"""command-center-orchestrator-view: conversation index, transcript pages, Summary projection."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import subprocess
import sys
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
from forge_web.sampler import BoardOutcome, BoardSampler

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


def current(root, c, state="working", sid=SID, created=None, name="forge-a", offset=0.0):
    created = str(created if created is not None else CREATED)
    key = orch.inc_key(str(root), name, sid, created)
    write_json(root / ".dev/attention/turns" / ("current.%s.json" % key),
               {"schema": "cc-orchestrator-current/1", "kind": "orchestrator-current", "root": str(root),
                "session": name, "session_id": sid, "session_created": created, "capture_id": c,
                "state": state, "updated_at": iso(offset), "recent": [{"capture_id": c, "turn_id": None}]})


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


def view(pub, now, *, asks=(), rows=(), facts=None, feed=(), board_fresh=True,
         handles=None, session_key=None):
    return orch.project_view(pub, asks=list(asks), rows=list(rows), facts=facts or StageFacts(),
                             feed=list(feed), board_fresh=board_fresh, now=now,
                             handles=handles, session_key=session_key)


def row(root, condition, msg="m", acked=False):
    return BoardItem(condition=condition, row_class="hot", msg=msg, root=str(root), session="forge-a", acked=acked)


def event(kind, offset, *, slug="alpha", stage="coding", proof=True, worker="codex-a", pending_ts=None):
    detail = {"stage": stage, "worker": worker}
    if pending_ts:
        detail["pending_timestamp"] = pending_ts
    return FeedEntry(entry_id="e%s%s" % (kind, offset), source=FeedSource.EVENT_LOG, kind=kind,
                     observed_at=iso(offset), occurred_at=iso(offset)[:19] + "Z", text=kind,
                     slug=slug, stage=stage, session_proof=proof, detail=detail)


def perm(root, *, offset=0.0, exact=True, question="Pick?", options=("A", "B"), h="0000000a",
         question_count=2, multi_select=False, tool_name="AskUserQuestion"):
    rec = {"schema": "cc-attention/1", "event": "permissionrequest", "variant": "permission",
           "session": "forge-a", "root": str(root), "pane_index": "0", "role": "orchestrator",
           "emitted_at": iso(offset)[:19] + "Z", "state": "needs-input", "tool_name": tool_name,
           "command": "", "command_hash": "00000000", "question_snippet": question,
           "question_options": list(options), "question_count": question_count,
           "multi_select": multi_select}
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


def test_a_single_option_askuserquestion_is_answerable_with_a_dialog_id(root):
    perm(root, offset=10, options=("Yes",), question_count=1)
    _, pub = build(root)
    handles = HandleTable()
    v = view(pub, at(20), handles=handles, session_key=KEY)
    (t,) = v.summary.awaiting_owner
    assert t.answerable is True
    assert t.dialog_id is not None
    ref = handles.resolve(t.dialog_id, expect_kind="terminal_dialog")
    assert ref.session_key == KEY


def test_dialog_id_is_absent_without_handles_even_when_answerable(root):
    perm(root, offset=10, options=("Yes",), question_count=1)
    _, pub = build(root)
    (t,) = view(pub, at(20)).summary.awaiting_owner
    assert t.answerable is True and t.dialog_id is None


@pytest.mark.parametrize("field,value", [
    ("question_count", 2),            # more than one question
    ("multi_select", True),           # multi-select
    ("tool_name", "Bash"),            # not AskUserQuestion
    ("exact", False),                 # identity not exact
    ("options", ()),                  # zero options
])
def test_an_unanswerable_dialog_never_gets_a_dialog_id(root, field, value):
    kwargs = {"offset": 10, "options": ("Yes",), "question_count": 1, field: value}
    perm(root, **kwargs)
    _, pub = build(root)
    handles = HandleTable()
    (t,) = view(pub, at(20), handles=handles, session_key=KEY).summary.awaiting_owner
    assert t.answerable is False and t.dialog_id is None


def test_a_later_stop_ends_the_permission(root):
    perm(root, offset=10)
    lww(root, "stop", 15, snippet="moved on")
    _, pub = build(root)
    s = view(pub, at(20)).summary
    assert s.awaiting_owner == [] and s.state != "waiting_terminal"


def test_a_later_prompt_ends_the_permission(root):
    # Finding 1a, display side: an Esc-interrupted dialog emits no Stop, but the owner's next
    # prompt proves it is gone.
    perm(root, offset=10)
    lww(root, "prompt", 15, session_id=SID, session_created=str(CREATED), prompt_snippet="next")
    _, pub = build(root)
    s = view(pub, at(20)).summary
    assert s.awaiting_owner == [] and s.state != "waiting_terminal"


# ── live_terminal_perm (the action's narrow, fresh re-read — command-center-terminal-answer) ──


def test_live_terminal_perm_reads_the_newest_answerable_record_fresh(root):
    perm(root, offset=10, options=("Yes",), question_count=1)
    found = orch.live_terminal_perm(sess(root))
    assert found is not None
    assert found["_identity"] == "exact" and found["question_options"] == ["Yes"]


def test_live_terminal_perm_is_none_once_a_later_stop_lands(root):
    perm(root, offset=10, options=("Yes",), question_count=1)
    lww(root, "stop", 15, snippet="moved on")
    assert orch.live_terminal_perm(sess(root)) is None


def test_live_terminal_perm_is_none_for_another_session(root):
    perm(root, offset=10, options=("Yes",), question_count=1)
    assert orch.live_terminal_perm(sess(root, name="forge-b")) is None


def test_live_terminal_perm_picks_the_newest_of_several_records(root):
    perm(root, offset=5, options=("Yes",), question_count=1, h="00000001")
    perm(root, offset=10, options=("No",), question_count=1, h="00000002")
    found = orch.live_terminal_perm(sess(root))
    assert found is not None and found["question_options"] == ["No"]


def test_live_terminal_perm_is_none_once_a_later_prompt_lands(root):
    # Finding 1a: an Esc-interrupted dialog emits no Stop and completes no turn, but the
    # owner's NEXT prompt proves it is gone — `live_terminal_perm` must see that too, exactly
    # as `project_view`'s display gate does.
    perm(root, offset=10, options=("Yes",), question_count=1)
    lww(root, "prompt", 15, session_id=SID, session_created=str(CREATED), prompt_snippet="next")
    assert orch.live_terminal_perm(sess(root)) is None


def test_live_terminal_perm_ignores_a_limited_identity_prompt(root):
    perm(root, offset=10, options=("Yes",), question_count=1)
    lww(root, "prompt", 15, prompt_snippet="next")              # no session_id/session_created
    found = orch.live_terminal_perm(sess(root))
    assert found is not None


def test_live_terminal_perm_is_none_once_the_turn_completes(root):
    # Finding 1b: the re-check must apply the same turn-completion ("last_done") exclusion the
    # display uses, via the cheap `turns/current` read (no full conversation index needed).
    perm(root, offset=10, options=("Yes",), question_count=1)
    c = turn(root, 1, state="complete", started=11, completed=12)
    current(root, c, state="complete", offset=15)
    assert orch.live_terminal_perm(sess(root)) is None


def test_live_terminal_perm_survives_a_still_working_current(root):
    perm(root, offset=10, options=("Yes",), question_count=1)
    c = turn(root, 1, state="working", started=11)
    current(root, c, state="working", offset=15)
    found = orch.live_terminal_perm(sess(root))
    assert found is not None


def test_live_terminal_perm_ignores_a_loosely_named_perm_file(root):
    # Finding 5: mirror `_load_perm`'s exact filename regex, not a bare glob. The stray file is
    # NEWER and carries different options; if it were not excluded by name it would win.
    perm(root, offset=10, options=("Yes",), question_count=1)
    perm(root, offset=20, options=("No",), question_count=1, h="not-a-valid-hex-suffix")
    found = orch.live_terminal_perm(sess(root))
    assert found is not None and found["question_options"] == ["Yes"]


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


@pytest.mark.parametrize(("source", "description"), [
    ("screen", "Seen on screen."),
    ("unknown-screen", "Screen not recognised."),
    ("notification", "Reported by a notification."),
])
def test_pane_zero_display_only_sources_clear_with_the_next_fresh_board(root, source, description):
    _, pub = build(root)
    prompt = row(root, "NEEDS-PERMISSION").model_copy(update={
        "pane": "0", "window": "0", "pane_id": "%10", "source": source,
        "prompt_text": "Terminal gate is open.",
    })
    summary = view(pub, at(20), rows=[prompt]).summary
    assert summary.state == "waiting_terminal"
    [obligation] = summary.awaiting_owner
    assert (obligation.pane_label, obligation.evidence, obligation.text, obligation.detail) == (
        "pane 0", source, "Terminal gate is open.", description,
    )
    assert obligation.answerable is False and obligation.dialog_id is None
    assert view(pub, at(21), rows=[prompt], board_fresh=False).summary.awaiting_owner == []
    next_summary = view(pub, at(22)).summary
    assert next_summary.awaiting_owner == [] and next_summary.state != "waiting_terminal"


def test_retired_pane_zero_record_does_not_revive_an_older_dialog(root):
    perm(root, offset=10, h="0000000a", question="Older?")
    perm(root, offset=11, h="0000000b", question="Latest?", question_count=1)
    _, pub = build(root)
    path = root / ".dev/attention/perm.forge-a.0000000b.json"
    retired = {"session": "forge-a", "pane": "0", "emitted_at": iso(11), "file": str(path)}
    kwargs = {"asks": [], "rows": [], "facts": StageFacts(), "feed": [], "now": at(20)}
    fresh = orch.project_view(pub, **kwargs, board_fresh=True, retired_records=[retired]).summary
    assert fresh.awaiting_owner == [] and fresh.state != "waiting_terminal"
    stale = orch.project_view(pub, **kwargs, board_fresh=False, retired_records=[retired]).summary
    [obligation] = stale.awaiting_owner
    assert obligation.question == "Latest?" and obligation.answerable
    wrong_stamp = {**retired, "emitted_at": iso(10)}
    fresh_again = orch.project_view(pub, **kwargs, board_fresh=True, retired_records=[wrong_stamp]).summary
    assert [item.question for item in fresh_again.awaiting_owner] == ["Latest?"]


def test_worker_permission_with_typed_pane_zero_in_another_window_is_notice_only(root):
    _, pub = build(root)
    prompt = row(root, "NEEDS-PERMISSION", acked=True).model_copy(update={
        "pane": "0", "window": "1", "pane_id": "%14", "source": "screen",
        "prompt_text": "Trust this folder?",
    })
    summary = view(pub, at(20), rows=[prompt]).summary
    [notice] = summary.awaiting_owner
    assert notice.pane_label == "pane w1.p0"
    assert notice.text == "A worker (w1.p0) is waiting: Trust this folder?"
    assert notice.evidence == "screen" and notice.dialog_id is None and not notice.answerable
    assert summary.state != "waiting_terminal"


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


def _watch_prompt_board(tmp_path, *, checks=2, cwd=None):
    toolkit = Path(__file__).resolve().parents[3]
    pane_pids = tmp_path / "pane-pids.tsv"
    pane_pids.touch()
    env = {"PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
           "HOME": str(tmp_path),
           "FORGE_WATCH_CACHE_DIR": str(tmp_path / "cache"),
           "FORGE_WATCH_CONFIG_DIR": str(tmp_path / "cfg"),
           "FORGE_WATCH_TMUX_LIST": str(tmp_path / "sessions.tsv"),
           "FORGE_WATCH_TMUX_PANE_PIDS": str(pane_pids),
           "FORGE_WATCH_PANE_SCREEN_DIR": str(tmp_path / "pane-screens"),
           "FORGE_WATCH_SINK_CAPTURE": str(tmp_path / "rings"),
           "FORGE_IDLE_PROMPTS_FILE": str(toolkit / "config/idle-prompts.yml")}
    watch = str(toolkit / "bin/forge-watch")
    for _ in range(checks):
        subprocess.run([watch, "check"], cwd=cwd, env=env, check=True, capture_output=True, timeout=10)
    result = subprocess.run([watch, "status", "--board", "--json"], cwd=cwd, env=env,
                            check=True, capture_output=True, text=True, timeout=10)
    return json.loads(result.stdout)


def test_watcher_prompt_rows_reach_command_center(checkout, root, tmp_path):
    fixture = tmp_path / "pane-screens"
    fixture.mkdir()
    (fixture / "panes.tsv").write_text("".join(
        f"forge-a\t0\t{pane}\t%{20 + pane}\t11\t90\t{command}\t{worker}\t{provider}\n"
        for pane, command, worker, provider in (
            (0, "codex", "claude", "codex"), (1, "claude", "claude-opus", ""),
            (2, "claude", "claude-sonnet", ""), (3, "codex", "codex-a", ""),
            (4, "claude", "claude-opus", ""),
        )
    ))
    (fixture / "%20.txt").write_text("Trust this folder?\n› 1. Trust\n  2. Quit\n")
    (fixture / "%21.txt").write_text("Run echo guarded?\n ❯ 1. Yes\n   2. No\n")
    (fixture / "%23.txt").write_text("Unknown terminal form\nChoose a project identifier\n")
    session_list = tmp_path / "sessions.tsv"
    session_list.write_text(f"forge-a\t{root}\t{SID}\t{CREATED}\n")
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    attention = root / ".dev/attention"
    for pane, command in ((1, "echo guarded"), (2, "echo hook-only")):
        digest = hashlib.sha256(command.encode()).hexdigest()
        write_json(attention / f"wperm.forge-a.p{pane}.nodelivery.{digest[:12]}.json", {
            "schema": "cc-attention/1", "event": "permissionrequest", "variant": "worker-permission",
            "session": "forge-a", "root": str(root), "role": "worker", "pane_index": str(pane),
            "emitted_at": now, "tmux_pane": f"%{20 + pane}", "source": "hook", "state": "needs-input",
            "command": command, "command_hash": digest, "tool_name": "Bash",
        })
    write_json(attention / "wnotify.forge-a.p4.json", {
        "schema": "cc-attention/1", "event": "notification", "variant": "worker-notification",
        "session": "forge-a", "root": str(root), "role": "worker", "pane_index": "4",
        "emitted_at": now, "tmux_pane": "%24", "notification_type": "permission_prompt",
        "message": "Allow a background action?",
    })
    board = _watch_prompt_board(tmp_path)
    c = collector(checkout)
    c._apply_board(BoardOutcome.SUCCESS, board, 0, 1.0)
    c._publish(Inventory(sessions=[sess(root)]))
    [detail] = c.snapshot().details.values()
    projected = {item.source: item for item in detail.board_items if item.condition == "NEEDS-PERMISSION"}
    assert len([item for item in detail.board_items if item.condition == "NEEDS-PERMISSION"]) == 5
    assert detail.orchestrator is not None
    summary = detail.orchestrator.summary
    assert summary.state == "waiting_terminal"
    obligations = {item.evidence: item for item in summary.awaiting_owner}
    expected = {
        "screen": ("0", "pane 0", "Trust this folder?"),
        "hook+screen": ("1", "pane p1", "Run echo guarded?"),
        "hook": ("2", "pane p2", "echo hook-only"),
        "unknown-screen": ("3", "pane p3", "Unknown terminal form"),
        "notification": ("4", "pane p4", "Allow a background action?"),
    }
    assert projected.keys() == obligations.keys() == expected.keys()
    for source, (pane, pane_label, text) in expected.items():
        item = projected[source]
        assert (item.pane, item.window, item.pane_id) == (pane, "0", f"%{20 + int(pane)}")
        assert item.prompt_text and text in item.prompt_text
        assert obligations[source].pane_label == pane_label and text in obligations[source].text
        assert not obligations[source].answerable and obligations[source].dialog_id is None


def test_blank_path_watcher_prompt_is_displayed_without_a_session_or_project_handle(checkout, tmp_path):
    fixture = tmp_path / "pane-screens"
    fixture.mkdir()
    other_cwd = tmp_path / "unrelated-checkout"
    other_cwd.mkdir()
    (tmp_path / "sessions.tsv").write_text(f"forge-a\t\t{SID}\t{CREATED}\n")
    (fixture / "panes.tsv").write_text("forge-a\t1\t2\t%40\t11\t90\tcodex\tcodex-b\t\n")
    screen = fixture / "%40.txt"
    screen.write_text("Trust this folder?\n› 1. Trust\n  2. Quit\n")
    board = _watch_prompt_board(tmp_path, checks=1, cwd=other_cwd)
    [row] = [entry for entry in board["hot"] if entry["condition"] == "NEEDS-PERMISSION"]
    assert row["root_path_known"] is False and row["root"] == str(other_cwd)
    c = collector(checkout)
    c._apply_board(BoardOutcome.SUCCESS, board, 0, 1.0)
    c._publish(Inventory())
    snapshot = c.snapshot()
    assert snapshot.fleet.sessions == [] and not snapshot.details and not snapshot.scopes
    [notice] = snapshot.fleet.unattributed_prompt_rows
    assert (notice.session, notice.window, notice.pane, notice.pane_id, notice.source) == (
        "forge-a", "1", "2", "%40", "screen",
    )
    assert "Trust this folder?" in notice.prompt_text
    assert "root" not in notice.model_dump()
    # Even a card matching the watcher's guessed legacy root cannot claim this row.
    c._publish(Inventory(sessions=[sess(other_cwd)]))
    [detail] = c.snapshot().details.values()
    assert not detail.board_items and c.snapshot().fleet.unattributed_prompt_rows == [notice]
    screen.write_text("› What would you like to do?\n")
    board = _watch_prompt_board(tmp_path, checks=0, cwd=other_cwd)
    c._apply_board(BoardOutcome.SUCCESS, board, 0, 1.0)
    c._publish(Inventory())
    assert c.snapshot().fleet.unattributed_prompt_rows == []


def test_collector_applies_pane_zero_retirement_only_on_a_fresh_board(checkout, root):
    offset = time.time() - at() - 10
    perm(root, offset=offset, question_count=1)
    path = root / ".dev/attention/perm.forge-a.0000000a.json"
    retired = {"session": "forge-a", "pane": "0", "emitted_at": iso(offset), "file": str(path)}
    inventory = Inventory(sessions=[sess(root)])
    c = collector(checkout)
    board = {"schema": "cc-board/1", "hot": [], "meta": {"retired_records": [retired]}}
    c._apply_board(BoardOutcome.SUCCESS, {**board, "stale": True}, 0, 1.0)
    c._publish(inventory)
    [detail] = c.snapshot().details.values()
    assert detail.orchestrator is not None
    assert detail.orchestrator.summary.state == "waiting_terminal"
    assert len(detail.orchestrator.summary.awaiting_owner) == 1
    c._apply_board(BoardOutcome.SUCCESS, {**board, "stale": False}, 0, 1.0)
    c._publish(inventory)
    [detail] = c.snapshot().details.values()
    assert detail.orchestrator is not None
    assert detail.orchestrator.summary.state != "waiting_terminal"
    assert detail.orchestrator.summary.awaiting_owner == []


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
    # cc-idle-status-flicker D2: the deferred copy's SOURCES go stale at once; its collection flag
    # only follows on the third consecutive miss (test_nonidle_collection_status_uses_three_miss_hysteresis).
    deferred = [d for d in c.snapshot().details.values()
                if d.orchestrator and all(src.state.value == "stale" for src in d.sources)]
    assert len(deferred) == 1 and deferred[0].orchestrator.collection == "ok"
    assert any(src.state.value == "ok" for d in c.snapshot().details.values() for src in d.sources)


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



# ── cc-idle-status-flicker: queue classification (DC2), log aging (DC3), deferral (DC1) ─────────

TTL = orch.TTL_S
BAD_SENDERS = ["<missing>", "", "   ", " seat", "seat ", 5, None]


def _set_sender(root, did, sender):
    path = root / ".dev/attention" / ("dispatch-%s.json" % did)
    rec = json.loads(path.read_text())
    if sender == "<missing>":
        rec.pop("sender", None)
    else:
        rec["sender"] = sender
    path.write_text(json.dumps(rec))


def _queue_pair(root, q_sender, a_sender, *, q_offset=1.0, a_offset=10.0):
    """An old unmatched queued dispatch `q` and an accepted dispatch `a` (linked by a turn)."""
    dispatch(root, "q", offset=q_offset)
    dispatch(root, "a", offset=a_offset)
    _set_sender(root, "q", q_sender)
    _set_sender(root, "a", a_sender)
    turn(root, 1, origin="dispatch", dispatch_ids=["a"], started=a_offset + 1, assistant="done")
    _, pub = build(root)
    return pub


def _delivery(pub, did):
    return [m.delivery for m in page(pub).messages if m.message_id == "d:" + did]


@pytest.mark.parametrize("a_sender,a_offset,superseded", [
    ("seat", 10.0, True),                   # strictly later, same proved sender
    ("seat", 1.0, False),                   # equal timestamp is not later
    ("seat", 0.0, False),                   # earlier acceptance never supersedes
    ("forge-bridge", 10.0, False),          # a different sender is a different stream
    ("Seat", 10.0, False),                  # exact, case-sensitive equality
])
def test_old_unmatched_queue_is_superseded_only_by_later_same_sender_acceptance(root, a_sender, a_offset, superseded):
    pub = _queue_pair(root, "seat", a_sender, a_offset=a_offset)
    s = view(pub, at(30)).summary
    if superseded:
        assert s.state == "idle" and s.queued_count == 0
    else:
        assert s.state == "queued" and s.queued_count == 1
        assert s.activity == "1 message(s) queued for the orchestrator."
    assert _delivery(pub, "q") == ["queued"] and _delivery(pub, "a") == ["accepted"]   # transcript untouched


@pytest.mark.parametrize("bad", BAD_SENDERS, ids=repr)
@pytest.mark.parametrize("direction", ["queued-bad", "accepted-bad", "both-bad"])
def test_senderless_or_malformed_dispatches_never_share_a_supersession_stream(root, bad, direction):
    q_sender, a_sender = {"queued-bad": (bad, "seat"), "accepted-bad": ("seat", bad),
                          "both-bad": (bad, bad)}[direction]
    pub = _queue_pair(root, q_sender, a_sender)
    s = view(pub, at(30)).summary
    assert s.state == "queued" and s.queued_count == 1, (direction, bad)
    assert _delivery(pub, "q") == ["queued"]
    # TTL independence: an invalid-sender record still ages out on its own valid timestamp.
    expired = view(pub, at(1) + TTL + 1).summary
    assert expired.queued_count == 0 and expired.state == "idle"


def test_senderless_supersession_controls(root):
    pub = _queue_pair(root, "seat", "seat")          # valid same-sender success control
    assert view(pub, at(30)).summary.queued_count == 0
    assert orch._sender_key({"sender": "seat"}) == "seat"
    for bad in BAD_SENDERS:
        rec = {} if bad == "<missing>" else {"sender": bad}
        assert orch._sender_key(rec) is None, repr(bad)


@pytest.mark.parametrize("stamp,now_offset,queued", [
    ("valid", TTL, True),                    # exactly TTL: the boundary stays queued
    ("valid", TTL + 0.5, False),             # strictly after TTL: aged out
    ("valid", TTL + 86400, False),           # older still
    ("valid", 30.0, True),                   # recent
    ("missing", TTL + 86400, True),
    ("malformed", TTL + 86400, True),
    ("future", 30.0, True),                  # a stamp after `now` is not a valid age
])
def test_unmatched_queue_expires_strictly_after_attention_ttl(root, stamp, now_offset, queued):
    offset = 10_000.0 if stamp == "future" else 0.0
    dispatch(root, "q", offset=offset)
    path = root / ".dev/attention/dispatch-q.json"
    rec = json.loads(path.read_text())
    if stamp == "missing":
        rec.pop("dispatched_at"); rec.pop("dispatched_at_precise")
    elif stamp == "malformed":
        rec.update(dispatched_at="yesterday", dispatched_at_precise="not-a-time")
    path.write_text(json.dumps(rec))
    turn(root, 1, assistant="done", started=1)
    _, pub = build(root)
    assert [d["dispatch_id"] for d in pub.dispatches] == ["q"]
    s = view(pub, at(0) + now_offset).summary
    assert (s.queued_count, s.state) == ((1, "queued") if queued else (0, "idle"))


@pytest.mark.parametrize("fixture,expected", [
    ("waiting_terminal", "waiting_terminal"), ("working", "working"), ("waiting_owner", "waiting_owner"),
    ("unknown_open_turn", "unknown"), ("queued", "queued"), ("idle", "idle"),
])
def test_queue_classifier_preserves_nonqueued_state_precedence_and_summary_contract(root, fixture, expected):
    T = TTL + 1000.0                                 # `now` offset: the stale queue below is past TTL
    dispatch(root, "stale", offset=0.0)              # old unmatched queue, never linked
    asks = []
    turn(root, 1, assistant="earlier", started=T - 400)
    if fixture == "waiting_terminal":
        perm(root, offset=T - 10)
    elif fixture == "working":
        c = turn(root, 2, state="working", owner="go", started=T - 30)
        current(root, c)
    elif fixture == "waiting_owner":
        asks = [ask()]
    elif fixture == "unknown_open_turn":
        c = turn(root, 2, state="working", owner="go", started=T - 900)
        current(root, c)
    elif fixture == "queued":
        dispatch(root, "fresh", offset=T - 20)
    _, pub = build(root)
    s = view(pub, at(T), asks=asks).summary
    assert s.state == expected
    assert s.queued_count == (1 if fixture == "queued" else 0)
    dumped = s.model_dump(mode="json")
    assert set(dumped) == set(orch.OrchestratorSummary.model_fields)
    assert isinstance(dumped["queued_count"], int) and isinstance(dumped["awaiting_owner"], list)
    assert _delivery(pub, "stale") == ["queued"]                      # history is never rewritten


# ── DC3 (v6 D4): owner-first seven-day demotion of quiet, callback-less log rows ─────────────────────────

def _log_ts(age_s):
    return datetime.datetime.fromtimestamp(time.time() - age_s, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_log(root, slug, entries):
    import yaml
    path = root / ".dev/proposals" / slug / "forge-log.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"entries": entries}, sort_keys=False))
    return path


def _entry(stage, age_s, **extra):
    rec = {"timestamp": _log_ts(age_s) if isinstance(age_s, (int, float)) else age_s, "stage": stage,
           "from": "claude", "to": "codex-a", "session": "forge-a", "incarnation": str(CREATED),
           "prompt": "x", "response": None}
    rec.update(extra)
    return rec


D7 = 604800


def _session_d4(root):
    return LiveSession("forge-a", str(root), SID, str(CREATED), True)


def _cb_path(root, slug, stage):
    return root / ".dev/forge-tmp/callbacks" / ("%s-%s.forge-a.%s.callback" % (slug, stage, CREATED))


def _cb_text(slug, stage, ts, status="BLOCKED", callback_id="cb-live", worker="codex-a"):
    """Bridge-format bytes: uppercase status, unquoted YAML timestamp, quoted incarnation."""
    return ("slug: %s\nstage: %s\nstatus: %s\nworker: %s\ntimestamp: %s\nsession: forge-a\n"
            "incarnation: \"%s\"\nselected_pending_timestamp: \"%s\"\ncallback_id: %s\n"
            "delivery_id: \"\"\nmessage: callback\n" % (slug, stage, status, worker, ts, CREATED, ts, callback_id))


def _evidence_bytes(root):
    out = {}
    for base in (root / ".dev/proposals", root / ".dev/forge-tmp/callbacks"):
        for p in sorted(base.rglob("*")):
            if p.is_file() and not p.is_symlink():
                out[str(p.relative_to(root))] = p.read_bytes()
    return out


def _project_one(checkout, root):
    (root / ".dev/forge-context.forge-a.yml").write_text("active_pipeline: alpha\n")
    turn(root, 1, owner="hi", assistant="done")
    c = collector(checkout)
    c._publish(Inventory(sessions=[sess(root)]))
    (detail,) = c.snapshot().details.values()
    return c, detail


def _assert_demoted_to_idle(detail):
    facts = detail.stage
    assert facts.current_pending is None and facts.concurrent_pending == []
    assert facts.session_pending_stage is None
    s = detail.orchestrator.summary
    assert s.progress is None and s.state == "idle" and s.queued_count == 0


def _overflow_callbacks(root, n=70):
    cdir = root / ".dev/forge-tmp/callbacks"
    for i in range(n):
        (cdir / ("noise-%03d.txt" % i)).write_text("x")


def test_d4_age_boundary_is_projection_scoped(root):
    from forge_web.projection import stage_facts
    now = float(int(time.time()))
    stamp = lambda age: datetime.datetime.fromtimestamp(now - age, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entries = [
        _entry("three-hour", stamp(3 * 3600)),
        _entry("seven-day", stamp(D7)),                               # exact boundary: retained
        _entry("seven-day-plus", stamp(D7 + 1)),                      # strictly older: demoted
        _entry("bad-time", "not-a-time"),
        _entry("zoneless", "2026-01-01T00:00:00"),
        _entry("future", stamp(-60)),
        {k: v for k, v in _entry("missing", 0).items() if k != "timestamp"},
        _entry("delivery", stamp(D7 + 1), delivery_id="delivery-abc"),
        _entry("parked", stamp(D7 + 1), parked_at=stamp(D7), parked_reason="later"),
        _entry("responded", stamp(D7 + 1), response="FORGE_DONE"),
    ]
    common = dict(session=_session_d4(root), session_key=KEY, handles=HandleTable(),
                  logs={"alpha": (entries, True)}, context={}, board_rows=[], status_excerpt=None)
    facts = stage_facts(now=now, **common)
    live = {facts.current_pending.stage} | {p.stage for p in facts.concurrent_pending}
    assert live == {"three-hour", "seven-day", "bad-time", "zoneless", "future", "missing", "delivery"}
    assert [p.stage for p in facts.parked] == ["parked"]
    # Without the caller's projection clock D4 does not run: direct callers keep their behaviour.
    unclocked = stage_facts(**common)
    assert "seven-day-plus" in {unclocked.current_pending.stage} | {p.stage for p in unclocked.concurrent_pending}


def test_three_hour_nonparked_deliveryless_log_remains_projected_under_v5(checkout, root):
    import copy
    entries = [
        _entry("old-logonly", 3 * 3600),
        _entry("recent-logonly", 600),
        _entry("old-delivery", 3 * 3600, delivery_id="delivery-abc"),
        _entry("old-parked", 3 * 3600, parked_at=_log_ts(3 * 3600 - 60), parked_reason="later"),
        _entry("old-closed", 3 * 3600, response="FORGE_DONE"),
        _entry("bad-time", "not-a-time"),
    ]
    path = _write_log(root, "alpha", entries)
    raw = path.read_bytes()
    (root / ".dev/forge-context.forge-a.yml").write_text("active_pipeline: alpha\n")
    turn(root, 1, owner="hi", assistant="done")
    c = collector(checkout)
    c._publish(Inventory(sessions=[sess(root)]))
    (detail,) = c.snapshot().details.values()
    facts = detail.stage
    live = {facts.current_pending.stage} | {p.stage for p in facts.concurrent_pending}
    assert live == {"old-logonly", "recent-logonly", "old-delivery", "bad-time"}
    assert [p.stage for p in facts.parked] == ["old-parked"]
    # Non-mutation: YAML bytes, the collector's log cache and its raw entry dicts are unchanged.
    assert path.read_bytes() == raw
    (cache,) = c._log_cache.values()
    cached_entries, clean = cache["alpha"]
    assert clean and [e["stage"] for e in cached_entries] == [e["stage"] for e in entries]
    snapshot = copy.deepcopy(cached_entries)
    c._publish(Inventory(sessions=[sess(root)]))
    assert c._log_cache[next(iter(c._log_cache))]["alpha"][0] == snapshot


def test_a_three_hour_log_only_pending_alone_remains_projected(checkout, root):
    _write_log(root, "alpha", [_entry("old-logonly", 3 * 3600)])
    (root / ".dev/forge-context.forge-a.yml").write_text("active_pipeline: alpha\n")
    turn(root, 1, owner="hi", assistant="done")
    c = collector(checkout)
    c._publish(Inventory(sessions=[sess(root)]))
    (detail,) = c.snapshot().details.values()
    assert detail.stage.current_pending.stage == "old-logonly" and detail.stage.concurrent_pending == []
    s = detail.orchestrator.summary
    assert s.state == "idle" and s.queued_count == 0
    assert s.progress.phase == "pending"
    assert s.progress.text == "old-logonly is pending · running status unconfirmed."


@pytest.mark.parametrize("tree", ["log-only", "empty-subdir", "old-artifact"])
def test_proved_zombie_log_only_residue_demotes_to_idle(checkout, root, tree):
    _write_log(root, "alpha", [_entry("zombie", D7 + 1)])
    if tree == "empty-subdir":
        (root / ".dev/proposals/alpha/evidence").mkdir()
    elif tree == "old-artifact":
        artifact = root / ".dev/proposals/alpha/report.md"
        artifact.write_text("old")
        os.utime(artifact, (time.time() - 3600, time.time() - 3600))
    before = _evidence_bytes(root)
    c, detail = _project_one(checkout, root)
    _assert_demoted_to_idle(detail)
    assert _evidence_bytes(root) == before
    (cache,) = c._log_cache.values()
    assert [e["stage"] for e in cache["alpha"][0]] == ["zombie"]          # cache is unfiltered


@pytest.mark.parametrize("status", ["BLOCKED", "PARKED"])
def test_block_1_aged_blocked_log_only_pending_keeps_actionable_handle(checkout, root, status):
    from forge_web import readers
    entry = _entry("review", 3 * 3600)
    _write_log(root, "alpha", [entry])
    cb = _cb_path(root, "alpha", "review")
    cb.write_text(_cb_text("alpha", "review", entry["timestamp"], status=status))
    baseline = readers.callback_binding(str(root), "alpha", entry, "forge-a", str(CREATED))
    assert baseline == ("cb-live", hashlib.sha256(cb.read_bytes()).hexdigest())
    before = _evidence_bytes(root)
    c, detail = _project_one(checkout, root)
    facts = detail.stage
    assert facts.current_pending.stage == "review" and facts.session_pending_stage == "review"
    assert detail.orchestrator.summary.progress is not None
    payload = c.handles.resolve(facts.current_pending.object_key).payload
    assert (payload["callback_id"], payload["callback_sha"]) == baseline
    assert _evidence_bytes(root) == before


@pytest.mark.parametrize("age", [3 * 3600, D7 + 1], ids=["three-hour", "over-seven-days"])
def test_block_2_aged_active_log_only_stage_remains_pending_not_idle(checkout, root, age):
    _write_log(root, "alpha", [_entry("coding", age)])
    artifact = root / ".dev/proposals/alpha/notes.md"
    artifact.write_text("working")
    fresh = time.time() - 599
    os.utime(artifact, (fresh, fresh))
    before = _evidence_bytes(root)
    _c, detail = _project_one(checkout, root)
    assert detail.stage.current_pending.stage == "coding" and detail.stage.session_pending_stage == "coding"
    s = detail.orchestrator.summary
    assert s.state == "idle" and s.queued_count == 0 and s.progress.phase == "pending"
    assert _evidence_bytes(root) == before


def test_zombie_old_unknown_owner_still_reports_ambiguity(checkout, root):
    row = {k: v for k, v in _entry("legacy", D7 + 1).items() if k not in ("session", "incarnation")}
    _write_log(root, "alpha", [row])
    _c, detail = _project_one(checkout, root)
    facts = detail.stage
    assert facts.current_pending is None and facts.session_pending_stage is None
    assert facts.ambiguous is True and facts.running is False
    assert "no provable current session incarnation" in facts.ambiguity_detail


def test_d4_real_root_callback_overflow_and_done_residue_demotes_to_idle(checkout, root):
    from forge_web import readers
    entry = _entry("coding", D7 + 1)
    _write_log(root, "alpha", [entry])
    _overflow_callbacks(root)
    _cb_path(root, "alpha", "coding").write_text(_cb_text("alpha", "coding", entry["timestamp"], status="DONE"))
    assert readers.callback_binding(str(root), "alpha", entry, "forge-a", str(CREATED)) == ("ambiguous", "ambiguous")
    before = _evidence_bytes(root)
    _c, detail = _project_one(checkout, root)
    _assert_demoted_to_idle(detail)
    assert _evidence_bytes(root) == before


@pytest.mark.parametrize("leftover", ["ERROR", "malformed", "invalid_utf8"])
def test_zombie_residue_demotes_with_error_or_invalid_callback_leftover(checkout, root, leftover):
    from forge_web import readers
    entry = _entry("coding", D7 + 1)
    _write_log(root, "alpha", [entry])
    cb = _cb_path(root, "alpha", "coding")
    text = _cb_text("alpha", "coding", entry["timestamp"], status="BLOCKED")
    if leftover == "ERROR":
        cb.write_text(text.replace("BLOCKED", "ERROR"))
    elif leftover == "malformed":
        cb.write_text("unreadable: [")
    else:
        cb.write_bytes(text.encode() + b"\xff")
    assert readers.callback_binding(str(root), "alpha", entry, "forge-a", str(CREATED)) == ("ambiguous", "ambiguous")
    before = _evidence_bytes(root)
    _c, detail = _project_one(checkout, root)
    _assert_demoted_to_idle(detail)
    assert _evidence_bytes(root) == before


@pytest.mark.parametrize("status", ["BLOCKED", "PARKED"])
def test_d4_overflow_exact_blocked_with_leftover_done_retains_fail_closed_pending(checkout, root, status):
    entry = _entry("coding", D7 + 1)
    _write_log(root, "alpha", [entry])
    _overflow_callbacks(root)
    _cb_path(root, "alpha", "coding").write_text(_cb_text("alpha", "coding", entry["timestamp"], status=status))
    sibling = root / ".dev/forge-tmp/callbacks/alpha-coding.forge-a.callback"
    sibling.write_text(_cb_text("alpha", "coding", entry["timestamp"], status="DONE").replace(
        "incarnation: \"%s\"\n" % CREATED, ""))
    before = _evidence_bytes(root)
    c, detail = _project_one(checkout, root)
    assert detail.stage.current_pending.stage == "coding"
    payload = c.handles.resolve(detail.stage.current_pending.object_key).payload
    assert (payload["callback_id"], payload["callback_sha"]) == ("ambiguous", "ambiguous")
    assert _evidence_bytes(root) == before


@pytest.mark.parametrize("status", ["BLOCKED", "PARKED"])
def test_d4_clean_exact_blocked_retains_existing_actionable_handle(checkout, root, status):
    from forge_web import readers
    entry = _entry("coding", D7 + 1)
    _write_log(root, "alpha", [entry])
    cb = _cb_path(root, "alpha", "coding")
    cb.write_text(_cb_text("alpha", "coding", entry["timestamp"], status=status))
    baseline = readers.callback_binding(str(root), "alpha", entry, "forge-a", str(CREATED))
    assert baseline == ("cb-live", hashlib.sha256(cb.read_bytes()).hexdigest())
    c, detail = _project_one(checkout, root)
    assert detail.stage.current_pending.stage == "coding"
    payload = c.handles.resolve(detail.stage.current_pending.object_key).payload
    assert (payload["callback_id"], payload["callback_sha"]) == baseline


# MIN-5: the D4 exact reader's copied parser rules must give the shared parser's verdicts on the
# same bytes. The edit table is the pinned test_callback_schema_and_selection_fail_closed data.
_PINNED_EDITS = ['duplicate_id', 'duplicate_session', 'duplicate_status', 'nested', 'invalid_utf8',
                 'missing_worker', 'missing_selected', 'delivery', 'worker']


def _pinned_bytes(text, change):
    edits = {'duplicate_id': text + 'callback_id: second\n', 'duplicate_session': text + 'session: forge-a\n',
             'duplicate_status': text + 'status: PARKED\n', 'nested': text.replace('worker: codex', 'worker: [codex]'),
             'missing_worker': text.replace('worker: codex\n', ''),
             'missing_selected': text.replace('selected_pending_timestamp: "2026-09-14T10:00:00Z"\n', ''),
             'delivery': text + 'delivery_id: wrong\n', 'worker': text.replace('worker: codex', 'worker: sonnet')}
    return text.encode() + b'\xff' if change == 'invalid_utf8' else edits[change].encode()


_PARITY = (
    [("canonical", True, True), ("parked", True, True), ("bridge_real", True, True),
     ("done", True, False), ("error", True, False)]
    + [(c, False, False) for c in ('duplicate_id', 'duplicate_session', 'duplicate_status', 'nested',
                                    'invalid_utf8', 'missing_worker')]
    + [(c, True, False) for c in ('missing_selected', 'delivery', 'worker')]
    + [("filename_mismatch", False, False), ("session_mismatch", False, False),
       ("incarnation_mismatch", False, False), ("malformed_timestamp", False, False),
       ("selected_differs", True, False)]
)


@pytest.mark.parametrize("case,shared_valid,live", _PARITY, ids=[p[0] for p in _PARITY])
def test_d4_exact_reader_matches_shared_parser_validity_and_live_status_matrix(project_root, case, shared_valid, live):
    from forge_web import readers
    from test_synthesis import canonical_callback
    from test_web_revision import CREATED as PINNED_CREATED
    path, text, entry = canonical_callback(project_root)
    if case in _PINNED_EDITS:
        blob = _pinned_bytes(text, case)
    else:
        blob = {
            "canonical": text, "parked": text.replace("BLOCKED", "PARKED"),
            "bridge_real": ("slug: alpha\nstage: coding\nstatus: BLOCKED\nworker: codex-a\ntimestamp: 2026-09-14T10:00:00Z\n"
                            "session: forge-a\nincarnation: '1700000000'\ncallback_id: cb-real\n"
                            "selected_pending_timestamp: 2026-09-14T10:00:00Z\nmessage: |\n  original\n"),
            "done": text.replace("BLOCKED", "DONE"), "error": text.replace("BLOCKED", "ERROR"),
            "filename_mismatch": text.replace("stage: coding", "stage: review"),
            "session_mismatch": text.replace("session: forge-a", "session: forge-b"),
            "incarnation_mismatch": text.replace('incarnation: "1700000000"', 'incarnation: "1700000001"'),
            "malformed_timestamp": text.replace("timestamp: 2026-09-14T10:00:00Z", "timestamp: not-a-time"),
            "selected_differs": text.replace('selected_pending_timestamp: "2026-09-14T10:00:00Z"',
                                             'selected_pending_timestamp: "2026-09-14T11:00:00Z"'),
        }[case].encode()
    path.write_bytes(blob)
    (shared,) = [r for r in readers.callbacks_for(str(project_root), None) if r.get("_file") == path.name]
    assert (not shared.get("_invalid")) is shared_valid
    try:
        decoded = blob.decode("utf-8")
    except UnicodeDecodeError:
        decoded = None
    private = readers._d4_parse_callback(path.name, decoded) if decoded is not None else None
    assert (private is not None) is shared_valid
    if shared_valid:
        assert {k: private.get(k) for k in ("status", "slug", "stage", "session", "incarnation", "worker")} == \
               {k: shared.get(k) for k in ("status", "slug", "stage", "session", "incarnation", "worker")}
    verdict = readers.d4_exact_callback_evidence(str(project_root), "alpha", entry, "forge-a", PINNED_CREATED)
    assert verdict == (readers.D4_LIVE if live else readers.D4_NOT_LIVE)
    binding = readers.callback_binding(str(project_root), "alpha", entry, "forge-a", PINNED_CREATED)
    if live:
        assert binding[0] == "cb-real"
    else:
        assert binding == ("ambiguous", "ambiguous")
    assert path.read_bytes() == blob


def test_d4_exact_reader_absence_is_not_live_and_unsafe_names_are_unknown(project_root):
    from forge_web import readers
    entry = {"stage": "coding", "to": "codex-a", "timestamp": "2026-09-14T10:00:00Z"}
    assert readers.d4_exact_callback_evidence(str(project_root), "alpha", entry, "forge-a", "1700000000") == readers.D4_NOT_LIVE
    assert readers.d4_exact_callback_evidence(str(project_root), "alpha", {**entry, "stage": "../x"}, "forge-a", "1700000000") == readers.D4_UNKNOWN
    assert readers.d4_exact_callback_evidence(str(project_root), "../alpha", entry, "forge-a", "1700000000") == readers.D4_UNKNOWN


def test_d4_activity_boundaries_quiet_trees_and_fail_visible_cases(root, monkeypatch):
    from forge_web import projection
    now = time.time()
    base = root / ".dev/proposals/alpha"
    budget = lambda: [projection.D4_PROJECTION_BUDGET_S]
    act = lambda: projection._d4_activity(str(root), "alpha", now, budget())
    assert act() == "quiet"                                              # absent tree
    base.mkdir()
    assert act() == "quiet"                                              # empty tree
    (base / "forge-log.yml").write_text("entries: []\n")
    assert act() == "quiet"                                              # log-only (fresh log ignored)
    f = base / "artifact.md"
    f.write_text("x")
    os.utime(f, (now - 600, now - 600))
    assert act() == "quiet"                                              # exactly 600 s: not fresh
    os.utime(f, (now - 599, now - 599))
    assert act() == "fresh"
    os.utime(f, (now + 60, now + 60))
    assert act() == "unknown"                                            # future mtime
    os.utime(f, (now - 3600, now - 3600))
    link = base / "link"
    link.symlink_to(f)
    assert act() == "unknown"                                            # symlink: unsafe node
    link.unlink()
    fifo = base / "pipe"
    os.mkfifo(fifo)
    assert act() == "unknown"                                            # non-regular node
    fifo.unlink()
    locked = base / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        assert act() == "unknown"                                        # unreadable directory
    finally:
        locked.chmod(0o755)
    locked.rmdir()
    assert act() == "quiet"
    assert projection._d4_activity(str(root), "alpha", now, [0.0]) == "unknown"   # aggregate budget spent
    shared = [projection.D4_PROJECTION_BUDGET_S]
    projection._d4_activity(str(root), "alpha", now, shared)
    assert shared[0] < projection.D4_PROJECTION_BUDGET_S                 # each scan draws on the aggregate
    for i in range(projection.D4_SCAN_ENTRY_CAP + 1):
        (base / ("old-%03d" % i)).write_text("")
        os.utime(base / ("old-%03d" % i), (now - 3600, now - 3600))
    assert act() == "unknown"                                            # entry cap exhausted
    for i in range(projection.D4_SCAN_ENTRY_CAP + 1):
        (base / ("old-%03d" % i)).unlink()
    monkeypatch.setattr(projection, "D4_SCAN_BUDGET_S", 0.0)
    assert act() == "unknown"                                            # per-scan budget exhausted


def test_d4_unknown_activity_retains_a_seven_day_plus_row(root):
    from forge_web.projection import stage_facts
    now = time.time()
    base = root / ".dev/proposals/alpha"
    base.mkdir()
    (base / "link").symlink_to(root / ".dev")
    entry = _entry("coding", D7 + 1)
    facts = stage_facts(session=_session_d4(root), session_key=KEY, handles=HandleTable(),
                        logs={"alpha": ([entry], True)}, context={}, board_rows=[], status_excerpt=None, now=now)
    assert facts.current_pending.stage == "coding"


# ── DC1: settled-idle collection status through deferral ─────────────────────────────────────────

def _force_misses(monkeypatch, on):
    from forge_web import collector as module
    monkeypatch.setattr(module, "REGULAR_PROJECTIONS_PER_TICK", 0 if on else 8)


def _target(c):
    (detail,) = c.snapshot().details.values()
    return detail


@pytest.mark.parametrize("progress", ["absent", "completed"])
def test_settled_idle_collection_status_is_stable_through_sustained_deferral_and_recovery(checkout, root, monkeypatch, progress):
    if progress == "completed":
        (root / ".dev/forge-context.forge-a.yml").write_text(
            "active_pipeline: alpha\nlast_stage_completed: coding\nlast_worker: codex-a\n")
    turn(root, 1, owner="hi", assistant="done")
    inv = Inventory(sessions=[sess(root)])
    c = collector(checkout)
    c._publish(inv)
    s = _target(c).orchestrator.summary
    assert s.state == "idle" and s.queued_count == 0 and s.awaiting_owner == []
    assert (s.progress is None) if progress == "absent" else (s.progress.phase == "completed")
    seen = []
    for phase, misses in (("miss", 4), ("refresh", 1), ("miss", 2)):
        _force_misses(monkeypatch, phase == "miss")
        for _ in range(misses):
            c._publish(inv)
            d = _target(c)
            src = {x.state.value for x in d.sources}
            seen.append((phase, d.orchestrator.collection, src))
            assert d.orchestrator.collection == "ok"
            assert d.orchestrator.summary.state == "idle"
            assert (src == {"stale"}) if phase == "miss" else ("stale" not in src)
    assert [p for p, _, src in seen if src == {"stale"}] == ["miss"] * 6      # deferral proved
    assert all("stale" not in src for p, _, src in seen if p == "refresh")     # refresh proved


def test_nonidle_collection_status_uses_three_miss_hysteresis(checkout, root, monkeypatch):
    dispatch(root, "fresh", offset=3500)             # a genuine, recent queued message: not settled
    turn(root, 1, owner="hi", assistant="done")
    inv = Inventory(sessions=[sess(root)])
    c = collector(checkout)
    c._publish(inv)
    assert _target(c).orchestrator.summary.state == "queued"
    _force_misses(monkeypatch, True)
    flags = []
    for _ in range(3):
        c._publish(inv)
        flags.append(_target(c).orchestrator.collection)
    assert flags == ["ok", "ok", "stale"]                                       # positive control
    _force_misses(monkeypatch, False)
    c._publish(inv)
    assert _target(c).orchestrator.collection == "ok"
    _force_misses(monkeypatch, True)
    c._publish(inv)
    assert _target(c).orchestrator.collection == "ok"                          # count was reset
    assert all(x.state.value == "stale" for x in _target(c).sources)


def test_deferral_counts_are_per_physical_session_and_pruned_on_departure(checkout, root, monkeypatch):
    dispatch(root, "fresh", offset=3500)
    first = sess(root)
    c = collector(checkout)
    c._publish(Inventory(sessions=[first]))
    _force_misses(monkeypatch, True)
    c._publish(Inventory(sessions=[first])); c._publish(Inventory(sessions=[first]))
    assert list(c._deferrals.values()) == [2]
    recreated = sess(root, sid="$77")                # same name, new physical identity
    c._publish(Inventory(sessions=[recreated]))
    assert c._deferrals == {}                         # departed identity pruned; the new one is cold
    _force_misses(monkeypatch, False)
    c._publish(Inventory(sessions=[recreated]))
    _force_misses(monkeypatch, True)
    c._publish(Inventory(sessions=[recreated]))
    assert list(c._deferrals.values()) == [1]        # recreation did not inherit the old count
