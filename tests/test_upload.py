"""Upload, receipt and cutoff checks for the ephemeral database in ops/test.sh."""

import hashlib
import uuid
from datetime import datetime, timedelta

import pytest

from server import work


@pytest.fixture(autouse=True)
def before_cutoff(clients, monkeypatch):
    assert work.engine.url.database.startswith("labtest_")
    monkeypatch.setattr(
        work, "now", lambda: datetime.fromisoformat("2099-02-01T12:00:00+08:00")
    )


def post(client, path, data=None, status=200):
    response = client.post("/api/" + path, json=data or {})
    assert response.status_code == status, (path, response.text[:200])
    return response.json()


def spec(data, **kw):
    return dict(
        name=uuid.uuid4().hex + ".txt",
        size=len(data),
        field="other",
        sha256=hashlib.sha256(data).hexdigest(),
        **kw,
    )


def chunk(client, fid, index, content, status=200):
    r = client.put(f"/api/uploads/{fid}/{index}", content=content)
    assert r.status_code == status, r.text[:200]


def finish(client, fid, status=200):
    return post(client, f"uploads/{fid}/finish", status=status)


def upload(client, course, content, **kw):
    data = spec(content, **kw)
    fid = post(client, f"courses/{course}/uploads", data)["id"]
    chunk(client, fid, 0, content)
    return finish(client, fid)["id"]


def payload(client, course, files):
    config = next(c for c in client.get("/api/courses").json() if c["id"] == course)
    answers = {k: "联测样例" for k in config["schema"]["required"]}
    if "link" in answers:
        answers["link"] = "https://example.invalid/fictional"
    return dict(
        answers=answers,
        file_ids=files,
        schema_version=config["version"],
        request_id=uuid.uuid4().hex,
    )


def test_resume_conflict_isolation_and_restore(clients, monkeypatch, tmp_path):
    a, b = clients["lab019"], clients["lab020"]
    start = "courses/1/uploads"
    first = b"a" * (5 * 1024**2)
    data = spec(first + b"z")
    task = post(a, start, data)
    fid = task["id"]
    assert task["chunk_size"] == len(first) and task["received"] == []
    chunk(b, fid, 1, b"z", 404)
    finish(b, fid, 404)
    chunk(a, fid, 2, b"z", 400)
    chunk(a, fid, 0, first + b"x", 413)
    chunk(a, fid, 1, b"z")
    chunk(a, fid, 1, b"z")
    chunk(a, fid, 1, b"y", 409)
    finish(a, fid, 409)
    assert post(a, start, data)["received"] == [1]
    # The backup intentionally excludes partial bytes. Emulate a clean storage tree.
    with monkeypatch.context() as patch:
        patch.setattr(work, "STORE", tmp_path)
        finish(a, fid, 409)
        assert post(a, start, data)["received"] == []
    chunk(a, fid, 0, first)
    chunk(a, fid, 1, b"z")
    ready = finish(a, fid)
    assert ready["sha256"] == data["sha256"]
    assert post(a, start, data)["ready"]
    assert finish(a, fid) == ready
    chunk(a, fid, 1, b"y", 409)
    assert b.get("/api/files/" + fid).status_code == 403
    assert a.get("/api/files/" + fid).content == first + b"z"
    for client, k, mock in [(b, 1, False), (a, 2, False), (a, 1, True)]:
        draft = dict(payload(client, k, [fid]), mock=mock)
        post(client, f"courses/{k}/draft", draft, 400)


def test_hash_mismatch_then_retry(clients):
    a = clients["lab019"]
    data = spec(b"right")
    fid = post(a, "courses/1/uploads", data)["id"]
    chunk(a, fid, 0, b"wrong")
    finish(a, fid, 400)
    assert post(a, "courses/1/uploads", data)["received"] == []
    chunk(a, fid, 0, b"right")
    assert finish(a, fid)["status"] == "ready"


def test_last_second_and_receipt_replay(clients, monkeypatch):
    a = clients["lab019"]
    path = "courses/1/submit"
    f1, f2 = [upload(a, 1, content) for content in (b"first", b"second")]
    pending = post(a, "courses/1/uploads", spec(b"later"))["id"]
    chunk(a, pending, 0, b"later")
    d = payload(a, 1, [f1, f2])
    cutoff = datetime.fromisoformat("2099-02-07T00:00:00+08:00")
    monkeypatch.setattr(work, "now", lambda: cutoff - timedelta(microseconds=1))
    receipt = post(a, path, d)
    monkeypatch.setattr(work, "now", lambda: cutoff)
    assert post(a, path, dict(d, file_ids=[f2, f1]))["receipt"] == receipt["receipt"]
    for change in [
        dict(file_ids=[f1]),
        dict(file_ids=[f1, f2, f2]),
        dict(answers=dict(d["answers"], title="不同内容")),
        dict(schema_version=d["schema_version"] + 1),
    ]:
        post(a, path, {**d, **change}, 409)
    post(a, path, dict(d, request_id=uuid.uuid4().hex), 403)
    post(a, "courses/1/uploads", spec(b"too late"), 403)
    chunk(a, pending, 0, b"later", 403)
    finish(a, pending, 403)
    assert finish(a, f1)["id"] == f1
    assert upload(a, 1, b"practice", mock=True)
    assert a.get("/api/courses/1/work").json()["versions"][0]["id"] == receipt["id"]


def test_pending_budget_and_current_form(clients, monkeypatch):
    a = clients["lab020"]
    monkeypatch.setattr(work, "MAX_PENDING_BYTES", 3)
    f = upload(a, 3, b"abc")
    post(a, "courses/3/uploads", spec(b"d"), 413)
    d = payload(a, 3, [f])
    original = work.course

    def changed(*args, **kw):
        cfg = original(*args, **kw)
        cfg["uploads"] = [field for field in cfg["uploads"] if field["key"] != "other"]
        return cfg

    with monkeypatch.context() as patch:
        patch.setattr(work, "course", changed)
        post(a, "courses/3/draft", d, 409)
        post(a, "courses/3/submit", d, 409)
    post(a, "courses/3/submit", d)
    assert upload(a, 3, b"d")


def test_exact_limits(clients):
    a = clients["lab020"]
    block = b"x" * (5 * 1024**2)
    digest = hashlib.sha256()
    for _ in range(10):
        digest.update(block)
    data = dict(
        field="other", name="A.txt", size=10 * len(block), sha256=digest.hexdigest()
    )
    post(a, "courses/1/uploads", dict(data, size=data["size"] + 1), 422)
    files = []
    for name in ["A.txt", "B.txt"]:
        fid = post(a, "courses/1/uploads", dict(data, name=name))["id"]
        for i in range(10):
            chunk(a, fid, i, block)
        files.append(finish(a, fid)["id"])
    extra = upload(a, 1, b"!")
    d = payload(a, 1, files)
    post(a, "courses/1/submit", dict(d, file_ids=files + [extra]), 400)
    assert len(post(a, "courses/1/submit", d)["files"]) == 2


def test_course_windows_and_partial_cleanup(clients, monkeypatch):
    from server import worker

    a = clients["lab019"]
    for k in (1, 2, 3):
        cutoff = datetime.fromisoformat(f"2099-02-0{k + 6}T00:00:00+08:00")
        path = f"/api/courses/{k}/work"
        monkeypatch.setattr(work, "now", lambda: cutoff - timedelta(microseconds=1))
        assert a.get(path).json()["open"] is True
        monkeypatch.setattr(work, "now", lambda: cutoff)
        assert a.get(path).json()["open"] is False
    # Simulated submissions remain available at all three cutoffs.
    stale, recent = [
        post(a, "courses/2/uploads", spec(b"x", mock=True))["id"] for _ in range(2)
    ]
    for fid in (stale, recent):
        chunk(a, fid, 0, b"x")
    ready = upload(a, 2, b"original", mock=True)
    with work.engine.begin() as c:
        work.query(
            c,
            "update files set updated_at=now()-interval '25 hours' where id in (:s,:r)",
            s=stale,
            r=ready,
        )
        work.query(
            c,
            "update files set updated_at=now()-interval '23 hours' where id=:id",
            id=recent,
        )
    worker.clean()
    assert not (work.STORE / "parts" / stale).exists()
    finish(a, stale, 404)
    assert finish(a, recent)["status"] == "ready"
    assert a.get("/api/files/" + ready).content == b"original"
