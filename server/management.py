import csv
import hashlib
import io
import re
import secrets
from pathlib import Path
from typing import Literal

import openpyxl
from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, Field

from .core import (
    P,
    allow,
    audit,
    check,
    course,
    digest,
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
from .work import MB, FileResponse, clean_name, url_ok, validate_file

router = APIRouter()
ok = {"ok": True}


@router.get("/roster")
def roster(k: int, u=Depends(user)):
    allow(u, "admin", "teacher", "assistant", "manager")
    limited = not has(u, "admin", "teacher", "manager")
    with engine.begin() as c:
        course(c, k)
        return rows(
            c,
            """select u.id,u.login,u.name,u.department,u.position,u.password is not null activated,
        array(select course_id from enrollments where user_id=u.id and enabled order by 1) courses,
        s.id submission_id,s.version,coalesce(s.status,'未交') status,greatest(e.extension,c.deadline) deadline,s.submitted_at,
        coalesce((select published from evaluations where submission_id=s.id order by id desc limit 1),false) published,e.assistant_id
        from enrollments e join users u on u.id=e.user_id join courses c on c.project_id=e.project_id and c.id=e.course_id
        left join latest_work s on s.user_id=e.user_id and s.course_id=e.course_id and s.project_id=e.project_id
        where e.project_id=:p and e.course_id=:k and e.enabled and (not :limited or e.assistant_id=:a) order by u.login""",
            k=k,
            limited=limited,
            a=u["id"],
        )


def safe(s):
    return (
        "'" + s
        if isinstance(s, str) and s.lstrip().startswith(("=", "+", "-", "@"))
        else s
    )


@router.get("/roster.csv")
def csv_download(k: int, u=Depends(user)):
    allow(u, "admin", "teacher", "manager")
    data = roster(k, u)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "工号",
            "姓名",
            "部门",
            "岗位",
            "提交状态",
            "核验状态",
            "版本",
            "提交时间",
            "截止时间",
        ]
    )
    for r in data:
        writer.writerow(
            map(
                safe,
                [
                    r["login"],
                    r["name"],
                    r["department"],
                    r["position"],
                    "已交" if r["submission_id"] else "未交",
                    r["status"],
                    r["version"],
                    r["submitted_at"],
                    r["deadline"],
                ],
            )
        )
    with engine.begin() as c:
        audit(c, u, "导出进度", k)
    return Response(
        buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=course-{k}.csv"},
    )


def sheet(data, name):
    book = openpyxl.Workbook()
    for row in data:
        book.active.append([safe(v) for v in row])
    for col in "ABCDEFG":
        book.active.column_dimensions[col].width = 23
    buf = io.BytesIO()
    book.save(buf)
    return Response(
        buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={name}.xlsx"},
    )


HEAD = ["工号", "姓名", "部门", "岗位", "第一课", "第二课", "第三课"]


@router.get("/template.xlsx")
def template(u=Depends(user)):
    allow(u, "admin")
    return sheet([HEAD], "roster")


def code_for(c, sid):
    code = "LAB" + secrets.token_urlsafe(12)
    check(
        query(
            c,
            """update users set password=null,activation=:h,expires=now()+interval '72 hours',failures=0,locked_until=null where id=:s and project_id=:p and 'student'=any(roles)""",
            h=digest(code),
            s=sid,
        ).rowcount,
        "学员不存在",
        404,
    )
    query(c, "delete from logins where user_id=:s", s=sid)
    return code


def enroll(c, sid, courses):
    check(courses and set(courses) <= set(range(1, 4)), "至少选一门有效课程", 400)
    query(
        c,
        "update enrollments set enabled=(course_id=any(:cs)) where project_id=:p and user_id=:s",
        s=sid,
        cs=courses,
    )
    for k in set(courses):
        query(
            c,
            "insert into enrollments(project_id,course_id,user_id) values(:p,:k,:s) on conflict do nothing",
            s=sid,
            k=k,
        )


@router.post("/import")
def upload_roster(file: UploadFile, u=Depends(user)):
    allow(u, "admin")
    check(file.size and file.size <= 3 * MB, "名单应小于 3 MiB", 400)
    try:
        import zipfile

        with zipfile.ZipFile(file.file) as z:
            check(
                sum(i.file_size for i in z.infolist()) < 15 * MB, "名单解压后过大", 400
            )
        book = openpyxl.load_workbook(file.file, read_only=True, keep_links=False)
        values = book.active.iter_rows(values_only=True, max_col=7, max_row=2002)
        check(list(next(values)) == HEAD, "请使用平台提供的模板", 400)
        data = [
            (i, [str(v).strip() if v != None else "" for v in row])
            for i, row in enumerate(values, 2)
            if any(row)
        ]
        book.close()
    except HTTPException:
        raise
    except Exception:
        check(False, "无法读取 Excel 名单", 400)
    check(data and len(data) <= 2000, "名单为空或超过 2000 人", 400)
    out = [["工号", "姓名", "一次性激活码（72 小时内有效）"]]
    with engine.begin() as c:
        query(c, "select 1 from projects where id=:p for update")
        for i, (login, name, dep, pos, *flags) in data:
            login = login.lower()
            check(
                re.fullmatch(r"[a-z0-9][a-z0-9_.@-]{0,63}", login)
                and name
                and max(map(len, [name, dep, pos])) <= 100
                and all(v in ("是", "否") for v in flags)
                and "是" in flags,
                f"第 {i} 行信息或选课无效，请填写是或否",
                400,
            )
            check(
                not one(
                    c, "select 1 from users where project_id=:p and login=:l", l=login
                ),
                f"第 {i} 行账号已存在，本批未导入",
                409,
            )
            sid = uid()
            query(
                c,
                """insert into users(id,project_id,login,name,department,position,roles) values(:id,:p,:l,:n,:d,:pos,'{student}')""",
                id=sid,
                l=login,
                n=name,
                d=dep,
                pos=pos,
            )
            enroll(c, sid, [k for k, v in enumerate(flags, 1) if v == "是"])
            out.append([login, name, code_for(c, sid)])
        audit(c, u, "导入名单", len(data))
        return sheet(out, "activation")


@router.post("/students/{sid}/reset")
def reset(sid: str, u=Depends(user)):
    allow(u, "admin")
    with engine.begin() as c:
        check(sid != u["id"])
        code = code_for(c, sid)
        audit(c, u, "重置激活码", sid)
        return {"code": code}


class Courses(BaseModel):
    courses: list[int]


@router.post("/students/{sid}/courses")
def change(sid: str, d: Courses, u=Depends(user)):
    allow(u, "admin")
    with engine.begin() as c:
        check(
            one(
                c,
                "select id from users where id=:id and project_id=:p and 'student'=any(roles)",
                id=sid,
            )
        )
        enroll(c, sid, d.courses)
        audit(c, u, "调整课程", sid + str(d.courses))
    return ok


class Roles(BaseModel):
    roles: list[Literal["admin", "teacher", "assistant", "manager", "student"]]


@router.post("/students/{sid}/roles")
def roles(sid: str, d: Roles, u=Depends(user)):
    allow(u, "admin")
    check(sid != u["id"] and d.roles)
    with engine.begin() as c:
        old = one(
            c,
            "select roles from users where id=:id and project_id=:p for update",
            id=sid,
        )
        check(old)
        check(
            "student" in d.roles or "student" not in old["roles"],
            "有选课记录的账号需保留学员角色",
            400,
        )
        query(
            c,
            "update users set roles=:roles where id=:id",
            roles=sorted(set(d.roles)),
            id=sid,
        )
        query(c, "delete from logins where user_id=:s", s=sid)
        audit(c, u, "角色调整", sid + str(d.roles))
    return ok


@router.get("/staff")
def staff(u=Depends(user)):
    allow(u, "admin", "teacher")
    with engine.begin() as c:
        return rows(
            c,
            "select id,name,roles from users where project_id=:p and roles <> '{student}' order by name",
        )


class Selection(BaseModel):
    student_ids: list[str] = Field(min_length=1, max_length=2000)


class Assign(Selection):
    assistant_id: str


class Extend(Selection):
    deadline: AwareDatetime
    reason: str = Field(min_length=1, max_length=500)


@router.post("/courses/{k}/assign")
def assign(k: int, d: Assign, u=Depends(user)):
    allow(u, "admin", "teacher")
    with engine.begin() as c:
        check(
            one(
                c,
                "select 1 from users where project_id=:p and id=:a and 'assistant'=any(roles)",
                a=d.assistant_id,
            )
        )
        check(d.assistant_id not in d.student_ids, "不能分配本人作业", 400)
        result = query(
            c,
            "update enrollments set assistant_id=:a where project_id=:p and course_id=:k and user_id=any(:ids) and enabled",
            a=d.assistant_id,
            k=k,
            ids=d.student_ids,
        )
        check(result.rowcount == len(set(d.student_ids)), "名单不匹配", 400)
        audit(c, u, "分配助教", d.model_dump())
    return ok


@router.post("/courses/{k}/extend")
def extend(k: int, d: Extend, u=Depends(user)):
    allow(u, "admin", "teacher")
    with engine.begin() as c:
        x = course(c, k)
        check(
            d.reason.strip() and d.deadline > max(now(), x["deadline"]),
            "请填写原因及晚于原期限的新截止时间",
            400,
        )
        result = query(
            c,
            "update enrollments set extension=:t,reason=:r where project_id=:p and course_id=:k and enabled and user_id=any(:ids) and (extension is null or extension<=:t)",
            t=d.deadline,
            r=d.reason,
            k=k,
            ids=d.student_ids,
        )
        check(
            result.rowcount == len(set(d.student_ids)), "名单不匹配或已有更晚期限", 400
        )
        audit(c, u, "授权补交或顺延", dict(k=k, **d.model_dump()))
    return ok


class Resource(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    kind: str = Field(max_length=100)
    url: str = Field(max_length=3000)


class Resources(BaseModel):
    resources: list[Resource] = Field(max_length=100)


class Settings(Resources):
    published: bool
    replay: str = ""


def check_resources(c, d, k):
    for r in d.resources:
        if r.url.startswith("/api/resources/"):
            check(
                one(
                    c,
                    "select 1 from files where id=:id and project_id=:p and course_id=:k and field='resource'",
                    id=r.url.split("/")[-1],
                    k=k,
                )
                and re.fullmatch("/api/resources/[a-f0-9]{32}", r.url)
            )
        else:
            check(
                r.url == "/api/tools/lab_export.pyz" or url_ok(r.url),
                "请使用 http(s) 链接",
                400,
            )
    return Jsonb([r.model_dump() for r in d.resources])


@router.post("/courses/{k}/settings")
def settings(k: int, d: Settings, u=Depends(user)):
    allow(u, "admin", "teacher")
    check(
        not d.replay or d.replay == f"/api/preview/{k}" or url_ok(d.replay),
        "回看链接不正确",
        400,
    )
    with engine.begin() as c:
        course(c, k)
        query(
            c,
            "update courses set published=:on,replay=:r,resources=:res where project_id=:p and id=:k",
            on=d.published,
            r=d.replay,
            res=check_resources(c, d, k),
            k=k,
        )
        audit(c, u, "发布课程与资源" if d.published else "关闭课程与更新资源", k)
    return ok


@router.get("/resources")
def resources(u=Depends(user)):
    with engine.begin() as c:
        return one(c, "select resources from projects where id=:p")["resources"]


@router.post("/resources")
def update_resources(d: Resources, u=Depends(user)):
    allow(u, "admin", "teacher")
    with engine.begin() as c:
        query(
            c,
            "update projects set resources=:r where id=:p",
            r=check_resources(c, d, 0),
        )
        audit(c, u, "更新公共资源", P)
    return ok


@router.post("/resources/upload")
def upload_resource(course_id: int, file: UploadFile, u=Depends(user)):
    allow(u, "admin", "teacher")
    name = file.filename or ""
    check(
        clean_name(name)
        and Path(name).suffix.lower()
        in ".pdf .md .txt .zip .docx .pptx .xlsx .png .jpg .jpeg .webp .csv".split()
        and file.size
        and file.size <= 50 * MB,
        "格式不支持或超过 50 MiB",
        400,
    )
    fid = uid()
    path = file_path(fid)
    with engine.begin() as c:
        if course_id:
            course(c, course_id)
        try:
            path.write_bytes(file.file.read())
            validate_file(path, name)
            with path.open("rb") as fp:
                sha = hashlib.file_digest(fp, "sha256").hexdigest()
            query(
                c,
                """insert into files(id,project_id,course_id,user_id,mock,field,name,size,sha256,status) values(:id,:p,:k,:u,false,'resource',:name,:size,:sha,'ready')""",
                id=fid,
                k=course_id,
                u=u["id"],
                name=name,
                size=file.size,
                sha=sha,
            )
            audit(c, u, "上传资源", fid)
        except Exception:
            path.unlink(missing_ok=True)
            raise
    return dict(title=name, url="/api/resources/" + fid, kind="资料")


@router.get("/resources/{fid}")
def get_resource(fid: str, u=Depends(user)):
    with engine.begin() as c:
        f = one(
            c,
            "select * from files where id=:id and project_id=:p and field='resource'",
            id=fid,
        )
        check(f, "资料不存在", 404)
        if not has(u, "admin", "teacher"):
            res = (
                course(
                    c, f["course_id"], None if has(u, "manager", "assistant") else u
                )["resources"]
                if f["course_id"]
                else one(c, "select resources from projects where id=:p")["resources"]
            )
            check(any(r["url"] == "/api/resources/" + fid for r in res))
        return FileResponse(
            file_path(fid), filename=f["name"], media_type="application/octet-stream"
        )


@router.get("/preview/{k}")
def preview(k: int, u=Depends(user)):
    with engine.begin() as c:
        x = course(
            c, k, None if has(u, "admin", "teacher", "manager", "assistant") else u
        )
        check(x["replay"] == f"/api/preview/{k}", "本课已更新录像入口", 404)
        return Response(
            f"{x['title']}\n\n本机回看入口联测成功。此页没有实际录像。主办方提供受控链接后，由讲师在课程管理中更新。\n回看不改变作业截止时间。",
            media_type="text/plain",
        )


class FormVersion(BaseModel):
    base_version: int
    properties: dict[str, dict]
    required: list[str]
    uploads: list[dict]


@router.post("/courses/{k}/forms")
def version_form(k: int, d: FormVersion, u=Depends(user)):
    """Only allow the subset of JSON Schema supported by the local form renderer."""
    import jsonschema

    allow(u, "admin")
    check(
        d.properties
        and set(d.required) <= d.properties.keys()
        and len(d.properties) <= 80,
        "字段或必填设置不正确",
        400,
    )
    for key, field in d.properties.items():
        check(
            re.fullmatch("[a-z][a-z0-9_]{0,49}", key)
            and field.get("type") == "string"
            and isinstance(field.get("title"), str)
            and field.get("widget", "text") in ("text", "textarea", "select", "url")
            and set(field)
            <= set(
                "type title description enum minLength maxLength widget format".split()
            )
            and all(isinstance(i, str) for i in field.get("enum", [])),
            "请使用文本、链接、单选或多行文本",
            400,
        )
    schema = dict(
        type="object",
        properties=d.properties,
        required=d.required,
        additionalProperties=False,
    )
    schema["x-order"] = list(d.properties)
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError:
        check(False, "表单格式不合法", 400)
    with engine.begin() as c:
        current = one(
            c, "select * from courses where project_id=:p and id=:k for update", k=k
        )
        check(current and current["version"] == d.base_version, "版本已变更", 409)
        fields = {f["key"]: f for f in course(c, k)["uploads"]}
        check(
            len(d.uploads) == len(fields)
            and all(isinstance(f.get("key"), str) for f in d.uploads)
            and set(f["key"] for f in d.uploads) == set(fields),
            "请保留本课的附件组件",
            400,
        )
        for f in d.uploads:
            check(
                isinstance(f.get("required"), bool)
                and isinstance(f.get("title"), str)
                and f.get("accept") == fields[f["key"]]["accept"],
                "附件格式不正确",
                400,
            )
        v = d.base_version + 1
        query(
            c,
            "insert into forms values(:p,:k,:v,:schema,:uploads)",
            k=k,
            v=v,
            schema=Jsonb(schema),
            uploads=Jsonb(d.uploads),
        )
        query(
            c, "update courses set version=:v where project_id=:p and id=:k", v=v, k=k
        )
        audit(c, u, "升级作业表单", f"{k} v{v}")
    return {"version": v}


@router.get("/roster.xlsx")
def excel_download(k: int, u=Depends(user)):
    allow(u, "admin", "teacher", "manager")
    data = roster(k, u)
    with engine.begin() as c:
        audit(c, u, "导出 Excel 进度", k)
    return sheet(
        [["工号", "姓名", "部门", "岗位", "状态", "版本", "提交时间"]]
        + [
            [
                r["login"],
                r["name"],
                r["department"],
                r["position"],
                r["status"],
                r["version"],
                str(r["submitted_at"] or ""),
            ]
            for r in data
        ],
        f"course-{k}",
    )
