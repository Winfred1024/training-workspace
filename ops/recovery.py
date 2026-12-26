"""Local-only database + immutable ready objects backup and non-destructive restore drill."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
BACKUPS = LOCAL / "backups"
DOCKER = ["docker", "compose", "-p", "labtraining", "exec", "-T", "db"]
PSQL = ["psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-U", "lab", "-d"]
FILES = """SELECT coalesce(json_agg(json_build_object(
    'id', id, 'sha256', lower(sha256), 'size', size) ORDER BY id), '[]'::json)
    FROM public.files WHERE status='ready'"""


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(4)


def command(*args, **kw):
    return subprocess.run([*DOCKER, *args], cwd=ROOT, check=True, **kw)


def sha(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def copy_objects(source, target, files):
    if source.is_symlink():
        raise ValueError("不允许以符号链接作为原件目录")
    target.mkdir(parents=True)
    for entry in files:
        key = entry["id"]
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", key):
            raise ValueError("文件 ID 不合法")
        src, dst = source / key, target / key
        if src.is_symlink() or not src.is_file() or dst.exists():
            raise ValueError("缺少原件或 ID 冲突 " + key)
        shutil.copyfile(src, dst)
        if dst.stat().st_size != entry["size"] or sha(dst) != entry["sha256"]:
            raise ValueError("原件大小或 SHA-256 不一致 " + key)


def backup():
    BACKUPS.mkdir(parents=True, exist_ok=True)
    name = stamp()
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=BACKUPS) as temp:
        work = Path(temp)
        archive = work / "data.dump"
        # Keep the exporting session alive until pg_dump finishes. Both queries see
        # exactly the same committed rows, even if another upload completes meanwhile.
        with subprocess.Popen([*DOCKER, *PSQL, "lab"], cwd=ROOT, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as db:
            try:
                db.stdin.write("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
                               f"SELECT json_build_array(pg_export_snapshot(), ({FILES}));\n")
                db.stdin.flush()
                line = db.stdout.readline()
                if not line:
                    raise RuntimeError("无法取得 PostgreSQL 快照，检查服务和 files 表")
                snapshot, files = json.loads(line)
                with archive.open("wb") as out:
                    command("pg_dump", "-U", "lab", "-d", "lab", "-Fc", "--no-acl",
                            "--snapshot=" + snapshot, stdout=out)
            finally:
                db.stdin.close()  # EOF releases the read-only transaction
        if db.returncode != 0:
            raise RuntimeError("导出数据库快照失败")
        copy_objects(LOCAL / "storage" / "objects", work / "objects", files)
        manifest = {"id": name, "database_sha256": sha(archive), "files": files}
        write(work / "manifest.json", manifest)
        work.rename(BACKUPS / name)
    print(json.dumps({"backup": str(BACKUPS / name), "files": len(files)}, ensure_ascii=False))


def restore(name=None):
    pattern = r"[0-9]{8}_[0-9]{6}_[a-f0-9]{8}"
    if name is None:
        choices = sorted(p.name for p in BACKUPS.glob("*") if re.fullmatch(pattern, p.name))
        if not choices:
            raise RuntimeError("未发现已完成的备份")
        name = max(choices, key=lambda item: (BACKUPS / item).stat().st_mtime_ns)
    if not re.fullmatch(pattern, name):
        raise ValueError("请仅提供备份目录名")
    source = BACKUPS / name
    archive = source / "data.dump"
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if manifest["id"] != name or sha(archive) != manifest["database_sha256"]:
        raise ValueError("备份标识或数据库归档校验失败")
    key = stamp()
    db = "lab_drill_" + key
    dest = LOCAL / "restores" / key
    dest.mkdir(parents=True)
    print(f"演练库 {db}，演练目录 {dest}", flush=True)
    copy_objects(source / "objects", dest / "storage" / "objects", manifest["files"])
    (dest / "storage" / "parts").mkdir()
    command("createdb", "-U", "lab", "-T", "template0", db)
    with archive.open("rb") as dump:
        command("pg_restore", "-U", "lab", "-d", db, "--no-owner", "--no-acl",
                "--single-transaction", "--exit-on-error", stdin=dump)
    files = json.loads(command(*PSQL, db, "-c", FILES, stdout=subprocess.PIPE).stdout)
    if files != manifest["files"]:
        raise ValueError("恢复库文件清单与校验过的原件不一致")
    report = {"backup": name, "restored_database": db, "directory": str(dest),
              "verified_files": len(files), "verified_bytes": sum(i["size"] for i in files),
              "database_sha256": manifest["database_sha256"], "verified": True}
    write(dest / "verified.json", report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("backup")
    sub.add_parser("restore").add_argument("name", nargs="?")
    args = parser.parse_args()
    if args.mode == "backup":
        backup()
    else:
        restore(args.name)
