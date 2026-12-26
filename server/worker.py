"""Run with python -m server.worker. Row locks are leases tied to DB connectivity."""

import shutil
import sys
import time
from pathlib import Path

from PIL import Image
from psycopg.types.json import Jsonb

from . import parser
from .core import STORE, engine, file_path, one, query, rows, uid


def sessions(c, fid, items):
    for s in items:
        sid = uid()
        query(
            c,
            "insert into agent_sessions values(:id,:f,:external_id,:title,:model,:started_at,:ended_at)",
            id=sid,
            f=fid,
            **s,
        )
        for seq, m in enumerate(s["messages"]):
            mid = one(
                c,
                "insert into agent_messages(session_id,seq,role,content,recorded_at) values(:id,:seq,:role,:content,:timestamp) returning id",
                id=sid,
                seq=seq,
                **m,
            )["id"]
            for call in m["tool_calls"]:
                query(
                    c,
                    "insert into agent_tool_calls(message_id,name,arguments,result) values(:m,:name,:a,:r)",
                    m=mid,
                    name=call["name"],
                    a=Jsonb(call["arguments"]),
                    r=Jsonb(call["result"]),
                )
        for a in s["artifacts"]:
            query(c, "insert into agent_artifacts values(:id,:a)", id=sid, a=Jsonb(a))
        query(
            c,
            "insert into agent_metrics values(:id,:data)",
            id=sid,
            data=Jsonb(s["metrics"]),
        )


def process(c, job):
    if job["kind"] == "snapshot":
        from .exchange import dump

        folder = STORE / "snapshots"
        folder.mkdir(exist_ok=True)
        tmp = folder / (job["id"] + ".tmp")
        try:
            # A separate repeatable-read connection fixes the selection and versions.
            with engine.begin() as export:
                query(
                    export, "set transaction isolation level repeatable read, read only"
                )
                dump(export, tmp)
            tmp.replace(folder / (job["id"] + ".zip"))
        finally:
            tmp.unlink(missing_ok=True)
        return
    fid = job["file_id"]
    path = file_path(fid)
    f = one(c, "select * from files where project_id=:p and id=:id", id=fid)
    ext = Path(f["name"]).suffix.lower()
    meta = {}
    if f["field"] == "history":
        agent = "自动识别"
        if ext in (".json", ".jsonl", ".md", ".txt", ".zip"):
            items = parser.parse(path, f["name"], agent)
            agent = " / ".join(
                sorted({str(x["metrics"].get("source", agent)) for x in items})
            )
            meta.update(sessions=len(items), parser=parser.VERSION)
            query(
                c,
                "insert into agent_imports values(:id,:agent,:v,'done')",
                id=fid,
                agent=agent,
                v=parser.VERSION,
            )
            sessions(c, fid, items)
        else:
            query(
                c,
                "insert into agent_imports values(:id,:agent,:v,'original_only')",
                id=fid,
                agent=agent,
                v=parser.VERSION,
            )
            meta["notice"] = "仅保留原件"
    elif f["field"] == "project":
        meta["entries"] = parser.index_zip(path) if ext == ".zip" else [f["name"]]
    elif f["field"] == "screenshots":
        with Image.open(path) as im:
            meta.update(width=im.width, height=im.height)
            im.thumbnail((320, 320))
            folder = STORE / "thumbs"
            folder.mkdir(exist_ok=True)
            im.convert("RGB").save(folder / fid, format="JPEG")
    query(c, "update files set metadata=:data where id=:id", data=Jsonb(meta), id=fid)


def tick():
    with engine.begin() as c:
        job = one(
            c,
            """select * from jobs where project_id=:p and status='queued' and next_at<=now() order by created_at limit 1 for update skip locked""",
        )
        if not job:
            return False
        try:
            with c.begin_nested():
                process(c, job)
        except Exception as e:
            fail = job["attempts"] >= 2 or isinstance(e, ValueError)
            error = str(e)[:200] if isinstance(e, ValueError) else type(e).__name__
            query(
                c,
                """update jobs set attempts=attempts+1,status=:s,error=:error,next_at=now()+interval '10 seconds' where id=:id""",
                s="failed" if fail else "queued",
                error=error.replace(chr(0), ""),
                id=job["id"],
            )
            if fail and job["kind"] == "history":
                query(
                    c,
                    "insert into agent_imports values(:f,'未知',:v,'failed') on conflict do nothing",
                    f=job["file_id"],
                    v=parser.VERSION,
                )
        else:
            query(
                c,
                "update jobs set status='done',attempts=attempts+1,finished_at=now(),error=null where id=:id",
                id=job["id"],
            )
        return True


def clean():
    with engine.begin() as c:
        ids = rows(
            c,
            """delete from files where project_id=:p and status='partial' and updated_at<now()-interval '24 hours' returning id""",
        )
        query(c, "delete from logins where expires<now()")
        expired = rows(
            c,
            "update jobs set status='expired' where project_id=:p and status='done' and kind='snapshot' and finished_at<now()-interval '24 hours' returning id",
        )
    for job in expired:
        (STORE / "snapshots" / (job["id"] + ".zip")).unlink(missing_ok=True)
    for f in ids:
        shutil.rmtree(STORE / "parts" / f["id"], ignore_errors=True)


if __name__ == "__main__":
    next_clean = 0
    while True:
        if time.monotonic() > next_clean:
            clean()
            next_clean = time.monotonic() + 1800
        if not tick():
            if "--once" in sys.argv:
                break
            time.sleep(1)
