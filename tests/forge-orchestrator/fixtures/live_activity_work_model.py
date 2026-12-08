"""Probe-only COST MODEL of the per-event work final-plan.md G1 and G2 add to bin/forge-cc-hook.

hook_capture.py (probe mode) calls run() in-process on every PreToolUse and times it. It is not
the implementation and is never installed: it does the same kind and amount of work the plan
specifies, so G0 measurement M3 can price that work before any of it is built.

Per call, under an exclusive flock with the plan's 0.5 s wait (G1.6):
- read live.json, append the tool to tools_open (G1.8 pretooluse writer);
- read the transcript from the stored offset to the last complete line, at most 8 MiB or 150 ms
  (G2.1-2.2), prefilter on "assistant" before json.loads (G2.3), keep main-chain text blocks of
  the payload's session (G2.4), redact then clip to 64 KiB and write one private payload file
  per block (G2.5);
- write live.json atomically, mode 0600 (G1.7).

Every path it writes is under the state directory it is given (the probe's scratch root).
"""
import fcntl
import json
import os
import re
import stat
import time
from pathlib import Path

MAX_BYTES = 8 << 20
BUDGET_S = 0.150
LOCK_WAIT_S = 0.5
CLIP = 64 << 10
# Copied from bin/forge-cc-hook (SECRETS, KV): the redaction cost is part of the modelled work.
SECRETS = re.compile(
    r"(?<![A-Za-z0-9_-])"
    r"(sk-[A-Za-z0-9_\-]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9-]{8,}|AIza[0-9A-Za-z_\-]{20,})")
KV = re.compile(r"(?i)\b(api[_-]?key|token|secret|password)(\s*[=:]\s*)\S+")


def redact(text):
    return KV.sub(r"\1\2«redacted»", SECRETS.sub("«redacted»", text or ""))


def write_private(path, data):
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
    os.replace(tmp, path)


def lock(stream):
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)


def text_blocks(line, session_id):
    if b'"assistant"' not in line:
        return []
    try:
        record = json.loads(line)
    except ValueError:
        return []
    if (not isinstance(record, dict) or record.get("type") != "assistant"
            or record.get("isSidechain") or record.get("parent_tool_use_id")
            or (session_id and record.get("sessionId") not in (None, session_id))):
        return []
    content = (record.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [block["text"] for block in content
            if isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str) and block["text"].strip()]


def ingest(live, payload, state, started):
    path = payload.get("transcript_path")
    if not isinstance(path, str) or not path:
        return 0, 0
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return 0, 0
        tx = live.get("tx") or {}
        if tx.get("dev") != st.st_dev or tx.get("ino") != st.st_ino:
            tx = {"dev": st.st_dev, "ino": st.st_ino, "offset": st.st_size}
        offset = min(tx["offset"], st.st_size)
        os.lseek(fd, offset, os.SEEK_SET)
        data = os.read(fd, min(MAX_BYTES, st.st_size - offset)) if st.st_size > offset else b""
    finally:
        os.close(fd)
    consumed = 0
    segments = 0
    payloads = state / "payloads"
    payloads.mkdir(exist_ok=True)
    while consumed < len(data) and time.monotonic() - started < BUDGET_S:
        end = data.find(b"\n", consumed)
        if end < 0:
            break
        for text in text_blocks(data[consumed:end], payload.get("session_id")):
            body = redact(text).encode("utf-8", "replace")[:CLIP]
            live["segments"] = live.get("segments", 0) + 1
            write_private(payloads / ("turn.m%03d.txt" % (live["segments"] % 1000)), body)
            segments += 1
        consumed = end + 1
    tx["offset"] = offset + consumed
    tx["state"] = "backlog" if offset + consumed < st.st_size else "ok"
    live["tx"] = tx
    return consumed, segments


def run(payload, state_dir):
    started = time.monotonic()
    state = Path(state_dir)
    state.mkdir(parents=True, exist_ok=True)
    with (state / "live.lock").open("a+") as stream:
        if not lock(stream):
            return {"locked": False}
        try:
            live = json.loads((state / "live.json").read_text())
        except (OSError, ValueError):
            live = {"tools_open": [], "tx": None, "segments": 0}
        tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        summary = redact(str(tool_input.get("command") or tool_input.get("description")
                             or tool_input.get("file_path") or "")).replace("\n", " ")[:120]
        live["tools_open"] = (live.get("tools_open") or [])[-15:] + [
            {"id": payload.get("tool_use_id"), "tool": payload.get("tool_name"), "summary": summary,
             "started_at": time.time()}]
        consumed, segments = ingest(live, payload, state, started)
        write_private(state / "live.json", json.dumps(live, sort_keys=True).encode())
    return {"locked": True, "bytes": consumed, "segments": segments}
