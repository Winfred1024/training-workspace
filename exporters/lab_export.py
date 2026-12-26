"""Offline export wizard. No dependencies, network, clipboard, browser or uploads."""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import re
import sys
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from server.parser import (
    MAX_BATCH,
    MAX_FILE,
    MAX_MESSAGES,
    MAX_SESSIONS,
    VERSION,
    _events,
    _json,
)

_DSH = re.compile(r"session(?:\.v(\d+))?\.jsonl(?:\.zstd)?$")
_SECRET = re.compile(
    r"(?i)(?:api[_-]?key|password|passwd|secret|token|authorization|cookie|密码|密钥)"
)
_MASKS = [
    re.compile(
        r"(?i)\b(?:sk-[\w-]{12,}|gh[pousr]_[\w-]{12,}|github_pat_[\w-]{12,}|AKIA[A-Z0-9]{16})\b"
    ),
    re.compile(r"(?i)\bbearer\s+[^\s,;]+"),
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
        re.DOTALL,
    ),
    re.compile(
        r"(?i)(?:api[_-]?key|password|passwd|secret|token|authorization|cookie|密码|密钥)"
        r"""["']?\s*[:：=]\s*[^\r\n]+"""
    ),
    re.compile(r"(?<![\w.-])[\w.-]{1,64}@[\w.-]{1,253}\.[a-zA-Z]{2,63}"),
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
]


def _safe_print(value):
    print("".join(c if c.isprintable() or c in "\n\t" else "?" for c in str(value)))


def _redact(value, counter):
    if isinstance(value, str):
        for pattern in _MASKS:
            value, n = pattern.subn("[已遮盖]", value)
            counter[0] += n
        return value
    if isinstance(value, dict):
        obj = {}
        for k, v in value.items():
            if _SECRET.search(k) and k not in {
                "input_tokens",
                "output_tokens",
                "total_tokens",
                "cached_input_tokens",
            }:
                obj[k] = "[已遮盖]"
                counter[0] += 1
            else:
                obj[_redact(k, counter)] = _redact(v, counter)
        return obj
    if isinstance(value, list):
        return [_redact(v, counter) for v in value]
    return value


@contextmanager
def stream(path):
    if path.suffix == ".zstd":
        try:
            from compression import zstd
        except ImportError as e:
            raise ValueError("DSH 压缩日志需要 Python 3.14+") from e
        try:
            with zstd.open(path, mode="rb") as f:
                yield f
        except zstd.ZstdError as e:
            raise ValueError("DSH 压缩日志损坏") from e
    else:
        with path.open("rb") as f:
            yield f


def _candidates(root, agent):
    if not root.is_dir() or root.is_symlink():
        raise ValueError("会话目录不存在或为符号链接")
    for base, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(base) / d).is_symlink())
        files = sorted(
            n
            for n in names
            if not (Path(base) / n).is_symlink() and (Path(base) / n).is_file()
        )
        if agent == "dsh":
            choices = [(int(m[1] or 0), n) for n in files if (m := _DSH.fullmatch(n))]
            if choices:
                yield Path(base) / max(choices)[1]
        else:
            for n in files:
                if n.endswith(".jsonl"):
                    yield Path(base) / n


def _id(path):
    if not isinstance(path, str) or not os.path.isabs(path):
        return None
    return os.path.normcase(os.path.normpath(path))


def _header(row, agent):
    if agent == "codex" and row.get("type") in ("session_meta", "turn_context"):
        return row.get("payload", {})
    if agent == "dsh" and row.get("type") == "session":
        return row
    return {}


@dataclass
class Source:
    path: Path
    project: str
    agent: str
    tag: str
    created: str


def discover(root, project, agent):
    target = _id(project)
    if not target:
        raise ValueError("项目必须填写绝对路径")
    items, skipped = [], 0
    for path in _candidates(root, agent):
        try:
            with stream(path) as f:
                head = _json(f.readline(2**20).decode("utf-8-sig"))
            header = _header(head, agent)
            cwd = _id(header.get("cwd"))
            if not cwd:
                skipped += 1
            if cwd == target:
                when = (
                    header.get("timestamp")
                    or header.get("createdAt")
                    or head.get("timestamp")
                    or ""
                )
                if isinstance(when, (int, float)) and 1e11 < when < 1e13:
                    when = dt.datetime.fromtimestamp(when / 1000).isoformat(
                        timespec="minutes"
                    )
                items.append(
                    Source(
                        path,
                        target,
                        agent,
                        str(header.get("id") or "?")[:64],
                        str(when)[:48],
                    )
                )
        except (
            ValueError,
            OSError,
            AttributeError,
            EOFError,
            TypeError,
            OverflowError,
        ):
            if path.suffix == ".zstd" and sys.version_info < (3, 14):
                raise ValueError("检出 DSH 压缩日志，请用 Python 3.14+ 运行")
            skipped += 1
    return items, skipped


def prepare(item, details=False):
    # Check the project again before reading. Do not copy raw logs or ambient files.
    if item.path.is_symlink() or not item.path.is_file():
        raise ValueError("源文件已更改")
    with stream(item.path) as f:

        def rows():
            total = 0
            while raw := f.readline(MAX_FILE + 1):
                total += len(raw)
                if total > 256 * 1024**2 or len(raw) > MAX_FILE:
                    raise ValueError("源会话过大，请改用所选对话导出")
                row = _json(raw.decode("utf-8-sig"))
                if (
                    total == len(raw)
                    and _id(_header(row, item.agent).get("cwd")) != item.project
                ):
                    raise ValueError("所属目录变化，请重新选择")
                yield row

        session = _events(rows(), "会话")
    if not details:
        for message in session["messages"]:
            for c in message["tool_calls"]:
                c.update(arguments=None, result=None)
            if message["role"] == "tool":
                message["content"] = "[未附带工具输出]"
    counter = [0]
    export = _redact(session, counter)
    export["source"] = item.agent
    return export, counter[0]


def write_archive(target: Path, prepared):
    if not prepared or len(prepared) > MAX_SESSIONS:
        raise ValueError("请选择 1 至 1000 个会话")
    if sum(len(s["messages"]) for s in prepared) > MAX_MESSAGES:
        raise ValueError("超过消息数量上限，请分批导出")
    # Write to memory before creating the destination, never overwrite an old file.
    buf = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i, session in enumerate(prepared, 1):
            data = json.dumps(session, ensure_ascii=False).encode("utf-8")
            total += len(data)
            if len(data) > MAX_FILE or total > MAX_BATCH:
                raise ValueError("超过会话包大小限制，请分批导出")
            name = f"sessions/{i:04}.json"
            z.writestr(name, data)
            if z.getinfo(name).compress_size * 250 < len(data):
                raise ValueError("压缩比超过平台限制，请去除重复数据")
        z.writestr(
            "manifest.json", json.dumps({"version": VERSION, "count": len(prepared)})
        )
    if buf.tell() > MAX_FILE:
        raise ValueError("导出 ZIP 超过 50 MiB，请分批导出")
    if target.suffix.lower() != ".zip":
        raise ValueError("请指定 .zip 文件名")
    with os.fdopen(
        os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as outfile:
        outfile.write(buf.getbuffer())


def wizard():
    arg = argparse.ArgumentParser(
        description="按会话起始工程目录离线导出作业，所有文件留在本机"
    )
    arg.add_argument("--agent", choices=("codex", "dsh"))
    arg.add_argument("--project", help="工程绝对路径，匹配记录中的 cwd")
    arg.add_argument(
        "--root", type=Path, help="自定义的会话存储根目录，如 DSH 的 sessions 目录"
    )
    arg.add_argument("--out", type=Path, help="目标 ZIP 文件，须尚不存在")
    arg.add_argument(
        "--details", action="store_true", help="包含工具参数与结果，可能带有敏感内容"
    )
    args = arg.parse_args()
    print(
        "作业会话导出助手 · 离线版\n仅处理经许可的培训工程。不要导出真实员工或客户数据。"
    )
    agent = args.agent or input("工具 (codex/dsh) > ").strip().lower()
    if agent not in ("codex", "dsh"):
        raise ValueError("工具名称不正确")
    project = args.project or input("项目绝对路径 > ").strip().strip('"')
    if not project:
        raise ValueError("请填写实际工程目录")
    project = str(Path(project).expanduser())
    if args.root:
        roots = [args.root.expanduser()]
    elif agent == "codex":
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        roots = [home / "sessions", home / "archived_sessions"]
    else:
        roots = [Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh") / "sessions"]
    all_items, unreadable = [], 0
    for root in roots:
        if root.exists():
            items, errors = discover(root, project, agent)
            all_items.extend(items)
            unreadable += errors
    if unreadable:
        print(f"有 {unreadable} 个日志头不可读，可能漏选，请检查来源。")
    if not all_items:
        raise ValueError("找不到匹配的本地会话。请核对工程和日志路径、会话格式")
    print(f"起始目录精确匹配 {len(all_items)} 个日志。请确认会话期间未处理其他项目。")
    for i, item in enumerate(all_items, 1):
        _safe_print(f"{i:>3}  {item.created}  {item.tag}")
    print("输入 all 选择全部，或填逗号分隔的编号。回车退出。")
    chosen = input("选择 > ").strip()
    if not chosen:
        return
    ids = (
        range(1, len(all_items) + 1)
        if chosen.lower() == "all"
        else sorted({int(k) for k in chosen.split(",")})
    )
    if len(ids) > MAX_SESSIONS or min(ids) < 1 or max(ids) > len(all_items):
        raise ValueError("选择编号无效或数量超限")
    if args.details:
        print("注意，此次会包含工具参数与输出，可能含无关项目、密钥或个人数据。")
    selection, size = {}, 0
    for i in ids:
        try:
            data, hidden = prepare(all_items[i - 1], args.details)
        except (
            OSError,
            EOFError,
            ValueError,
            TypeError,
            RecursionError,
            AttributeError,
        ):
            print(f"#{i} 无法读取或没有可见对话，已排除。请检查日志是否完整。")
            continue
        size += len(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        if size > MAX_BATCH:
            raise ValueError("请减少选择并分批导出")
        selection[i] = data
        preview = next(
            (m["content"] for m in data["messages"] if m["role"] == "user"), ""
        )
        _safe_print(
            f"#{i}  {len(data['messages'])} 条消息，已遮盖 {hidden} 处，首问 {preview[:68]}"
        )
    if not selection:
        raise ValueError("没有可导出的会话")
    print(f"已选 {len(ids)} 项，其中 {len(selection)} 项可以导出。")
    print("自动遮盖可能遗漏敏感信息。输入正编号查看完整内容，负编号排除该会话。")
    print("仅在检查全部所选内容后输入 EXPORT 保存，回车取消。")
    while selection:
        command = input("预览 / 排除 / EXPORT > ").strip()
        if not command:
            return
        if command == "EXPORT":
            dest = (
                args.out
                or Path(input("另存为 (.zip) > ").strip().strip('"')).expanduser()
            )
            write_archive(dest, list(selection.values()))
            _safe_print(f"已保存 {len(selection)} 份会话至 {dest}，请核对后自行上传。")
            return
        if (
            not re.fullmatch(r"-?\d{1,6}", command)
            or abs(int(command)) not in selection
        ):
            print("请输入已选的编号")
            continue
        n = int(command)
        if n < 0:
            del selection[-n]
            print(f"已排除 {-n}")
        else:
            _safe_print(json.dumps(selection[n], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        wizard()
    except (
        KeyboardInterrupt,
        EOFError,
        ValueError,
        OSError,
        TypeError,
        RecursionError,
        AttributeError,
    ) as exc:
        _safe_print(
            "导出中止，请检查本地路径、日志格式与文件权限。"
            if not isinstance(exc, ValueError)
            else str(exc)
        )
        sys.exit(1)
