"""Build web/dist first. Run web/test.sh with a local Chrome installation."""

import json
import os
import socket
import threading
import time
from io import BytesIO
from pathlib import Path

from dotenv import load_dotenv
from playwright.sync_api import expect, sync_playwright

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def test_ui(browser, base):
    issues = []

    def login(name, width=1280):
        p = browser.new_page(viewport={"width": width, "height": 880})
        p.set_default_timeout(5000)
        p.on("pageerror", lambda e: issues.append(str(e)))
        p.on(
            "response",
            lambda r: (
                issues.append(r.url + " " + str(r.status))
                if r.status >= 400 and not r.url.endswith("/me")
                else None
            ),
        )
        p.goto(base)
        p.locator("[name=login]").fill(name)
        p.locator("[name=password]").fill(os.environ["LAB_DEMO_PASSWORD"])
        p.get_by_role("button", name="登录", exact=True).click()
        p.locator("main").wait_for()
        return p

    p = login("lab298", 390)
    expect(p.locator("section").filter(has_text="模拟提交练习")).to_have_count(2)
    assert p.evaluate("document.body.scrollWidth<=window.innerWidth")
    with p.expect_popup() as popup:
        p.get_by_role("link", name="课程回看").first.click()
    popup.value.get_by_text("本机回看入口联测成功", exact=False).wait_for()
    popup.value.close()
    print("PASS replay test entry")
    p.get_by_text("模拟提交练习").first.click()
    p.wait_for_load_state("networkidle")
    if p.get_by_text("编辑并重新提交").count():
        p.get_by_text("编辑并重新提交").click()
    if p.get_by_text("继续编辑草稿").count():
        p.get_by_text("继续编辑草稿").click()
    expect(p.locator("[name=title]")).to_be_visible()
    for field in ["title", "agent", "task", "prompt", "output", "verification"]:
        p.locator("[name=" + field + "]").fill("联测示例 " + field)
    p.locator("input[type=file]").last.set_input_files(
        {
            "name": "联测文本.txt",
            "mimeType": "text/plain",
            "buffer": b"Local demo only.",
        }
    )
    p.get_by_role("link", name="联测文本.txt").first.wait_for()
    p.get_by_text("草稿已保存").wait_for()
    p.get_by_role("button", name="模拟提交", exact=True).click()
    p.get_by_text("模拟提交成功 ·").wait_for()
    p.get_by_text("查看内容及附件").first.click()
    p.get_by_role("link", name="联测文本.txt").first.wait_for()
    assert p.evaluate("document.body.scrollWidth<=window.innerWidth")
    p.close()
    print("PASS mock homework, file upload, autosave, receipt and mobile layout")
    p = login("admin")
    for name in [
        "数据看板",
        "学员管理",
        "课程管理",
        "作业管理",
        "评价管理",
        "数据中心",
        "系统管理",
    ]:
        p.get_by_role("button", name=name, exact=True).click()
        p.wait_for_load_state("networkidle")
        expect(p.get_by_role("heading", name=name, exact=True)).to_be_visible()
        assert p.evaluate("document.body.scrollWidth<=window.innerWidth"), name
        assert not p.get_by_role("alert").count(), p.get_by_role(
            "alert"
        ).all_text_contents()
        print("PASS admin", name)
    p.close()
    p = login("manager")
    expect(p.get_by_text("提交明细", exact=False).first).to_be_visible()
    assert not p.get_by_text("评价管理").count()
    assert not p.get_by_text("查看作业").count()
    p.close()
    print("PASS manager isolation")
    assert not issues, issues

    from PIL import Image

    png = BytesIO()
    Image.new("RGB", (40, 40), "#013251").save(png, format="PNG")

    def button(p, label):
        p.get_by_role("button", name=label, exact=True).first.click()

    p = login("admin")
    p.on("dialog", lambda d: d.accept())
    button(p, "课程管理")
    p.get_by_role("checkbox", name="已发布作业").check()
    button(p, "保存设置")
    p.get_by_text("设置已保存").wait_for()
    p.close()
    p = login("lab001")
    p.on("dialog", lambda d: d.accept())
    button(p, "提交作业")
    for field in ["title", "agent", "task", "prompt", "output", "verification"]:
        p.locator("[name=" + field + "]").fill("正式联测 " + field)
    p.locator("input[type=file]").nth(2).set_input_files(
        {"name": "示例.png", "mimeType": "image/png", "buffer": png.getvalue()}
    )
    button(p, "预览")
    p.wait_for_function("document.querySelector('img')?.naturalWidth===40")
    with p.expect_response(lambda r: r.url.endswith("/submit")) as reply:
        button(p, "正式提交")
    sid = reply.value.json()["id"]
    p.get_by_text("正式提交成功 ·").wait_for()
    p.close()
    p = login("teacher")
    p.on("dialog", lambda d: d.accept())
    button(p, "评价管理")
    button(p, "查看作业")
    button(p, "预览")
    p.wait_for_function("document.querySelector('img')?.naturalWidth===40")
    button(p, "有效性核验")
    p.locator("[name=status]").select_option("有效")
    button(p, "更新核验结果")
    p.get_by_text("核验状态已更新").wait_for()
    p.get_by_text("批量导入 Agent 评价结果").click()
    rows = [
        {
            "submission_id": sid,
            "score": 93,
            "advice": "建议核对步骤",
            "conclusion": "内部评价",
            "evidence": "内部证据",
        }
    ]
    for payload in (rows, {"items": rows}):
        with p.expect_response(lambda r: r.url.endswith("/evaluations")) as reply:
            p.locator("input[type=file]").set_input_files(
                {
                    "name": "results.json",
                    "mimeType": "application/json",
                    "buffer": json.dumps(payload).encode(),
                }
            )
        assert reply.value.ok, reply.value.text()
    p.get_by_role("checkbox", name="选择 lab001", exact=True).check()
    button(p, "发布建议")
    button(p, "确认发布建议")
    p.get_by_text("发布建议成功").wait_for()
    p.close()
    p = login("lab001")
    p.get_by_text("建议核对步骤").wait_for()
    button(p, "查看作业")
    p.get_by_text("建议核对步骤").wait_for()
    assert not p.get_by_text("内部评价").count()
    assert not p.get_by_text("内部证据").count()
    p.close()
    assert not issues, issues
    print(
        "PASS formal upload, PNG preview, validation, JSON array/wrapper, publishing and suggestions-only view"
    )
    from zipfile import ZipFile

    from server import worker

    p = login("admin")
    p.on("dialog", lambda d: d.accept())
    button(p, "数据中心")
    with p.expect_response(lambda r: r.url.endswith("/snapshots")) as reply:
        button(p, "生成 ZIP 快照")
    assert reply.value.ok
    while worker.tick():
        pass
    with p.expect_download() as download:
        p.get_by_role("link", name="下载 ZIP 快照").click()
    with ZipFile(download.value.path()) as archive:
        assert "manifest.json" in archive.namelist()
    p.close()
    assert not issues, issues
    print("PASS background snapshot, polling and ZIP download")


if __name__ == "__main__":
    import uvicorn
    from server.core import engine, query
    from server.main import app
    from server.seed import seed

    assert engine.url.database.startswith("labtest_ui_")
    seed()
    # Keep this isolated test usable after the actual deadlines.
    with engine.begin() as connection:
        query(connection, "update courses set deadline=now()+interval '1 day'")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            with sync_playwright() as lib:
                browser = lib.chromium.launch(channel="chrome", headless=True)
                try:
                    test_ui(browser, address)
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(10)
            engine.dispose()
