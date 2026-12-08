"""command-center-orchestrator-view: conversation index, transcript pages, Summary projection."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import threading
import time
from pathlib import Path

import pytest

from conftest import write_json
from forge_web import orchestrator as orch
from forge_web.collector import Collector
from forge_web.discovery import Inventory, LiveSession
from forge_web.handles import HandleError, HandleTable
from forge_web.models import (
    AskCard, AskTextState, BoardItem, FeedEntry, FeedSource, PendingEntry, StageFacts,
)
from forge_web.sampler import BoardSampler

CREATED = int(time.time()) - 3600          # recent: the retention-window reason stays off
SID = "$5"
KEY = "s-" + "1" * 32
P = ".dev/attention/payloads/"


def at(offset: float = 0.0) -> float:
    return CREATED + 60 + offset


def iso(offset: float = 0.0) -> str:
    return datetime.datetime.fromtimestamp(at(offset), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def cid(n: int) -> str:
    return "t20260914T100000%06dZ-%08x" % (n, n)


@pytest.fixture
def root(project_root) -> Path:
    real = Path(os.path.realpath(project_root))
    (real / ".dev/attention/turns").mkdir(parents=True, exist_ok=True)
    return real


def sess(root, sid=SID, created=None, name="forge-a"):
    return LiveSession(name, str(root), sid, str(created if created is not None else CREATED), True)


def payload(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def turn(root, n, *, state="complete", origin="terminal", started=0.0, completed=None, owner=None,
         assistant=None, dispatch_ids=(), question=False, sid=SID, created=None, name="forge-a",
         association=None, **extra):
    c = cid(n)
    rec = {"schema": "cc-orchestrator-turn/1", "kind": "orchestrator-turn", "capture_id": c,
           "turn_id": None, "root": str(root), "session": name, "session_id": sid,
           "session_created": str(created if created is not None else CREATED), "pane_index": 0,
           "started_at": iso(started),
           "completed_at": iso(completed if completed is not None else started + 1) if state == "complete" else None,
           "state": state, "origin": origin, "dispatch_ids": list(dispatch_ids),
           "owner_payload": None, "assistant_payload": None, "assistant_text_state": "unavailable",
           "looks_like_question": question, "question_snippet": "Which one?" if question else None,
           "association": association or ("proved" if state == "complete" else None)}
    if owner is not None:
        rel = P + "turn.%s.owner.txt" % c
        payload(root, rel, owner)
        rec.update(owner_payload=rel, owner_text_state="full", owner_bytes=len(owner.encode()))
    if assistant is not None:
        rel = P + "turn.%s.assistant.txt" % c
        payload(root, rel, assistant)
        rec.update(assistant_payload=rel, assistant_text_state="full", assistant_bytes=len(assistant.encode()))
    rec.update(extra)
    write_json(root / ".dev/attention/turns" / ("turn.%s.json" % c), rec)
    return c


def current(root, c, state="working", sid=SID, created=None, name="forge-a"):
    created = str(created if created is not None else CREATED)
    key = orch.inc_key(str(root), name, sid, created)
    write_json(root / ".dev/attention/turns" / ("current.%s.json" % key),
               {"schema": "cc-orchestrator-current/1", "kind": "orchestrator-current", "root": str(root),
                "session": name, "session_id": sid, "session_created": created, "capture_id": c,
                "state": state, "updated_at": iso(0), "recent": [{"capture_id": c, "turn_id": None}]})


def dispatch(root, did, *, offset=0.0, sender="seat", exact=True, delivery="queued", display="hello", rec_root=None,
             dry=False, name="forge-a", sid=SID, **extra):
    rec = {"schema": "cc-dispatch/1", "event": "dispatch", "dispatch_id": did, "session": name,
           "root": str(rec_root or root), "target_pane": 0, "sender": sender, "state": "queued-input",
           "dispatched_at": iso(offset)[:19] + "Z", "dispatched_at_precise": iso(offset),
           "instruction_snippet": display[:200]}
    if exact:
        rec.update(session_id=sid, session_created=str(CREATED), identity="exact")
    else:
        rec.update(identity="limited")
    if delivery is not None:
        rec["delivery"] = delivery
    if dry:
        rec["dry_run"] = True
    elif display is not None:
        rel = P + "display.%s.txt" % did
        payload(root, rel, display)
        rec.update(display_path=rel, display_state="full")
    rec.update(extra)
    write_json(root / ".dev/attention" / ("dispatch-%s.json" % did), rec)


def build(root, s=None, passes=3):
    index = orch.ConversationIndex(session=s or sess(root))
    pub = None
    for _ in range(passes):
        pub = index.refresh()
    return index, pub


def page(pub, cursor=None, handles=None, key=KEY, instance="inst"):
    # `handles or HandleTable()` would be wrong: HandleTable defines __len__, so an EMPTY table is falsy.
    return orch.page(pub, handles if handles is not None else HandleTable(), key, instance, cursor)


def view(pub, now, *, asks=(), rows=(), facts=None, feed=(), board_fresh=True):
    return orch.project_view(pub, asks=list(asks), rows=list(rows), facts=facts or StageFacts(),
                             feed=list(feed), board_fresh=board_fresh, now=now)


def row(root, condition, msg="m", acked=False):
    return BoardItem(condition=condition, row_class="hot", msg=msg, root=str(root), session="forge-a", acked=acked)


def event(kind, offset, *, slug="alpha", stage="coding", proof=True, worker="codex-a", pending_ts=None):
    detail = {"stage": stage, "worker": worker}
    if pending_ts:
        detail["pending_timestamp"] = pending_ts
    return FeedEntry(entry_id="e%s%s" % (kind, offset), source=FeedSource.EVENT_LOG, kind=kind,
                     observed_at=iso(offset), occurred_at=iso(offset)[:19] + "Z", text=kind,
                     slug=slug, stage=stage, session_proof=proof, detail=detail)


def perm(root, *, offset=0.0, exact=True, question="Pick?", options=("A", "B"), h="0000000a"):
    rec = {"schema": "cc-attention/1", "event": "permissionrequest", "variant": "permission",
           "session": "forge-a", "root": str(root), "pane_index": "0", "role": "orchestrator",
           "emitted_at": iso(offset)[:19] + "Z", "state": "needs-input", "tool_name": "AskUserQuestion",
           "command": "", "command_hash": "00000000", "question_snippet": question,
           "question_options": list(options), "question_count": 2}
    if exact:
        rec.update(session_id=SID, session_created=str(CREATED), emitted_at_precise=iso(offset))
    write_json(root / ".dev/attention" / ("perm.forge-a.%s.json" % h), rec)


def lww(root, kind, offset, **fields):
    write_json(root / ".dev/attention" / ("%s.forge-a.json" % kind),
               {"schema": "cc-attention/1", "event": kind, "session": "forge-a", "root": str(root),
                "pane_index": "0", "emitted_at": iso(offset)[:19] + "Z", **fields})


def ask(n="ask-1", actionable=True):
    return AskCard(object_key="o-" + "a" * 32, ask_id=n, mode="session-scope", emitted_at=iso(0),
                   snippet="Choose a path", question_text="Choose a path", text_state=AskTextState.FULL,
                   text_label="Saved question", actionable=actionable)


def pending(ts=None, slug="alpha", stage="coding"):
    return StageFacts(current_pending=PendingEntry(object_key="o-" + "b" * 32, slug=slug, stage=stage,
                                                   worker="codex-a", timestamp=ts or iso(0)[:19] + "Z"),
                      active_pipeline=slug)


# ── reader rules 1-9 ─────────────────────────────────────────────────────────


def test_exact_terminal_turn_renders_owner_then_assistant(root):
    turn(root, 1, owner="hi there", assistant="hello back")
    _, pub = build(root)
    p = page(pub)
    assert [(m.role.value, m.text) for m in p.messages] == [("owner", "hi there"), ("orchestrator", "hello back")]
    assert all(m.origin.value == "terminal" and m.association == "proved" for m in p.messages)
    assert p.coverage == "complete" and p.coverage_note == "Beginning of this session."
    assert p.messages[0].sort_key < p.messages[1].sort_key


def test_limited_dispatch_is_marked_and_foreign_records_are_excluded(root):
    dispatch(root, "d1")
    dispatch(root, "d2", exact=False, offset=1)
    dispatch(root, "d3", sid="$9", offset=2)                            # other incarnation
    dispatch(root, "d4", offset=3, rec_root="/elsewhere")               # other root
    dispatch(root, "d5", exact=False, offset=-120)                      # before creation
    dispatch(root, "d6", offset=4, dry=True)
    _, pub = build(root)
    ids = {m.message_id: m.identity for m in page(pub).messages}
    assert ids == {"d:d1": "exact", "d:d2": "limited"}


def test_delivery_is_accepted_only_from_a_validated_link(root):
    dispatch(root, "acc"); dispatch(root, "que", offset=1); dispatch(root, "fail", offset=2, delivery="failed")
    dispatch(root, "old", offset=3, delivery=None)                       # pre-feature record
    dispatch(root, "byprompt", offset=4)
    dispatch(root, "harn", offset=5)
    turn(root, 1, origin="dispatch", dispatch_ids=["acc"], started=6, assistant="ok")
    turn(root, 2, origin="harness", dispatch_ids=["harn"], started=8, assistant="bg")
    lww(root, "prompt", 9, session_id=SID, session_created=str(CREATED), dispatch_ids=["byprompt"],
        prompt_snippet="do it [dispatch_id:byprompt]")
    _, pub = build(root)
    got = {m.message_id: (m.delivery.value if m.delivery else None, m.association) for m in page(pub).messages
           if m.message_id.startswith("d:")}
    assert got == {"d:acc": ("accepted", "proved"), "d:que": ("queued", "proved"), "d:fail": ("failed", "proved"),
                   "d:old": ("unconfirmed", "legacy"), "d:byprompt": ("accepted", "proved"),
                   "d:harn": ("queued", "proved")}


def test_a_working_turn_completes_in_place(root):
    c = turn(root, 1, state="working", owner="long job")
    current(root, c)
    index, pub = build(root)
    first = page(pub)
    assert [m.message_id for m in first.messages] == ["t:%s:owner" % c]
    assert first.messages[0].turn_state == "working"
    turn(root, 1, owner="long job", assistant="finished")
    current(root, c, state="complete")
    pub2 = index.refresh()
    second = page(pub2)
    assert [m.message_id for m in second.messages] == ["t:%s:owner" % c, "t:%s:assistant" % c]
    assert second.messages[0].turn_state == "complete" and pub2.revision != pub.revision


def test_one_completion_for_two_dispatches_renders_once_and_suppresses_legacy(root):
    dispatch(root, "a"); dispatch(root, "b", offset=1)
    payload(root, P + "response.a.txt", "reply"); payload(root, P + "response.b.txt", "reply")
    turn(root, 1, origin="dispatch", dispatch_ids=["a", "b"], started=2, assistant="one reply for both")
    _, pub = build(root)
    ids = [m.message_id for m in page(pub).messages]
    assert ids == ["d:a", "d:b", "t:%s:assistant" % cid(1)]


def test_dry_runs_and_replyless_harness_turns_are_omitted(root):
    dispatch(root, "dry", dry=True)
    turn(root, 1, origin="harness")                                   # a notification nobody answered
    turn(root, 2, origin="harness", state="working", started=3)
    _, pub = build(root)
    assert page(pub).messages == []


def test_a_harness_turns_reply_is_shown_unpaired_and_its_notification_never_is(root):
    """Operator decision O6: the answer that follows a background-task notification is shown."""
    turn(root, 1, owner="start the job", assistant="Started; I will report back.", started=0)
    turn(root, 2, origin="harness", assistant="The job finished: 3 files changed.", question=True, started=60)
    _, pub = build(root)
    msgs = page(pub).messages
    assert [(m.role.value, m.association) for m in msgs] == [
        ("owner", "proved"), ("orchestrator", "proved"), ("orchestrator", "unresolved")]
    assert msgs[-1].text == "The job finished: 3 files changed." and msgs[-1].turn_id is None
    s = view(pub, at(120)).summary
    assert s.latest_update.text == "The job finished: 3 files changed."
    assert s.latest_update.association == "unresolved"
    assert not [a for a in s.awaiting_owner if a.kind == "message"]   # it can never raise a question


def test_unmatched_stop_text_is_kept_unresolved(root):
    turn(root, 1, origin="unmatched_stop", association="unresolved", assistant="who was this for")
    _, pub = build(root)
    (m,) = page(pub).messages
    assert m.role.value == "orchestrator" and m.association == "unresolved"
    assert m.turn_id is None and m.order_uncertain and m.origin.value == "terminal"


def test_malformed_records_are_a_visible_coverage_gap(root):
    (root / ".dev/attention/turns" / ("turn.%s.json" % cid(1))).write_text("{")
    turn(root, 2, owner="x", capture_id=cid(3))                         # ours, but id mismatch
    turn(root, 4, owner="y", name="forge-other")                        # someone else's: silent
    _, pub = build(root)
    p = page(pub)
    assert p.messages == [] and p.coverage == "retained" and "2 malformed" in p.coverage_note


def test_non_regular_and_escaping_payloads_are_unavailable(root, tmp_path):
    c = turn(root, 1, owner="placeholder", assistant="placeholder")
    owner = root / P / ("turn.%s.owner.txt" % c); owner.unlink(); os.mkfifo(owner)
    outside = tmp_path / "secret.txt"; outside.write_text("SECRET")
    assistant = root / P / ("turn.%s.assistant.txt" % c); assistant.unlink(); assistant.symlink_to(outside)
    _, pub = build(root)
    msgs = page(pub).messages
    assert [(m.text, m.text_state.value) for m in msgs] == [("", "unavailable"), ("", "unavailable")]


def test_an_oversized_payload_is_clipped_to_64k(root):
    turn(root, 1, assistant="é" * 50000)                                # 100 000 bytes
    _, pub = build(root)
    m = page(pub).messages[-1]      # a terminal turn always renders its owner side too (here: unavailable)
    assert len(m.text.encode()) <= 65536 and m.text_state.value == "truncated"


def test_legacy_reply_is_reconstructed_with_unknown_time(root):
    dispatch(root, "lg", exact=False, delivery=None)
    payload(root, P + "response.lg.txt", "legacy reply")
    _, pub = build(root)
    msgs = {m.message_id: m for m in page(pub).messages}
    r = msgs["r:lg"]
    assert r.occurred_at is None and r.time_uncertain and r.association == "legacy"
    assert r.text_state.value == "unknown" and r.text == "legacy reply"
    assert pub.coverage == "retained" and "legacy" in pub.coverage_note
    lww(root, "stop", 30, response_dispatch_ids=["lg"], response_paths=[P + "response.lg.txt"], truncated=False)
    _, pub = build(root)
    r = {m.message_id: m for m in page(pub).messages}["r:lg"]
    assert r.occurred_at is not None and r.text_state.value == "full"


def test_newest_page_caps_and_keyset_cursor_ignores_new_arrivals(root):
    for n in range(25):
        dispatch(root, "d%02d" % n, offset=n)
    index, pub = build(root)
    handles = HandleTable()
    first = page(pub, handles=handles)
    assert len(first.messages) == 20 and first.has_older and first.older_cursor
    assert first.messages[0].message_id == "d:d05"
    for n in range(25, 28):
        dispatch(root, "d%02d" % n, offset=n)
    pub2 = index.refresh()
    older = page(pub2, cursor=first.older_cursor, handles=handles)
    assert [m.message_id for m in older.messages] == ["d:d%02d" % n for n in range(5)]
    assert not older.has_older and older.older_cursor is None


def test_pages_respect_the_byte_caps(root):
    for n in range(10):
        dispatch(root, "big%d" % n, offset=n, display="x" * 10240)
    _, pub = build(root)
    p = page(pub)
    assert len(p.messages) == 6 and p.has_older                          # 6 x 10 KiB <= 64 KiB < 7


def test_older_pages_cap_at_100_messages(root):
    for n in range(130):
        dispatch(root, "m%03d" % n, offset=n)
    _, pub = build(root, passes=4)
    handles = HandleTable()
    newest = page(pub, handles=handles)
    older = page(pub, cursor=newest.older_cursor, handles=handles)
    rest = page(pub, cursor=older.older_cursor, handles=handles)
    assert (len(newest.messages), len(older.messages), len(rest.messages)) == (20, 100, 10)


@pytest.mark.parametrize("variant", ["cross_session", "other_instance", "rebuilt_index", "unknown"])
def test_invalid_cursors_are_refused(root, variant):
    for n in range(25):
        dispatch(root, "c%02d" % n, offset=n)
    _, pub = build(root)
    handles = HandleTable()
    cursor = page(pub, handles=handles).older_cursor
    with pytest.raises(HandleError) as err:
        if variant == "cross_session":
            page(pub, cursor=cursor, handles=handles, key="s-" + "2" * 32)
        elif variant == "other_instance":
            page(pub, cursor=cursor, handles=handles, instance="restarted")
        elif variant == "rebuilt_index":
            _, rebuilt = build(root)
            page(rebuilt, cursor=cursor, handles=handles)
        else:
            page(pub, cursor="o-" + "0" * 32, handles=handles)
    assert err.value.code == "cursor_invalid"


def test_coverage_is_loading_until_both_passes_finish(root):
    for n in range(70):
        turn(root, n, origin="harness")
    index = orch.ConversationIndex(session=sess(root))
    first = index.refresh()
    assert first.coverage == "loading" and first.coverage_note == "Still loading retained history."
    second = index.refresh()
    assert second.coverage == "complete"


def test_the_index_cap_and_session_age_mark_coverage_retained(root, monkeypatch):
    monkeypatch.setattr(orch, "INDEX_MAX", 3)
    for n in range(5):
        dispatch(root, "cap%d" % n, offset=n)
    _, pub = build(root)
    assert pub.coverage == "retained" and "index limit" in pub.coverage_note
    monkeypatch.setattr(orch, "INDEX_MAX", 2000)
    old = int(time.time()) - 9 * 86400
    _, pub = build(root, s=sess(root, created=old))
    assert "retention window" in pub.coverage_note


def test_the_revision_is_stable_across_a_bare_refresh(root):
    turn(root, 1, owner="a", assistant="b")
    index, pub = build(root)
    assert index.refresh().revision == pub.revision


def test_inc_key_matches_the_hook_formula():
    hook = (Path(__file__).resolve().parents[3] / "bin" / "forge-cc-hook").read_text()
    assert "INC_KEY = hashlib.sha256('\\x00'.join((root, session, tmux_sid, tmux_created))" in hook
    assert ".hexdigest()[:16]" in hook.split("INC_KEY =", 1)[1].split("\n", 2)[1]
    assert orch.inc_key("/r", "n", "$1", "2") == hashlib.sha256(b"/r\x00n\x00$1\x002").hexdigest()[:16]


# ── Summary rules (plan Step 5) ──────────────────────────────────────────────


def test_an_exact_pane0_permission_is_waiting_terminal_with_its_question(root):
    perm(root, offset=10)
    _, pub = build(root)
    v = view(pub, at(20))
    s = v.summary
    assert s.state == "waiting_terminal"
    (t,) = s.awaiting_owner
    assert (t.kind, t.pane_label, t.question, t.options, t.question_count, t.evidence) == \
        ("terminal", "pane 0", "Pick?", ["A", "B"], 2, "exact")
    assert "Answer in the terminal" in t.detail and t.ask_key is None


def test_a_later_stop_ends_the_permission(root):
    perm(root, offset=10)
    lww(root, "stop", 15, snippet="moved on")
    _, pub = build(root)
    s = view(pub, at(20)).summary
    assert s.awaiting_owner == [] and s.state != "waiting_terminal"


def test_a_limited_permission_is_shown_but_never_sets_waiting_terminal(root):
    perm(root, offset=10, exact=False)
    _, pub = build(root)
    s = view(pub, at(20)).summary
    assert [a.evidence for a in s.awaiting_owner] == ["limited"] and s.state != "waiting_terminal"


def test_worker_permission_notices_are_labelled_by_pane_and_never_waiting_terminal(root):
    _, pub = build(root)
    rows = [row(root, "NEEDS-PERMISSION", "fixture · forge-a p2 — permission needed: Bash", acked=True),
            row(root, "NEEDS-PERMISSION", "fixture · forge-a — permission needed: Read"),
            row(root, "NEEDS-PERMISSION", "fixture · forge-a p0 — permission needed: Edit")]
    s = view(pub, at(20), rows=rows).summary
    assert [a.pane_label for a in s.awaiting_owner] == ["pane 2"]   # ack never dismisses; no-pane row = pane 0 → records only
    assert s.state != "waiting_terminal"
    assert view(pub, at(20), rows=rows, board_fresh=False).summary.awaiting_owner == []


def test_simultaneous_obligations_are_all_kept(root):
    perm(root, offset=10)
    _, pub = build(root)
    rows = [row(root, "NEEDS-PERMISSION", "x · forge-a p3 — permission needed: Bash")]
    s = view(pub, at(20), rows=rows, asks=[ask()]).summary
    assert [a.kind for a in s.awaiting_owner] == ["terminal", "terminal", "ask"]
    assert s.state == "waiting_terminal" and s.awaiting_owner[2].ask_key == "o-" + "a" * 32


def test_an_actionable_ask_is_waiting_owner_and_a_non_actionable_one_is_not(root):
    _, pub = build(root)
    assert view(pub, at(20), asks=[ask()]).summary.state == "waiting_owner"
    assert view(pub, at(20), asks=[ask(actionable=False)]).summary.awaiting_owner == []


def test_working_requires_fresh_evidence_within_ten_minutes(root):
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    _, pub = build(root)
    assert view(pub, at(120)).summary.state == "working"
    stale = view(pub, at(900)).summary
    assert stale.state == "unknown"
    assert stale.activity == "Turn started at %s · current activity unconfirmed." % \
        datetime.datetime.fromtimestamp(at(0), datetime.timezone.utc).strftime("%H:%M")
    lww(root, "notify", 880, session_id=SID, session_created=str(CREATED), emitted_at_precise=iso(880))
    _, pub = build(root)
    assert view(pub, at(900)).summary.state == "unknown"                   # a notification is not work evidence
    renewed = view(pub, at(900), feed=[event("DISPATCH", 890)]).summary  # a fresh session-proved event is
    assert renewed.state == "working" and renewed.fresh


def test_a_harness_turn_never_reports_working(root):
    turn(root, 1, owner="done", assistant="ok")
    c = turn(root, 2, state="working", origin="harness", started=5)
    current(root, c)
    _, pub = build(root)
    assert view(pub, at(10)).summary.state == "idle"


def test_queued_then_idle(root):
    dispatch(root, "q1", offset=1)
    _, pub = build(root)
    s = view(pub, at(5)).summary
    assert s.state == "queued" and s.queued_count == 1
    turn(root, 1, origin="dispatch", dispatch_ids=["q1"], started=2, assistant="done")
    _, pub = build(root)
    s = view(pub, at(5)).summary
    assert s.state == "idle" and s.queued_count == 0 and s.evidence == "exact"


@pytest.mark.parametrize("condition,fresh,expected", [
    ("SESSION-QUEUED", True, ("unknown", "Awaiting delivery confirmation.")),
    ("SESSION-QUEUED", False, ("unknown", "No exact orchestrator activity recorded yet.")),
    ("SESSION-DONE", True, ("idle", "Idle (legacy watcher evidence).")),
])
def test_legacy_watcher_hints_apply_only_without_writer_evidence_and_with_a_fresh_board(root, condition, fresh, expected):
    _, pub = build(root)
    s = view(pub, at(5), rows=[row(root, condition)], board_fresh=fresh).summary
    assert (s.state, s.activity) == expected and s.evidence != "exact"


def test_legacy_session_working_needs_a_fresh_prompt(root):
    lww(root, "prompt", 100, prompt_snippet="hi")
    _, pub = build(root)
    assert view(pub, at(200), rows=[row(root, "SESSION-WORKING")]).summary.state == "working"
    assert view(pub, at(2000), rows=[row(root, "SESSION-WORKING")]).summary.state == "unknown"


def test_writer_evidence_beats_the_board(root):
    turn(root, 1, owner="x", assistant="done")
    _, pub = build(root)
    assert view(pub, at(5), rows=[row(root, "SESSION-QUEUED")]).summary.state == "idle"


def test_a_conversational_question_sets_and_clears_by_the_rules(root):
    turn(root, 1, owner="plan?", assistant="Which one?", question=True, started=0)
    _, pub = build(root)
    s = view(pub, at(5)).summary
    assert s.state == "waiting_owner"
    (m,) = s.awaiting_owner
    assert m.kind == "message" and m.text == "May be waiting for your reply." and m.question == "Which one?"
    # a harness turn start or a NON-seat dispatch turn start never clears it
    turn(root, 2, state="working", origin="harness", started=3)
    dispatch(root, "other", offset=3.5, sender="codex-a")
    turn(root, 3, state="working", origin="dispatch", dispatch_ids=["other"], started=4)
    _, pub = build(root)
    assert view(pub, at(6)).summary.awaiting_owner[0].kind == "message"
    # a seat dispatch queued after the question is noted, not treated as a reply
    (root / ".dev/attention/turns" / ("turn.%s.json" % cid(3))).unlink()
    dispatch(root, "reply", offset=5)
    _, pub = build(root)
    m = view(pub, at(6)).summary.awaiting_owner[0]
    assert m.detail == "A reply is queued; delivery not yet confirmed."
    # a later terminal turn start clears it
    turn(root, 4, state="working", owner="answering", started=7)
    _, pub = build(root)
    assert all(a.kind != "message" for a in view(pub, at(8)).summary.awaiting_owner)


def test_stage_progress_running_returned_pending_and_completed(root):
    _, pub = build(root)
    facts = pending()
    running = view(pub, at(100), facts=facts, feed=[event("DISPATCH", 50)]).summary.progress
    assert running.phase == "running" and running.text.startswith("coding is running for alpha on codex-a")
    returned = view(pub, at(100), facts=facts, feed=[event("CALLBACK", 60), event("DISPATCH", 50)]).summary.progress
    assert returned.phase == "returned" and returned.text == "coding returned · stage result pending"
    for feed in ([event("DISPATCH", -30)],                            # an earlier run of the stage
                 [event("DISPATCH", 50, proof=False)],                 # no session proof
                 [event("DISPATCH", 50, stage="qa")],                  # another stage
                 [event("DISPATCH", 50, pending_ts="2020-01-01T00:00:00Z")]):  # bound to another run
        p = view(pub, at(100), facts=facts, feed=feed).summary.progress
        assert p.phase == "pending" and p.text == "coding is pending · running status unconfirmed."
    done = view(pub, at(100), facts=StageFacts(active_pipeline="alpha", last_stage_completed="qa")).summary.progress
    assert done.phase == "completed"


def test_stage_progress_is_shown_in_every_state(root):
    perm(root, offset=10)
    _, pub = build(root)
    s = view(pub, at(20), facts=pending(), feed=[event("DISPATCH", 15)]).summary
    assert s.state == "waiting_terminal" and s.progress.phase == "running"


def test_stage_progress_survives_feed_eviction(root):
    index, pub = build(root)
    facts = pending()
    feed = index.note_milestones([event("DISPATCH", 50)])
    assert view(pub, at(100), facts=facts, feed=feed).summary.progress.phase == "running"
    later = index.note_milestones([])                    # the bounded feed rotated the event out
    assert [e.entry_id for e in later] == ["eDISPATCH50"]
    assert view(pub, at(100), facts=facts, feed=later).summary.progress.phase == "running"
    unproved = orch.ConversationIndex(session=sess(root))
    assert unproved.note_milestones([event("DISPATCH", 50, proof=False)])[0].entry_id == "eDISPATCH50"
    assert unproved.note_milestones([]) == []           # an unproved event is never stored
    old = orch.ConversationIndex(session=sess(root))
    old.note_milestones([event("DISPATCH", -30)])                 # an earlier run of the stage
    assert view(pub, at(100), facts=facts, feed=old.note_milestones([])).summary.progress.phase == "pending"
    for n in range(orch.MILESTONES_MAX + 5):
        index.note_milestones([event("CALLBACK", n, stage="s%d" % n)])
    assert len(index.milestones) == orch.MILESTONES_MAX


def test_an_ambiguous_stop_is_not_reattached_through_the_legacy_reply(root):
    dispatch(root, "d2", offset=1)
    turn(root, 1, state="incomplete", origin="dispatch", dispatch_ids=["d2"], started=2,
         incomplete_reason="ambiguous-stop")
    turn(root, 2, origin="unmatched_stop", assistant="B1 text", association="unresolved", started=3)
    payload(root, P + "response.d2.txt", "B1 text")          # legacy LWW attribution of the same text
    _, pub = build(root)
    hits = [m for m in page(pub).messages if m.text == "B1 text"]
    assert len(hits) == 1 and hits[0].association == "unresolved" and hits[0].dispatch_ids == []


def test_an_automation_dispatch_turn_neither_sets_nor_clears_the_question(root):
    dispatch(root, "bot", offset=1, sender="forge-bridge")
    turn(root, 1, origin="dispatch", dispatch_ids=["bot"], assistant="Proceed?", question=True, started=2)
    _, pub = build(root)
    assert not [a for a in view(pub, at(10)).summary.awaiting_owner if a.kind == "message"]
    turn(root, 2, owner="plan?", assistant="Which one?", question=True, started=4)
    dispatch(root, "bot2", offset=6, sender="forge-bridge")
    turn(root, 3, origin="dispatch", dispatch_ids=["bot2"], assistant="Done.", started=7)
    _, pub = build(root)
    (m,) = [a for a in view(pub, at(10)).summary.awaiting_owner if a.kind == "message"]
    assert m.question == "Which one?"                          # the automation turn did not clear it


def test_long_ask_and_stage_text_are_clipped_not_fatal(root):
    _, pub = build(root)
    long = ask().model_copy(update={"question_text": "x" * 10240})
    s = view(pub, at(5), asks=[long]).summary
    (a,) = [x for x in s.awaiting_owner if x.kind == "ask"]
    assert len(a.question) == 4096 and s.state == "waiting_owner"
    p = view(pub, at(100), facts=pending(), feed=[event("DISPATCH", 50, worker="w" * 500)]).summary.progress
    assert p.phase == "running" and len(p.text) == 400


def test_summary_and_transcript_agree_on_accepted(root):
    dispatch(root, "dd", delivery="queued")
    lww(root, "prompt", 2, session_id=SID, session_created=str(CREATED), dispatch_ids=["dd"],
        prompt_snippet="do [dispatch_id:dd]")          # accepted via the prompt record (no turn, e.g. lock timeout)
    _, pub = build(root)
    assert [m.delivery for m in page(pub).messages if m.message_id == "d:dd"] == ["accepted"]
    assert view(pub, at(5)).summary.queued_count == 0


def test_a_harness_turns_reply_is_the_latest_update_when_it_is_newest(root):
    turn(root, 1, owner="q", assistant="real reply", started=0)
    turn(root, 2, origin="harness", assistant="background result", started=5)
    _, pub = build(root)
    assert view(pub, at(10)).summary.latest_update.text == "background result"
    turn(root, 3, owner="next", assistant="newer reply", started=8)
    _, pub = build(root)
    assert view(pub, at(10)).summary.latest_update.text == "newer reply"


def test_an_unpaired_reply_never_raises_a_question(root):
    # A mid-turn harness prompt left the owner turn unpaired (hook default): the reply is an
    # unmatched_stop whose question can neither set nor clear the conversational question.
    turn(root, 1, state="incomplete", owner="which file?", started=0, incomplete_reason="ambiguous-stop")
    turn(root, 2, origin="unmatched_stop", assistant="Which one?", question=True,
         association="unresolved", started=2)
    _, pub = build(root)
    s = view(pub, at(10)).summary
    assert not [a for a in s.awaiting_owner if a.kind == "message"]
    assert s.latest_update.association == "unresolved"


def test_current_permission_files_are_read_first(root, monkeypatch):
    perm(root, offset=10)
    c = turn(root, 1, state="working", owner="go")
    current(root, c)
    path = root / ".dev/attention/turns" / ("current.%s.json" % orch.inc_key(str(root), "forge-a", SID, str(CREATED)))
    rec = json.loads(path.read_text()); rec["open_perms"] = ["perm.forge-a.0000000a.json"]; path.write_text(json.dumps(rec))
    real = orch.readers.rotating_names
    monkeypatch.setattr(orch.readers, "rotating_names",
                        lambda p, n, k: [] if k.startswith("orch:") else real(p, n, k))
    pub = orch.ConversationIndex(session=sess(root)).refresh()      # ONE tick, rotation blind
    assert len(pub.perms) == 1 and view(pub, at(20)).summary.state == "waiting_terminal"
    rec["open_perms"] = ["../escape.json", "perm.other.0000000a.json"]; path.write_text(json.dumps(rec))
    assert orch.ConversationIndex(session=sess(root)).refresh().perms == ()  # foreign/escaping names ignored


def test_latest_update_and_last_completed_turn(root):
    turn(root, 1, owner="q", assistant="z" * 10000, started=0)
    _, pub = build(root)
    lu = view(pub, at(5)).summary.latest_update
    assert len(lu.text.encode()) <= 4096 and lu.text_state.value == "truncated" and not lu.predates_open_turn
    c = turn(root, 2, state="working", owner="next", started=10)
    current(root, c)
    _, pub = build(root)
    assert view(pub, at(12)).summary.latest_update.predates_open_turn


def test_latest_update_falls_back_to_the_legacy_reply(root):
    payload(root, P + "response.forge-a.txt", "legacy text")
    lww(root, "stop", 5, response_paths=[P + "response.forge-a.txt"], response_dispatch_ids=[])
    _, pub = build(root)
    lu = view(pub, at(6)).summary.latest_update
    assert lu.legacy and lu.text == "legacy text" and lu.association == "legacy"


def test_no_published_index_is_an_unavailable_view():
    v = orch.project_view(None, asks=[], rows=[], facts=StageFacts(), feed=[], board_fresh=True)
    assert v.summary.state == "unknown" and v.transcript_coverage == "loading"


# ── collector + HTTP integration (plan Step 7) ───────────────────────────────


def collector(checkout):
    return Collector(checkout.cfg(), handles=HandleTable(), sampler=BoardSampler(), server_instance="instance",
                     mutations_enabled=True, mutations_detail="")


def test_the_detail_carries_the_view_and_the_transcript_pages_the_same_snapshot(checkout, root):
    turn(root, 1, owner="hi", assistant="hello")
    c = collector(checkout)
    c._publish(Inventory(sessions=[sess(root)]))
    key, detail = next(iter(c.snapshot().details.items()))
    assert detail.orchestrator is not None and detail.orchestrator.transcript_messages == 2
    p = c.transcript(key, None)
    assert p.transcript_revision == detail.orchestrator.transcript_revision
    assert [m.text for m in p.messages] == ["hi", "hello"]


def test_recreation_discards_the_index_and_its_cursors(checkout, root):
    for n in range(25):
        dispatch(root, "r%02d" % n, offset=n)
    c = collector(checkout)
    c._publish(Inventory(sessions=[sess(root)]))
    key = next(iter(c.snapshot().details))
    cursor = c.transcript(key, None).older_cursor
    later = int(time.time()) - 60
    c._publish(Inventory(sessions=[sess(root, sid="$9", created=later)]))
    new_key = next(iter(c.snapshot().details))
    assert new_key != key and len(c._orch) == 1
    with pytest.raises(HandleError) as err:
        c.transcript(key, cursor)
    assert err.value.code == "unknown_session"
    with pytest.raises(HandleError) as err:
        c.transcript(new_key, cursor)
    assert err.value.code == "cursor_invalid"
    assert c.transcript(new_key, None).messages == []                   # old incarnation's records excluded


def test_a_deferred_session_keeps_its_last_view_marked_stale(checkout, root):
    sessions = [sess(root, name="forge-%d" % n, sid="$%d" % (n + 10)) for n in range(9)]
    c = collector(checkout)
    c._publish(Inventory(sessions=sessions))
    c._publish(Inventory(sessions=sessions))
    states = [d.orchestrator.collection for d in c.snapshot().details.values() if d.orchestrator]
    assert "stale" in states and "ok" in states


def test_an_unavailable_inventory_retains_the_last_view(checkout, root):
    turn(root, 1, owner="hi", assistant="hello")
    c = collector(checkout)
    c._publish(Inventory(sessions=[sess(root)]))
    before = next(iter(c.snapshot().details.values())).orchestrator
    c._publish(Inventory(state="unavailable", detail="timeout"))
    after = next(iter(c.snapshot().details.values())).orchestrator
    assert after == before


def test_a_delivery_rewrite_yields_one_feed_entry_and_one_response_card(checkout, root):
    dispatch(root, "dd", delivery="unconfirmed")
    payload(root, P + "response.dd.txt", "the reply")
    c = collector(checkout)
    c._publish(Inventory(sessions=[sess(root)]))
    path = root / ".dev/attention/dispatch-dd.json"
    rec = json.loads(path.read_text()); rec.update(delivery="queued", delivery_at=iso(1)); path.write_text(json.dumps(rec))
    c._publish(Inventory(sessions=[sess(root)]))
    detail = next(iter(c.snapshot().details.values()))
    assert len([e for e in detail.feed if e.detail.get("dispatch_id") == "dd"]) == 1
    assert len([r for r in detail.responses if r.dispatch_id == "dd"]) == 1


def test_the_handle_table_survives_concurrent_issue_and_resolve():
    table = HandleTable(maxsize=64)
    errors = []

    def worker(n):
        try:
            for i in range(3000):
                key = table.issue("transcript-cursor", KEY, "%d-%d" % (n, i), "v")
                try:
                    table.resolve(key)
                except HandleError:
                    pass                                   # evicted by another thread: fine
        except Exception as exc:                           # RuntimeError = corrupted OrderedDict
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_an_open_fresh_turn_reads_working_even_with_an_ask_outstanding(root):
    """Operator decision O4: Working outranks an outstanding ask while the turn is fresh; the ask
    stays listed. Once the turn is stale the ask is the headline again (never Unknown), and a
    pane-0 terminal dialog still outranks Working."""
    c = turn(root, 1, state="working", owner="go", started=0)
    current(root, c)
    _, pub = build(root)
    s = view(pub, at(30), asks=[ask()]).summary
    assert s.state == "working" and "also waiting for your reply" in s.activity
    assert [a.kind for a in s.awaiting_owner] == ["ask"]
    assert view(pub, at(30)).summary.activity == "Working on your request."
    assert view(pub, at(11 * 60), asks=[ask()]).summary.state == "waiting_owner"
    perm(root, offset=20)
    _, pub = build(root)
    assert view(pub, at(30), asks=[ask()]).summary.state == "waiting_terminal"


def test_only_the_newest_pane0_dialog_is_an_obligation(root):
    """A pane has one open dialog. A denied request is never archived by posttooluse, so its
    record outlives the dialog; a newer request must replace it, not stack beside it."""
    perm(root, offset=10, question="Denied earlier?", h="0000000a")
    perm(root, offset=40, question="Open now?", h="0000000b")
    _, pub = build(root)
    v = view(pub, at(60))
    terminal = [a for a in v.summary.awaiting_owner if a.kind == "terminal"]
    assert [a.question for a in terminal] == ["Open now?"]
    assert v.summary.state == "waiting_terminal"


def test_injected_by_is_projection_neutral_in_both_real_projections(checkout, root):
    captures=[
      turn(root,801,origin="terminal",owner="ordinary owner turn"),
      turn(root,802,origin="terminal",owner="FORGE_DONE: qa — complete"),
      turn(root,803,origin="terminal",owner="FORGE_BLOCKED: qa — waiting"),
      turn(root,804,origin="terminal",owner="FORGE_PARKED: qa — later"),
    ]
    live=sess(root); inventory=Inventory(sessions=[live])
    baseline_collector=collector(checkout); baseline_collector._publish(inventory)
    key=next(iter(baseline_collector.snapshot().details))
    transcript_before=baseline_collector.transcript(key,None).model_dump_json()
    _,published_before=build(root); view_before=view(published_before,at(90)).model_dump_json()
    original={}
    for capture in captures:
        path=root/".dev/attention/turns"/("turn.%s.json"%capture)
        original[capture]=path.read_bytes()
        record=json.loads(original[capture]); record["injected_by"]="forge-bridge"
        path.write_text(json.dumps(record))
    tagged_collector=collector(checkout); tagged_collector._publish(inventory)
    tagged_key=next(iter(tagged_collector.snapshot().details))
    transcript_after=tagged_collector.transcript(tagged_key,None).model_dump_json()
    _,published_after=build(root); view_after=view(published_after,at(90)).model_dump_json()
    assert transcript_after==transcript_before
    assert view_after==view_before
    for capture in captures:
        record=json.loads((root/".dev/attention/turns"/("turn.%s.json"%capture)).read_text())
        assert record.pop("injected_by")=="forge-bridge"
        assert record==json.loads(original[capture])


def test_the_harness_tag_matches_the_hook_copy():
    """LOCKSTEP from the web side. tests/forge-cc/run.sh T-OV-HARNESS-LOCKSTEP lands in Commit 1,
    two commits before this module exists, so it can only compare the web copy when present; this
    test makes the web copy's agreement with the hook unconditional from Commit 3 on."""
    import ast
    import re
    hook = Path(__file__).resolve().parents[3] / "bin" / "forge-cc-hook"
    m = re.search(r"_HARNESS_TAG = re\.compile\(\s*((?:r?'[^']*'\s*)+)\)", hook.read_text(encoding="utf-8"))
    assert m, "hook _HARNESS_TAG not found"
    hook_pattern = "".join(ast.literal_eval(p) for p in re.findall(r"r?'[^']*'", m.group(1)))
    assert hook_pattern == orch._HARNESS_TAG.pattern
