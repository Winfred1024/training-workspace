import asyncio
import os
import secrets
from concurrent.futures import ThreadPoolExecutor

from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import exchange, management, work
from .core import ROOT, audit, check, digest, engine, hasher, now, one, query, uid, user

app = FastAPI(
    title="作业联测",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
)


@app.middleware("http")
async def local(request: Request, call_next):
    if request.method not in ("GET", "HEAD") and (
        request.headers.get("x-lab") != "1"
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        return JSONResponse({"detail": "请求来源不合法"}, 403)
    length = request.headers.get("content-length", "0")
    if not length.isdigit() or int(length) > 52 * 1024**2:
        return JSONResponse({"detail": "请求过大"}, 413)
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "DENY"
    if request.url.path.startswith("/api"):
        r.headers["Cache-Control"] = "no-store"
    return r


api = APIRouter(prefix="/api")
auth_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="password")


class Login(BaseModel):
    login: str = Field(max_length=80)
    password: str = Field(max_length=256)


class Activation(Login):
    code: str = Field(max_length=100)


def authenticate(data, response, activate=False):
    token = uid() + uid()
    with engine.begin() as c:
        u = one(
            c,
            """select u.*,p.name project from users u join projects p on p.id=u.project_id where u.project_id=:p and login=:login for update of u""",
            login=data.login.strip().lower(),
        )
        check(u, "账号或凭据错误", 401)
        check(
            not u["locked_until"] or u["locked_until"] <= now(),
            "尝试过多，请稍后重试",
            429,
        )
        ok = False
        if activate:
            check(len(data.password.strip()) >= 10, "密码至少 10 个字符", 400)
            ok = (
                u["activation"]
                and u["expires"] > now()
                and secrets.compare_digest(u["activation"], digest(data.code))
            )
        elif u["password"]:
            try:
                ok = hasher.verify(u["password"], data.password)
            except VerificationError:
                pass
        if ok:
            if activate:
                query(
                    c,
                    "update users set password=:pw,activation=null,expires=null where id=:id",
                    pw=hasher.hash(data.password),
                    id=u["id"],
                )
            query(
                c,
                "update users set failures=0,locked_until=null where id=:id",
                id=u["id"],
            )
            query(
                c,
                "insert into logins values(:t,:id,now()+interval '12 hours')",
                t=digest(token),
                id=u["id"],
            )
        else:
            query(
                c,
                """update users set failures=(failures+1)%8,locked_until=case when failures>=7 then now()+interval '10 minutes' end where id=:id""",
                id=u["id"],
            )
        audit(
            c, u, ("激活" if activate else "登录") + ("成功" if ok else "失败"), u["id"]
        )
    check(ok, "账号或凭据错误", 401)
    response.set_cookie(
        "lab_session",
        token,
        httponly=True,
        samesite="strict",
        secure=os.getenv("LAB_HTTPS") == "1",
        max_age=43200,
    )
    return {k: u[k] for k in ["id", "login", "name", "department", "roles", "project"]}


@api.post("/login")
async def login(data: Login, response: Response):
    return await asyncio.get_running_loop().run_in_executor(
        auth_pool, authenticate, data, response
    )


@api.post("/activate")
def activate(data: Activation, response: Response):
    return authenticate(data, response, True)


@api.get("/me")
def me(u=Depends(user)):
    return u


@api.post("/logout")
def logout(request: Request, response: Response):
    with engine.begin() as c:
        query(
            c,
            "delete from logins where token=:t",
            t=digest(request.cookies.get("lab_session", "")),
        )
    response.delete_cookie("lab_session")
    return {"ok": True}


@api.get("/tools/lab_export.pyz")
def tool(u=Depends(user)):
    path = ROOT / "exporters/lab_export.pyz"
    check(path.is_file(), "导出助手尚未构建", 404)
    return FileResponse(path, filename=path.name, media_type="application/octet-stream")


for module in (work, management, exchange):
    api.include_router(module.router)
app.include_router(api)
if (ROOT / "web/dist").is_dir():
    app.mount("/", StaticFiles(directory=ROOT / "web/dist", html=True), name="web")
