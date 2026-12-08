"""Bounded, read-only preview of completed orchestrator transcript blocks."""
from __future__ import annotations

import datetime
import fcntl
import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

READ_MAX = 256 * 1024
TEXT_MAX = 64 * 1024
PREVIEW_MAX = 16
SECRETS = re.compile(
    r"(?<![A-Za-z0-9_-])"
    r"(sk-[A-Za-z0-9_\-]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9-]{8,}|AIza[0-9A-Za-z_\-]{20,})"
)
KV = re.compile(r"(?i)\b(api[_-]?key|token|secret|password)(\s*[=:]\s*)\S+")
KEY = re.compile(r"^[A-Za-z0-9-]{1,64}$")


def redact(value: str) -> str:
    return KV.sub(r"\1\2«redacted»", SECRETS.sub("«redacted»", value or ""))


def clip(value: str) -> str:
    data = redact(value).encode("utf-8", "replace")[:TEXT_MAX]
    return data.decode("utf-8", "ignore")


@dataclass(frozen=True)
class Preview:
    key: str
    at: str | None
    text: str
    sha: str


@dataclass
class Cursor:
    capture_id: str
    path: str
    dev: int
    ino: int
    offset: int
    previews: list[Preview]
    dropped: bool = False
    read_at: str | None = None


def _contained(path: str, roots: tuple[Path, ...]) -> bool:
    resolved = Path(path).resolve()
    return any(root.resolve() in resolved.parents for root in roots)


def _fd_path(fd: int) -> str | None:
    """The path of the OPENED descriptor (macOS F_GETPATH, Linux /proc), never the given name."""
    getpath = getattr(fcntl, "F_GETPATH", None)
    try:
        if getpath is not None:
            raw = fcntl.fcntl(fd, getpath, bytes(1024))
            return os.fsdecode(raw.split(b"\0", 1)[0])
        return os.readlink("/proc/self/fd/%d" % fd)
    except OSError:
        return None


def _open_verified(path: str, roots: tuple[Path, ...], native: str) -> tuple[int, os.stat_result] | None:
    """R2 trust model. The live record only NAMES the path; nothing it says is trusted for
    identity. Open without following a final symlink, then prove on the opened descriptor:
    a regular file, owned by this user, contained in a configured root, and named
    ``<native session id>.jsonl`` (Claude Code's own transcript name). Fail closed."""
    if not native or not KEY.fullmatch(native) or not os.path.isabs(path):
        return None
    if not _contained(path, roots):
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        real = _fd_path(fd)
        if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and real
                and _contained(real, roots) and os.path.basename(real) == native + ".jsonl"):
            return fd, info
    except (OSError, ValueError):
        pass
    os.close(fd)
    return None


def _text_blocks(record: dict[str, Any], provider: str) -> list[tuple[int, str]]:
    if provider != "claude":
        return []
    if (record.get("type") != "assistant" or record.get("isSidechain")
            or record.get("parent_tool_use_id") or record.get("agent_id")):
        return []
    message = record.get("message")
    if not isinstance(message, dict) or message.get("role") != "assistant":
        return []
    content = message.get("content")
    if isinstance(content, str):
        return [(0, content)] if content.strip() else []
    if not isinstance(content, list):
        return []
    return [(index, str(block.get("text"))) for index, block in enumerate(content)
            if isinstance(block, dict) and block.get("type") == "text" and block.get("text")]


def read(cursor: Cursor | None, live: dict[str, Any], roots: tuple[Path, ...],
         *, capture_id: str, native_session_id: str | None = None) -> Cursor | None:
    """``native_session_id`` is the open turn's host-verified native session id when the turn
    record carries one; the live record's own value must then agree with it."""
    tx = live.get("tx") if isinstance(live.get("tx"), dict) else {}
    path = tx.get("path")
    native = live.get("native_session_id")
    if native_session_id is not None and native != native_session_id:
        return None
    if not isinstance(path, str) or not isinstance(native, str):
        return None
    opened = _open_verified(path, roots, native)
    if opened is None:
        return None
    fd, info = opened
    try:
        if (int(tx.get("dev", -1)), int(tx.get("ino", -1))) != (info.st_dev, info.st_ino):
            return None
        base = max(0, int(tx.get("offset", 0)))
        if (cursor is None or cursor.capture_id != capture_id
                or (cursor.path, cursor.dev, cursor.ino) != (path, info.st_dev, info.st_ino)):
            cursor = Cursor(capture_id, path, info.st_dev, info.st_ino, base, [])
        cursor.offset = max(cursor.offset, base)
        os.lseek(fd, cursor.offset, os.SEEK_SET)
        data = os.read(fd, READ_MAX)
    except (OSError, TypeError, ValueError):
        return None
    finally:
        os.close(fd)
    end = data.rfind(b"\n")
    if end < 0:
        return cursor
    complete = data[:end + 1]
    start = cursor.offset
    cursor.offset += len(complete)
    seen = {p.key for p in cursor.previews}
    offset = start
    for raw in complete.splitlines(keepends=True):
        here = offset
        offset += len(raw)
        if b'assistant' not in raw:
            continue
        try:
            record = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        record_session = record.get("sessionId") or record.get("session_id")
        if record_session != native:
            continue
        raw_key = record.get("uuid")
        base_key = str(raw_key) if isinstance(raw_key, str) and KEY.fullmatch(raw_key) else "o%d" % here
        for block_index, text_value in _text_blocks(record, str(live.get("agent") or "")):
            key = "%s:b%d" % (base_key, block_index)
            if key in seen:
                continue
            shown = clip(text_value)
            cursor.previews.append(Preview(key, record.get("timestamp"), shown,
                                           hashlib.sha256(shown.encode()).hexdigest()))
            seen.add(key)
    if len(cursor.previews) > PREVIEW_MAX:
        cursor.previews = cursor.previews[-PREVIEW_MAX:]
        cursor.dropped = True
    cursor.read_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return cursor
