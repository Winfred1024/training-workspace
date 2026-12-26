"""Read-only transcript adapters for the training portal and the offline exporter.

User-controlled text is data. No rendering, extraction, execution, URL resolution
or external services. Any failed import leaves the original upload untouched.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import math
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

VERSION = "lab-1.0"
MIB = 1024**2
MAX_FILE = 50 * MIB
MAX_BATCH = 100 * MIB
MAX_MESSAGES = 30000
MAX_SESSIONS = 1000
MAX_ZIP_ITEMS = 5000
PLAIN = {".jsonl", ".json", ".md", ".markdown", ".txt"}
SYS = (
    "<environment_context>",
    "<permissions instructions>",
    "<user_instructions>",
    "# AGENTS.md instructions for ",
    "<turn_aborted>",
    "<collaboration_mode>",
)


@contextmanager
def _archive(path):
    """Inspect the directory before reading. Reject aliases, links and ZIP64."""
    try:
        with Path(path).open("rb") as f:
            size = f.seek(0, 2)
            if size > MAX_FILE:
                raise ValueError("ZIP 超过 50 MiB")
            f.seek(max(0, size - 65557))
            tail = f.read()
            i = tail.rfind(b"PK\x05\x06")
            if i < 0 or i + 22 > len(tail):
                raise ValueError("缺少 ZIP 尾部目录")
            disk, start, n, total, directory, offset, comment = struct.unpack_from(
                "<4H2IH", tail, i + 4
            )
            if (
                disk
                or start
                or not total
                or total != n
                or n > MAX_ZIP_ITEMS
                or i + 22 + comment != len(tail)
                or directory > 2 * MIB
                or directory + offset != size - len(tail) + i
            ):
                raise ValueError("ZIP 目录不受支持或超过限制")
            with zipfile.ZipFile(f) as z:
                if len(z.filelist) != n:
                    raise ValueError("ZIP 目录数目不符")
                names = set()
                members = []
                budget = 256 * MIB
                for info in z.infolist():
                    raw = info.orig_filename
                    name = raw[:-1] if info.is_dir() else raw
                    key = unicodedata.normalize("NFC", name).casefold()
                    if (
                        len(name) > 1024
                        or any(ord(c) < 32 or c in "\\:" for c in raw)
                        or any(
                            p in {"", ".", ".."} or p.endswith((" ", "."))
                            for p in name.split("/")
                        )
                        or key in names
                        or stat.S_IFMT(info.external_attr >> 16)
                        not in {0, stat.S_IFREG, stat.S_IFDIR}
                        or info.flag_bits & 1
                        or info.compress_type
                        not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    ):
                        raise ValueError(
                            "ZIP 含不安全路径、重复文件、链接、加密或不兼容压缩方式"
                        )
                    names.add(key)
                    budget -= info.file_size
                    if (
                        budget < 0
                        or info.file_size > 100 * MIB
                        or info.file_size > max(1, info.compress_size) * 250
                    ):
                        raise ValueError("ZIP 展开大小或压缩比超过安全限制")
                    if not info.is_dir():
                        members.append(info)
                if not members:
                    raise ValueError("ZIP 中没有文件")
                yield z, members
    except (
        zipfile.BadZipFile,
        NotImplementedError,
        EOFError,
        zlib.error,
        struct.error,
    ) as e:
        raise ValueError("ZIP 损坏或格式不支持") from e


def index_zip(path: Path) -> list[str]:
    """Verify CRCs and return a listing only. No writes, no recursive expansion."""
    with _archive(path) as (z, members):
        for info in members:
            with z.open(info) as stream:
                while stream.read(256 * 1024):
                    pass
        return [m.filename for m in members]


def _stamp(value):
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    ):
        try:
            return dt.datetime.fromtimestamp(
                value / 1000 if value >= 1e11 else value, dt.UTC
            ).isoformat()
        except (ValueError, OverflowError, OSError):
            return None
    if isinstance(value, str) and len(value) <= 80:
        try:
            return dt.datetime.fromisoformat(
                value.strip().replace(" UTC", "+00:00")
            ).isoformat()
        except ValueError:
            pass
    return None


def _dict(value):
    return value if isinstance(value, dict) else {}


def _scalar(value):
    return str(value)[:512] if isinstance(value, (int, str)) else None


def _text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        value = [value]
    if isinstance(value, list):
        return "\n".join(
            b["text"]
            for b in value
            if isinstance(b, dict)
            and b.get("type") in {None, "input_text", "output_text", "text"}
            and isinstance(b.get("text"), str)
        )
    return ""


def _message(role, text, at):
    return {"role": role, "content": text, "timestamp": _stamp(at), "tool_calls": []}


def _session(meta, messages, title, metrics, artifacts):
    if not messages:
        raise ValueError("没有识别到可见对话或工具事件")
    if len(messages) > MAX_MESSAGES:
        raise ValueError("会话消息数过多")
    dates = [m["timestamp"] for m in messages if m["timestamp"]]
    source = str(meta.get("source", "")).lower()
    if source in ("codex", "dsh"):
        metrics["source"] = {"codex": "Codex", "dsh": "DSH"}[source]
    metrics.update(
        message_count=len(messages),
        user_turns=sum(m["role"] == "user" for m in messages),
        tool_call_count=sum(len(m["tool_calls"]) for m in messages),
    )
    return {
        "external_id": _scalar(
            meta.get("external_id") or meta.get("id") or meta.get("session_id")
        ),
        "title": _scalar(meta.get("title")) or title[:256],
        "model": _scalar(meta.get("model")),
        "started_at": _stamp(
            meta.get("started_at") or meta.get("createdAt") or meta.get("timestamp")
        )
        or (dates[0] if dates else None),
        "ended_at": _stamp(meta.get("ended_at")) or (dates[-1] if dates else None),
        "messages": messages,
        "metrics": metrics,
        "artifacts": artifacts,
    }


def _json(source):
    # Pre-parse budgets bound amplification from large arrays of tiny JSON values.
    if sum(source.count(c) for c in ",{[") > 800000:
        raise ValueError("JSON 结构过大，请分批上传")

    def invalid(_):
        raise ValueError("JSON 数字无效")

    def finite(n):
        v = float(n)
        return v if math.isfinite(v) else invalid(n)

    try:
        return json.loads(source, parse_constant=invalid, parse_float=finite)
    except (json.JSONDecodeError, RecursionError) as e:
        raise ValueError("JSON 格式错误或嵌套过深") from e


def _events(rows, title, header=None):
    """Order by the source stream, associate results by call ID, ignore private events."""
    meta = _dict(header).copy()
    pending, metrics, artifacts = {}, {}, []
    for ref in meta.get("artifacts", []) or []:
        if (
            isinstance(ref, dict)
            and ref.get("kind")
            in ("input_image", "image", "output_image", "input_file")
            and isinstance(ref.get("source_index"), int)
        ):
            artifacts.append({"kind": ref["kind"], "source_index": ref["source_index"]})
    messages = []
    mirror = []
    direct = set()

    def add_call(msg, call):
        payload = _dict(call.get("function")) or call
        key = _scalar(call.get("call_id") or call.get("callId") or call.get("id"))
        name = _scalar(payload.get("name"))
        if not name:
            return
        args = payload.get("arguments", payload.get("input"))
        if isinstance(args, str) and args.lstrip().startswith(("{", "[")):
            try:
                args = _json(args)
            except ValueError:
                pass
        obj = {"name": name, "arguments": args, "result": payload.get("result")}
        msg["tool_calls"].append(obj)
        if key:
            pending[key] = obj

    for i, row in enumerate(rows):
        if (
            i >= 100000
            or len(messages) > MAX_MESSAGES
            or len(mirror) > MAX_MESSAGES
            or not isinstance(row, dict)
        ):
            raise ValueError("会话事件过多或格式无效")
        t = row.get("type")
        at = row.get("timestamp", row.get("time", row.get("created_at")))
        data = _dict(row.get("data"))
        payload = _dict(row.get("payload"))
        body = row
        if t in ("session_meta", "turn_context", "event_msg", "response_item"):
            meta["source"] = "Codex"
        elif t in (
            "user/message",
            "assistant/message",
            "tool/call",
            "tool/result",
            "session/title",
        ):
            meta["source"] = "DSH"
        if t in ("session_meta", "session", "turn_context"):
            for k in ("title", "model", "id", "session_id", "timestamp", "createdAt"):
                if k in (payload or row) and (k == "model" or t != "turn_context"):
                    meta[k] = (payload or row)[k]
            if t == "session_meta" and at:
                meta.setdefault("timestamp", at)
            continue
        if t == "session/title":
            meta["title"] = data.get("title")
            continue
        if t == "event_msg":
            kind = payload.get("type")
            if kind in ("user_message", "agent_message"):
                role = "user" if kind == "user_message" else "assistant"
                text = _text(payload.get("message"))
                if text and not (role == "user" and text.lstrip().startswith(SYS)):
                    mirror.append((i, _message(role, text, at)))
            elif kind == "token_count":
                usage = _dict(_dict(payload.get("info")).get("total_token_usage"))
                for k in (
                    "input_tokens",
                    "output_tokens",
                    "total_tokens",
                    "cached_input_tokens",
                ):
                    if isinstance(usage.get(k), int):
                        metrics[k] = usage[k]
            continue
        if t == "response_item":
            body, t = payload, payload.get("type")
        elif t in ("user/message", "assistant/message"):
            if t == "user/message" and _dict(data.get("source")).get("kind") not in (
                None,
                "user",
            ):
                continue
            body = _dict(data.get("message")) or data
            model = _dict(body.get("source")).get("model")
            if model:
                meta["model"] = model
        elif t in ("tool/call", "tool/result"):
            body = data
        elif t == "message" and isinstance(row.get("message"), dict):
            body = row["message"]
        if t in ("function_call", "custom_tool_call", "tool/call", "tool_call"):
            msg = _message("assistant", "", at)
            add_call(msg, body)
            if msg["tool_calls"]:
                messages.append((i, msg))
            continue
        if (
            t
            in (
                "function_call_output",
                "custom_tool_call_output",
                "tool/result",
                "tool_result",
            )
            or body.get("role") == "tool"
        ):
            result = _dict(body.get("message")) or body
            key = _scalar(
                result.get("tool_call_id")
                or result.get("toolCallId")
                or result.get("call_id")
                or body.get("callId")
                or body.get("call_id")
            )
            value = result.get("output", result.get("content", result.get("result")))
            if isinstance(value, list):
                value = _text(value)
            if key in pending:
                pending.pop(key)["result"] = value
            elif value:
                messages.append(
                    (
                        i,
                        _message(
                            "tool",
                            _text(value) or json.dumps(value, ensure_ascii=False),
                            at,
                        ),
                    )
                )
            continue
        role = {"user/message": "user", "assistant/message": "assistant"}.get(
            t, body.get("role")
        )
        if role not in ("user", "assistant"):
            continue
        content = body.get("content", body.get("text", body.get("message")))
        text = _text(content)
        if role == "user" and text.lstrip().startswith(SYS):
            continue
        msg = _message(role, text, at)
        for call in body.get("tool_calls") or []:
            add_call(msg, call)
        if isinstance(content, list):
            for block in content:
                if _dict(block).get("type") in (
                    "input_image",
                    "output_image",
                    "image",
                    "input_file",
                ):
                    artifacts.append({"kind": block["type"], "source_index": i})
        if text or msg["tool_calls"]:
            messages.append((i, msg))
            if text:
                direct.add((role, text))
    # Codex mirrors many response_item messages as event_msg. Keep distinct turns.
    messages.extend(
        (i, m) for i, m in mirror if (m["role"], m["content"]) not in direct
    )
    messages.sort(key=lambda t: t[0])
    for k in ("input_tokens", "output_tokens", "total_tokens", "cached_input_tokens"):
        if isinstance(_dict(meta.get("metrics")).get(k), int):
            metrics[k] = meta["metrics"][k]
    return _session(meta, [m for _, m in messages], title, metrics, artifacts)


_ROLE = re.compile(
    r"^(?:#{1,6}\s+)?(用户|助手|学员|助理|user|assistant|agent|codex|dsh|AI)"
    r"(?:(?:\s*[：:]\s*)(.*)|\s*(?:[（(–·-]\s*(.{1,80}?)[）)]?)?)$",
    re.IGNORECASE,
)
_META = re.compile(
    r"^-\s*(会话 ID|Session ID|创建时间|Started|Updated|Model)[:：]\s*(.*)$",
    re.IGNORECASE,
)


def _markdown(source, title):
    messages, meta, content = [], {}, []
    role, stamp, fence = None, None, None

    def flush():
        body = "\n".join(content).strip()
        if len(messages) >= MAX_MESSAGES:
            raise ValueError("会话消息数过多")
        if role and body:
            messages.append(_message(role, body, stamp))
        content.clear()

    for line in io.StringIO(source):
        line = line.rstrip("\n\r")
        if line.startswith(("```", "~~~")):
            marker = line[:3]
            fence = None if marker == fence else fence or marker
        if fence:
            content.append(line)
            continue
        if not role:
            if line.startswith("# "):
                meta["title"] = line[2:]
            elif m := _META.match(line):
                key, value = m.groups()
                key = key.lower()
                if key == "会话 id":
                    meta["source"] = "DSH"
                if key == "session id" and "- Project:" in source[:4096]:
                    meta["source"] = "Codex"
                if key == "创建时间":
                    value += "+08:00"
                meta[
                    {
                        "会话 id": "id",
                        "session id": "id",
                        "创建时间": "started_at",
                        "started": "started_at",
                        "updated": "ended_at",
                        "model": "model",
                    }[key]
                ] = value
        match = _ROLE.fullmatch(line)
        if match:
            flush()
            who, rest, stamp = match.groups()
            role = "user" if who.lower() in ("user", "用户", "学员") else "assistant"
            if stamp and "（" in line and re.fullmatch(r"[\d :\-]{19}", stamp):
                stamp += "+08:00"
            if rest:
                content.append(rest)
        elif line.startswith("## ") and line.strip() == "## Additional stored context":
            break
        else:
            content.append(line)
    flush()
    if not messages and source.strip():
        # Never guess which side spoke in an unstructured transcript.
        messages.append(_message("unknown", source.strip(), None))
    return _session(meta, messages, title, {}, [])


def decode(source: str, filename: str):
    """Shared reader for a single already-decoded text file."""
    p = Path(filename)
    ext = p.suffix.lower()
    if "\0" in source:
        raise ValueError("文件含无效字符")
    if ext in (".txt", ".md", ".markdown"):
        return [_markdown(source, p.stem)]
    if ext == ".jsonl":
        return [
            _events(
                (_json(line) for line in io.StringIO(source) if line.strip()), p.stem
            )
        ]
    if ext != ".json":
        raise ValueError("不支持的会话文件")
    root = _json(source)
    if isinstance(root, dict) and "sessions" in root:
        root = root["sessions"]
    if isinstance(root, dict) and isinstance(root.get("session"), dict):
        root = root["session"]
    if isinstance(root, dict) and ("messages" in root or "events" in root):
        root = [root]
    if (
        isinstance(root, list)
        and root
        and isinstance(root[0], dict)
        and ("messages" in root[0] or "events" in root[0])
    ):
        if len(root) > MAX_SESSIONS:
            raise ValueError("会话数量过多")
        return [
            _events(d.get("messages", d.get("events")), p.stem, d.get("header", d))
            for d in root
        ]
    return [_events(root if isinstance(root, list) else [root], p.stem)]


def parse(path: Path, filename: str, agent: str) -> list[dict]:
    """Use the actual file schema, not the student's declared agent as authority."""
    path = Path(path)
    ext = Path(filename).suffix.lower()
    sessions, count = [], 0

    def read(blob, name):
        nonlocal count
        try:
            for s in decode(blob.decode("utf-8-sig"), name):
                count += len(s["messages"])
                if count > MAX_MESSAGES or len(sessions) >= MAX_SESSIONS:
                    raise ValueError("请分批上传")
                sessions.append(s)
        except (
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
            AttributeError,
            KeyError,
        ) as e:
            raise ValueError(
                f"第 {len(sessions) + 1} 条会话解析失败，请检查 UTF-8、文件格式及数量限制"
            ) from e

    if path.stat().st_size > MAX_FILE:
        raise ValueError("文件超过 50 MiB")
    if ext == ".zip":
        with _archive(path) as (z, members):
            items = [
                m
                for m in members
                if Path(m.filename).suffix.lower() in PLAIN
                and "__MACOSX" not in Path(m.filename).parts
                and not Path(m.filename).name.startswith(("._", ".DS_Store"))
                and Path(m.filename).name.lower()
                not in {
                    "readme.txt",
                    "index.md",
                    "manifest.json",
                    "index.json",
                    "session_index.jsonl",
                }
            ]
            # The Codex "complete" archive has a JSONL and derived MD per chat.
            raw = {
                ("/" + m.filename).replace("/raw/", "/md/", 1)[:-6] + ".md"
                for m in items
                if "/raw/" in "/" + m.filename and m.filename.endswith(".jsonl")
            }
            items = [m for m in items if "/" + m.filename not in raw]
            # DSH official ZIP includes arbitrary user attachments; do not parse those as chats.
            dsh_logs = [
                m
                for m in items
                if re.fullmatch(
                    r"(?:subagents/[^/]+/)?session(?:\.v\d+)?\.jsonl", m.filename
                )
            ]
            if dsh_logs and all(
                m in dsh_logs
                or m.filename.startswith(("files/", "media/"))
                or m.filename == "attachments-missing.txt"
                for m in items
            ):
                items = dsh_logs
            if sum(m.file_size for m in items) > MAX_BATCH or len(items) > MAX_SESSIONS:
                raise ValueError("请将会话包分批上传")
            for m in items:
                if m.file_size > MAX_FILE:
                    raise ValueError("包内会话超过单文件限制")
                read(z.read(m), m.filename)
    elif ext in PLAIN:
        read(path.read_bytes(), filename)
    if not sessions:
        raise ValueError(
            "未找到支持的会话，请提供 JSON、JSONL、Markdown、TXT 或包含这些文件的 ZIP"
        )
    # PostgreSQL text/JSONB cannot represent escaped NULs or lone surrogates.
    for session in sessions:
        if agent in ("DSH", "Codex"):
            session["metrics"].setdefault("source", agent)
        encoded = json.dumps(session, ensure_ascii=False)
        if "\\u0000" in encoded:
            raise ValueError("会话包含不支持的字符")
        encoded.encode("utf-8")
    return sessions
