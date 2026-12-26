import os

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def clients():
    from server.core import engine, query
    from server.main import app
    from server.seed import seed

    assert engine.url.database.startswith("labtest_"), (
        "请通过 ./ops/test.sh 建立一次性测试库"
    )
    os.environ["LAB_START_DATE"] = "2099-02-01"
    seed()
    with engine.begin() as c:
        query(c, "update courses set published=true")
    sessions = {}
    for login in [
        "admin",
        "teacher",
        "manager",
        "assistant",
        "lab001",
        "lab002",
        "lab019",
        "lab020",
        "lab300",
    ]:
        cl = TestClient(app, headers={"X-LAB": "1"})
        res = cl.post(
            "/api/login",
            json=dict(login=login, password=os.environ["LAB_DEMO_PASSWORD"]),
        )
        assert res.status_code == 200, res.text
        sessions[login] = cl
    yield sessions
    for cl in sessions.values():
        cl.close()
