import hashlib
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

from argon2 import PasswordHasher
from dotenv import load_dotenv
from fastapi import HTTPException, Request
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
P = os.getenv("LAB_PROJECT", "demo-project")
STORE = Path(os.getenv("LAB_STORAGE", ROOT / ".local/storage")).resolve()
for d in ("objects", "parts"):
    (STORE / d).mkdir(parents=True, exist_ok=True)
URL = (
    os.getenv("DATABASE_URL")
    or "postgresql+psycopg://lab:"
    + os.environ["POSTGRES_PASSWORD"]
    + "@127.0.0.1:55487/lab"
)
engine = create_engine(
    URL,
    pool_size=12,
    max_overflow=32,
    pool_pre_ping=True,
    connect_args={"options": "-c timezone=Asia/Shanghai"},
)
hasher = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)


def uid():
    return secrets.token_hex(16)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def now():
    return datetime.now(timezone.utc)


def check(ok, msg="无权访问", code=403):
    if not ok:
        raise HTTPException(code, msg)


def query(c, sql, **kw):
    return c.execute(text(sql), {"p": P, **kw})


def rows(c, sql, **kw):
    return [dict(x) for x in query(c, sql, **kw).mappings()]


def one(c, sql, **kw):
    x = query(c, sql, **kw).mappings().first()
    return dict(x) if x else None


def audit(c, u, action, target):
    query(
        c,
        "insert into audit(project_id,actor,action,target) values(:p,:actor,:action,:t)",
        actor=u["login"],
        action=action,
        t=str(target),
    )


def has(u, *roles):
    return bool(set(u["roles"]) & set(roles))


def allow(u, *roles):
    check(has(u, *roles))


def user(request: Request):
    with engine.begin() as c:
        u = one(
            c,
            """select u.id,login,u.name,department,roles,p.name project from users u join logins l on l.user_id=u.id join projects p on p.id=u.project_id where l.token=:t and l.expires>now() and u.project_id=:p""",
            t=digest(request.cookies.get("lab_session", "")),
        )
        check(u, "请先登录", 401)
        return u


def course(c, k, u=None, lock=False):
    x = one(
        c,
        """select c.*,f.schema,f.uploads from courses c join forms f on (c.project_id,c.id,c.version)=(f.project_id,f.course_id,f.version) where c.project_id=:p and c.id=:k"""
        + (" for share of c" if lock else ""),
        k=k,
    )
    check(x, "课程不存在", 404)
    if u:
        allow(u, "student")
        e = one(
            c,
            "select * from enrollments where project_id=:p and course_id=:k and user_id=:u and enabled"
            + (" for update" if lock else ""),
            k=k,
            u=u["id"],
        )
        check(e)
        x["deadline"] = max(x["deadline"], e["extension"] or x["deadline"])
        x["reason"] = e["reason"]
    return x


def assigned(c, u, k, sid):
    if has(u, "admin", "teacher"):
        return True
    return has(u, "assistant") and bool(
        one(
            c,
            "select 1 from enrollments where project_id=:p and course_id=:k and user_id=:u and assistant_id=:a and enabled",
            k=k,
            u=sid,
            a=u["id"],
        )
    )


def file_path(fid):
    return STORE / "objects" / fid


def enqueue(c, fid, kind):
    query(
        c,
        "insert into jobs(id,project_id,kind,file_id) values(:id,:p,:kind,:f)",
        id=uid(),
        kind=kind,
        f=fid,
    )
