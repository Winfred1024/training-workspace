"""Unit and end-to-end checks on synthetic logs only, including the distributable."""

import json
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from exporters.lab_export import discover, prepare, write_archive
from server.parser import decode, index_zip, parse


def data(rows):
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode()


def codex(cwd, session="demo"):
    return [
        {
            "type": "session_meta",
            "payload": {"id": session, "timestamp": "2026-11-30T01:02:03Z", "cwd": cwd},
        },
        {"type": "turn_context", "payload": {"model": "test-model"}},
        {
            "type": "response_item",
            "payload": {"type": "message", "role": "developer", "content": "ignored"},
        },
        {
            "type": "response_item",
            "payload": {"type": "reasoning", "summary": "ignored"},
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "生成测试任务"},
                    {"type": "input_image", "image_url": "ignored"},
                ],
            },
        },
        {
            "type": "event_msg",
            "payload": {"type": "user_message", "message": "生成测试任务"},
        },
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "test",
                "call_id": "1",
                "arguments": '{"value":2}',
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": "1",
                "output": "test result",
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": "API_KEY=FAKE_SECRET",
            },
        },
        {
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {"total_token_usage": {"total_tokens": 5}},
            },
        },
    ]


def dsh(cwd):
    return [
        {
            "type": "session",
            "cwd": cwd,
            "version": 4,
            "id": "demo",
            "createdAt": 1787472000000,
        },
        {"type": "session/title", "data": {"title": "练习"}},
        {
            "type": "user/message",
            "data": {"content": [{"type": "text", "text": "生成测试"}]},
            "time": 1787472000001,
        },
        {
            "type": "tool/call",
            "data": {"callId": "t1", "name": "test", "arguments": "{}"},
        },
        {
            "type": "tool/result",
            "data": {
                "message": {
                    "toolCallId": "t1",
                    "content": [{"type": "text", "text": "done"}],
                }
            },
        },
        {
            "type": "assistant/message",
            "data": {
                "message": {"source": {"model": "test-model"}, "content": "已完成"}
            },
        },
    ]


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.target = self.root / "upload"
        self.project = str(self.root / "A")

    def tearDown(self):
        self.tmp.cleanup()

    def archive(self, entries, compressed=False):
        with zipfile.ZipFile(
            self.target, "w", zipfile.ZIP_DEFLATED if compressed else zipfile.ZIP_STORED
        ) as z:
            for entry, blob in entries:
                z.writestr(entry, blob)

    def test_codex_events_keep_calls_without_mirrors_or_internal_records(self):
        self.target.write_bytes(data(codex(self.project)))
        (out,) = parse(self.target, "raw.jsonl", "Codex")
        self.assertEqual(out["model"], "test-model")
        self.assertEqual(out["external_id"], "demo")
        self.assertEqual(
            out["metrics"],
            {
                "source": "Codex",
                "message_count": 3,
                "user_turns": 1,
                "tool_call_count": 1,
                "total_tokens": 5,
            },
        )
        self.assertEqual(
            out["messages"][1]["tool_calls"],
            [{"name": "test", "arguments": {"value": 2}, "result": "test result"}],
        )
        self.assertNotIn("ignored", str(out))
        self.assertEqual(out["artifacts"], [{"kind": "input_image", "source_index": 4}])

    def test_dsh_events(self):
        (out,) = decode(data(dsh(self.project)).decode(), "session.v4.jsonl")
        self.assertEqual(out["model"], "test-model")
        self.assertEqual(out["title"], "练习")
        self.assertEqual(out["messages"][1]["tool_calls"][0]["result"], "done")
        self.assertTrue(out["messages"][0]["timestamp"].endswith("+00:00"))

    def test_dsh_native_zip_ignores_attachments_and_injected_context(self):
        session = dsh(self.project)
        session.insert(
            1,
            {
                "type": "user/message",
                "data": {"content": "injected", "source": {"kind": "internal"}},
            },
        )
        self.archive(
            [
                ("session.v4.jsonl", data(session)),
                ("files/ab/cd/note.txt", "private input"),
                ("attachments-missing.txt", "metadata"),
            ]
        )
        (out,) = parse(self.target, "x.zip", "自动识别")
        self.assertEqual(out["metrics"]["source"], "DSH")
        self.assertNotIn("private input", str(out))
        self.assertNotIn("injected", str(out))

    def test_both_markdown_formats(self):
        self.archive(
            [
                ("manifest.json", '{"sessions":[]}'),
                ("index.html", "<script>ignored</script>"),
                (
                    "DSH.md",
                    "# 测试\n- 会话 ID：123\n### 用户（2026-12-01 19:00:00）\n提交\n### 助手\n收到",
                ),
                (
                    "md/demo/test.md",
                    "# Example\n- Session ID: 456\n## User – 2026-12-01T11:00:00Z\n请测试\n## Assistant\n没问题",
                ),
            ]
        )
        a, b = parse(self.target, "test.zip", "DSH")
        self.assertEqual(a["external_id"], "123")
        self.assertEqual(a["messages"][0]["timestamp"], "2026-12-01T19:00:00+08:00")
        self.assertEqual(b["messages"][0]["timestamp"], "2026-12-01T11:00:00+00:00")
        self.assertEqual(b["messages"][1]["content"], "没问题")
        self.assertEqual(b["external_id"], "456")

    def test_archive_prefers_raw_to_derived_markdown(self):
        self.archive(
            [
                ("README.txt", "ignore"),
                ("index.md", "ignore"),
                ("assets/manifest.json", "{}"),
                ("md/p1/s1.md", "ignore"),
                ("raw/p1/s1.jsonl", data(codex(self.project))),
            ]
        )
        self.assertEqual(len(index_zip(self.target)), 5)
        (session,) = parse(self.target, "test.zip", "Codex")
        self.assertEqual(session["external_id"], "demo")

    def test_openai_and_plain_text(self):
        obj = {
            "sessions": [
                {
                    "messages": [
                        {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "id": "c",
                                    "function": {"name": "test", "arguments": "{}"},
                                }
                            ],
                        },
                        {"role": "tool", "tool_call_id": "c", "content": "ok"},
                    ]
                }
            ]
        }
        (session,) = decode(json.dumps(obj), "x.json")
        self.assertEqual(session["messages"][0]["tool_calls"][0]["result"], "ok")
        (out,) = decode("用户：你好\n助手：收到", "demo.txt")
        self.assertEqual(out["messages"][0]["role"], "user")
        (plain,) = decode("仅原文", "plain.txt")
        self.assertEqual(plain["messages"][0]["role"], "unknown")

    def test_bad_zip(self):
        entry = zipfile.ZipInfo("link")
        entry.external_attr = (stat.S_IFLNK | 0o755) << 16
        for entries in [
            [("a/../../bad.md", "bad")],
            [("a\\bad.md", "bad")],
            [("/abs", "bad")],
            [("A", "a"), ("a", "b")],
            [(entry, "relative")],
            [("a.md", "A" * 2000000)],
        ]:
            self.archive(entries, True)
            with self.assertRaises(ValueError):
                index_zip(self.target)
            with self.assertRaises(ValueError):
                parse(self.target, "x.zip", "DSH")

    def test_malformed_records_rejected(self):
        for title, raw in [
            ("b.jsonl", b"{{}"),
            ("x.json", b"[]"),
            ("x.zip", b"broken"),
            ("ab.json", b'{"messages":[null]}'),
            ("x.json", b'[{"type":"session"}]'),
            ("a.md", b"\xff"),
            ("x.pdf", b"not text"),
        ]:
            self.target.write_bytes(raw)
            with self.assertRaises(ValueError):
                parse(self.target, title, "Codex")

    def test_cli_filters_project_and_redacts(self):
        for n, cwd in enumerate(
            [self.project, self.project + "B", self.project + "/child", self.project]
        ):
            (self.root / f"{n}.jsonl").write_bytes(data(codex(cwd, str(n))))
        target = self.root / "bundle.zip"
        result = subprocess.run(
            [
                sys.executable,
                str(
                    Path(__file__).resolve().parents[1] / "exporters" / "lab_export.pyz"
                ),
                "--agent",
                "codex",
                "--project",
                self.project,
                "--root",
                self.tmp.name,
                "--out",
                str(target),
            ],
            text=True,
            input="all\n1\n-2\nEXPORT\n",
            capture_output=True,
            check=True,
        )
        self.assertNotIn("FAKE_SECRET", result.stdout)
        self.assertIn("匹配 2", result.stdout)
        (session,) = parse(target, target.name, "Codex")
        self.assertEqual(session["external_id"], "0")
        self.assertNotIn("FAKE_SECRET", str(session))
        self.assertNotIn("test result", str(session))
        self.assertNotIn(self.project, str(session))
        self.assertEqual(session["metrics"]["total_tokens"], 5)
        with self.assertRaises(FileExistsError):
            write_archive(target, [session])

    def test_dsh_latest_generation_only(self):
        for i in (3, 4):
            (self.root / f"session.v{i}.jsonl").write_bytes(data(dsh(self.project)))
        items, errors = discover(self.root, self.project, "dsh")
        self.assertEqual(errors, 0)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].path.name, "session.v4.jsonl")
        obj, _ = prepare(items[0], True)
        self.assertEqual(obj["messages"][1]["tool_calls"][0]["result"], "done")

    @unittest.skipUnless(sys.version_info >= (3, 14), "Python 3.14 compression.zstd")
    def test_dsh_zstd_multi_frame(self):
        from compression import zstd

        header, *events = dsh(self.project)
        (self.root / "session.v4.jsonl.zstd").write_bytes(
            zstd.compress(data([header])) + zstd.compress(data(events))
        )
        items, errors = discover(self.root, self.project, "dsh")
        self.assertEqual(errors, 0)
        obj, _ = prepare(items[0])
        self.assertEqual(len(obj["messages"]), 3)


if __name__ == "__main__":
    unittest.main()
