import hashlib
import math
import os
import re
import secrets
import shutil
import zipfile
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import jsonschema
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from PIL import Image
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .core import (
    STORE,
    assigned,
    audit,
    check,
    course,
    engine,
    enqueue,
    file_path,
    has,
    now,
    one,
    query,
    rows,
    uid,
    user,
)

router = APIRouter()
MB = 1024 * 1024
CHUNK = 5 * MB
MAX_PENDING_BYTES = 300 * MB
MAX_PENDING_FILES = 300


def in_time(x):
    return x["published"] and now() < x["deadline"] + timedelta(seconds=1)


def url_ok(url):
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme in ("https", "http")
            and parsed.hostname
            and not parsed.username
            and not any(ch.isspace() for ch in url)
        )
    except ValueError:
        return False


def validate_file(path, name):
    ext = Path(name).suffix.lower()
    try:
        if ext in (".docx", ".pptx", ".xlsx", ".zip"):
            with zipfile.ZipFile(path) as z:
                check(
                    0 < len(z.infolist()) <= 15000
                    and sum(i.file_size for i in z.infolist()) <= 512 * MB,
                    "压缩包过大或文件数量异常",
                    400,
                )
                key = {
                    ".docx": "word/document.xml",
                    ".pptx": "ppt/presentation.xml",
                    ".xlsx": "xl/workbook.xml",
                }.get(ext)
                if key:
                    check(
                        "[Content_Types].xml" in z.namelist()
                        and key in z.namelist()
                        and z.getinfo(key).file_size > 0
                        and z.testzip() is None,
                        "Office 文件不完整",
                        400,
                    )
        elif ext in (".png", ".jpg", ".jpeg", ".webp"):
            with Image.open(path) as im:
                check(
                    im.format in ("JPEG", "PNG", "WEBP")
                    and im.width * im.height <= 40000000,
                    "图片格式或大小不合适",
                    400,
                )
                im.verify()
        elif ext == ".pdf":
            with path.open("rb") as fp:
                check(fp.read(5) == b"%PDF-", "无效 PDF", 400)
    except (
        OSError,
        ValueError,
        RuntimeError,
        zipfile.BadZipFile,
        Image.DecompressionBombError,
        SyntaxError,
        EOFError,
    ):
        check(False, "文件损坏或格式不正确", 400)


def info(f):
    return {k: f[k] for k in ("id", "name", "size", "field", "sha256", "status")}


def submission(c, s):
    obj = {
        k: s[k]
        for k in (
            "id",
            "version",
            "answers",
            "submitted_at",
            "receipt",
            "status",
            "reason",
            "schema_version",
        )
    }
    obj["files"] = [
        info(f)
        for f in rows(
            c,
            """
        select f.* from attachments a join submissions s on s.id=a.submission_id
        join files f on f.id=a.file_id and (f.project_id,f.course_id,f.user_id,f.mock)
            =(s.project_id,s.course_id,s.user_id,s.mock)
        where s.project_id=:p and s.id=:id and f.status='ready' and f.field!='resource'
        order by f.field,f.name""",
            id=s["id"],
        )
    ]
    e = one(
        c,
        "select advice,published from evaluations where submission_id=:id order by id desc limit 1",
        id=s["id"],
    )
    obj["advice"] = e["advice"] if e and e["published"] else ""
    return obj


@router.get("/courses")
def courses(u=Depends(user)):
    with engine.begin() as c:
        staff = has(u, "admin", "teacher", "manager", "assistant")
        data = rows(
            c,
            """
            select c.*,f.schema,f.uploads,e.enabled enrolled,e.extension,w.id sid,
              w.version work_version,w.status,w.submitted_at,w.reason,ev.advice,ev.published visible
            from courses c
            join forms f on (f.project_id,f.course_id,f.version)=(c.project_id,c.id,c.version)
            left join enrollments e on (e.project_id,e.course_id,e.user_id)=(c.project_id,c.id,:id) and e.enabled
            left join lateral (
              select id,version,status,submitted_at,reason from submissions
              where project_id=c.project_id and user_id=e.user_id and course_id=c.id and not mock
              order by version desc limit 1
            ) w on true
            left join lateral (
              select published,advice from evaluations where submission_id=w.id order by id desc limit 1
            ) ev on true
            where c.project_id=:p and (:staff or e.enabled) order by c.id
        """,
            staff=staff,
            id=u["id"],
        )
        for x in data:
            k = x["id"]
            if staff:
                scope = (
                    " and e.assistant_id=:a"
                    if not has(u, "admin", "teacher", "manager")
                    else ""
                )
                x["stats"] = one(
                    c,
                    """select count(*) expected,count(s.id) submitted,count(*)-count(s.id) missing,count(*) filter(where s.status='待补交') pending,count(*) filter(where s.status='有效') valid from enrollments e left join latest_work s using(project_id,course_id,user_id) where e.project_id=:p and e.course_id=:k and e.enabled"""
                    + scope,
                    k=k,
                    a=u["id"],
                )
            if x["enrolled"]:
                deadline = max(x["deadline"], x["extension"] or x["deadline"])
                x["mine"] = dict(
                    id=x["sid"],
                    version=x["work_version"] or 0,
                    status=x["status"] or "未交",
                    submitted_at=x["submitted_at"],
                    reason=x["reason"] if x["status"] == "待补交" else "",
                    deadline=deadline,
                    advice=x["advice"] if x["visible"] else "",
                )
                if not staff:
                    x["deadline"] = deadline
            for key in [
                "sid",
                "work_version",
                "status",
                "submitted_at",
                "reason",
                "advice",
                "visible",
                "extension",
                "enrolled",
            ]:
                x.pop(key)
            props = x["schema"]["properties"]
            order = x["schema"].get(
                "x-order", list(x["schema"]["required"]) + list(props)
            )
            x["schema"]["properties"] = {
                key: props[key] for key in order if key in props
            }
        return data


@router.get("/courses/{k}/work")
def work(k: int, mock: bool = False, u=Depends(user)):
    with engine.begin() as c:
        x = course(c, k, u)
        params = dict(k=k, u=u["id"], m=mock)
        where = " where project_id=:p and course_id=:k and user_id=:u and mock=:m"
        draft = one(c, "select * from drafts" + where, **params)
        versions = rows(
            c, "select * from submissions" + where + " order by version desc", **params
        )
        files = (
            [
                info(f)
                for f in rows(
                    c,
                    "select * from files"
                    + where
                    + " and id=any(:ids) and status='ready' and field!='resource'",
                    ids=draft["file_ids"],
                    **params,
                )
            ]
            if draft
            else []
        )
        return dict(
            draft=dict(answers=draft["answers"] if draft else {}, files=files),
            versions=[submission(c, s) for s in versions],
            deadline=x["deadline"],
            reason=x.get("reason", ""),
            open=mock or in_time(x),
        )


class Upload(BaseModel):
    mock: bool = False
    field: str
    name: str = Field(min_length=1, max_length=200)
    size: int = Field(gt=0, le=50 * MB)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")


def clean_name(name):
    return (
        name not in (".", "..")
        and not re.search(r"[\\/\x00-\x1f]", name)
        and len(name.encode()) <= 240
    )


def accepts(x, key, name):
    field = next((f for f in x["uploads"] if f["key"] == key), None)
    return bool(
        field
        and clean_name(name)
        and Path(name).suffix.lower() in field["accept"].split(",")
    )


def reserve_space(c, k, u, d):
    # The enrollment row is locked. Reserve each partial's full size at creation,
    # then count it exactly once until formally attached (including drafts).
    usage = one(
        c,
        """select count(*) n,coalesce(sum(f.size),0) total from files f
        where f.project_id=:p and f.course_id=:k and f.user_id=:u and f.mock=:m
          and f.field!='resource' and f.status in ('ready','partial')
          and not exists (select 1 from attachments a join submissions s on s.id=a.submission_id
              where a.file_id=f.id and (s.project_id,s.course_id,s.user_id,s.mock)
                  =(f.project_id,f.course_id,f.user_id,f.mock))""",
        k=k,
        u=u["id"],
        m=d.mock,
    )
    check(
        usage["n"] < MAX_PENDING_FILES and usage["total"] + d.size <= MAX_PENDING_BYTES,
        "本课未提交附件已达上限，请先提交已有附件或联系管理员",
        413,
    )


def reconcile_parts(c, f):
    # Temporary pieces are intentionally absent from a restored backup.
    if f["status"] != "partial":
        return
    folder = STORE / "parts" / f["id"]
    present = []
    for index in sorted(set(f["received"])):
        path = folder / str(index)
        size = min(CHUNK, f["size"] - index * CHUNK)
        if index >= 0 and size > 0 and path.is_file() and path.stat().st_size == size:
            present.append(index)
    if present != f["received"]:
        query(
            c,
            "update files set received=:parts where id=:id",
            parts=present,
            id=f["id"],
        )
        f["received"] = present


@router.post("/courses/{k}/uploads")
def start(k: int, d: Upload, u=Depends(user)):
    with engine.begin() as c:
        x = course(c, k, u, True)
        check(d.mock or in_time(x), "尚未发布或已截止")
        check(accepts(x, d.field, d.name), "文件类型不支持", 400)
        kw = dict(k=k, u=u["id"], **d.model_dump())
        f = one(
            c,
            "select * from files where project_id=:p and course_id=:k and user_id=:u and mock=:mock and field=:field and sha256=:sha256 and size=:size and name=:name for update",
            **kw,
        )
        if not f:
            reserve_space(c, k, u, d)
            f = one(
                c,
                "insert into files(id,project_id,course_id,user_id,mock,field,name,size,sha256) values(:id,:p,:k,:u,:mock,:field,:name,:size,:sha256) returning *",
                id=uid(),
                **kw,
            )
        else:
            reconcile_parts(c, f)
            query(c, "update files set updated_at=now() where id=:id", id=f["id"])
        return dict(
            id=f["id"],
            received=f["received"],
            chunk_size=CHUNK,
            ready=f["status"] == "ready",
        )


def locked(c, fid, u):
    # Keep the same course -> enrollment -> file lock order as start() and save().
    by_id = " from files where project_id=:p and user_id=:u and id=:id and field!='resource'"
    target = one(c, "select course_id" + by_id, u=u["id"], id=fid)
    check(target, "上传任务不存在", 404)
    x = course(c, target["course_id"], u, True)
    f = one(
        c,
        "select *" + by_id + " and course_id=:k for update",
        u=u["id"],
        id=fid,
        k=x["id"],
    )
    check(f, "上传任务不存在", 404)
    if f["status"] != "ready":
        check(f["mock"] or in_time(x), "尚未发布或已截止")
        check(accepts(x, f["field"], f["name"]), "表单已更新，请刷新", 409)
        reconcile_parts(c, f)
    return f


def put(fid, index, data, u):
    with engine.begin() as c:
        f = locked(c, fid, u)
        check(
            0 <= index < math.ceil(f["size"] / CHUNK)
            and len(data) == min(CHUNK, f["size"] - index * CHUNK),
            "分片编号或长度不一致",
            400,
        )
        folder = STORE / "parts" / fid
        path = folder / str(index)
        if f["status"] == "ready":
            with file_path(fid).open("rb") as fp:
                fp.seek(index * CHUNK)
                check(fp.read(len(data)) == data, "与原分片冲突", 409)
        elif index in f["received"]:
            check(path.read_bytes() == data, "与原分片冲突", 409)
            query(c, "update files set updated_at=now() where id=:id", id=fid)
        else:
            folder.mkdir(exist_ok=True)
            path.write_bytes(data)
            query(
                c,
                "update files set received=array_append(received,:i),updated_at=now() where id=:id",
                i=index,
                id=fid,
            )
        return {"ok": True}


@router.put("/uploads/{fid}/{index}")
async def chunk(fid: str, index: int, request: Request, u=Depends(user)):
    data = bytearray()
    async for b in request.stream():
        check(len(data) + len(b) <= CHUNK, "单片超过 5 MiB", 413)
        data.extend(b)
    return await run_in_threadpool(put, fid, index, data, u)


@router.post("/uploads/{fid}/finish")
def finish(fid: str, u=Depends(user)):
    folder = STORE / "parts" / fid
    with engine.begin() as c:
        f = locked(c, fid, u)
        if f["status"] == "ready":
            return info(f)
        n = math.ceil(f["size"] / CHUNK)
        check(len(f["received"]) == n, "分片尚未全部上传", 409)
        tmp = folder / "joined"
        sha = hashlib.sha256()
        with tmp.open("wb") as fp:
            for i in range(n):
                b = (folder / str(i)).read_bytes()
                sha.update(b)
                fp.write(b)
            fp.flush()
            os.fsync(fp.fileno())
        valid = tmp.stat().st_size == f["size"] and sha.hexdigest() == f["sha256"]
        if valid:
            validate_file(tmp, f["name"])
            tmp.replace(file_path(fid))
            f = one(
                c,
                "update files set status='ready',updated_at=now() where id=:id returning *",
                id=fid,
            )
            if f["field"] in ("history", "project", "screenshots"):
                enqueue(c, fid, f["field"])
        else:
            query(c, "update files set received='{}' where id=:id", id=fid)
    if valid:
        shutil.rmtree(folder, ignore_errors=True)
    check(valid, "整件校验失败，请重新上传", 400)
    return info(f)


@router.get("/files/{fid}")
def download(fid: str, u=Depends(user)):
    with engine.begin() as c:
        f = one(
            c,
            "select * from files where project_id=:p and id=:id and status='ready' and field!='resource'",
            id=fid,
        )
        check(f, "未找到文件", 404)
        if f["user_id"] == u["id"]:
            course(c, f["course_id"], u)
        else:
            check(
                not f["mock"]
                and assigned(c, u, f["course_id"], f["user_id"])
                and one(
                    c,
                    """select 1 from attachments a join submissions s on s.id=a.submission_id
                   where a.file_id=:id and s.project_id=:p and s.course_id=:k
                     and s.user_id=:u and not s.mock""",
                    id=fid,
                    k=f["course_id"],
                    u=f["user_id"],
                )
            )
        audit(c, u, "下载附件", fid)
        return FileResponse(
            file_path(fid), filename=f["name"], media_type="application/octet-stream"
        )


class Save(BaseModel):
    mock: bool = False
    answers: dict[str, str]
    file_ids: list[str] = Field(max_length=100)
    schema_version: int
    request_id: str = Field(default="", max_length=128)


def save(k, d, u, final):
    with engine.begin() as c:
        x = course(c, k, u, True)
        params = dict(k=k, u=u["id"], m=d.mock, r=d.request_id)
        where = " where project_id=:p and course_id=:k and user_id=:u and mock=:m"
        if final:
            check(d.request_id.strip(), "提交请求缺少编号", 400)
            old = one(
                c, "select * from submissions" + where + " and request_id=:r", **params
            )
            if old:
                previous = submission(c, old)
                check(
                    old["answers"] == d.answers
                    and old["schema_version"] == d.schema_version
                    and sorted(f["id"] for f in previous["files"])
                    == sorted(d.file_ids),
                    "该提交编号已用于另一份作业内容，请重新提交",
                    409,
                )
                return previous
        check(x["version"] == d.schema_version, "表单已更新，请刷新", 409)
        check(d.mock or x["published"], "作业未开放")
        schema = dict(x["schema"])
        if not final:
            schema.pop("required", None)
        try:
            jsonschema.validate(d.answers, schema)
        except jsonschema.ValidationError:
            check(False, "请按表单要求填写各项", 400)
        files = rows(
            c,
            "select * from files"
            + where
            + " and id=any(:ids) and status='ready' and field!='resource'",
            ids=d.file_ids,
            **params,
        )
        check(len(files) == len(d.file_ids), "附件重复、未就绪或无权使用", 400)
        check(
            all(accepts(x, f["field"], f["name"]) for f in files),
            "附件不符合当前表单，请刷新并重新选择",
            409,
        )
        check(sum(f["size"] for f in files) <= 100 * MB, "附件合计超过 100 MiB", 400)
        if final:
            for key in schema["required"]:
                check(d.answers[key].strip(), "必填项不能为空", 400)
            if "link" in schema["properties"]:
                check(url_ok(d.answers.get("link", "")), "请填写有效 HTTP(S) 链接", 400)
            for field in x["uploads"]:
                if field["required"]:
                    check(
                        any(f["field"] == field["key"] for f in files),
                        "请上传" + field["title"],
                        400,
                    )
        t = now()
        check(d.mock or t < x["deadline"] + timedelta(seconds=1), "已截止")
        if not final:
            query(
                c,
                """insert into drafts values(:p,:k,:u,:m,:a,:ids,:v,now()) on conflict(project_id,course_id,user_id,mock) do update set answers=excluded.answers,file_ids=excluded.file_ids,schema_version=excluded.schema_version,updated_at=now()""",
                a=Jsonb(d.answers),
                ids=d.file_ids,
                v=d.schema_version,
                **params,
            )
            return {"ok": True}
        v = one(
            c, "select coalesce(max(version),0)+1 n from submissions" + where, **params
        )["n"]
        sid = uid()
        s = one(
            c,
            """insert into submissions(id,project_id,course_id,user_id,mock,version,schema_version,answers,submitted_at,receipt,request_id) values(:id,:p,:k,:u,:m,:v,:sv,:a,:t,:receipt,:r) returning *""",
            id=sid,
            v=v,
            sv=d.schema_version,
            a=Jsonb(d.answers),
            t=t,
            receipt=("TRY-" if d.mock else "LAB-") + secrets.token_hex(9).upper(),
            **params,
        )
        for f in files:
            query(c, "insert into attachments values(:s,:f)", s=sid, f=f["id"])
        query(c, "delete from drafts" + where, **params)
        audit(c, u, "模拟提交" if d.mock else "正式提交", sid)
        return submission(c, s)


@router.post("/courses/{k}/draft")
def draft(k: int, d: Save, u=Depends(user)):
    return save(k, d, u, False)


@router.post("/courses/{k}/submit")
def submit(k: int, d: Save, u=Depends(user)):
    return save(k, d, u, True)
