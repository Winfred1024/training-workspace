"""Human / authorized coding agent exchange. No outbound AI calls."""

import json
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from .core import (
    ROOT,
    STORE,
    P,
    allow,
    assigned,
    audit,
    check,
    engine,
    file_path,
    has,
    now,
    one,
    query,
    rows,
    uid,
    user,
)
from .work import submission

router = APIRouter()
ok = {"ok": True}


def reviewable(c, sid, u, edit=False):
    s = one(
        c,
        "select * from submissions where id=:s and project_id=:p and not mock"
        + (" for update" if edit else ""),
        s=sid,
    )
    check(s, "作业不存在", 404)
    check(assigned(c, u, s["course_id"], s["user_id"]) and u["id"] != s["user_id"])
    if edit:
        e = one(
            c,
            "select 1 from enrollments where project_id=:p and course_id=:k and user_id=:u and enabled for update",
            k=s["course_id"],
            u=s["user_id"],
        )
        check(
            e and one(c, "select 1 from latest_work where id=:s", s=sid),
            "只能操作当前有效名单内的最新版本",
            409,
        )
    return s


@router.get("/submissions/{sid}")
def review(sid: str, u=Depends(user)):
    with engine.begin() as c:
        s = reviewable(c, sid, u)
        obj = submission(c, s)
        obj["evaluation"] = (
            one(
                c,
                "select score,conclusion,evidence,advice,published from evaluations where submission_id=:s order by id desc limit 1",
                s=sid,
            )
            if has(u, "teacher", "admin")
            else None
        )
        obj["sessions"] = rows(
            c,
            """select x.id,x.title,i.agent,(select count(*) from agent_messages where session_id=x.id) count
        from attachments a join files f on f.id=a.file_id join agent_imports i on i.id=f.id join agent_sessions x on x.import_id=i.id
        where a.submission_id=:s and f.project_id=:p and f.user_id=:owner and f.course_id=:k and not f.mock""",
            s=sid,
            owner=s["user_id"],
            k=s["course_id"],
        )
        audit(c, u, "查看作业", sid)
        return obj


@router.get("/sessions/{sid}")
def messages(sid: str, u=Depends(user)):
    with engine.begin() as c:
        f = one(
            c,
            """select f.* from agent_sessions x join files f on f.id=x.import_id where x.id=:id and f.project_id=:p and not f.mock
         and exists(select 1 from attachments a join submissions s on s.id=a.submission_id where a.file_id=f.id and not s.mock and s.project_id=f.project_id and s.user_id=f.user_id and s.course_id=f.course_id)""",
            id=sid,
        )
        check(f and assigned(c, u, f["course_id"], f["user_id"]))
        audit(c, u, "阅读会话", sid)
        return rows(
            c,
            "select role,content from agent_messages where session_id=:id order by seq",
            id=sid,
        )


class Status(BaseModel):
    status: Literal["待核验", "有效", "无效", "待补交"]
    reason: str = Field(default="", max_length=1000)


@router.post("/submissions/{sid}/status")
def status(sid: str, d: Status, u=Depends(user)):
    check(d.status not in ("待补交", "无效") or d.reason.strip(), "请填写原因", 400)
    with engine.begin() as c:
        reviewable(c, sid, u, True)
        query(
            c,
            "update submissions set status=:status,reason=:reason where id=:s",
            s=sid,
            **d.model_dump(),
        )
        audit(c, u, "核验为" + d.status, sid)
    return ok


class Eval(BaseModel):
    score: float | None = Field(default=None, ge=0, le=100)
    advice: str = Field(min_length=1, max_length=30000)
    evidence: str = Field(min_length=1, max_length=30000)
    conclusion: str = Field(min_length=1, max_length=30000)
    source: str = Field(default="manual", max_length=200)


class Item(Eval):
    submission_id: str


class Batch(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=1000)


def write(c, sid, d, u, source):
    check(
        all(s.strip() for s in (d.advice, d.evidence, d.conclusion)),
        "建议、依据和结论不能为空",
        400,
    )
    reviewable(c, sid, u, True)
    query(
        c,
        "update evaluations set published=false where submission_id=:s and published",
        s=sid,
    )
    query(
        c,
        """insert into evaluations(submission_id,score,advice,evidence,conclusion,author,source) values(:s,:score,:advice,:evidence,:conclusion,:a,:source)""",
        s=sid,
        score=d.score,
        advice=d.advice,
        evidence=d.evidence,
        conclusion=d.conclusion,
        a=u["id"],
        source=source,
    )
    audit(c, u, "保存评价", sid)


@router.post("/submissions/{sid}/evaluation")
def single(sid: str, d: Eval, u=Depends(user)):
    allow(u, "admin", "teacher")
    with engine.begin() as c:
        write(c, sid, d, u, d.source)
    return ok


@router.post("/evaluations")
def batch(d: Batch, u=Depends(user)):
    allow(u, "admin", "teacher")
    check(
        len({i.submission_id for i in d.items}) == len(d.items),
        "一批中存在重复作业",
        400,
    )
    with engine.begin() as c:
        for i in sorted(d.items, key=lambda x: x.submission_id):
            write(c, i.submission_id, i, u, "batch:" + i.source)
    return ok


class Publish(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=1000)
    published: bool


@router.post("/publish")
def publish(d: Publish, u=Depends(user)):
    allow(u, "admin", "teacher")
    with engine.begin() as c:
        for sid in sorted(set(d.ids)):
            reviewable(c, sid, u, True)
            check(
                query(
                    c,
                    "update evaluations set published=:pub where id=(select max(id) from evaluations where submission_id=:s)",
                    s=sid,
                    pub=d.published,
                ).rowcount,
                "所选作业缺少评价，未执行本批操作",
                409,
            )
            audit(c, u, "发布建议" if d.published else "撤回建议", sid)
    return ok


class Analysis(BaseModel):
    source: str = Field(min_length=1, max_length=200)
    user_id: str | None = None
    data: dict


@router.post("/analytics")
def analytics(d: Analysis, u=Depends(user)):
    allow(u, "admin")
    with engine.begin() as c:
        if d.user_id:
            check(
                one(c, "select 1 from users where id=:u and project_id=:p", u=d.user_id)
            )
        query(
            c,
            "insert into analytics(project_id,user_id,source,data) values(:p,:u,:s,:d)",
            u=d.user_id,
            s=d.source,
            d=Jsonb(d.data),
        )
        audit(c, u, "写入分析", d.source)
    return ok


@router.get("/audit")
def audit_list(u=Depends(user)):
    allow(u, "admin")
    with engine.begin() as c:
        return rows(
            c,
            "select created_at,actor,action,target from audit where project_id=:p order by id desc limit 300",
        )


@router.get("/jobs")
def jobs(u=Depends(user)):
    allow(u, "admin")
    with engine.begin() as c:
        return rows(
            c,
            "select * from jobs where project_id=:p order by created_at desc limit 300",
        )


@router.get("/backups")
def backups(u=Depends(user)):
    allow(u, "admin")
    return [
        dict(
            name=f.parent.name,
            size=f.stat().st_size,
            created_at=datetime.fromtimestamp(f.stat().st_mtime, timezone.utc),
        )
        for f in sorted((ROOT / ".local/backups").glob("*/data.dump"), reverse=True)
        if not f.parent.name.startswith(".")
    ]


def encode(x):
    def iso(v):
        if hasattr(v, "isoformat"):
            return v.isoformat()
        return float(v)

    return json.dumps(x, ensure_ascii=False, default=iso)


def dump(c, out):
    with zipfile.ZipFile(out, "w", allowZip64=True) as z:

        def put(name, data):
            z.writestr(name, encode(data))

        z.write(ROOT / "AGENTS.md", "AGENTS.md")
        z.write(ROOT / "docs/数据字典.md", "schema.md")
        put(
            "manifest.json",
            dict(project_id=P, created_at=now(), snapshot=uid(), mode="formal-only"),
        )
        put(
            "assignments/forms.json", rows(c, "select * from forms where project_id=:p")
        )
        put(
            "assignments/courses.json",
            rows(
                c,
                "select id,title,lesson_date,deadline,version from courses where project_id=:p",
            ),
        )
        for person in rows(
            c,
            """select id,department,position,array(select course_id from enrollments where user_id=u.id and enabled order by 1) courses from users u where project_id=:p and 'student'=any(roles)""",
        ):
            put("students/" + person["id"] + "/profile.json", person)
        with z.open("submissions.jsonl", "w") as log:
            for item in query(
                c,
                """select s.*,l.id is not null is_latest from submissions s left join latest_work l on l.id=s.id where s.project_id=:p and not s.mock order by user_id,course_id,version""",
            ).mappings():
                log.write((encode(dict(item)) + "\n").encode())
        for s in rows(
            c,
            "select * from submissions where project_id=:p and not mock order by user_id,course_id,version",
        ):
            base = f"students/{s['user_id']}/lesson-{s['course_id']:02d}/versions/{s['version']}/"
            obj = submission(c, s)
            for f in obj["files"]:
                file = one(
                    c,
                    "select * from files where project_id=:p and user_id=:u and course_id=:k and not mock and id=:id",
                    id=f["id"],
                    u=s["user_id"],
                    k=s["course_id"],
                )
                check(file)
                f["path"] = (
                    base + f["field"] + "/" + f["id"] + Path(f["name"]).suffix.lower()
                )
                z.write(file_path(f["id"]), f["path"])
                f["metadata"] = file["metadata"]
                for ses in rows(
                    c, "select * from agent_sessions where import_id=:id", id=f["id"]
                ):
                    ses["messages"] = rows(
                        c,
                        """select m.seq,m.role,m.content,m.recorded_at,(select json_agg(json_build_object('name',t.name,'arguments',t.arguments,'result',t.result)) from agent_tool_calls t where t.message_id=m.id) tool_calls from agent_messages m where session_id=:id order by seq""",
                        id=ses["id"],
                    )
                    put(base + "conversations/" + ses["id"] + ".json", ses)
            put(base + "submission.json", obj)
        put(
            "evaluations/history.json",
            rows(
                c,
                "select e.* from evaluations e join submissions s on s.id=e.submission_id where s.project_id=:p and not s.mock",
            ),
        )
        put(
            "analytics/results.json",
            rows(c, "select * from analytics where project_id=:p"),
        )


@router.get("/snapshot.zip")
def snapshot(u=Depends(user)):
    allow(u, "admin")
    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    tmp.close()
    path = Path(tmp.name)
    try:
        with engine.begin() as c:
            query(c, "set transaction isolation level repeatable read")
            dump(c, path)
            audit(c, u, "导出正式作业快照", P)
        return FileResponse(
            path, filename="training-data.zip", background=BackgroundTask(path.unlink)
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise


@router.post("/snapshots")
def request_snapshot(u=Depends(user)):
    allow(u, "admin")
    with engine.begin() as c:
        query(c, "select 1 from projects where id=:p for update")
        job = one(
            c,
            "select id from jobs where project_id=:p and kind='snapshot' and status='queued' limit 1",
        )
        if not job:
            job = one(
                c,
                "insert into jobs(id,project_id,kind) values(:id,:p,'snapshot') returning id",
                id=uid(),
            )
        audit(c, u, "申请生成快照", job["id"])
        return job


def snapshot_info(c, jid):
    job = one(
        c,
        "select status,error,id from jobs where id=:id and project_id=:p and kind='snapshot'",
        id=jid,
    )
    check(job, "快照不存在", 404)
    return job


@router.get("/snapshots/{jid}")
def status_snapshot(jid: str, u=Depends(user)):
    allow(u, "admin")
    with engine.begin() as c:
        return snapshot_info(c, jid)


@router.get("/snapshots/{jid}/download")
def download_snapshot(jid: str, u=Depends(user)):
    allow(u, "admin")
    with engine.begin() as c:
        job = snapshot_info(c, jid)
        output = STORE / "snapshots" / (job["id"] + ".zip")
        check(
            job["status"] == "done" and output.is_file(),
            "尚未完成或已过期，请重新生成",
            409,
        )
        audit(c, u, "下载快照", jid)
        return FileResponse(output, filename="training-data-" + jid + ".zip")
