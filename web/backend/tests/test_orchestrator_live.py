from __future__ import annotations

import ast
import datetime
import json
import time
from pathlib import Path

from forge_web import orchestrator
from forge_web.models import OrchestratorActivity, OrchestratorSummary, SessionCard, TranscriptMessage


def test_frozen_g0_constants():
    assert orchestrator.TOOL_OPEN_MAX_S == 900
    assert orchestrator.INFLIGHT_MAX_S == 7200
    assert orchestrator.STAGE_WAIT_MAX_S == 1800
    assert orchestrator.CAP_PANE_CHURN is False
    assert orchestrator.AGENT_EXIT_SHELLS == {"zsh"}
    assert orchestrator.WORK_HARNESS_TAGS == {"agent-message", "task-notification"}


def test_activity_line_is_bounded():
    try:
        OrchestratorActivity(state="working", line="x" * 241)
    except ValueError:
        pass
    else:
        raise AssertionError("activity line accepted more than 240 characters")


def test_persisted_interim_has_interim_kind():
    fields = TranscriptMessage.model_fields
    assert fields["kind"].default == "message"
    assert "interim" in str(fields["kind"].annotation)



def test_evidence_constants_match_committed_probe():
    evidence = json.loads((Path(__file__).parents[3] / "tests/forge-orchestrator/evidence/g0-evidence.json").read_text())
    decisions = evidence["decisions"]
    assert decisions["BUILD_G5"] is True
    assert decisions["CAP_PANE_CHURN"] is False
    assert decisions["STAGE_WAIT_MAX_S"] == orchestrator.STAGE_WAIT_MAX_S
    assert decisions["TOOL_OPEN_MAX_S"] == orchestrator.TOOL_OPEN_MAX_S
    assert decisions["INFLIGHT_MAX_S"] == orchestrator.INFLIGHT_MAX_S


def test_unknown_reason_contract_contains_every_state_table_reason():
    annotation = str(OrchestratorActivity.model_fields["unknown_reason"].annotation)
    for reason in ("pane_gone", "agent_exited", "silent", "unproved", "not_recorded", "unsupported"):
        assert reason in annotation



def _pub(live, *, open_turn=None, preview_dropped=False, preview_as_of=None):
    from types import SimpleNamespace
    return SimpleNamespace(live=live, open_turn=open_turn, preview_dropped=preview_dropped,
                           preview_as_of=preview_as_of)


def _live(now, *, turn=True, tools=(), inflight=(), untracked=None, age=0):
    stamp = datetime.datetime.fromtimestamp(now - age, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    return {"updated_at": stamp, "turn": ({"capture_id": "c", "origin": "terminal",
             "started_at": stamp, "state": "working"} if turn else None),
            "last_event": {"name": "pretooluse", "at": stamp}, "tools_open": list(tools),
            "inflight": list(inflight), "untracked_bg": untracked,
            "caps": {"tool_start": True, "mid_text": True},
            "tx": {"state": "ok", "at": stamp, "dropped": 0}}


def test_state_precedence_and_hook_ceilings():
    now = 2_000_000_000.0
    open_turn = {"capture_id": "c"}
    terminal = orchestrator._describe_live(_pub(_live(now), open_turn=open_turn), None, now=now,
        owed=False, fallback_state="waiting_terminal", fallback_line="Waiting for you in the terminal.",
        pane_known=True, pane_present=False, pane_command="zsh")
    assert terminal.state == "waiting_terminal"
    working = orchestrator._describe_live(_pub(_live(now, age=899, tools=[{"tool":"Bash","summary":"pytest","started_at":"x"}]), open_turn=open_turn), None,
        now=now, owed=False, fallback_state="unknown", fallback_line="unknown", pane_known=False,
        pane_present=True, pane_command=None)
    assert working.state == "working"
    silent = orchestrator._describe_live(_pub(_live(now, age=901, tools=[{"tool":"Bash","summary":"pytest"}]), open_turn=open_turn), None,
        now=now, owed=False, fallback_state="unknown", fallback_line="unknown", pane_known=False,
        pane_present=True, pane_command=None)
    assert (silent.state, silent.unknown_reason) == ("unknown", "silent")


def test_pane_failure_does_not_prove_absence_but_successful_empty_does():
    now = 2_000_000_000.0
    pub = _pub(_live(now), open_turn={"capture_id":"c"})
    unknown_probe = orchestrator._describe_live(pub, None, now=now, owed=False,
        fallback_state="working", fallback_line="Working", pane_known=False, pane_present=False,
        pane_command=None)
    gone = orchestrator._describe_live(pub, None, now=now, owed=False,
        fallback_state="working", fallback_line="Working", pane_known=True, pane_present=False,
        pane_command=None)
    assert unknown_probe.state == "working"
    assert (gone.state, gone.unknown_reason) == ("unknown", "pane_gone")


def test_an_open_agent_tool_call_stays_working_past_the_ordinary_tool_cap():
    # F-028: a foreground Agent/Task call may run far longer than TOOL_OPEN_MAX_S (900s) before
    # its own PostToolUse; it gets its own, longer cap instead of reading "unconfirmed" early.
    now = 2_000_000_000.0
    open_turn = {"capture_id": "c"}
    agent_tool = [{"tool": "Agent", "summary": "review the plan", "started_at": "x"}]
    working = orchestrator._describe_live(
        _pub(_live(now, age=960, tools=agent_tool), open_turn=open_turn), None, now=now, owed=False,
        fallback_state="unknown", fallback_line="unknown", pane_known=False, pane_present=True,
        pane_command=None)
    assert working.state == "working"
    silent = orchestrator._describe_live(
        _pub(_live(now, age=orchestrator.AGENT_TOOL_OPEN_MAX_S + 1, tools=agent_tool), open_turn=open_turn),
        None, now=now, owed=False, fallback_state="unknown", fallback_line="unknown",
        pane_known=False, pane_present=True, pane_command=None)
    assert (silent.state, silent.unknown_reason) == ("unknown", "silent")


def test_behind_conversation_gets_a_note_distinct_from_merely_mid_turn():
    # F-003: "behind" (dropped/backlogged text) used to read identically to a plain open turn.
    now = 2_000_000_000.0
    open_turn = {"capture_id": "c"}
    live = _live(now, tools=[{"tool": "Bash", "summary": "pytest", "started_at": "x"}])
    live["tx"] = {"state": "backlog", "at": live["tx"]["at"], "dropped": 0}
    behind = orchestrator._describe_live(_pub(live, open_turn=open_turn), None, now=now, owed=False,
        fallback_state="unknown", fallback_line="unknown", pane_known=False, pane_present=True,
        pane_command=None)
    current_turn = orchestrator._describe_live(_pub(_live(now, tools=[{"tool": "Bash", "summary": "pytest",
        "started_at": "x"}]), open_turn=open_turn), None, now=now, owed=False, fallback_state="unknown",
        fallback_line="unknown", pane_known=False, pane_present=True, pane_command=None)
    assert behind.conversation == "behind"
    assert behind.conversation_note != current_turn.conversation_note
    assert "not shown yet" in behind.conversation_note.lower()


def test_untracked_background_wording_names_one_background_not_two():
    # F-004: `untracked_bg.kind` already says "background …"; the line must not say it twice,
    # nor keep the "started by a background result" lead-in.
    now = 2_000_000_000.0
    stamp = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    item = orchestrator._describe_live(
        _pub(_live(now, turn=False, untracked={"kind": "background command", "at": stamp})),
        None, now=now, owed=False, fallback_state="idle", fallback_line="Idle · last turn complete.",
        pane_known=False, pane_present=True, pane_command=None)
    assert "background background" not in item.line
    assert "started by a background result" not in item.line
    assert "not tracked" in item.line
    assert item.since == stamp


def test_read_pane_context_is_unchanged_by_read_panes(monkeypatch):
    from types import SimpleNamespace
    from forge_web import panes
    outputs = {
        ("list-panes", "-t", "$1:0", "-F", "#{pane_index}\t#{pane_id}"): "0\t%0\n1\t%1\n2\t%2\n",
        ("capture-pane", "-p", "-t", "%0"): "ctx: 10k (10%)",
        ("capture-pane", "-p", "-t", "%1"): "ctx: 20k (20%)",
        ("capture-pane", "-p", "-t", "%2"): "Context 70% left",
    }
    monkeypatch.setattr(panes, "_tmux", lambda _cfg, *args: outputs.get(args))
    monkeypatch.setattr(panes, "read_roster", lambda _cfg, _session_id: (
        "claude-opus", "claude-sonnet", "codex-a", "codex-b"))
    cfg = SimpleNamespace()
    contexts, screen = panes.read_panes(cfg, "$1")
    assert panes.read_pane_context(cfg, "$1") == contexts
    assert [(item.pane, item.used_pct) for item in contexts] == [(0, 10), (1, 20), (2, 30)]
    assert screen is not None and screen.pane_id == "%0"


def test_untracked_background_is_idle_with_stated_limit():
    now = 2_000_000_000.0
    stamp = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    item = orchestrator._describe_live(_pub(_live(now, turn=False, untracked={"kind":"command","at":stamp})),
        None, now=now, owed=False, fallback_state="idle", fallback_line="Idle · last turn complete.",
        pane_known=False, pane_present=True, pane_command=None)
    assert item.state == "idle" and "not tracked" in item.line


def test_preview_eviction_marks_conversation_behind():
    now = 2_000_000_000.0
    item = orchestrator._describe_live(_pub(_live(now), open_turn={"capture_id":"c"}, preview_dropped=True),
        None, now=now, owed=False, fallback_state="working", fallback_line="Working",
        pane_known=False, pane_present=True, pane_command=None)
    assert item.conversation == "behind"



def test_tail_refuses_paths_outside_configured_roots(tmp_path):
    from forge_web import transcript_tail
    path = tmp_path / "outside.jsonl"; path.write_text("{}\n")
    stat = path.stat()
    live = {"tx":{"path":str(path),"dev":stat.st_dev,"ino":stat.st_ino,"offset":0},
            "agent":"claude","native_session_id":"s"}
    assert transcript_tail.read(None, live, (tmp_path / "allowed",), capture_id="c") is None


def test_restart_rereads_unpersisted_preview_with_same_id(tmp_path):
    from forge_web import transcript_tail
    root = tmp_path / "allowed"; root.mkdir(); path = root / "s.jsonl"
    record = {"type":"assistant","uuid":"stable","sessionId":"s","message":{"role":"assistant","content":[{"type":"text","text":"hello"}]}}
    path.write_text(json.dumps(record) + "\n")
    stat = path.stat(); live = {"tx":{"path":str(path),"dev":stat.st_dev,"ino":stat.st_ino,"offset":0},
        "agent":"claude","native_session_id":"s"}
    first = transcript_tail.read(None, live, (root,), capture_id="c")
    again = transcript_tail.read(None, live, (root,), capture_id="c")
    assert [p.key for p in first.previews] == [p.key for p in again.previews] == ["stable:b0"]


def test_preview_changes_revision_and_persisted_replacement_is_one_row():
    from forge_web.discovery import LiveSession
    from forge_web.transcript_tail import Cursor, Preview
    import tempfile
    with tempfile.TemporaryDirectory() as root:
        session = LiveSession("forge-test", root, "$1", "1700000000", True)
        index = orchestrator.ConversationIndex(session=session, transcript_roots=(Path(root),))
        index.preview_cursor = Cursor("c", "/unused", 1, 2, 0,
            [Preview("stable", "2026-12-07T00:00:01Z", "hello", "abc")],
            read_at="2026-12-07T00:00:02Z")
        live = {"turn":{"capture_id":"c","origin":"terminal","started_at":"2026-12-07T00:00:00Z"},
                "tx":{"state":"ok","at":"2026-12-07T00:00:02Z"}}
        current = {"state":"working","capture_id":"c"}
        first = index._build(current, None, None, None, live)
        assert [item.message_id for item in first.items] == ["t:c:m:stable"]
        index.turns["turn.c.json"] = {"capture_id":"c","origin":"terminal","state":"working",
            "started_at":"2026-12-07T00:00:00Z", "dispatch_ids":[],
            "interim":[{"n":1,"key":"stable","at":"2026-12-07T00:00:01Z","bytes":5,"state":"full"}]}
        second = index._build(current, None, None, None, live)
        assert [item.message_id for item in second.items if item.message_id == "t:c:m:stable"] == ["t:c:m:stable"]
        assert first.revision != second.revision
        assert index.preview_cursor.previews == []


def test_real_tail_append_refreshes_revision_then_persisted_row_replaces_preview(tmp_path):
    from forge_web.discovery import LiveSession
    root = tmp_path / "project"; turns = root / ".dev/attention/turns"; turns.mkdir(parents=True)
    payloads = root / ".dev/attention/payloads"
    transcript_root = tmp_path / "transcripts"; transcript_root.mkdir()
    transcript = transcript_root / "native.jsonl"; transcript.write_text("")
    session = LiveSession("forge-test", str(root), "$1", "1700000000", True)
    key = orchestrator.inc_key(str(root.resolve()), session.name, session.session_id, session.created)
    cid = "t20261207T000000000000Z-deadbeef"
    base = {"root":str(root.resolve()), "session":session.name, "session_id":"$1",
            "session_created":"1700000000"}
    current = {**base, "schema":"cc-orchestrator-current/1", "kind":"orchestrator-current",
               "capture_id":cid, "state":"working", "recent":[], "updated_at":"2026-12-07T00:00:00Z"}
    turn = {**base, "schema":"cc-orchestrator-turn/1", "kind":"orchestrator-turn",
            "capture_id":cid, "pane_index":0, "origin":"terminal", "state":"working",
            "started_at":"2026-12-07T00:00:00Z", "dispatch_ids":[], "interim":[]}
    info = transcript.stat()
    live = {**base, "schema":"cc-orchestrator-live/1", "kind":"orchestrator-live",
            "agent":"claude", "native_session_id":"native", "updated_at":"2026-12-07T00:00:01Z",
            "turn":{"capture_id":cid,"origin":"terminal","started_at":"2026-12-07T00:00:00Z","state":"working"},
            "last_event":{"name":"pretooluse","at":"2026-12-07T00:00:01Z"}, "tools_open":[], "inflight":[],
            "tx":{"path":str(transcript),"dev":info.st_dev,"ino":info.st_ino,"offset":0,"state":"ok"}}
    (turns / ("current.%s.json" % key)).write_text(json.dumps(current))
    (turns / ("turn.%s.json" % cid)).write_text(json.dumps(turn))
    (turns / ("live.%s.json" % key)).write_text(json.dumps(live))
    index = orchestrator.ConversationIndex(session=session, transcript_roots=(transcript_root,))
    before = index.refresh().revision
    record = {"type":"assistant","sessionId":"native","uuid":"stable",
              "timestamp":"2026-12-07T00:00:02Z","message":{"role":"assistant","content":[{"type":"text","text":"hello"}]}}
    transcript.write_text(json.dumps(record) + "\n")
    preview = index.refresh()
    assert [item.message_id for item in preview.items if ":m:" in item.message_id] == ["t:%s:m:stable:b0" % cid]
    assert preview.revision != before and not payloads.exists() and turn["interim"] == []
    payloads.mkdir(); (payloads / ("turn.%s.m001.txt" % cid)).write_text("hello")
    turn["interim"] = [{"n":1,"key":"stable:b0","at":"2026-12-07T00:00:02Z","bytes":5,"state":"full"}]
    (turns / ("turn.%s.json" % cid)).write_text(json.dumps(turn))
    persisted = index.refresh()
    assert [item.message_id for item in persisted.items if ":m:" in item.message_id] == ["t:%s:m:stable:b0" % cid]
    assert persisted.revision != preview.revision



def test_tail_rejects_another_native_session_and_missing_or_child_records(tmp_path):
    from forge_web import transcript_tail
    root = tmp_path / "allowed"; root.mkdir(); path = root / "s.jsonl"
    records = [
        {"type":"assistant", "sessionId":"other", "uuid":"wrong", "message":{"role":"assistant","content":[{"type":"text","text":"wrong"}]}},
        {"type":"assistant", "uuid":"missing", "message":{"role":"assistant","content":[{"type":"text","text":"missing"}]}},
        {"type":"assistant", "sessionId":"s", "uuid":"side", "isSidechain":True, "message":{"role":"assistant","content":[{"type":"text","text":"side"}]}},
        {"type":"assistant", "sessionId":"s", "uuid":"child", "agent_id":"a", "message":{"role":"assistant","content":[{"type":"text","text":"child"}]}},
        {"type":"assistant", "sessionId":"s", "uuid":"ok", "message":{"role":"assistant","content":[{"type":"text","text":"one"},{"type":"text","text":"two"}]}}]
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    info = path.stat(); live = {"tx":{"path":str(path),"dev":info.st_dev,"ino":info.st_ino,"offset":0},
        "agent":"claude", "native_session_id":"s"}
    cursor = transcript_tail.read(None, live, (root,), capture_id="c")
    assert [p.key for p in cursor.previews] == ["ok:b0", "ok:b1"]


def test_live_record_requires_exact_identity():
    now = 2_000_000_000.0
    waiting = orchestrator._describe_live(_pub(_live(now), open_turn={"capture_id":"c"}), None,
        now=now, owed=False, fallback_state="waiting_owner", fallback_line="Needs you",
        pane_known=True, pane_present=False, pane_command="zsh")
    assert waiting.state == "waiting_owner"




def test_state_table_harness_codex_returned_and_expired_paths():
    from types import SimpleNamespace
    now = 2_000_000_000.0
    live = _live(now); live["turn"]["origin"] = "harness"; live["turn"]["harness_tag"] = None
    live["last_event"]["name"] = "userpromptsubmit"
    untagged = orchestrator._describe_live(_pub(live, open_turn={"capture_id":"c"}), None, now=now,
        owed=False, fallback_state="idle", fallback_line="Idle", pane_known=False, pane_present=True, pane_command=None)
    assert untagged.state == "idle"
    codex = _live(now); codex["caps"] = {"tool_start":False, "mid_text":False}; codex["last_tool"] = {
        "tool":"Bash", "summary":"pytest", "ended_at":codex["updated_at"]}
    codex_item = orchestrator._describe_live(_pub(codex, open_turn={"capture_id":"c"}), None, now=now,
        owed=False, fallback_state="idle", fallback_line="Idle", pane_known=False, pane_present=True, pane_command=None)
    # F-008: this text must not repeat the StageLine's own "Working" state label.
    assert codex_item.line.startswith("Last ran a command") and "unsupported" in codex_item.line
    returned = SimpleNamespace(phase="returned", worker="w", stage="implementation", started_at=codex["updated_at"], source_at=codex["updated_at"], text="returned")
    idle_live = _live(now, turn=False)
    returned_item = orchestrator._describe_live(_pub(idle_live), returned, now=now, owed=False,
        fallback_state="idle", fallback_line="Idle", pane_known=False, pane_present=True, pane_command=None)
    assert "returned, not yet picked up" in returned_item.line
    idle_live["inflight_expired"] = 1
    expired = orchestrator._describe_live(_pub(idle_live), None, now=now, owed=False,
        fallback_state="idle", fallback_line="Idle", pane_known=False, pane_present=True, pane_command=None)
    assert (expired.state, expired.unknown_reason) == ("unknown", "silent")


# ── behavioural cases over real records (p2r2): every test below drives ConversationIndex,
# project_view, the Collector or the real hook, never a constant or source text ────────────

import os
import subprocess

import pytest

from conftest import write_json
from forge_web.collector import Collector
from forge_web.discovery import Inventory
from forge_web.models import StageFacts
from test_orchestrator import (  # noqa: F401  (root is a fixture)
    CREATED, SID, at, ask, build, cid, collector, current, event, iso, pending, perm, root,
    sess, turn,
)

HOOK = Path(__file__).resolve().parents[3] / "bin" / "forge-cc-hook"


def live_record(root, c, *, started=0.0, last=0.0, last_event="pretooluse", origin="terminal",
                tag=None, open_turn=True, tools=(), inflight=(), tx=None, native="native", **extra):
    rec = {"schema": "cc-orchestrator-live/1", "kind": "orchestrator-live", "root": str(root),
           "session": "forge-a", "session_id": SID, "session_created": str(CREATED),
           "tmux_pane": "%1", "agent": "claude", "native_session_id": native, "seq": 1,
           "updated_at": iso(last),
           "caps": {"tool_start": True, "subagents": True,
                    "bg_commands": {"requested": True, "auto": False},
                    "child_events": False, "mid_text": True},
           "turn": {"capture_id": c, "origin": origin, "harness_tag": tag, "started_at": iso(started),
                    "state": "working" if open_turn else "complete"},
           "last_event": {"name": last_event, "at": iso(last)}, "tools_open": list(tools),
           "last_tool": None, "inflight": list(inflight), "inflight_dropped": 0,
           "untracked_bg": None, "tx": tx, "inflight_expired": 0}
    rec.update(extra)
    key = orchestrator.inc_key(str(root), "forge-a", SID, str(CREATED))
    write_json(root / ".dev/attention/turns" / ("live.%s.json" % key), rec)
    return rec


def lview(pub, now, *, facts=None, feed=(), asks=(), rows=(), board_fresh=True,
          pane_known=False, pane_present=True, pane_command=None):
    return orchestrator.project_view(pub, asks=list(asks), rows=list(rows),
                                     facts=facts or StageFacts(), feed=list(feed),
                                     board_fresh=board_fresh, pane_known=pane_known,
                                     pane_present=pane_present, pane_command=pane_command, now=now)


def tool(name="Bash", summary="pytest", started=0.0):
    return {"id": "u-%s" % started, "tool": name, "summary": summary, "started_at": iso(started)}


# -- acceptance: a system-started (notification) turn is Working: the owner's original report --


def _hook(root, home, event, payload):
    env = {**os.environ, "FORGE_CC_PANE_META": "0\tforge-a\t%s\t5\t%s\t%s" % (root, SID, CREATED),
           "FORGE_ROLE": "orchestrator", "FORGE_WATCH_TRIGGER": "0", "TMUX_PANE": "%1",
           "HOME": str(home)}
    done = subprocess.run([str(HOOK), event], input=json.dumps(payload), text=True,
                          capture_output=True, env=env, timeout=30)
    assert (done.returncode, done.stdout) == (0, "")


@pytest.mark.parametrize("prompt,expected", [
    ("<task-notification>\n<task-id>bg-1</task-id>\n<status>completed</status>", "working"),
    ("<agent-message>worker reply</agent-message>", "working"),
    ("<system-reminder>context only</system-reminder>", "idle"),   # untagged harness input
])
def test_a_notification_started_turn_is_working(root, tmp_path, prompt, expected):
    # The real hook records the system-started turn; the real index and projection read it.
    turn(root, 1, owner="earlier", assistant="earlier reply")
    _hook(root, tmp_path, "userpromptsubmit", {"prompt": prompt, "session_id": "native"})
    index = orchestrator.ConversationIndex(session=sess(root))
    pub = None
    for _ in range(3):
        pub = index.refresh()
    assert pub.open_turn is not None and pub.open_turn.get("origin") == "harness"
    summary = lview(pub, time.time()).summary
    assert summary.state == expected
    assert summary.live.state == expected


@pytest.mark.parametrize("prompt", [
    "<task-notification>\n<task-id>bg-mid</task-id>\n<status>completed</status>\n<summary>done</summary>\n</task-notification>",
    "<agent-message>child says hi</agent-message>",
    "<system-reminder>note</system-reminder>",
    "<local-command-stdout>ok</local-command-stdout>",
])
@pytest.mark.parametrize("with_tool", [True, False])
def test_midturn_harness_input_does_not_blank_the_running_turn(root, tmp_path, prompt, with_tool):
    # F-031 (retry pass): a task-notification/agent-message/system-reminder/local-command queued
    # while the owner turn is RUNNING is absorbed into it by the provider (turn_prompt returns no
    # capture id); the live record's turn and tools_open must survive, with or without a tool
    # already open when it arrives. Real hook, real projection; provider stays "unknown".
    _hook(root, tmp_path, "userpromptsubmit", {"prompt": "build and test", "session_id": "native"})
    if with_tool:
        _hook(root, tmp_path, "pretooluse", {"session_id": "native", "tool_name": "Bash",
                                             "tool_use_id": "m1", "tool_input": {"command": "make all"}})
    _hook(root, tmp_path, "userpromptsubmit", {"prompt": prompt, "session_id": "native"})
    index = orchestrator.ConversationIndex(session=sess(root))
    pub = None
    for _ in range(3):
        pub = index.refresh()
    assert pub.open_turn is not None and pub.open_turn.get("origin") == "terminal"
    summary = lview(pub, time.time()).summary
    assert summary.state == "working"
    if with_tool:
        assert "make all" in summary.live.line
    else:
        assert summary.live.line == "Thinking or writing"


# -- acceptance: stopped with a worker stage pending → waiting on that worker and stage -------


def test_a_proved_running_stage_after_stop_is_waiting_work(root):
    c = turn(root, 1, owner="run the pipeline", assistant="dispatched", started=0, completed=10)
    current(root, c, state="complete")
    live_record(root, c, open_turn=False, last_event="stop", last=10)
    _, pub = build(root)
    s = lview(pub, at(100), facts=pending(), feed=[event("DISPATCH", 50)]).summary
    assert (s.state, s.live.kind) == ("waiting_work", "worker_stage")
    assert s.live.line == "Waiting on codex-a for coding"
    assert s.fresh is True


def test_an_unproved_pending_stage_is_unknown_and_named(root):
    c = turn(root, 1, owner="run the pipeline", assistant="dispatched", started=0, completed=10)
    current(root, c, state="complete")
    live_record(root, c, open_turn=False, last_event="stop", last=10)
    _, pub = build(root)
    s = lview(pub, at(100), facts=pending(), feed=[]).summary
    assert (s.state, s.live.unknown_reason) == ("unknown", "unproved")
    assert s.live.line.startswith("coding is pending")


def test_a_stage_wait_past_the_ceiling_keeps_naming_the_worker_and_stage(root):
    # F-002: past STAGE_WAIT_MAX_S the line used to drop the worker/stage name and contradict
    # itself ("is running ... not confirmed running"). It must keep naming them, marked unconfirmed.
    c = turn(root, 1, owner="run", assistant="dispatched", started=0, completed=10)
    current(root, c, state="complete")
    live_record(root, c, open_turn=False, last_event="stop", last=10)
    _, pub = build(root)
    late = at(0) + orchestrator.STAGE_WAIT_MAX_S + 1
    s = lview(pub, late, facts=pending(), feed=[event("DISPATCH", 50)]).summary
    assert s.state == "waiting_work"
    assert "not recently confirmed" in s.live.line
    assert "is running" not in s.live.line and "not confirmed running" not in s.live.line


def test_an_open_bridge_wait_past_the_ceiling_keeps_naming_the_worker_and_stage(root):
    # F-002 remainder (retry pass): the fix above only covered the STOPPED case. An open turn
    # with a `forge-bridge wait` tool call running past STAGE_WAIT_MAX_S fell through to the
    # generic "Current activity is no longer confirmed." instead of naming worker and stage.
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, last=0,
                tools=[tool(summary="forge-bridge wait alpha implementation", started=0)])
    _, pub = build(root)
    late = at(0) + orchestrator.STAGE_WAIT_MAX_S + 60
    s = lview(pub, late, facts=pending(slug="alpha", stage="implementation"),
             feed=[event("DISPATCH", 50, slug="alpha", stage="implementation", worker="claude-opus")]).summary
    assert s.state == "unknown"
    assert "not recently confirmed" in s.live.line
    assert "claude-opus" in s.live.line and "implementation" in s.live.line


# -- acceptance: the agent left its pane → unknown, never Working ------------------------------


def test_a_shell_in_the_pane_is_agent_exited(root):
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, last=5, tools=[tool(started=5)])
    _, pub = build(root)
    working = lview(pub, at(10), pane_known=True, pane_present=True, pane_command="claude").summary
    assert working.state == "working"
    exited = lview(pub, at(10), pane_known=True, pane_present=True, pane_command="zsh").summary
    assert (exited.state, exited.live.unknown_reason) == ("unknown", "agent_exited")
    gone = lview(pub, at(10), pane_known=True, pane_present=False).summary
    assert (gone.state, gone.live.unknown_reason) == ("unknown", "pane_gone")
    unprobed = lview(pub, at(10), pane_known=False, pane_present=False).summary
    assert unprobed.state == "working"          # a failed listing decides nothing


def test_agent_exited_after_the_turn_is_unknown_not_idle(root):
    c = turn(root, 1, owner="go", assistant="done", started=0, completed=5)
    current(root, c, state="complete")
    live_record(root, c, open_turn=False, last_event="stop", last=5)
    _, pub = build(root)
    assert lview(pub, at(10)).summary.state == "idle"
    s = lview(pub, at(10), pane_known=True, pane_command="zsh").summary
    assert (s.state, s.live.unknown_reason) == ("unknown", "agent_exited")


# -- acceptance: Idle on the first refresh after all work ends (real hook records) --------------


def test_idle_on_the_first_refresh_after_all_work_ends(root, tmp_path):
    _hook(root, tmp_path, "userpromptsubmit", {"prompt": "do it", "session_id": "native"})
    tdir = root / ".dev/attention/turns"
    turn_path = next(tdir.glob("turn.*.json"))
    rec = json.loads(turn_path.read_text())
    # F-030: the real hook writes "unknown" on every unregistered deployment — keep it, never
    # strip it, so this fixture stays the shape every real session produces.
    assert rec["provider"] == "unknown"
    _hook(root, tmp_path, "subagentstart", {"session_id": "native", "agent_id": "a1",
                                             "agent_type": "Explore"})
    _hook(root, tmp_path, "stop", {"session_id": "native", "last_assistant_message": "started it"})
    index = orchestrator.ConversationIndex(session=sess(root))
    for _ in range(3):
        pub = index.refresh()
    waiting = lview(pub, time.time()).summary
    assert (waiting.state, waiting.live.kind) == ("waiting_work", "agent")
    _hook(root, tmp_path, "subagentstop", {"session_id": "native", "agent_id": "a1"})
    stopped_at = time.time()
    pub = index.refresh()                       # the very next refresh, no settle window
    idle = lview(pub, stopped_at + 1).summary
    assert idle.state == "idle"
    assert idle.live.in_flight_count == 0


def test_idle_after_work_ends_with_an_absent_provider_field(root, tmp_path):
    # F-030: the projection must not depend on `provider` being present at all — an absent
    # field (no host registry, not even "unknown") still reaches the same idle outcome.
    _hook(root, tmp_path, "userpromptsubmit", {"prompt": "do it", "session_id": "native"})
    turn_path = next((root / ".dev/attention/turns").glob("turn.*.json"))
    rec = json.loads(turn_path.read_text())
    rec.pop("provider", None)
    rec.pop("provider_observation", None)
    turn_path.write_text(json.dumps(rec))
    _hook(root, tmp_path, "stop", {"session_id": "native", "last_assistant_message": "done"})
    index = orchestrator.ConversationIndex(session=sess(root))
    for _ in range(3):
        pub = index.refresh()
    assert lview(pub, time.time() + 1).summary.state == "idle"


def test_idle_after_work_ends_with_a_matching_verified_provider(root, tmp_path):
    # F-030: a verified, matching provider (the host actually proved this pane) must reach
    # the same idle outcome as the real "unknown" default.
    _hook(root, tmp_path, "userpromptsubmit", {"prompt": "do it", "session_id": "native"})
    turn_path = next((root / ".dev/attention/turns").glob("turn.*.json"))
    rec = json.loads(turn_path.read_text())
    rec["provider"], rec["provider_observation"] = "claude", "verified"
    turn_path.write_text(json.dumps(rec))
    _hook(root, tmp_path, "stop", {"session_id": "native", "last_assistant_message": "done"})
    index = orchestrator.ConversationIndex(session=sess(root))
    for _ in range(3):
        pub = index.refresh()
    assert lview(pub, time.time() + 1).summary.state == "idle"


# -- acceptance: a 15-minute turn with continuous tool activity stays Working (injected clock) --


def test_fifteen_minutes_of_tool_events_stays_working(root):
    c = turn(root, 1, state="working", owner="long job", started=0)
    current(root, c)
    index = orchestrator.ConversationIndex(session=sess(root))
    seen = []
    for minute in range(0, 16):
        t = minute * 60.0
        live_record(root, c, started=0, last=t, tools=[tool("Bash", "pytest -x", started=t)])
        pub = index.refresh()
        s = lview(pub, at(t + 30)).summary
        seen.append((minute, s.state, s.live.line))
    assert all(state == "working" for _, state, _ in seen), seen
    assert seen[-1][2] == "Running a command: pytest -x"
    # Control: the same open turn with the events stopping at minute 15 is no longer Working
    # once the open-tool ceiling passes (never Working forever).
    pub = index.refresh()
    late = lview(pub, at(15 * 60 + orchestrator.TOOL_OPEN_MAX_S + 1)).summary
    assert (late.state, late.live.unknown_reason) == ("unknown", "silent")


def test_past_the_agent_tool_cap_keeps_naming_the_agent(root):
    # F-028: past AGENT_TOOL_OPEN_MAX_S the line must keep naming the running agent, marked
    # unconfirmed, instead of the generic "Current activity is no longer confirmed".
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, started=0, last=0, tools=[tool("Agent", "digging into it", started=0)])
    _, pub = build(root)
    late = lview(pub, at(orchestrator.AGENT_TOOL_OPEN_MAX_S + 1)).summary
    assert late.state == "unknown"
    assert late.live.unknown_reason == "silent"
    assert "Running an agent: digging into it" in late.live.line
    assert "not recently confirmed" in late.live.line


def test_child_event_refresh_keeps_a_foreground_agent_call_working(root):
    # F-028: a child's own PostToolUse refreshes only inflight[].last_seen_at (CHILD_TOOL_EVENT
    # never touches last_event — see the hook); the freshness check for the open Agent/Task tool
    # must read that refresh too, or a live call with active children still goes stale.
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, started=0, last=0, tools=[tool("Agent", "digging into it", started=0)],
                inflight=[{"id": "a1", "kind": "agent", "started_at": iso(0),
                          "last_seen_at": iso(orchestrator.AGENT_TOOL_OPEN_MAX_S - 10)}])
    _, pub = build(root)
    late = lview(pub, at(orchestrator.AGENT_TOOL_OPEN_MAX_S + 1)).summary
    assert late.state == "working"
    assert late.live.kind == "agent"


def test_a_proved_bridge_wait_stays_working_past_900s(root):
    c = turn(root, 1, state="working", owner="run stage", started=0)
    current(root, c)
    live_record(root, c, last=10, tools=[tool("Bash", "~/bin/forge-bridge wait --slug a", started=10)])
    _, pub = build(root)
    s = lview(pub, at(1200), facts=pending(ts=iso(5)[:19] + "Z"),
              feed=[event("DISPATCH", 8, pending_ts=iso(5)[:19] + "Z")]).summary
    assert s.state == "working" and s.live.kind == "worker_stage"


# -- Needs-you precedence with a live record --------------------------------------------------


def test_owed_reply_outranks_pane_gone_and_agent_exited(root):
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, last=5, inflight=[{"id": "a1", "kind": "agent", "label": "Explore",
                                             "started_at": iso(5), "last_seen_at": iso(5)}])
    _, pub = build(root)
    for pane in ({"pane_known": True, "pane_present": False},
                 {"pane_known": True, "pane_present": True, "pane_command": "zsh"}):
        s = lview(pub, at(10), asks=[ask()], **pane).summary
        assert s.state == "waiting_owner", pane
        assert "1 background task still running" in s.live.line


def test_permission_and_owed_reply_with_a_live_record_keep_todays_state(root):
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    _, baseline_pub = build(root)
    live_record(root, c, last=5, tools=[tool(started=5)],
                inflight=[{"id": "a1", "kind": "agent", "label": "x", "started_at": iso(5),
                           "last_seen_at": iso(5)}])
    perm(root, offset=6, exact=True)
    _, pub = build(root)
    for pane in ({}, {"pane_known": True, "pane_present": False}):
        s = lview(pub, at(10), **pane).summary
        assert s.state == "waiting_terminal", pane
    perm(root, offset=6, exact=False, h="0000000b")
    (root / ".dev/attention/perm.forge-a.0000000a.json").unlink()
    _, pub = build(root)
    limited = lview(pub, at(10)).summary
    assert limited.state == "working"           # a limited permission never sets waiting_terminal
    assert limited.awaiting_owner and limited.awaiting_owner[0].evidence == "limited"


# -- C1: the card and the detail carry the same activity (built through the Collector) --------


def test_card_and_detail_carry_the_same_activity_object(checkout, root):
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    now = time.time()
    stamp = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    live_record(root, c, tools=[{"id": "u", "tool": "Bash", "summary": "pytest", "started_at": stamp}])
    key = orchestrator.inc_key(str(root), "forge-a", SID, str(CREATED))
    path = root / ".dev/attention/turns" / ("live.%s.json" % key)
    rec = json.loads(path.read_text())
    rec["last_event"]["at"] = rec["updated_at"] = stamp
    rec["turn"]["started_at"] = stamp
    path.write_text(json.dumps(rec))
    col = collector(checkout)
    col._publish(Inventory(sessions=[sess(root)]))
    snap = col.snapshot()
    card = next(card for card in snap.fleet.sessions if card.identity.name == "forge-a")
    detail = snap.details[card.identity.key]
    live = detail.orchestrator.summary.live
    assert card.activity == live
    assert (card.status, card.status_text) == (live.state, live.line)
    assert (detail.orchestrator.summary.state, detail.orchestrator.summary.activity) == (live.state, live.line)
    assert live.state == "working" and live.line == "Running a command: pytest"


# -- F-014 / F-017: the orchestrator's pane is looked up by the live record's OWN pane id -------


def test_a_renumbered_pane_zero_is_not_mistaken_for_the_orchestrators_pane(checkout, root):
    # tmux renumbers panes after a kill: the former pane 1 becomes index 0. An index-0 lookup
    # would see a live pane and miss that the orchestrator's OWN pane ("%0") is simply gone.
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, last=5, tools=[tool(started=5)], tmux_pane="%0")
    col = collector(checkout)
    col._publish(Inventory(sessions=[sess(root)], pane_commands={SID: [(0, "%1", "zsh")]}))
    card = next(cc for cc in col.snapshot().fleet.sessions if cc.identity.name == "forge-a")
    assert card.status == "unknown"
    assert card.activity.unknown_reason == "pane_gone"


def test_a_second_windows_pane_zero_does_not_shadow_the_orchestrators(checkout, root):
    # A second tmux window has its own index-0 pane. An index lookup would pick whichever row
    # the inventory lists last for index 0; looking up by pane id cannot be shadowed this way.
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, last=5, tools=[tool(started=5)], tmux_pane="%0")
    col = collector(checkout)
    col._publish(Inventory(sessions=[sess(root)],
        pane_commands={SID: [(0, "%0", "node"), (0, "%7", "zsh")]}))
    card = next(cc for cc in col.snapshot().fleet.sessions if cc.identity.name == "forge-a")
    assert card.activity.unknown_reason != "agent_exited"


# -- P9: changed sessions are projected first; the bounded rotation still reaches everyone ----


def test_changed_sessions_are_projected_within_two_ticks_with_refresh_feed_true(checkout, root, monkeypatch):
    # F-015 (retry pass): "changed first" reordering is gone (it starved sessions past its cap
    # and could skip a quiet session forever — see retry/issues.md and
    # test_every_session_is_refreshed_within_the_base_bound). A changed session no longer jumps
    # the rotation, but the bounded rotation still reaches it, with refresh_feed=True, quickly.
    sessions = [sess(root, name="forge-%02d" % n, sid="$%d" % (n + 10)) for n in range(12)]
    col = collector(checkout)
    calls = []
    original = Collector._project_session

    def spy(self, session, *args, **kwargs):
        calls.append((session.name, kwargs.get("refresh_feed")))
        return original(self, session, *args, **kwargs)
    monkeypatch.setattr(Collector, "_project_session", spy)
    col._publish(Inventory(sessions=sessions))
    col._publish(Inventory(sessions=sessions))
    calls.clear()
    target = sessions[11]
    write_json(root / ".dev/attention/turns" / ("current.%s.json" % orchestrator.inc_key(
        str(root), target.name, target.session_id, target.created)),
        {"schema": "cc-orchestrator-current/1", "kind": "orchestrator-current", "root": str(root),
         "session": target.name, "session_id": target.session_id,
         "session_created": target.created, "capture_id": cid(99), "state": "working",
         "updated_at": iso(0), "recent": []})
    seen_within_two_ticks = []
    for _ in range(2):
        calls.clear()
        col._publish(Inventory(sessions=sessions))
        assert len(calls) <= 8
        seen_within_two_ticks.extend(calls)
    assert ("forge-11", True) in seen_within_two_ticks
    # Fairness: without further changes the rotation reaches every session within bounded ticks.
    seen = {name for name, _ in seen_within_two_ticks}
    for _ in range(24):
        if len(seen) == 12:
            break
        calls.clear()
        col._publish(Inventory(sessions=sessions))
        assert len(calls) <= 8
        seen.update(name for name, _ in calls)
    assert len(seen) == 12


# -- F-015 (regression vs 93d25f5): the rotating set is never starved by 8+ always-changing -----


def test_a_quiet_session_is_still_refreshed_while_eight_others_keep_changing(checkout, root):
    busy = [sess(root, name="busy-%d" % n, sid="$%d" % (n + 10)) for n in range(8)]
    quiet = sess(root, name="quiet", sid="$30")
    inv = Inventory(sessions=busy + [quiet])
    col = collector(checkout)

    def touch_current(s, n):
        key = orchestrator.inc_key(str(root), s.name, s.session_id, s.created)
        path = root / ".dev/attention/turns" / ("current.%s.json" % key)
        write_json(path, {"n": n})
        stamp_ns = time.time_ns() + n * 1000
        os.utime(path, ns=(stamp_ns, stamp_ns))

    for _ in range(4):                          # warm up: every session projected at least once
        col._publish(inv)
    assert next(c.open_ask_count for c in col.snapshot().fleet.sessions if c.identity.name == "quiet") == 0
    write_json(root / ".dev/attention" / "ask-late.json", {
        "schema": "cc-ask/1", "event": "ask", "ask_id": "ask-late", "session": "quiet", "root": str(root),
        "emitted_at": iso(0), "slug": "alpha", "stage": "coding", "mode": "session-scope",
        "question_sha256": "abc", "question_text": "Late question", "question_snippet": "Late question"})
    for tick in range(20):                      # 20 ticks; busy sessions never stop changing
        for n, s in enumerate(busy):
            touch_current(s, tick * 10 + n)
        col._publish(inv)
    assert next(c.open_ask_count for c in col.snapshot().fleet.sessions if c.identity.name == "quiet") == 1, \
        "the quiet session's new ask was never collected"


# -- P8 / C2: the final message sorts after its interims (real records, equal timestamps) ----


def test_the_final_message_sorts_after_its_interims(root):
    c = turn(root, 1, owner="go", assistant="final answer", started=0, completed=5)
    path = root / ".dev/attention/turns" / ("turn.%s.json" % c)
    rec = json.loads(path.read_text())
    rec["interim"] = [{"n": 1, "key": "m1:b0", "at": iso(5), "bytes": 5, "state": "full"},
                      {"n": 2, "key": "m2:b0", "at": iso(5), "bytes": 6, "state": "full"}]
    path.write_text(json.dumps(rec))
    for n, text in ((1, "first"), (2, "second")):
        target = root / ".dev/attention/payloads" / ("turn.%s.m%03d.txt" % (c, n))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    _, pub = build(root)
    from forge_web.handles import HandleTable
    messages = orchestrator.page(pub, HandleTable(), "s-" + "1" * 32, "inst", None).messages
    assert [(m.kind, m.text) for m in messages] == [
        ("message", "go"), ("interim", "first"), ("interim", "second"), ("message", "final answer")]


# -- C2: a closed turn's conversation is current even when the live tail was behind ------------


def test_closed_turn_conversation_is_current(root):
    c = turn(root, 1, owner="go", assistant="done", started=0, completed=5)
    current(root, c, state="complete")
    live_record(root, c, open_turn=False, last_event="stop", last=5,
                tx={"state": "backlog", "path": "/x", "dev": 1, "ino": 1, "offset": 0,
                    "at": iso(5), "dropped": 3})
    _, pub = build(root)
    s = lview(pub, at(10)).summary
    assert s.live.conversation == "current"
    assert s.live.text_as_of is None
    # Control: the same tail state during an open turn reads "behind".
    c2 = turn(root, 2, state="working", owner="again", started=20)
    current(root, c2)
    live_record(root, c2, started=20, last=21, tools=[tool(started=21)],
                tx={"state": "backlog", "path": "/x", "dev": 1, "ino": 1, "offset": 0,
                    "at": iso(21), "dropped": 3})
    _, pub = build(root)
    assert lview(pub, at(25)).summary.live.conversation == "behind"


# -- wire contract: every state the projection can produce survives the API round-trip --------


def test_models_parse_after_activity_change(root):
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, last=5, tools=[tool(started=5)])
    _, pub = build(root)
    produced = {
        "working": lview(pub, at(10)),
        "unknown": lview(pub, at(10), pane_known=True, pane_present=False),
    }
    c2 = turn(root, 2, owner="go", assistant="dispatched", started=20, completed=30)
    current(root, c2, state="complete")
    live_record(root, c2, open_turn=False, last_event="stop", last=30,
                inflight=[{"id": "a1", "kind": "agent", "label": "Explore",
                           "started_at": iso(30), "last_seen_at": iso(30)}])
    _, pub = build(root)
    produced["waiting_work"] = lview(pub, at(40))
    for state, view in produced.items():
        assert view.summary.state == state
        wire = json.loads(view.model_dump_json())
        again = type(view).model_validate(wire)
        assert again == view
        assert again.summary.live == view.summary.live
        card = SessionCard.model_fields["activity"].annotation
        assert "OrchestratorActivity" in str(card)


# -- M13 unmeasured defaults: the boundary behaviour each default controls ---------------------


def test_unmeasured_defaults_are_documented(root):
    evidence = json.loads((Path(__file__).parents[3] / "tests/forge-orchestrator/evidence/g0-evidence.json").read_text())
    assert evidence["decisions"]["TOOL_OPEN_MAX_S"] == orchestrator.TOOL_OPEN_MAX_S == 900
    assert evidence["decisions"]["INFLIGHT_MAX_S"] == orchestrator.INFLIGHT_MAX_S == 7200
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    live_record(root, c, last=0, tools=[tool(started=0)])
    _, pub = build(root)
    assert lview(pub, at(orchestrator.TOOL_OPEN_MAX_S)).summary.state == "working"
    assert lview(pub, at(orchestrator.TOOL_OPEN_MAX_S + 1)).summary.state == "unknown"
    c2 = turn(root, 2, owner="go", assistant="ok", started=10, completed=20)
    current(root, c2, state="complete")
    live_record(root, c2, open_turn=False, last_event="stop", last=20,
                inflight=[{"id": "bg", "kind": "background", "label": "sleep",
                           "started_at": iso(20), "last_seen_at": iso(20)}])
    _, pub = build(root)
    assert lview(pub, at(20 + orchestrator.INFLIGHT_MAX_S)).summary.state == "waiting_work"
    late = lview(pub, at(20 + orchestrator.INFLIGHT_MAX_S + 1)).summary
    assert (late.state, late.live.unknown_reason) == ("unknown", "silent")


# -- G5 / R2: transcript tail trust model -------------------------------------------------------


def _tail_fixture(tmp_path, *, name="native.jsonl", session="native"):
    projects = tmp_path / "home/.claude/projects"
    slug = projects / "slug"
    slug.mkdir(parents=True)
    path = slug / name
    path.write_text(json.dumps({"type": "assistant", "sessionId": session, "uuid": "u1",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "hello"}]}}) + "\n")
    return projects, path


def _tail_live(path, native="native"):
    info = os.stat(path)
    return {"tx": {"path": str(path), "dev": info.st_dev, "ino": info.st_ino, "offset": 0},
            "agent": "claude", "native_session_id": native}


def test_tail_reads_a_contained_session_named_file(tmp_path):
    from forge_web import transcript_tail
    projects, path = _tail_fixture(tmp_path)
    cursor = transcript_tail.read(None, _tail_live(path), (projects,), capture_id="c")
    assert [p.text for p in cursor.previews] == ["hello"]


def test_tail_refuses_a_symlink_swap(tmp_path):
    from forge_web import transcript_tail
    projects, path = _tail_fixture(tmp_path)
    live = _tail_live(path)
    secret = tmp_path / "elsewhere.jsonl"
    secret.write_text(path.read_text())
    path.unlink()
    path.symlink_to(secret)                     # swapped after the hook recorded it
    live["tx"].update(dev=os.stat(secret).st_dev, ino=os.stat(secret).st_ino)
    assert transcript_tail.read(None, live, (projects,), capture_id="c") is None
    # Even a symlink to a contained file with the right name is refused (O_NOFOLLOW).
    twin_dir = projects / "slug2"
    twin_dir.mkdir()
    inside = twin_dir / "native.jsonl"
    inside.write_text(secret.read_text())
    path.unlink()
    path.symlink_to(inside)
    live["tx"].update(dev=os.stat(inside).st_dev, ino=os.stat(inside).st_ino)
    assert transcript_tail.read(None, live, (projects,), capture_id="c") is None
    assert transcript_tail.read(None, _tail_live(inside), (projects,), capture_id="c") is not None


def test_tail_refuses_a_directory_symlink_out_of_the_root(tmp_path):
    from forge_web import transcript_tail
    projects, _ = _tail_fixture(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "native.jsonl"
    target.write_text(json.dumps({"type": "assistant", "sessionId": "native", "uuid": "u",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "x"}]}}) + "\n")
    (projects / "escape").symlink_to(outside)
    live = _tail_live(projects / "escape" / "native.jsonl")
    assert transcript_tail.read(None, live, (projects,), capture_id="c") is None


def test_tail_refuses_a_file_owned_by_another_user(tmp_path, monkeypatch):
    from forge_web import transcript_tail
    projects, path = _tail_fixture(tmp_path)
    live = _tail_live(path)
    monkeypatch.setattr(transcript_tail.os, "getuid", lambda: os.stat(path).st_uid + 1)
    assert transcript_tail.read(None, live, (projects,), capture_id="c") is None


def test_tail_refuses_a_fifo(tmp_path):
    from forge_web import transcript_tail
    projects, path = _tail_fixture(tmp_path)
    path.unlink()
    os.mkfifo(path)
    live = _tail_live(path)
    assert transcript_tail.read(None, live, (projects,), capture_id="c") is None
    # Any non-regular file: a directory carrying the transcript's name is refused too.
    os.unlink(path)
    path.mkdir()
    assert transcript_tail.read(None, _tail_live(path), (projects,), capture_id="c") is None


def test_tail_containment_is_proved_on_the_opened_descriptor(tmp_path, monkeypatch):
    # Simulates the resolve/open race: the name is contained when checked, then the directory
    # is swapped for a symlink out of the root just before open(). Only the check on the
    # opened descriptor can catch it.
    from forge_web import transcript_tail
    projects, path = _tail_fixture(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "native.jsonl").write_text(path.read_text())
    live = _tail_live(outside / "native.jsonl")
    live["tx"]["path"] = str(path)
    real_open = transcript_tail.os.open

    def racing_open(name, flags, *args):
        if name == str(path):
            path.unlink()
            path.parent.rmdir()
            path.parent.symlink_to(outside)
        return real_open(name, flags, *args)
    monkeypatch.setattr(transcript_tail.os, "open", racing_open)
    assert transcript_tail.read(None, live, (projects,), capture_id="c") is None


def test_tail_resets_on_an_inode_change_between_polls(tmp_path):
    from forge_web import transcript_tail
    projects, path = _tail_fixture(tmp_path)
    live = _tail_live(path)
    first = transcript_tail.read(None, live, (projects,), capture_id="c")
    assert [p.text for p in first.previews] == ["hello"]
    replacement = path.with_name("next.tmp")
    replacement.write_text(json.dumps({"type": "assistant", "sessionId": "native", "uuid": "u2",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "new"}]}}) + "\n")
    os.replace(replacement, path)               # a new inode at the same name
    # The live record still names the old inode: the reader refuses rather than trusting it.
    assert transcript_tail.read(first, live, (projects,), capture_id="c") is None
    fresh = _tail_live(path)
    second = transcript_tail.read(first, fresh, (projects,), capture_id="c")
    assert [p.text for p in second.previews] == ["new"]
    assert (second.dev, second.ino) != (first.dev, first.ino) or second is not first


def test_tail_refuses_a_path_outside_the_root(tmp_path):
    from forge_web import transcript_tail
    projects, _ = _tail_fixture(tmp_path)
    outside = tmp_path / "native.jsonl"
    outside.write_text(json.dumps({"type": "assistant", "sessionId": "native", "uuid": "u",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "x"}]}}) + "\n")
    assert transcript_tail.read(None, _tail_live(outside), (projects,), capture_id="c") is None


def test_tail_refuses_a_session_id_mismatch(tmp_path):
    from forge_web import transcript_tail
    projects, path = _tail_fixture(tmp_path)
    # The live record's id disagrees with the open turn's verified id.
    assert transcript_tail.read(None, _tail_live(path), (projects,), capture_id="c",
                                native_session_id="someone-else") is None
    # The file is not named for the session the live record claims.
    _, other = _tail_fixture(tmp_path / "b", name="other.jsonl", session="other")
    assert transcript_tail.read(None, _tail_live(other, native="native"),
                                (tmp_path / "b/home/.claude/projects",), capture_id="c") is None
    # Records of another session inside the right file are skipped.
    with path.open("a") as stream:
        stream.write(json.dumps({"type": "assistant", "sessionId": "intruder", "uuid": "u9",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "no"}]}}) + "\n")
    cursor = transcript_tail.read(None, _tail_live(path), (projects,), capture_id="c",
                                  native_session_id="native")
    assert [p.text for p in cursor.previews] == ["hello"]


def test_configured_roots_are_only_claude_projects(checkout):
    roots = checkout.cfg().transcript_roots
    assert [root.parts[-2:] for root in roots] == [(".claude", "projects")]


# -- T-LA-REDACT-LOCKSTEP and tail redaction ---------------------------------------------------


def _hook_patterns():
    tree = ast.parse(HOOK.read_text())
    found = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ("SECRETS", "KV")):
            found[node.targets[0].id] = ast.literal_eval(node.value.args[0])
    return found


def test_tail_redaction_patterns_equal_the_hooks():
    from forge_web import transcript_tail
    hook = _hook_patterns()
    assert set(hook) == {"SECRETS", "KV"}
    assert transcript_tail.SECRETS.pattern == hook["SECRETS"]
    assert transcript_tail.KV.pattern == hook["KV"]
    import re
    assert transcript_tail.SECRETS.flags == re.compile(hook["SECRETS"]).flags
    assert transcript_tail.KV.flags == re.compile(hook["KV"]).flags


def test_tail_output_is_redacted(tmp_path):
    from forge_web import transcript_tail
    projects, path = _tail_fixture(tmp_path)
    secret = "token=sk-1234567890abcdef and ghp_" + "a" * 24
    path.write_text(json.dumps({"type": "assistant", "sessionId": "native", "uuid": "u1",
        "message": {"role": "assistant", "content": [{"type": "text", "text": secret}]}}) + "\n")
    cursor = transcript_tail.read(None, _tail_live(path), (projects,), capture_id="c")
    shown = cursor.previews[0].text
    assert "1234567890abcdef" not in shown and "a" * 24 not in shown
    assert shown.count("«redacted»") == 2


# -- interims never become the latest update or move evidence_at --------------------------------


def test_interims_never_become_latest_update_or_move_evidence_at(root):
    c = turn(root, 1, owner="go", assistant="final answer", started=0, completed=5)
    current(root, c, state="complete")
    _, plain = build(root)
    before = lview(plain, at(10)).summary
    path = root / ".dev/attention/turns" / ("turn.%s.json" % c)
    rec = json.loads(path.read_text())
    rec["interim"] = [{"n": 1, "key": "m1:b0", "at": iso(9), "bytes": 9, "state": "full"}]
    path.write_text(json.dumps(rec))
    payload_path = root / ".dev/attention/payloads" / ("turn.%s.m001.txt" % c)
    payload_path.write_text("newer mid")
    _, with_interim = build(root)
    after = lview(with_interim, at(10)).summary
    assert len(with_interim.items) == len(plain.items) + 1
    assert after.latest_update.text == before.latest_update.text == "final answer"
    assert after.latest_update.occurred_at == before.latest_update.occurred_at
    assert after.evidence_at == before.evidence_at
