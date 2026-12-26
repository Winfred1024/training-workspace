import hashlib
import uuid
import zipfile
from io import BytesIO

import openpyxl
from fastapi.testclient import TestClient

from server import worker
from server.core import engine, one
from server.main import app
from server.management import HEAD


def post(cl, path, data=None, code=200):
    r = cl.post("/api/" + path, json=data or {})
    assert r.status_code == code, (path, r.text[:500])
    return r.json()


def get(cl, path, code=200):
    r = cl.get("/api/" + path)
    assert r.status_code == code, (path, r.text[:500])
    return r.json()


def req(cl, k=1):
    schema = get(cl, "courses")[k - 1]["schema"]
    a = {key: "联测示例" for key in schema["required"]}
    if k == 3:
        a["link"] = "https://example.invalid/lab"
    return dict(
        answers=a,
        request_id=uuid.uuid4().hex,
        mock=False,
        file_ids=[],
        schema_version=1,
    )


def upload(cl, k, field, name, b):
    f = post(
        cl,
        f"courses/{k}/uploads",
        dict(name=name, field=field, sha256=hashlib.sha256(b).hexdigest(), size=len(b)),
    )
    assert cl.put("/api/uploads/" + f["id"] + "/0", content=b).is_success
    return post(cl, "uploads/" + f["id"] + "/finish")["id"]


def archive(entries):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for key, data in entries.items():
            z.writestr(key, data)
    return buf.getvalue()


def test_permissions_and_grading(clients):
    a, b, t, m, h = [
        clients[x] for x in ["lab001", "lab300", "teacher", "manager", "assistant"]
    ]
    assert len(get(b, "courses")) == 2
    get(b, "courses/3/work", 403)
    get(b, "roster?k=1", 403)
    sid = get(a, "me")["id"]
    who = lambda: next(x for x in get(m, "roster?k=1") if x["id"] == sid)
    d = req(a)
    post(a, "courses/1/submit", {**d, "mock": True})
    assert who()["status"] == "未交"
    log = '{"type":"session_meta","payload":{"id":"test"}}\n{"type":"response_item","payload":{"type":"message","role":"user","content":"联测"}}\n{"type":"response_item","payload":{"type":"function_call","call_id":"a","name":"example","arguments":"{}"}}\n{"type":"response_item","payload":{"type":"function_call_output","call_id":"a","output":"完成"}}'
    fid = upload(a, 1, "history", "test.jsonl", log.encode())
    d["file_ids"] = [fid]
    post(a, "courses/1/draft", d)
    assert get(a, "courses/1/work")["draft"]["files"][0]["id"] == fid
    assert a.get("/api/files/" + fid).content == log.encode()
    for cl in [b, t, h, m]:
        get(cl, "files/" + fid, 403)
    post(b, "courses/1/submit", d, 400)
    post(a, "courses/1/submit", {**d, "mock": True, "request_id": "another"}, 400)
    s = post(a, "courses/1/submit", d)
    assert post(a, "courses/1/submit", d)["receipt"] == s["receipt"]
    path = "submissions/" + s["id"]
    for cl in [a, b, m, h]:
        get(cl, path, 403)
    post(
        t, "courses/1/assign", dict(student_ids=[sid], assistant_id=get(h, "me")["id"])
    )
    assert len(get(h, "roster?k=1")) == 1
    assert h.get("/api/files/" + fid).content == log.encode()
    while worker.tick():
        pass
    sessions = get(h, path)["sessions"]
    assert len(sessions) == 1
    get(h, "sessions/" + sessions[0]["id"])
    get(m, "sessions/" + sessions[0]["id"], 403)
    with engine.begin() as c:
        assert one(c, "select name from agent_tool_calls where name='example'")
    post(h, path + "/status", dict(status="待补交", reason="链接过期"))
    assert who()["status"] == "待补交"
    assert get(a, "courses/1/work")["versions"][0]["reason"] == "链接过期"
    post(
        t,
        "courses/1/extend",
        dict(
            student_ids=[sid], deadline="2099-02-11T23:59:59+08:00", reason="模拟补交"
        ),
    )
    d["request_id"] = "v2"
    new = post(a, "courses/1/submit", d)
    assert new["version"] == 2 and who()["status"] == "待核验"
    ev = dict(
        score=87,
        conclusion="内部结论",
        evidence="内部依据",
        advice="建议增加测试",
        submission_id=new["id"],
    )
    post(t, "evaluations", dict(items=[{**ev, "submission_id": s["id"]}]), 409)
    post(m, "evaluations", dict(items=[ev]), 403)
    post(t, "evaluations", dict(items=[ev]))
    assert not get(a, "courses/1/work")["versions"][0]["advice"]
    pub = dict(ids=[new["id"]], published=True)
    post(t, "publish", pub)
    data = get(a, "courses/1/work")
    assert data["versions"][0]["advice"] == ev["advice"]
    for word in ("内部结论", "内部依据", "score", "evidence", "conclusion"):
        assert word not in str(data) + str(get(a, "courses"))
    assert "建议增加测试" not in str(get(b, "courses")) + str(get(m, "roster?k=1"))
    post(t, "publish", {**pub, "published": False})
    assert not get(a, "courses/1/work")["versions"][0]["advice"]
    post(t, "submissions/" + new["id"] + "/status", dict(status="有效"))
    assert get(t, "courses")[0]["stats"]["valid"] == 1
    assert "lab001" in m.get("/api/roster.csv?k=1").text
    get(t, "snapshot.zip", 403)
    r = clients["admin"].get("/api/snapshot.zip")
    with zipfile.ZipFile(BytesIO(r.content)) as z:
        assert "AGENTS.md" in z.namelist() and any(
            "/conversations/" in p for p in z.namelist()
        )
        assert b"TRY-" not in z.read("submissions.jsonl")


def test_files(clients):
    a = clients["lab002"]
    d = req(a, 2)
    post(a, "courses/2/submit", d, 400)
    for key, fn, xml in [
        ("document", "test.docx", "word/document.xml"),
        ("slides", "test.pptx", "ppt/presentation.xml"),
    ]:
        from docx import Document
        from pptx import Presentation

        buf = BytesIO()
        if key == "document":
            doc = Document()
            doc.add_paragraph("联测文档")
        else:
            doc = Presentation()
            doc.slides.add_slide(doc.slide_layouts[0]).shapes.title.text = "联测演示"
        doc.save(buf)
        b = buf.getvalue()
        d["file_ids"].append(upload(a, 2, key, fn, b))
    post(a, "courses/2/submit", d)
    d = req(a, 3)
    d["file_ids"] = [
        upload(a, 3, "project", "工程.zip", archive({"demo/main.py": "print(123)"}))
    ]
    post(a, "courses/3/submit", d)
    while worker.tick():
        pass
    with engine.begin() as c:
        assert one(c, "select metadata from files where id=:id", id=d["file_ids"][0])[
            "metadata"
        ]["entries"] == ["demo/main.py"]


def test_activation(clients):
    admin = clients["admin"]

    def send(login):
        book = openpyxl.Workbook()
        book.active.append(HEAD)
        book.active.append([login, "合成用户", "研发", "测试", "是", "是", "否"])
        buf = BytesIO()
        book.save(buf)
        return admin.post("/api/import", files={"file": ("test.xlsx", buf.getvalue())})

    r = send("test777")
    assert r.status_code == 200, r.text[:200]
    code = openpyxl.load_workbook(BytesIO(r.content)).active["C2"].value
    assert send("test777").status_code == 409
    fresh = TestClient(app, headers={"X-LAB": "1"})
    payload = dict(login="test777", code=code, password="fake-activate-password")
    uid = post(fresh, "activate", payload)["id"]
    post(fresh, "activate", payload, 401)
    post(admin, "students/" + uid + "/reset")
    get(fresh, "me", 401)
    post(fresh, "login", payload, 401)
    assert TestClient(app).post("/api/login", json=payload).status_code == 403


def test_resources(clients):
    t = clients["teacher"]
    r = t.post(
        "/api/resources/upload?course_id=3", files={"file": ("参考.txt", b"test")}
    )
    assert r.is_success
    settings = dict(
        published=True, replay="https://example.invalid/test", resources=[r.json()]
    )
    post(t, "courses/3/settings", settings)
    assert clients["lab300"].get(r.json()["url"]).status_code == 403
    assert clients["lab001"].get(r.json()["url"]).content == b"test"
    assert get(clients["lab001"], "courses")[2]["replay"] == settings["replay"]


def test_async(clients):
    a = clients["admin"]
    jid = post(a, "snapshots")["id"]
    path = "snapshots/" + jid
    get(clients["manager"], path, 403)
    assert get(a, path)["status"] == "queued"
    while worker.tick():
        pass
    assert get(a, path)["status"] == "done"
    assert a.get("/api/" + path + "/download").content[:2] == b"PK"


def test_form_edition_and_permissions(clients):
    admin = clients["admin"]
    cl = clients["lab002"]
    original = get(cl, "courses")[1]
    form = dict(
        base_version=original["version"],
        properties=original["schema"]["properties"],
        required=original["schema"]["required"],
        uploads=original["uploads"],
    )
    form["properties"]["comment"] = dict(type="string", title="可选备注")
    post(cl, "courses/2/forms", form, 403)
    assert post(admin, "courses/2/forms", form)["version"] == 2
    post(admin, "courses/2/forms", form, 409)
    post(cl, "courses/2/draft", req(cl, 2), 409)
    assert get(cl, "courses")[1]["version"] == 2
    for s in get(cl, "courses/2/work")["versions"]:
        assert s["schema_version"] == 1
    assert clients["manager"].get("/api/roster.xlsx?k=2").content[:2] == b"PK"
