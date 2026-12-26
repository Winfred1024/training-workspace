"""Fill only local mock slots and previously empty resource lists with synthetic material."""

import hashlib
import io
import json
import os
import sys
import zipfile
from pathlib import Path
from docx import Document
from pptx import Presentation
from PIL import Image
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.core import P, engine
from server.main import app


def book(kind):
    b = io.BytesIO()
    if kind == "docx":
        doc = Document()
        doc.add_heading("本机联测 · 办公案例", 0)
        doc.add_paragraph("虚构门店甲本周新增 12 份问卷，上周 8 份。")
        doc.add_paragraph("请说明问卷数量的变化，并记录核验方法。")
    else:
        doc = Presentation()
        slide = doc.slides.add_slide(doc.slide_layouts[0])
        slide.shapes.title.text = "本机联测 · 周报示例"
        slide.placeholders[1].text = "问卷数量由 8 份增加至 12 份，增幅 50%"
    doc.save(b)
    return b.getvalue()


def example():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("demo/README.md", "仅用于测试工程文件索引。")
        z.writestr("demo/index.html", "<title>Example</title><p>12 / 8</p>")
    return b.getvalue()


def image():
    b = io.BytesIO()
    Image.new("RGB", (480, 270), "#2665a8").save(b, "PNG")
    return b.getvalue()


def client(who):
    c = TestClient(app, headers={"X-LAB": "1"})
    c.post(
        "/api/login", json=dict(login=who, password=os.environ["LAB_DEMO_PASSWORD"])
    ).raise_for_status()
    return c


def attach(c, k, field, name, b):
    r = c.post(
        f"/api/courses/{k}/uploads",
        json=dict(
            field=field,
            name=name,
            size=len(b),
            mock=True,
            sha256=hashlib.sha256(b).hexdigest(),
        ),
    )
    r.raise_for_status()
    fid = r.json()["id"]
    c.put("/api/uploads/" + fid + "/0", content=b).raise_for_status()
    c.post("/api/uploads/" + fid + "/finish").raise_for_status()
    return fid


def main():
    assert (
        P == "demo-project" and engine.url.host == "127.0.0.1" and engine.url.database == "lab"
    )
    admin = client("admin")
    student = client("lab001")
    for item in admin.get("/api/courses").json():
        k = item["id"]
        if not item["resources"]:
            material = (
                "本机联测资料 · 非正式课件\n"
                + item["title"]
                + "\n\n请仅使用虚构案例。\n必填内容\n"
            )
            material += "\n".join(
                "- " + item["schema"]["properties"][key]["title"]
                for key in item["schema"]["required"]
            )
            material += "\n" + "\n".join(
                "- " + x["title"] for x in item["uploads"] if x["required"]
            )
            material += (
                "\n\n可另附截图、工程文件和已脱敏的会话历史。回看不重新计算作业时间。"
            )
            r = admin.post(
                "/api/resources/upload",
                params={"course_id": k},
                files={"file": (f"第{k}课联测说明.txt", material.encode())},
            )
            r.raise_for_status()
            admin.post(
                f"/api/courses/{k}/settings",
                json=dict(
                    published=item["published"],
                    replay=item["replay"],
                    resources=[r.json()],
                ),
            ).raise_for_status()
        data = student.get(f"/api/courses/{k}/work?mock=true").json()
        if data["versions"] or data["draft"]["answers"] or data["draft"]["files"]:
            continue
        entries = {
            1: [
                ("screenshots", "示例截图.png", image()),
                (
                    "history",
                    "codex.jsonl",
                    (
                        "\n".join(
                            json.dumps(e, ensure_ascii=False)
                            for e in [
                                dict(
                                    type="session_meta",
                                    payload={"id": "demo-session", "cwd": "/synthetic"},
                                ),
                                dict(
                                    type="response_item",
                                    payload=dict(
                                        type="message",
                                        role="user",
                                        content="问卷份数从 8 到 12 增长多少？",
                                    ),
                                ),
                                dict(
                                    type="response_item",
                                    payload=dict(
                                        type="function_call",
                                        name="calculator",
                                        arguments="{}",
                                        call_id="op",
                                    ),
                                ),
                                dict(
                                    type="response_item",
                                    payload=dict(
                                        type="function_call_output",
                                        call_id="op",
                                        output="0.5",
                                    ),
                                ),
                                dict(
                                    type="response_item",
                                    payload=dict(
                                        type="message",
                                        role="assistant",
                                        content="增长 50%。",
                                    ),
                                ),
                            ]
                        )
                        + "\n"
                    ).encode(),
                ),
            ],
            2: [
                ("document", "联测.docx", book("docx")),
                ("slides", "联测.pptx", book("pptx")),
            ],
            3: [
                ("project", "示例工程.zip", example()),
                (
                    "history",
                    "DSH.md",
                    "## 用户\n制作问卷统计页\n## 助手\n已生成本地示例".encode(),
                ),
            ],
        }[k]
        answers = {
            key: "本机示例 · 问卷份数从 8 增至 12，增长 50%"
            for key in item["schema"]["required"]
        }
        answers["agent"] = "DSH" if k == 3 else "Codex"
        if k == 3:
            answers["link"] = "https://example.invalid/training-demo"
        files = [attach(student, k, *e) for e in entries]
        r = student.post(
            f"/api/courses/{k}/submit",
            json=dict(
                mock=True,
                answers=answers,
                file_ids=files,
                schema_version=item["version"],
                request_id="seed-mock-" + str(k),
            ),
        )
        r.raise_for_status()
        print(k, r.json()["receipt"])
    for c in (student, admin):
        c.post("/api/logout")


if __name__ == "__main__":
    main()
