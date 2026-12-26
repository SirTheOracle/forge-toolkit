"""cc-thread-from-session-transcript G2 reader boundary: the real hook writes, the real `bin/forge gc`
sweeps at --days 0, and the Command Center reader still shows the same thread, open preview and
session-fallback reply. Base controls run the 046d53b binary and must lose them.

Every subprocess runs under FORGE_TEST_SANDBOX=tmp_path with a scratch HOME and empty discovery
seams, so no gc here can reach a real root.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict
from pathlib import Path

from forge_web import orchestrator
from forge_web.discovery import LiveSession
from forge_web.feed import current_session_reply

REPO = Path(__file__).resolve().parents[3]
FORGE = REPO / "bin" / "forge"
HOOK = REPO / "bin" / "forge-cc-hook"
BASE_SHA = "046d53b"
N1 = "orch é 1"
SID, CREATED = "$7", "1700000000"
OLD = 1577836800  # 2020-01-01T00:00:00Z


def _env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    empty = tmp_path / "empty"
    empty.write_text("")
    return {**os.environ, "FORGE_TEST_SANDBOX": str(tmp_path), "HOME": str(home),
            "FORGE_REGISTRY_FILE": str(empty), "FORGE_WATCH_ROOTS_FILE": str(empty),
            "FORGE_TMUX_LIST": str(empty), "FORGE_WATCH_CACHE_DIR": str(tmp_path / "wc"),
            "FORGE_WATCH_TRIGGER": "0"}


def _base_forge(tmp_path: Path) -> Path:
    base = tmp_path / "base"
    (base / "bin").mkdir(parents=True, exist_ok=True)
    target = base / "bin" / "forge"
    if not target.exists():
        blob = subprocess.run(["git", "-C", str(REPO), "show", "%s:bin/forge" % BASE_SHA],
                              capture_output=True, check=False)
        assert blob.returncode == 0, "base object %s:bin/forge missing" % BASE_SHA
        target.write_bytes(blob.stdout)
        target.chmod(0o755)
        (base / "lib").symlink_to(REPO / "lib")
    return target


def _hook(env: dict[str, str], root: Path, event: str, payload: dict) -> None:
    meta = "0\t%s\t%s\t5\t%s\t%s" % (N1, root, SID, CREATED)
    result = subprocess.run([str(HOOK), event], input=json.dumps(payload), text=True,
                            capture_output=True, env={**env, "FORGE_CC_PANE_META": meta}, timeout=10)
    assert result.returncode == 0, result.stderr


def _gc(env: dict[str, str], forge: Path, root: Path) -> None:
    result = subprocess.run([str(forge), "gc", "--root", str(root), "--days", "0"],
                            capture_output=True, text=True, env=env, timeout=60)
    assert result.returncode == 0, result.stderr


def _backdate(root: Path) -> None:
    for path in (root / ".dev").rglob("*"):
        if path.is_file():
            os.utime(path, (OLD, OLD))


def _open_turn_root(tmp_path: Path, name: str, env: dict[str, str]) -> Path:
    root = tmp_path / name
    (root / ".dev" / "attention").mkdir(parents=True)
    root = root.resolve()
    _hook(env, root, "userpromptsubmit", {"prompt": "hello", "session_id": "native", "turn_id": "turn"})
    _hook(env, root, "pretooluse", {"session_id": "native", "tool_name": "Bash", "tool_use_id": "u1",
                                    "tool_input": {"command": "ls"}})
    return root


def _view(root: Path, refreshes: int = 1):
    index = orchestrator.ConversationIndex(session=LiveSession(N1, str(root), SID, CREATED, True))
    for _ in range(refreshes):
        pub = index.refresh()
    return pub, (pub.live is not None, (pub.open_turn or {}).get("capture_id"),
                 [asdict(item) for item in pub.items])


def test_real_hook_then_real_gc_keeps_thread_preview_and_session_reply(tmp_path):
    env = _env(tmp_path)
    root = _open_turn_root(tmp_path, "proj", env)
    _pub, before = _view(root, refreshes=3)
    assert before[0] is True and before[1]

    _backdate(root)
    aged = root / ".dev" / "attention" / "prompt.other.json"
    aged.write_text("{}")
    os.utime(aged, (OLD, OLD))
    _gc(env, FORGE, root)
    assert not aged.exists()  # the sweep ran
    _pub, after = _view(root)
    assert after == before

    _hook(env, root, "stop", {"session_id": "native", "turn_id": "turn", "last_assistant_message": "reply body B"})
    card = current_session_reply(str(root), N1, int(CREATED))
    assert card is not None and "reply body B" in card.text
    _backdate(root)
    _gc(env, FORGE, root)
    card = current_session_reply(str(root), N1, int(CREATED))
    assert card is not None and "reply body B" in card.text

    # base control: the 046d53b binary sweeps the same records away
    base_root = _open_turn_root(tmp_path, "proj-base", env)
    _backdate(base_root)
    _gc(env, _base_forge(tmp_path), base_root)
    base_pub, _ = _view(base_root)
    assert base_pub.live is None or base_pub.open_turn is None


def _preview_root(tmp_path: Path, name: str):
    root = tmp_path / name
    turns = root / ".dev/attention/turns"
    turns.mkdir(parents=True)
    root = root.resolve()
    transcript_root = tmp_path / ("transcripts-" + name)
    transcript_root.mkdir()
    transcript = transcript_root / "native.jsonl"
    transcript.write_text("")
    session = LiveSession("forge-test", str(root), "$1", "1700000000", True)
    key = orchestrator.inc_key(str(root), session.name, session.session_id, session.created)
    cid = "t20261207T000000000000Z-deadbeef"
    base = {"root": str(root), "session": session.name, "session_id": "$1", "session_created": "1700000000"}
    current = {**base, "schema": "cc-orchestrator-current/1", "kind": "orchestrator-current",
               "capture_id": cid, "state": "working", "recent": [], "updated_at": "2026-12-07T00:00:00Z"}
    turn = {**base, "schema": "cc-orchestrator-turn/1", "kind": "orchestrator-turn", "capture_id": cid,
            "pane_index": 0, "origin": "terminal", "state": "working",
            "started_at": "2026-12-07T00:00:00Z", "dispatch_ids": [], "interim": []}
    info = transcript.stat()
    live = {**base, "schema": "cc-orchestrator-live/1", "kind": "orchestrator-live", "agent": "claude",
            "native_session_id": "native", "updated_at": "2026-12-07T00:00:01Z",
            "turn": {"capture_id": cid, "origin": "terminal", "started_at": "2026-12-07T00:00:00Z",
                     "state": "working"},
            "last_event": {"name": "pretooluse", "at": "2026-12-07T00:00:01Z"}, "tools_open": [],
            "inflight": [],
            "tx": {"path": str(transcript), "dev": info.st_dev, "ino": info.st_ino, "offset": 0, "state": "ok"}}
    (turns / ("current.%s.json" % key)).write_text(json.dumps(current))
    (turns / ("turn.%s.json" % cid)).write_text(json.dumps(turn))
    (turns / ("live.%s.json" % key)).write_text(json.dumps(live))
    record = {"type": "assistant", "sessionId": "native", "uuid": "stable",
              "timestamp": "2026-12-07T00:00:02Z",
              "message": {"role": "assistant", "content": [{"type": "text", "text": "hello"}]}}
    transcript.write_text(json.dumps(record) + "\n")
    return root, session, transcript_root, "t:%s:m:stable:b0" % cid


def _preview_ids(index) -> list[str]:
    return [item.message_id for item in index.refresh().items if ":m:" in item.message_id]


def test_open_preview_item_survives_gc_and_a_restart(tmp_path):
    env = _env(tmp_path)
    root, session, transcript_root, item_id = _preview_root(tmp_path, "proj")
    index = orchestrator.ConversationIndex(session=session, transcript_roots=(transcript_root,))
    assert _preview_ids(index) == [item_id]
    _backdate(root)
    _gc(env, FORGE, root)
    assert _preview_ids(index) == [item_id]
    fresh = orchestrator.ConversationIndex(session=session, transcript_roots=(transcript_root,))
    assert _preview_ids(fresh) == [item_id]

    # base control
    base_root, base_session, base_tx, base_id = _preview_root(tmp_path, "proj-base")
    _backdate(base_root)
    _gc(env, _base_forge(tmp_path), base_root)
    base_index = orchestrator.ConversationIndex(session=base_session, transcript_roots=(base_tx,))
    assert base_id not in _preview_ids(base_index)
