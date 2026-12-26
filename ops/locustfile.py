"""One synchronized wave, one cookie jar per user. Use ./ops/load300.sh."""
import csv
import json
import math
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import gevent
from gevent.event import Event
from locust import HttpUser, events, task
from locust.exception import StopUser

HOST = "http://127.0.0.1:8977"
PASSWORD = os.environ["LAB_DEMO_PASSWORD"]
OUTPUT = Path(os.environ["LAB_RESULTS"])
START = datetime.now(timezone.utc).isoformat()
USERS = [f"lab{i:03}" for i in range(1, 301)]
pending = iter(USERS)
gate = Event()
rows = {}
released = None


def ms(t):
    return round(1000 * (perf_counter() - t), 2)


def check_login(resp, account, row):
    data = resp.json()
    if data["login"] != account or "student" not in data["roles"]:
        return "wrong_identity"
    if not resp.cookies:
        return "missing_cookie"


def check_courses(resp, account, row):
    courses = resp.json()
    ids = sorted(c["id"] for c in courses)
    expected = [1, 2, 3] if int(account.removeprefix("lab")) <= 200 else [1, 2]
    if ids != expected:
        return "wrong_courses"
    row["courses"] = ",".join(map(str, ids))


class Student(HttpUser):
    host = HOST

    def on_start(self):
        global released
        if self.host != HOST:
            raise RuntimeError("仅允许向本机联测服务发送请求")
        self.client.trust_env = False  # Never send credentials via a configured proxy.
        self.account = next(pending)
        if self.account == USERS[-1]:
            released = perf_counter()
            gate.set()
        gate.wait()

    def call(self, row, method, stage, check, **kwargs):
        start = perf_counter()
        with self.client.request(method, "/api/" + stage, catch_response=True,
                                 allow_redirects=False, timeout=(10, 55), **kwargs) as resp:
            row[stage + "_ms"] = ms(start)
            row[stage + "_http"] = resp.status_code
            if resp.status_code == 200:
                try:
                    error = check(resp, self.account, row)
                except (ValueError, AttributeError, KeyError, TypeError):
                    error = "invalid_payload"
            elif not resp.status_code:
                error = type(resp.error).__name__
            else:
                error = f"http_{resp.status_code}"
            if error:
                row["result"] = stage + "_" + error
                resp.failure(row["result"])
                return False
            return True

    @task
    def run_once(self):
        row = {"login": self.account, "start_offset_ms": ms(released), "result": "interrupted"}
        try:
            if self.call(row, "POST", "login", check_login, headers={"X-LAB": "1"},
                         json={"login": self.account, "password": PASSWORD}):
                if self.call(row, "GET", "courses", check_courses):
                    row["result"] = "ok"
        finally:
            rows[self.account] = row
            if len(rows) == len(USERS):
                gevent.spawn_later(0.1, self.environment.runner.quit)
        raise StopUser()


@events.quitting.add_listener
def summarize(environment, **kwargs):
    records = [rows.get(name, {"login": name, "result": "missing"}) for name in USERS]
    fields = ["login", "start_offset_ms", "login_http", "login_ms", "courses_http",
              "courses_ms", "courses", "result"]
    with (OUTPUT / "users.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)
    outcomes = Counter(row["result"] for row in records)
    summary = {"started_utc": START, "ended_utc": datetime.now(timezone.utc).isoformat(),
               "host": HOST, "expected": len(USERS), "started": len(rows),
               "success": outcomes["ok"], "failed": len(USERS) - outcomes["ok"],
               "outcomes": dict(outcomes), "course_sets": dict(Counter(
                   row["courses"] for row in records if row["result"] == "ok")),
               "wave_start_spread_ms": max((r["start_offset_ms"] for r in rows.values()), default=None)}
    for stage in ("login", "courses"):
        times = sorted(r[stage + "_ms"] for r in records if stage + "_ms" in r)
        if times:
            summary[stage + "_ms"] = {f"p{p}": times[math.ceil(len(times)*p/100)-1]
                                      for p in (50, 95, 99, 100)}
    (OUTPUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    if summary["failed"]:
        environment.process_exit_code = 1
