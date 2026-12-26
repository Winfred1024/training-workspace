"""Only create a new synthetic project, never overwrite an existing roster."""

import os
from datetime import date, datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from .core import engine, hasher, one, query, uid


def form(k):
    props = {}
    required = []

    def add(key, title, multi=False, req=True):
        props[key] = dict(
            title=title,
            type="string",
            maxLength=50000 if multi else 300,
            widget="textarea" if multi else "text",
        )
        if req:
            required.append(key)

    add("title", "作业标题")
    add("agent", "使用的 AI 工具（如 Codex、DSH）")
    add("task", "任务或需求描述", True, k != 2)
    add("prompt", "关键提示词", True)
    if k == 1:
        add("output", "输出样例", True)
        add("verification", "核验说明", True)
    elif k == 2:
        add("revision", "修改说明", True)
    else:
        add("link", "小应用访问链接（HTTP / HTTPS）")
        add("tests", "测试记录", True)
    add("history_text", "粘贴会话（可选，请移除敏感信息）", True, False)
    uploads = []

    def field(key, title, accept, required=False):
        uploads.append(dict(key=key, title=title, accept=accept, required=required))

    if k != 3:
        field("document", "可编辑文档", ".docx", k == 2)
        field("slides", "演示文稿", ".pptx", k == 2)
    field("screenshots", "作业成果截图", ".png,.jpg,.jpeg,.webp")
    field(
        "project",
        "工程文件 / 源代码",
        ".zip,.py,.ts,.js,.vue,.tsx,.css,.html,.java,.md,.json,.txt",
    )
    field(
        "history",
        "Agent 会话历史（Codex / DSH）",
        ".json,.jsonl,.md,.txt,.zip,.pdf,.html,.png,.jpg,.jpeg,.webp",
    )
    field("other", "补充附件", ".pdf,.xlsx,.txt,.md,.zip,.csv")
    return dict(
        type="object", properties=props, required=required, additionalProperties=False
    ), uploads


def seed():
    password = os.environ["LAB_DEMO_PASSWORD"]
    with engine.begin() as c:
        if one(c, "select 1 from projects where id=:p"):
            return
        org = uid()
        query(c, "insert into organizations values(:org,'示例机构')", org=org)
        query(
            c,
            "insert into projects values(:p,:org,'学习空间 · AI 实战训练营（联测）',:r)",
            org=org,
            r=Jsonb(
                [
                    dict(
                        title="Codex / DSH 会话导出助手（Python）",
                        url="/api/tools/lab_export.pyz",
                        kind="工具",
                    )
                ]
            ),
        )
        local_today = datetime.now(timezone(timedelta(hours=8))).date()
        start = date.fromisoformat(os.getenv("LAB_START_DATE", local_today.isoformat()))
        for k, title in enumerate(
            ["AI 工具总论", "AI 办公实战", "Vibe Coding 小应用"], 1
        ):
            schema, uploads = form(k)
            query(
                c,
                "insert into courses(project_id,id,title,lesson_date,deadline) values(:p,:k,:t,:d,:end)",
                k=k,
                t=title,
                d=start + timedelta(days=k - 1),
                end=f"{start + timedelta(days=k + 4)} 23:59:59+08",
            )
            query(
                c,
                "update courses set replay=:r where project_id=:p and id=:k",
                r=f"/api/preview/{k}",
                k=k,
            )
            query(
                c,
                "insert into forms values(:p,:k,1,:s,:f)",
                k=k,
                s=Jsonb(schema),
                f=Jsonb(uploads),
            )
        for i, role in enumerate(
            ["admin", "teacher", "assistant", "manager"] + ["student"] * 300
        ):
            n = i - 3
            login = f"lab{n:03d}" if n > 0 else role
            name = f"模拟学员 {n:03d}" if n > 0 else "联测 " + role
            sid = uid()
            query(
                c,
                "insert into users(id,project_id,login,name,department,position,roles,password) values(:id,:p,:l,:name,:d,:pos,:r,:pw)",
                id=sid,
                l=login,
                name=name,
                d=("产品", "研发", "运营")[(n - 1) // 100] if n > 0 else "联测",
                pos=role,
                r=[role],
                pw=hasher.hash(password),
            )
            if n > 0:
                for k in range(1, 4 if n <= 200 else 3):
                    query(
                        c,
                        "insert into enrollments(project_id,course_id,user_id) values(:p,:k,:u)",
                        k=k,
                        u=sid,
                    )


if __name__ == "__main__":
    seed()
