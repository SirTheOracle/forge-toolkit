"""Orchestrator-centric session view (command-center-orchestrator-view, plan Steps 5-6).

READ-ONLY. Builds, per PHYSICAL session (root + name + `$N` + created), a bounded conversation
index from the writer-owned records under `.dev/attention/` and projects the owner-facing Summary.
Nothing here writes a file, spawns a process or reads a directory on a GET path: the collector
calls `ConversationIndex.refresh()` on its tick and publishes an immutable snapshot; the transcript
route pages that snapshot and reads only the named, validated payload files.

Evidence classes (rule 2): EXACT records carry `session_id` + `session_created` equal to the live
`$N` / creation stamp. LIMITED records carry neither but match name + physical root and are stamped
strictly after creation. Anything else - another incarnation, another root, a stamp at or before
creation - is excluded. A LIMITED record never proves exact identity, current activity or delivery.
"""
from __future__ import annotations

import datetime
import glob
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import readers, transcript_tail
from .discovery import LiveSession
from .handles import HandleError, HandleTable
from .models import (
    AskCard,
    AwaitingOwner,
    BoardItem,
    DeliveryState,
    FeedEntry,
    FeedSource,
    LatestUpdate,
    OrchestratorActivity,
    OrchestratorSummary,
    OrchestratorView,
    StageFacts,
    StageProgress,
    TextState,
    TranscriptMessage,
    TranscriptOrigin,
    TranscriptPage,
    TranscriptRole,
)

# ── bounds (plan Step 6) ─────────────────────────────────────────────────────
NEWEST_PAGE_MESSAGES = 20
NEWEST_PAGE_BYTES = 64 * 1024
OLDER_PAGE_MESSAGES = 100
OLDER_PAGE_BYTES = 512 * 1024
MESSAGE_TEXT_MAX = 64 * 1024
SUMMARY_EXCERPT_BYTES = 4 * 1024
RECORD_MAX = 64 * 1024             # a turn/current/dispatch/prompt/stop/perm record is small
LIVENESS_S = 600
TOOL_OPEN_MAX_S = 900              # G0 M13: unmeasured default
AGENT_TOOL_OPEN_MAX_S = 1800       # F-028: a foreground Agent/Task call may legitimately run long
INFLIGHT_MAX_S = 7200              # G0 M13: unmeasured default
STAGE_WAIT_MAX_S = 1800            # G0 M13: measured stall-table maximum
CAP_PANE_CHURN = False              # G0 M8: status-line part not measured
AGENT_EXIT_SHELLS = frozenset(("zsh",))  # G0 M9
WORK_HARNESS_TAGS = frozenset(("agent-message", "task-notification"))  # G0 M10 fallback
TURN_NAMES_PER_TICK = 64
ATTENTION_NAMES_PER_TICK = 128
INDEX_MAX = 2000                   # per physical session; the coverage note says when it bites
PERM_NAMES_PER_TICK = 16           # current pane-0 permission files (hook pointer list) read FIRST every tick
MILESTONES_MAX = 32                # latest corroborated DISPATCH/CALLBACK per (slug, stage, kind)
PERM_FRESH_S = 7 * 86400           # parity with bin/forge-watch ZOMBIE_AGE_S
TTL_S = float(os.environ.get("FORGE_ATTENTION_TTL_D", "7") or 7) * 86400

CAPTURE_RE = re.compile(r"^t\d{8}T\d{12}Z-[0-9a-f]{8}$")
TURN_NAME_RE = re.compile(r"^turn\.(t\d{8}T\d{12}Z-[0-9a-f]{8})\.json$")
DISPATCH_NAME_RE = re.compile(r"^dispatch-([A-Za-z0-9._-]{1,96})\.json$")   # message_id <= 128
DID_RE = re.compile(r"^[A-Za-z0-9._-]{1,96}$")
SID_RE = re.compile(r"^\$\d+$")
WORKER_PANE_RE = re.compile(r" p(\d+) — ")
SCREEN_DIALOG_DETAIL = {
    "screen": "Seen on screen.",
    "unknown-screen": "Screen not recognised.",
    "notification": "Reported by a notification.",
}
# LOCKSTEP (3 copies): bin/forge-watch _HARNESS_TAG, bin/forge-cc-hook _HARNESS_TAG, here.
# Pinned by tests/forge-cc/run.sh "orchestrator-view: harness tag lockstep".
_HARNESS_TAG = re.compile(
    r'^<(ta«redacted»|task-notification|agent-message|system-reminder'
    r'|command-name|local-command)')

PAYLOAD_DIR = os.path.join(".dev", "attention", "payloads")


def inc_key(root: str, name: str, sid: str, created: str) -> str:
    """LOCKSTEP: bin/forge-cc-hook INC_KEY (the per-incarnation current-reference name)."""
    return hashlib.sha256("\x00".join((root, name, sid, created)).encode("utf-8")).hexdigest()[:16]


def _epoch(stamp: Any) -> float | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.timestamp() if parsed.tzinfo is not None else None


def _iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _hhmm(epoch: float) -> str:
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).strftime("%H:%M")


def _ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%ds ago" % seconds
    if seconds < 3600:
        return "%dm ago" % (seconds // 60)
    if seconds < 86400:
        return "%dh ago" % (seconds // 3600)
    return "%dd ago" % (seconds // 86400)


def clip_utf8(text: str, cap: int) -> tuple[str, bool]:
    raw = text.encode("utf-8")
    if len(raw) <= cap:
        return text, False
    return raw[:cap].decode("utf-8", "ignore"), True


def identity_of(record: Any, session: LiveSession, *stamps: str) -> str | None:
    """'exact' | 'limited' | None (excluded). Rule 2."""
    if not isinstance(record, dict):
        return None
    if record.get("session") != session.name:
        return None
    if os.path.realpath(str(record.get("root") or "")) != os.path.realpath(session.root):
        return None
    sid, created = record.get("session_id"), record.get("session_created")
    for key in ("incarnation", "session_incarnation"):
        if record.get(key) is not None and str(record.get(key)) != session.created:
            return None
    if sid is not None or created is not None:
        if str(sid) == session.session_id and str(created) == session.created:
            return "exact"
        return None
    if not session.created.isdigit():
        return None
    for key in stamps:
        at = _epoch(record.get(key))
        if at is not None:
            return "limited" if at > int(session.created) else None
    return None


def _read_record(path: str) -> tuple[str, Any]:
    result = readers.read_json(path, RECORD_MAX)
    return result.state, (result.data if result.state == "ok" else None)


# ── index items ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Item:
    """One renderable message. Body text is NOT held here; the page read loads it."""

    message_id: str
    role: str
    sender_label: str | None
    payload_rel: str | None          # validated relative path under .dev/attention/payloads
    inline_text: str | None          # only for legacy snippets that have no payload
    text_state: str
    occurred_at: str | None
    epoch: float                     # sort time; legacy unknown times sort by their record mtime
    seq: int                         # 0 = owner/sender side, 1 = assistant side of one turn
    time_uncertain: bool
    order_uncertain: bool
    turn_id: str | None
    dispatch_ids: tuple[str, ...]
    origin: str
    delivery: str | None
    association: str
    turn_state: str | None
    identity: str
    material: str                    # what the revision hashes

    @property
    def sort_key(self) -> str:
        return "%020.6f|%d|%s" % (self.epoch, self.seq, self.message_id)


@dataclass(frozen=True)
class Published:
    """Immutable; swapped by reference. Everything a GET needs and nothing more."""

    root: str
    items: tuple[_Item, ...]
    revision: str
    live: dict[str, Any] | None
    preview_dropped: bool
    preview_as_of: str | None
    coverage: str                    # complete | retained | loading
    coverage_note: str
    epoch: int                       # index generation; a cursor from another epoch is refused
    open_turn: dict[str, Any] | None
    turns: tuple[dict[str, Any], ...]          # validated non-harness turn records, oldest first
    #: completed notification-started turns that carry a reply (O6). Kept OUT of `turns` so they
    #: can never set or clear a question, prove a dispatch link or count as owner activity.
    harness_replies: tuple[dict[str, Any], ...]
    harness_open: bool
    perms: tuple[dict[str, Any], ...]          # validated pane-0 permission records
    notify: dict[str, Any] | None
    prompt: dict[str, Any] | None
    stop: dict[str, Any] | None
    dispatches: tuple[dict[str, Any], ...]
    accepted: frozenset[str] = frozenset()     # dispatch ids the transcript renders as accepted


@dataclass
class ConversationIndex:
    session: LiveSession
    transcript_roots: tuple[Path, ...] = ()
    turns: dict[str, dict[str, Any]] = field(default_factory=dict)     # filename -> record
    dispatches: dict[str, dict[str, Any]] = field(default_factory=dict)
    perms: dict[str, dict[str, Any]] = field(default_factory=dict)
    malformed: set[str] = field(default_factory=set)
    turn_pass_done: bool = False
    attention_pass_done: bool = False
    turn_seen: set[str] = field(default_factory=set)
    attention_seen: set[str] = field(default_factory=set)
    cap_hit: bool = False
    epoch: int = field(default_factory=time.monotonic_ns)
    published: Published | None = None
    preview_cursor: transcript_tail.Cursor | None = None
    #: Plan Step 7 "store only the latest corroborated milestones per run": the newest
    #: session-proved bridge DISPATCH / CALLBACK per (slug, stage, kind), so stage progress
    #: survives the bounded diagnostic feed rotating the event out.
    milestones: dict[tuple[str, str, str], FeedEntry] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return self.session.root + "\x00" + self.session.identity_version

    # -- refresh (collector thread only) ----------------------------------------------------

    def refresh(self) -> Published:
        s = self.session
        adir = os.path.join(s.root, ".dev", "attention")
        tdir = os.path.join(adir, "turns")
        # Priority reads every tick: the current reference, its turn, prompt/stop/notify.
        current = None
        state, rec = _read_record(os.path.join(tdir, "current.%s.json" % inc_key(
            os.path.realpath(s.root), s.name, s.session_id, s.created)))
        if state == "ok" and identity_of(rec, s, "updated_at") == "exact" \
                and rec.get("schema") == "cc-orchestrator-current/1":
            current = rec
            for ref in [current.get("capture_id")] + [r.get("capture_id") for r in
                                                      (current.get("recent") or []) if isinstance(r, dict)]:
                if isinstance(ref, str) and CAPTURE_RE.match(ref):
                    self._load_turn(tdir, "turn.%s.json" % ref)
        # Current permission files FIRST (rule 1: "prioritize ... current permission files"):
        # the hook keeps a bounded pointer list on the current reference, so no directory is
        # listed. Limited (pre-6-field) permission records are still found by the rotation.
        perm_name_re = re.compile(r"^perm\.%s\.[0-9a-f]{8}\.json$" % re.escape(s.name))
        for name in ((current or {}).get("open_perms") or [])[:PERM_NAMES_PER_TICK]:
            if isinstance(name, str) and perm_name_re.match(name):
                self._load_perm(adir, name)           # missing -> dropped by the re-stat below
        # Bounded rotation over turns/ and the top-level attention dir.
        names = readers.rotating_names(tdir, TURN_NAMES_PER_TICK, "turns:" + self.key)
        for name in names:
            self.turn_seen.add(name)
            if TURN_NAME_RE.match(name):
                self._load_turn(tdir, name)
        if len(names) < TURN_NAMES_PER_TICK:
            self._end_pass(self.turns, tdir, self.turn_seen)
            self.turn_pass_done = True
        names = readers.rotating_names(adir, ATTENTION_NAMES_PER_TICK, "orch:" + self.key)
        for name in names:
            self.attention_seen.add(name)
            if DISPATCH_NAME_RE.match(name):
                self._load_dispatch(adir, name)
            elif name.startswith("perm.%s." % s.name) and name.endswith(".json"):   # _load_perm checks the exact name
                self._load_perm(adir, name)
        if len(names) < ATTENTION_NAMES_PER_TICK:
            self._end_pass(self.dispatches, adir, self.attention_seen)
            self._end_pass(self.perms, adir, self.attention_seen)
            self.attention_pass_done = True
        # Re-stat cached perms every tick: a resolved permission (posttooluse archives it) must
        # disappear on the next tick, not after a full rotation.
        for name in list(self.perms):
            if not os.path.isfile(os.path.join(adir, name)):
                self.perms.pop(name, None)
        prompt = self._lww(adir, "prompt")
        stop = self._lww(adir, "stop")
        notify = self._lww(adir, "notify")
        live = None
        live_path = os.path.join(tdir, "live.%s.json" % inc_key(
            os.path.realpath(s.root), s.name, s.session_id, s.created))
        live_state, live_record = _read_record(live_path)
        if (live_state == "ok" and isinstance(live_record, dict)
                and live_record.get("schema") == "cc-orchestrator-live/1"
                and live_record.get("kind") == "orchestrator-live"
                and identity_of(live_record, s, "updated_at") == "exact"):
            live = live_record
        open_capture = (current or {}).get("capture_id") if (current or {}).get("state") == "working" else None
        live_capture = ((live or {}).get("turn") or {}).get("capture_id")
        if live is not None and open_capture and live_capture == open_capture:
            open_turn = self.turns.get("turn.%s.json" % open_capture) or {}
            verified_native = open_turn.get("native_session_id")
            self.preview_cursor = transcript_tail.read(
                self.preview_cursor, live, self.transcript_roots, capture_id=open_capture,
                native_session_id=verified_native if isinstance(verified_native, str) else None)
        else:
            self.preview_cursor = None
        self.published = self._build(current, prompt, stop, notify, live)
        if (current or {}).get("state") != "working":
            self.preview_cursor = None
        return self.published

    def note_milestones(self, entries: list[FeedEntry]) -> list[FeedEntry]:
        """Record the newest corroborated milestones and return the feed for project_view:
        the recent entries newest-first (observation order, unchanged) followed by any stored
        milestone the bounded feed no longer holds."""
        for e in entries:
            if (e.source == FeedSource.EVENT_LOG and e.session_proof
                    and e.kind in ("DISPATCH", "CALLBACK") and e.slug and e.stage):
                k = (e.slug, e.stage, e.kind)
                old = self.milestones.get(k)
                if old is None or (_epoch(e.occurred_at) or 0.0) >= (_epoch(old.occurred_at) or 0.0):
                    self.milestones[k] = e
        if len(self.milestones) > MILESTONES_MAX:
            keep = sorted(self.milestones.items(), key=lambda kv: _epoch(kv[1].occurred_at) or 0.0)
            self.milestones = dict(keep[-MILESTONES_MAX:])
        recent = list(reversed(entries))
        ids = {e.entry_id for e in recent}
        older = sorted((m for m in self.milestones.values() if m.entry_id not in ids),
                       key=lambda m: _epoch(m.occurred_at) or 0.0, reverse=True)
        return recent + older

    def _end_pass(self, cache: dict[str, Any], directory: str, seen: set[str]) -> None:
        # Prune only entries whose file is GONE (an entry merely not yet revisited stays).
        for name in list(cache):
            if name not in seen and not os.path.isfile(os.path.join(directory, name)):
                cache.pop(name, None)
        seen.clear()

    def _admit(self, cache: dict[str, Any], name: str) -> bool:
        if name in cache or len(self.turns) + len(self.dispatches) < INDEX_MAX:
            return True
        self.cap_hit = True
        return False

    def _load_turn(self, tdir: str, name: str) -> None:
        match = TURN_NAME_RE.match(name)
        if not match or not self._admit(self.turns, name):
            return
        state, rec = _read_record(os.path.join(tdir, name))
        if state == "absent":
            self.turns.pop(name, None)
            self.malformed.discard(name)
            return
        if (state != "ok" or not isinstance(rec, dict)
                or rec.get("schema") != "cc-orchestrator-turn/1"
                or rec.get("kind") != "orchestrator-turn"
                or rec.get("capture_id") != match.group(1)
                or str(rec.get("pane_index")) != "0"
                or rec.get("state") not in ("working", "complete", "incomplete")
                or identity_of(rec, self.session, "started_at") != "exact"):
            if state != "ok" or (isinstance(rec, dict) and rec.get("session") == self.session.name):
                self.malformed.add(name)      # ours but invalid: a coverage gap, not silence
            self.turns.pop(name, None)
            return
        self.malformed.discard(name)
        self.turns[name] = rec

    def _load_dispatch(self, adir: str, name: str) -> None:
        did = DISPATCH_NAME_RE.match(name).group(1)
        if not self._admit(self.dispatches, name):
            return
        state, rec = _read_record(os.path.join(adir, name))
        if state == "absent":
            self.dispatches.pop(name, None)
            return
        if (state != "ok" or not isinstance(rec, dict) or rec.get("schema") != "cc-dispatch/1"
                or rec.get("dispatch_id") != did or str(rec.get("target_pane", 0)) != "0"):
            self.dispatches.pop(name, None)
            return
        ident = identity_of(rec, self.session, "dispatched_at")
        if ident is None:
            self.dispatches.pop(name, None)
            return
        self.dispatches[name] = {**rec, "_identity": ident}

    def _load_perm(self, adir: str, name: str) -> None:
        state, rec = _read_record(os.path.join(adir, name))
        # forge-cc-hook envelope: event = hook name ("permissionrequest"), variant = "permission".
        if not re.match(r"^perm\.%s\.[0-9a-f]{8}\.json$" % re.escape(self.session.name), name):
            self.perms.pop(name, None)                # another session's prefix or a stray name
            return
        if state != "ok" or not isinstance(rec, dict) or rec.get("variant") != "permission" \
                or rec.get("schema") != "cc-attention/1" or rec.get("event") != "permissionrequest" \
                or str(rec.get("pane_index", "0")) != "0" or rec.get("role", "orchestrator") != "orchestrator":
            self.perms.pop(name, None)
            return
        ident = identity_of(rec, self.session, "emitted_at")
        if ident is None:
            self.perms.pop(name, None)
            return
        self.perms[name] = {**rec, "_identity": ident, "_file": os.path.join(adir, name)}

    def _lww(self, adir: str, kind: str) -> dict[str, Any] | None:
        state, rec = _read_record(os.path.join(adir, "%s.%s.json" % (kind, self.session.name)))
        if state != "ok":
            return None
        ident = identity_of(rec, self.session, "emitted_at")
        return {**rec, "_identity": ident} if ident else None

    # -- build ------------------------------------------------------------------------------

    def _payload_ok(self, rel: Any, expected: str) -> str | None:
        """Only the exact derived name, contained under .dev, regular file (read checks type)."""
        if not isinstance(rel, str) or rel != os.path.join(PAYLOAD_DIR, expected):
            return None
        path = os.path.join(self.session.root, rel)
        return rel if readers.contained(self.session.root, path) else None

    def _build(self, current, prompt, stop, notify, live) -> Published:
        s = self.session
        turns = sorted(self.turns.values(), key=lambda r: (_epoch(r.get("started_at")) or 0.0,
                                                          r.get("capture_id")))
        dispatches = {r["dispatch_id"]: r for r in self.dispatches.values() if not r.get("dry_run")}
        items: list[_Item] = []
        accepted: set[str] = set()
        captured_dispatch_text: set[str] = set()
        missing_bodies = 0
        for t in turns:
            if t.get("origin") == "harness":
                continue
            for did in t.get("dispatch_ids") or []:
                if isinstance(did, str):
                    accepted.add(did)
                    if t.get("state") == "complete" and t.get("assistant_payload"):
                        captured_dispatch_text.add(did)
        if (prompt and prompt.get("_identity") == "exact"
                and not _HARNESS_TAG.match(str(prompt.get("prompt_snippet") or "").lstrip())):
            for did in prompt.get("dispatch_ids") or []:
                if isinstance(did, str):
                    accepted.add(did)

        for did, d in dispatches.items():
            at = _epoch(d.get("dispatched_at_precise")) or _epoch(d.get("dispatched_at"))
            rel = self._payload_ok(d.get("display_path"), "display.%s.txt" % did)
            legacy_record = "delivery" not in d
            if did in accepted:
                delivery = "accepted"
            elif d.get("delivery") in ("queued", "unconfirmed", "failed"):
                delivery = d["delivery"]
            else:
                delivery = "unconfirmed"
            sender = str(d.get("sender") or "")
            if rel is None:
                missing_bodies += 0 if legacy_record else 1
            items.append(_Item(
                message_id="d:" + did, role="owner" if sender == "seat" else "sender",
                sender_label=None if sender == "seat" else (sender[:64] or "unknown sender"),
                payload_rel=rel, inline_text=None if rel else str(d.get("instruction_snippet") or ""),
                text_state=(str(d.get("display_state") or "full") if rel else
                            ("snippet" if d.get("instruction_snippet") else "unavailable")),
                occurred_at=_iso(at), epoch=at or 0.0, seq=0,
                time_uncertain=d.get("dispatched_at_precise") is None,
                order_uncertain=d.get("dispatched_at_precise") is None,
                turn_id=None, dispatch_ids=(did,), origin="dispatch", delivery=delivery,
                association="legacy" if legacy_record else "proved", turn_state=None,
                identity=d["_identity"], material="d|%s|%s|%s" % (did, delivery, rel)))

        for t in turns:
            origin = t.get("origin")
            # Operator decision O6 (2026-12-03): the REPLY of a notification-started turn is shown
            # as an unpaired orchestrator message. The notification text itself is never stored
            # as owner text (the hook writes no owner payload for it) and is never shown.
            cid = t["capture_id"]
            started = _epoch(t.get("started_at"))
            if origin == "terminal":
                rel = self._payload_ok(t.get("owner_payload"), "turn.%s.owner.txt" % cid)
                if rel is None:
                    missing_bodies += 1
                items.append(_Item(
                    message_id="t:%s:owner" % cid, role="owner", sender_label=None,
                    payload_rel=rel, inline_text=None,
                    text_state=str(t.get("owner_text_state") or "full") if rel else "unavailable",
                    occurred_at=t.get("started_at"), epoch=started or 0.0, seq=0,
                    time_uncertain=False, order_uncertain=bool(t.get("overlap")),
                    turn_id=cid, dispatch_ids=tuple(t.get("dispatch_ids") or ()),
                    origin="terminal", delivery=None, association="proved",
                    turn_state=t.get("state"), identity="exact",
                    material="o|%s|%s|%s" % (cid, t.get("state"), t.get("owner_bytes"))))
            for segment in t.get("interim") or []:
                if not isinstance(segment, dict) or not isinstance(segment.get("n"), int):
                    continue
                n = segment["n"]
                key = str(segment.get("key") or "")
                expected = "turn.%s.m%03d.txt" % (cid, n)
                rel = self._payload_ok(os.path.join(PAYLOAD_DIR, expected), expected)
                if rel is None:
                    missing_bodies += 1
                    continue
                when = _epoch(segment.get("at")) or started or 0.0
                if started is not None:
                    when = max(when, started)
                done_at = _epoch(t.get("completed_at"))
                if done_at is not None:
                    when = min(when, done_at)
                items.append(_Item(
                    message_id="t:%s:m:%s" % (cid, key), role="orchestrator", sender_label=None,
                    payload_rel=rel, inline_text=None, text_state=str(segment.get("state") or "full"),
                    occurred_at=segment.get("at"), epoch=when, seq=1,
                    time_uncertain=False, order_uncertain=False, turn_id=cid,
                    dispatch_ids=tuple(t.get("dispatch_ids") or ()), origin="terminal",
                    delivery=None, association="proved", turn_state=t.get("state"), identity="exact",
                    material="m|%s|%s|%s" % (cid, key, segment.get("bytes")),
                ))
            if origin == "harness" and not (t.get("state") == "complete" and t.get("assistant_payload")):
                continue               # no notification owner row/final, but retained interims are visible
            if t.get("state") == "complete" or origin == "unmatched_stop":
                done = _epoch(t.get("completed_at")) or started
                rel = self._payload_ok(t.get("assistant_payload"), "turn.%s.assistant.txt" % cid)
                if rel is None and t.get("assistant_text_state") != "unavailable":
                    missing_bodies += 1
                unresolved = origin in ("unmatched_stop", "harness") or t.get("association") == "unresolved"
                items.append(_Item(
                    message_id="t:%s:assistant" % cid, role="orchestrator", sender_label=None,
                    payload_rel=rel, inline_text=None,
                    text_state=str(t.get("assistant_text_state") or "unavailable") if rel else "unavailable",
                    occurred_at=t.get("completed_at"), epoch=done or 0.0, seq=2,
                    time_uncertain=False, order_uncertain=unresolved,
                    turn_id=None if unresolved else cid,
                    dispatch_ids=() if unresolved else tuple(t.get("dispatch_ids") or ()),
                    origin="terminal" if (unresolved or origin == "terminal") else "dispatch",
                    delivery=None, association="unresolved" if unresolved else "proved",
                    turn_state=t.get("state"), identity="exact",
                    material="a|%s|%s|%s" % (cid, t.get("state"), t.get("assistant_bytes"))))

        # Rule 7: legacy reconstruction ONLY for dispatches no captured turn observed. A dispatch a
        # turn record links is owned by the turn bookkeeping (paired, or kept as unmatched_stop);
        # the LWW stop.<session>.json may have attributed a different turn's text to it.
        turn_linked = {did for t in turns if t.get("origin") != "harness"
                       for did in (t.get("dispatch_ids") or []) if isinstance(did, str)}
        legacy = 0
        stop_matched = set()
        if stop and stop.get("_identity"):
            stop_matched = {d for d in stop.get("response_dispatch_ids") or [] if isinstance(d, str)}
        for did, d in dispatches.items():
            if did in turn_linked or did in captured_dispatch_text or not DID_RE.match(did):
                continue
            rel = os.path.join(PAYLOAD_DIR, "response.%s.txt" % did)
            path = os.path.join(s.root, rel)
            if not readers.contained(s.root, path) or not os.path.isfile(path):
                continue
            legacy += 1
            matched = did in stop_matched
            at = _epoch(stop.get("emitted_at")) if matched else None
            items.append(_Item(
                message_id="r:" + did, role="orchestrator", sender_label=None, payload_rel=rel,
                inline_text=None, text_state=("truncated" if matched and stop.get("truncated")
                                              else "full" if matched else "unknown"),
                occurred_at=_iso(at) if at else None,
                epoch=(at if at else ((_epoch(d.get("dispatched_at")) or 0.0) + 0.000001)), seq=2,
                time_uncertain=at is None, order_uncertain=True, turn_id=None,
                dispatch_ids=(did,), origin="legacy", delivery=None, association="legacy",
                turn_state="incomplete", identity=d["_identity"],
                material="r|%s|%s" % (did, matched)))

        persisted_ids = {item.message_id for item in items}
        cursor = self.preview_cursor
        if cursor is not None and live is not None:
            turn = live.get("turn") if isinstance(live.get("turn"), dict) else {}
            cid = str(turn.get("capture_id") or "")
            opened = _epoch(turn.get("started_at")) or 0.0
            for preview in cursor.previews:
                message_id = "t:%s:m:%s" % (cid, preview.key)
                if not cid or message_id in persisted_ids:
                    continue
                when = _epoch(preview.at) or opened
                when = max(opened, when)
                items.append(_Item(
                    message_id=message_id, role="orchestrator", sender_label=None,
                    payload_rel=None, inline_text=preview.text, text_state="full",
                    occurred_at=preview.at, epoch=when, seq=1,
                    time_uncertain=preview.at is None, order_uncertain=False,
                    turn_id=cid, dispatch_ids=(), origin="terminal", delivery=None,
                    association="proved", turn_state="working", identity="exact",
                    material="p|%s|%s|%s" % (cid, preview.key, preview.sha),
                ))
            cursor.previews = [p for p in cursor.previews
                               if "t:%s:m:%s" % (cid, p.key) not in persisted_ids]
        items.sort(key=lambda i: (i.epoch, i.seq, i.message_id))
        revision = hashlib.sha256("\n".join(i.material for i in items).encode()).hexdigest()[:16]
        loading = not (self.turn_pass_done and self.attention_pass_done)
        reasons = []
        if legacy:
            reasons.append("%d reply(ies) reconstructed from legacy records; times and pairing are uncertain" % legacy)
        if self.malformed:
            reasons.append("%d malformed turn record(s) skipped" % len(self.malformed))
        if self.cap_hit:
            reasons.append("the %d-record index limit was reached; older records are not shown" % INDEX_MAX)
        if missing_bodies:
            reasons.append("%d message body(ies) unavailable" % missing_bodies)
        if s.created.isdigit() and time.time() - int(s.created) > TTL_S:
            reasons.append("this session is older than the %d-day attention retention window" % int(TTL_S // 86400))
        coverage = "loading" if loading else ("retained" if reasons else "complete")
        note = ("Still loading retained history." if loading else
                ("Retained transcript: " + "; ".join(reasons) + "." if reasons else
                 "Beginning of this session."))
        open_turn = None
        if current and current.get("state") == "working":
            ref = current.get("capture_id")
            open_turn = next((t for t in turns if t.get("capture_id") == ref
                              and t.get("state") == "working"), None)
        harness_open = bool(open_turn and open_turn.get("origin") == "harness")
        return Published(
            root=s.root, items=tuple(items), revision=revision, live=live,
            preview_dropped=bool(self.preview_cursor and self.preview_cursor.dropped),
            preview_as_of=self.preview_cursor.read_at if self.preview_cursor else None,
            coverage=coverage, coverage_note=note, epoch=self.epoch, open_turn=open_turn,
            turns=tuple(t for t in turns if t.get("origin") != "harness"),
            harness_replies=tuple(t for t in turns if t.get("origin") == "harness"
                                  and t.get("state") == "complete" and t.get("assistant_payload")),
            harness_open=harness_open,
            perms=tuple(self.perms.values()), notify=notify, prompt=prompt, stop=stop,
            dispatches=tuple(dispatches.values()), accepted=frozenset(accepted))


# ── transcript pages (plan Step 6) ───────────────────────────────────────────


def _message(pub: Published, item: _Item) -> TranscriptMessage:
    text, state = item.inline_text or "", item.text_state
    if item.payload_rel:
        result = readers.read_prefix(os.path.join(pub.root, item.payload_rel), MESSAGE_TEXT_MAX)
        if result.state == "ok":
            text, clipped = clip_utf8(result.text or "", MESSAGE_TEXT_MAX)
            if clipped or result.limit_hit:
                state = "truncated"
        else:
            text, state = "", "unavailable"
    elif not text:
        state = "unavailable"
    return TranscriptMessage(
        message_id=item.message_id,
        kind="interim" if ":m:" in item.message_id else "message",
        role=TranscriptRole(item.role), sender_label=item.sender_label,
        text=text, text_state=TextState(state), occurred_at=item.occurred_at,
        time_uncertain=item.time_uncertain, order_uncertain=item.order_uncertain,
        turn_id=item.turn_id, dispatch_ids=list(item.dispatch_ids),
        origin=TranscriptOrigin("terminal" if item.origin == "unmatched_stop" else item.origin),
        delivery=DeliveryState(item.delivery) if item.delivery else None,
        association=item.association, turn_state=item.turn_state, identity=item.identity,
        sort_key=item.sort_key)


def page(pub: Published, handles: HandleTable, session_key: str, server_instance: str,
         cursor: str | None) -> TranscriptPage:
    """Keyset pagination over the immutable snapshot. Raises HandleError('cursor_invalid')."""
    if cursor:
        try:
            ref = handles.resolve(cursor, expect_kind="transcript-cursor")
        except HandleError:
            raise HandleError("cursor_invalid", "transcript cursor expired or unknown to this "
                              "server instance; reload the newest page")
        if (ref.session_key != session_key or ref.payload.get("instance") != server_instance
                or ref.payload.get("epoch") != str(pub.epoch)):
            raise HandleError("cursor_invalid", "transcript cursor belongs to another session, "
                              "incarnation or server instance; reload the newest page")
        boundary = ref.payload.get("boundary") or ""
        pool = [i for i in pub.items if i.sort_key < boundary]
        limit_n, limit_b = OLDER_PAGE_MESSAGES, OLDER_PAGE_BYTES
    else:
        pool = list(pub.items)
        limit_n, limit_b = NEWEST_PAGE_MESSAGES, NEWEST_PAGE_BYTES
    chosen: list[TranscriptMessage] = []
    used = 0
    for item in reversed(pool):
        if len(chosen) >= limit_n:
            break
        msg = _message(pub, item)
        size = len(msg.text.encode("utf-8"))
        if chosen and used + size > limit_b:
            break
        chosen.append(msg)
        used += size
    chosen.reverse()
    has_older = len(chosen) < len(pool)
    older = None
    if has_older and chosen:
        boundary = chosen[0].sort_key
        older = handles.issue("transcript-cursor", session_key, boundary, pub.revision,
                              payload={"boundary": boundary, "instance": server_instance,
                                       "epoch": str(pub.epoch)})
    coverage, note = pub.coverage, pub.coverage_note
    if not has_older and coverage == "complete":
        note = "Beginning of this session."
    elif has_older:
        note = pub.coverage_note if coverage != "complete" else "Older messages available."
    return TranscriptPage(messages=chosen, has_older=has_older, older_cursor=older,
                          coverage=coverage, coverage_note=note,
                          transcript_revision=pub.revision)


# ── summary projection (plan Step 5) ─────────────────────────────────────────


def _excerpt(pub: Published, rel: str | None) -> tuple[str, bool]:
    if not rel:
        return "", False
    result = readers.read_prefix(os.path.join(pub.root, rel), SUMMARY_EXCERPT_BYTES + 4)
    if result.state != "ok":
        return "", False
    return clip_utf8(result.text or "", SUMMARY_EXCERPT_BYTES)


def _sp(**kw: Any) -> StageProgress:
    # text is built from unbounded slug/stage/worker strings; the model caps it at 400.
    kw["text"] = str(kw.get("text") or "")[:400]
    return StageProgress(**kw)


def _stage_progress(facts: StageFacts, feed: list[FeedEntry], now: float) -> StageProgress | None:
    pending = facts.current_pending
    if pending is None:
        if facts.last_stage_completed and facts.active_pipeline:
            return _sp(phase="completed", slug=facts.active_pipeline,
                                 stage=facts.last_stage_completed, worker=facts.last_worker,
                                 source_at=facts.context_updated_at,
                                 text="%s completed for %s (context file)" % (
                                     facts.last_stage_completed, facts.active_pipeline))
        return None
    start = _epoch(pending.timestamp)
    dispatch = callback = None
    for entry in feed:                          # newest first (collector passes reversed)
        if (entry.source != FeedSource.EVENT_LOG or not entry.session_proof
                or entry.slug != pending.slug or entry.stage != pending.stage):
            continue
        at = _epoch(entry.occurred_at)
        if at is None or start is None or at < start:
            continue                            # an earlier run of the same stage
        pts = _epoch(entry.detail.get("pending_timestamp"))
        if pts is not None and abs(pts - start) > 1:
            continue                            # bound to another run
        if entry.kind == "CALLBACK" and callback is None:
            callback = entry
        elif entry.kind == "DISPATCH" and dispatch is None:
            dispatch = entry
    worker = (dispatch.detail.get("worker") if dispatch else None) or pending.worker
    src = callback or dispatch
    source_at = src.occurred_at if src else pending.timestamp
    fresh = bool(src) and (now - (_epoch(source_at) or 0.0)) <= LIVENESS_S
    if callback is not None and (dispatch is None or (_epoch(callback.occurred_at) or 0)
                                 >= (_epoch(dispatch.occurred_at) or 0)):
        return _sp(phase="returned", slug=pending.slug, stage=pending.stage,
                             worker=worker, started_at=pending.timestamp, source_at=source_at,
                             fresh=fresh,
                             text="%s returned · stage result pending" % pending.stage)
    if dispatch is not None:
        age = _ago(now - (start or now))
        on = (" on %s" % worker) if worker else ""
        return _sp(phase="running", slug=pending.slug, stage=pending.stage,
                             worker=worker, started_at=pending.timestamp, source_at=source_at,
                             fresh=fresh, text="%s is running for %s%s · started %s" % (
                                 pending.stage, pending.slug, on, age))
    return _sp(phase="pending", slug=pending.slug, stage=pending.stage,
                         worker=pending.worker, started_at=pending.timestamp,
                         source_at=pending.timestamp, fresh=False,
                         text="%s is pending · running status unconfirmed." % pending.stage)


def _describe_live(pub: Published, progress: StageProgress | None, *, now: float,
                   owed: bool, fallback_state: str, fallback_line: str,
                   pane_known: bool, pane_present: bool, pane_command: str | None) -> OrchestratorActivity:
    live = pub.live
    if not live:
        return OrchestratorActivity(
            state=fallback_state, line=fallback_line[:240],
            unknown_reason="not_recorded" if fallback_state == "unknown" else None,
            observed_by="none")
    turn = live.get("turn") if isinstance(live.get("turn"), dict) else {}
    last = live.get("last_event") if isinstance(live.get("last_event"), dict) else {}
    tools = [x for x in live.get("tools_open") or [] if isinstance(x, dict)]
    inflight = [x for x in live.get("inflight") or [] if isinstance(x, dict)]
    event_at = _epoch(last.get("at")) or _epoch(turn.get("started_at")) or 0.0
    age = max(0.0, now - event_at)
    open_turn = bool(pub.open_turn and turn.get("capture_id") == pub.open_turn.get("capture_id"))
    harness = str(turn.get("origin") or "") == "harness"
    activity_event = (last.get("name") in ("pretooluse", "posttooluse", "subagentstart", "subagentstop")
                      and event_at >= (_epoch(turn.get("started_at")) or now))
    counts_as_work = not harness or turn.get("harness_tag") in WORK_HARNESS_TAGS or activity_event
    pane_gone = pane_known and not pane_present
    agent_exited = pane_known and pane_command in AGENT_EXIT_SHELLS
    tx = live.get("tx") if isinstance(live.get("tx"), dict) else {}
    conversation = "behind" if (tx.get("state") in ("backlog", "unreadable")
                                  or int(tx.get("dropped") or 0) or pub.preview_dropped) else "as_of"
    text_as_of = pub.preview_as_of or tx.get("at")
    # F-003: "behind" and merely-mid-turn ("as_of") read identically today; name the gap.
    conversation_note = ("Some messages are not shown yet." if conversation == "behind"
                         else "Turn in progress")

    if fallback_state == "waiting_terminal":
        return OrchestratorActivity(state="waiting_terminal", line=fallback_line[:240],
                                    observed_by="records", observed_at=live.get("updated_at"))
    newest = tools[-1] if tools else None
    bridge_wait_tool = bool(newest and str(newest.get("tool")) == "Bash"
                            and "forge-bridge wait" in str(newest.get("summary") or ""))
    bridge_wait = bool(bridge_wait_tool and progress and progress.phase == "running"
                       and now - (_epoch(progress.started_at) or now) <= STAGE_WAIT_MAX_S)
    # F-028: a foreground Agent/Task call may run far longer than an ordinary tool before its own
    # PostToolUse; a child's tool events refresh it where they carry agent_id (see the hook), but
    # even with none the open cap must not be the short, Bash-shaped default.
    agent_tool = bool(newest and str(newest.get("tool")) in ("Agent", "Task"))
    # The hook refreshes only inflight[].last_seen_at on a child's own PostToolUse (CHILD_TOOL_EVENT
    # never touches last_event), so the freshness check must read that too, or a foreground
    # Agent/Task call with active children goes stale the moment the host's own last_event does.
    child_last_seen = max((_epoch(x.get("last_seen_at")) or 0.0 for x in inflight
                           if isinstance(x, dict) and x.get("kind") == "agent"), default=0.0)
    open_cap = (AGENT_TOOL_OPEN_MAX_S if agent_tool else TOOL_OPEN_MAX_S) if tools else LIVENESS_S
    effective_at = max(event_at, child_last_seen) if agent_tool else event_at
    fresh = bridge_wait or (now - effective_at) <= open_cap
    if open_turn and counts_as_work and fresh and not pane_gone and not agent_exited:
        line, kind, since = "Thinking or writing", "model", turn.get("started_at")
        if bridge_wait and progress:
            line = "Waiting on %s for %s" % (progress.worker or "a worker", progress.stage or "the stage")
            kind, since = "worker_stage", progress.started_at
        elif newest:
            tool, summary = str(newest.get("tool") or "tool"), str(newest.get("summary") or "")
            line = (("Running a command: " + summary) if tool == "Bash" else
                    ("Reading " + summary) if tool == "Read" else
                    ("Editing " + summary) if tool in ("Edit", "Write") else
                    ("Running an agent: " + summary) if tool in ("Agent", "Task") else
                    ("Searching the code" if tool in ("Grep", "Glob") else "Using " + tool))
            kind, since = ("agent" if tool in ("Agent", "Task") else "tool"), newest.get("started_at") or since
        elif not bool((live.get("caps") or {}).get("tool_start")) and isinstance(live.get("last_tool"), dict):
            ended = _epoch(live["last_tool"].get("ended_at")) or event_at
            # F-008: the StageLine renders "Working" as its own state label already; this text
            # must not repeat it.
            line = "Last ran a command %s" % _ago(max(0.0, now - ended))
            kind, since = "tool", live["last_tool"].get("ended_at")
            if not bool((live.get("caps") or {}).get("mid_text")):
                line += " · live text is unsupported"
        if owed:
            line += " · also waiting for your reply"
        if age > 90:
            line += " · last activity seen " + _ago(age)
        return OrchestratorActivity(
            state="working", line=line[:240], since=since, kind=kind,
            in_flight_count=len(tools) + len(inflight), observed_at=last.get("at"),
            observed_by="hook", text_as_of=text_as_of, conversation=conversation,
            conversation_note=conversation_note)
    # Needs-you precedence (final-plan "owed reply outranks pane gone and agent exited"): when the
    # orchestrator is not running in its pane, an owed reply is what the owner must act on.
    if fallback_state == "waiting_owner" or (owed and (pane_gone or agent_exited)):
        base = fallback_line if fallback_state == "waiting_owner" else "Waiting for your reply."
        tail = ""
        if inflight:
            tail = " · %d background task%s still running" % (len(inflight), "" if len(inflight) == 1 else "s")
        return OrchestratorActivity(state="waiting_owner", line=(base.rstrip(".") + tail + ".")[:240],
                                    observed_by="records", observed_at=live.get("updated_at"),
                                    in_flight_count=len(inflight))
    if open_turn and counts_as_work:
        reason = "pane_gone" if pane_gone else "agent_exited" if agent_exited else "silent"
        if bridge_wait_tool and not pane_gone and not agent_exited and progress and progress.phase == "running":
            # F-002 remainder: an open `forge-bridge wait` tool call past its own staleness cap
            # must keep naming the worker and stage, the same treatment the STOPPED case already
            # gives it below, instead of dropping to the generic "no longer confirmed" line.
            age_s = now - (_epoch(progress.started_at) or now)
            line = ("Waiting on %s for %s · started %s · not recently confirmed" %
                    (progress.worker or "a worker", progress.stage or "the stage", _ago(age_s)))
        elif agent_tool and not pane_gone and not agent_exited:
            # F-028: same treatment F-002 got for a worker-stage wait past its ceiling — keep
            # naming the running agent, marked unconfirmed, instead of losing the name entirely.
            line = "Running an agent: %s · not recently confirmed" % str(newest.get("summary") or "agent")
        else:
            line = ("The orchestrator pane is gone." if pane_gone else
                    "The orchestrator is not running in its pane." if agent_exited else
                    "Current activity is no longer confirmed.")
        return OrchestratorActivity(state="unknown", line=line[:240], unknown_reason=reason,
                                    observed_by="pane" if pane_gone or agent_exited else "hook",
                                    observed_at=last.get("at"), text_as_of=text_as_of,
                                    conversation=conversation, conversation_note=conversation_note)
    if pane_gone or agent_exited:
        reason = "pane_gone" if pane_gone else "agent_exited"
        tail = ""
        if progress and progress.phase in ("pending", "running"):
            tail = " " + progress.text
        return OrchestratorActivity(state="unknown", line=("The orchestrator is not running in its pane." + tail)[:240],
                                    unknown_reason=reason, observed_by="pane", observed_at=_iso(now))
    if fallback_state == "queued":
        return OrchestratorActivity(state="queued", line=fallback_line[:240],
                                    observed_by="records", observed_at=live.get("updated_at"))
    live_inflight = [entry for entry in inflight
                     if now - (_epoch(entry.get("last_seen_at")) or _epoch(entry.get("started_at")) or 0) <= INFLIGHT_MAX_S]
    if live_inflight:
        count = len(live_inflight)
        kinds = {str(entry.get("kind") or "background") for entry in live_inflight}
        kind = "agent" if kinds == {"agent"} else "background"
        return OrchestratorActivity(
            state="waiting_work", line=("%d background %s%s running" %
                (count, "agent" if kind == "agent" else "task", "" if count == 1 else "s")),
            since=live_inflight[0].get("started_at"), kind=kind,
            in_flight_count=count, observed_by="hook", observed_at=last.get("at"))
    if inflight:
        return OrchestratorActivity(state="unknown", line="Background work is no longer confirmed.",
                                    unknown_reason="silent", observed_by="hook", observed_at=last.get("at"))
    if int(live.get("inflight_expired") or 0):
        return OrchestratorActivity(state="unknown", line="Background work is no longer confirmed.",
                                    unknown_reason="silent", observed_by="hook", observed_at=last.get("at"))
    if progress and progress.phase == "running":
        worker, on = progress.worker or "a worker", progress.stage or "the stage"
        age_s = now - (_epoch(progress.started_at) or now)
        if age_s <= STAGE_WAIT_MAX_S:
            return OrchestratorActivity(
                state="waiting_work", line=("Waiting on %s for %s" % (worker, on))[:240],
                since=progress.started_at, kind="worker_stage", in_flight_count=1,
                observed_by="records", observed_at=progress.source_at)
        # F-002: past the cap, keep naming the worker and stage rather than dropping to a line
        # that contradicts itself ("is running ... not confirmed running").
        return OrchestratorActivity(
            state="waiting_work", line=("Waiting on %s for %s · started %s · not recently confirmed" %
                (worker, on, _ago(age_s)))[:240],
            since=progress.started_at, kind="worker_stage", in_flight_count=1,
            observed_by="records", observed_at=progress.source_at)
    if progress and progress.phase == "pending":
        return OrchestratorActivity(state="unknown", line=(progress.text + " · not confirmed running")[:240],
                                    unknown_reason="unproved", observed_by="records", observed_at=progress.source_at)
    tail = ""
    since_untracked = None
    untracked = live.get("untracked_bg")
    if isinstance(untracked, dict) and now - (_epoch(untracked.get("at")) or 0) <= INFLIGHT_MAX_S:
        # F-004: `kind` already says "background …"; do not prefix it with "background" again.
        tail = " · a %s is not tracked" % str(untracked.get("kind") or "background task")
        since_untracked = untracked.get("at")
    if progress and progress.phase == "returned":
        tail += " · implementation returned, not yet picked up"
    return OrchestratorActivity(state=fallback_state, line=(fallback_line.rstrip(".") + tail + ".")[:240],
                                since=since_untracked, observed_by="records", observed_at=live.get("updated_at"))


def answerable_perm(tool: str, ident: str, question_count: int | None,
                     multi_select: bool, options: list[str]) -> bool:
    """Command Center answer-terminal gate (plan rule 2): a single-question, single-select
    pane-0 AskUserQuestion, exact tmux identity, at least one option. Computed ONCE here —
    never re-derived by the frontend or re-derived differently by the action's revalidation."""
    return (tool == "AskUserQuestion" and ident == "exact" and question_count == 1
            and not multi_select and len(options) >= 1)


def _dialog_superseded(at: float, *, stop_at: float | None, last_done: float,
                       prompt_at: float | None) -> bool:
    """R-fix1: the ONE rule for "this pane-0 dialog is no longer open", shared by the display
    gate (`project_view`) and the under-lock re-check (`live_terminal_perm`) so the two cannot
    drift (review finding 1). A dialog at `at` is gone once any of these happened LATER: a Stop,
    a turn completing, or a new owner prompt — the last case covers an Esc-interrupted dialog,
    which emits no Stop and completes no turn, but does start the orchestrator's next prompt."""
    if stop_at is not None and stop_at > at:
        return True                             # a later Stop ended the dialog
    if last_done > at:
        return True                             # a later turn completed (cleared the dialog)
    if prompt_at is not None and prompt_at > at:
        return True                             # a later owner prompt means the dialog is gone
    return False


def live_terminal_perm(session: LiveSession) -> dict[str, Any] | None:
    """Fresh, narrow re-read of this session's pane-0 permission record straight off disk,
    bypassing the cached collector snapshot entirely. Used ONLY to revalidate an
    answer-terminal action immediately before it sends a keystroke (R9): the cached view can
    be a couple of seconds stale, and nothing typed into the pane may be chosen from state
    that old. Mirrors `ConversationIndex._load_perm`'s validation and `project_view`'s newest-
    record, Stop-, prompt- and turn-completion exclusion rules via `_dialog_superseded`
    (review finding 1a/1b) — the turn-completion check reads `turns/current` directly rather
    than the full conversation index, which is cheap and exact: `current.state == "complete"`
    means `current.updated_at` IS that turn's `completed_at` (bin/forge-cc-hook turn_stop)."""
    adir = os.path.join(session.root, ".dev", "attention")
    sstate, srec = _read_record(os.path.join(adir, "stop.%s.json" % session.name))
    stop_at = None
    if sstate == "ok" and isinstance(srec, dict) and identity_of(srec, session, "emitted_at") is not None:
        stop_at = _epoch(srec.get("emitted_at"))
    pstate, prec = _read_record(os.path.join(adir, "prompt.%s.json" % session.name))
    prompt_at = None
    if pstate == "ok" and isinstance(prec, dict) and identity_of(prec, session, "emitted_at") == "exact":
        prompt_at = _epoch(prec.get("emitted_at"))
    tdir = os.path.join(session.root, ".dev", "attention", "turns")
    cstate, crec = _read_record(os.path.join(tdir, "current.%s.json" % inc_key(
        os.path.realpath(session.root), session.name, session.session_id, session.created)))
    last_done = 0.0
    if cstate == "ok" and isinstance(crec, dict) and crec.get("schema") == "cc-orchestrator-current/1" \
            and crec.get("state") == "complete" and identity_of(crec, session, "updated_at") == "exact":
        last_done = _epoch(crec.get("updated_at")) or 0.0
    pattern = os.path.join(adir, "perm.%s.*.json" % glob.escape(session.name))
    newest: tuple[float, dict[str, Any]] | None = None
    for path in glob.glob(pattern):
        if not re.match(r"^perm\.%s\.[0-9a-f]{8}\.json$" % re.escape(session.name), os.path.basename(path)):
            continue                            # review finding 5: mirror _load_perm's name check
        state, rec = _read_record(path)
        if state != "ok" or not isinstance(rec, dict) or rec.get("variant") != "permission" \
                or rec.get("schema") != "cc-attention/1" or rec.get("event") != "permissionrequest" \
                or str(rec.get("pane_index", "0")) != "0" or rec.get("role", "orchestrator") != "orchestrator":
            continue
        ident = identity_of(rec, session, "emitted_at")
        if ident is None:
            continue
        at = _epoch(rec.get("emitted_at_precise")) or _epoch(rec.get("emitted_at"))
        if at is None or time.time() - at > PERM_FRESH_S:
            continue
        if _dialog_superseded(at, stop_at=stop_at, last_done=last_done, prompt_at=prompt_at):
            continue
        if newest is None or at > newest[0]:
            newest = (at, {**rec, "_identity": ident})
    return newest[1] if newest is not None else None


def project_view(pub: Published | None, *, asks: list[AskCard], rows: list[BoardItem],
                 facts: StageFacts, feed: list[FeedEntry], board_fresh: bool,
                 retired_records: list[dict[str, Any]] | None = None,
                 pane_known: bool = False, pane_present: bool = True,
                 pane_command: str | None = None,
                 now: float | None = None,
                 handles: HandleTable | None = None,
                 session_key: str | None = None) -> OrchestratorView:
    now = time.time() if now is None else now
    if pub is None:
        return unavailable_view()
    awaiting: list[AwaitingOwner] = []
    open_turn = pub.open_turn
    open_at = _epoch(open_turn.get("started_at")) if open_turn else None

    # ── 1. obligations ───────────────────────────────────────────────────────────
    stop_at = _epoch(pub.stop.get("emitted_at")) if pub.stop else None
    last_done = max((_epoch(t.get("completed_at")) or 0.0 for t in pub.turns
                     if t.get("state") == "complete"), default=0.0)
    prompt_at = (_epoch(pub.prompt.get("emitted_at"))
                if pub.prompt and pub.prompt.get("_identity") == "exact" else None)
    retired = {
        (record.get("session"), record.get("file"), record.get("emitted_at"))
        for record in retired_records or []
        if isinstance(record, dict) and str(record.get("pane")) == "0"
        and all(isinstance(record.get(key), str) for key in ("session", "file", "emitted_at"))
    } if board_fresh else set()
    def perm_record_key(record):
        stamp = record.get("emitted_at_precise") or record.get("emitted_at")
        return record.get("session"), record.get("_file"), stamp if isinstance(stamp, str) else None

    exact_perm = False
    board_dialog = False
    pane_zero_dialog = False
    live_perms: list[tuple[float, dict[str, Any]]] = []
    for perm in pub.perms:
        at = _epoch(perm.get("emitted_at_precise")) or _epoch(perm.get("emitted_at"))
        if at is None or now - at > PERM_FRESH_S:
            continue
        if _dialog_superseded(at, stop_at=stop_at, last_done=last_done, prompt_at=prompt_at):
            continue                            # a later Stop / completion / prompt ended the dialog
        live_perms.append((at, perm))
    live_perms.sort(key=lambda pair: pair[0])
    # A pane holds at most ONE open permission dialog (bin/forge-cc-hook states this and supersedes
    # older worker wperm files). Pane-0 perm files have no supersede step, and a DENIED request is
    # never archived (posttooluse only fires for a tool that ran), so an older record cannot be the
    # open dialog once a newer one exists: only the newest is an obligation.
    for at, perm in live_perms[-1:]:
        if perm_record_key(perm) in retired:
            continue  # Older records must not reappear when the newest is retired.
        pane_zero_dialog = True
        tool = str(perm.get("tool_name") or "")
        question = perm.get("question_snippet")
        options = [str(o)[:60] for o in perm.get("question_options") or []][:8]
        ident = perm["_identity"]
        exact_perm = exact_perm or ident == "exact"
        question_count = perm.get("question_count") if isinstance(perm.get("question_count"), int) else None
        answerable = answerable_perm(tool, ident, question_count, bool(perm.get("multi_select")), options)
        dialog_id = None
        if answerable and handles is not None and session_key is not None:
            version = str(perm.get("emitted_at_precise") or perm.get("emitted_at") or "")
            dialog_id = handles.issue("terminal_dialog", session_key, "terminal-dialog", version)
        awaiting.append(AwaitingOwner(
            kind="terminal", pane_label="pane 0", tool_name=tool[:64] or None,
            command=(str(perm.get("command") or "")[:300] or None),
            question=question, options=options,
            question_count=question_count,
            evidence=ident, answerable=answerable, dialog_id=dialog_id,
            text=("The orchestrator is asking in the terminal: %s" % question if question
                  else "The orchestrator needs terminal permission for %s." % (tool or "a tool")),
            detail=("Answer in the terminal." if answerable else
                   "Answer in the terminal. This is not a Forge ask; the browser cannot approve it."
                   + ("" if ident == "exact" else " (identity limited: no tmux session id on the record)"))))
    if board_fresh:
        for row in rows:
            if row.condition != "NEEDS-PERMISSION":
                continue                        # acked is ignored: ack never dismisses a dialog
            if row.pane == "0" and row.window in (None, "0"):
                if not pane_zero_dialog and row.source in SCREEN_DIALOG_DETAIL:
                    awaiting.append(AwaitingOwner(
                        kind="terminal", pane_label="pane 0", evidence=row.source,
                        answerable=False, text=row.prompt_text or "The orchestrator is waiting in the terminal.",
                        detail=SCREEN_DIALOG_DETAIL[row.source]))
                    pane_zero_dialog = True
                    board_dialog = True
                continue
            if row.pane is not None and row.pane.isdecimal() and row.source:
                token = f"p{row.pane}"
                if row.window not in (None, "0"):
                    token = f"w{row.window}.{token}"
                label = f"pane {token}"
                text = (f"A worker ({token}) is waiting: {row.prompt_text[:400]}" if row.prompt_text
                        else f"A worker ({label}) is waiting for terminal permission.")
                awaiting.append(AwaitingOwner(
                    kind="terminal", pane_label=label, evidence=row.source, answerable=False, text=text,
                    detail="Answer in that pane's terminal. Worker notices never mean the orchestrator is waiting."))
                continue
            match = WORKER_PANE_RE.search(row.msg)
            if match and match.group(1) != "0":
                label = f"pane {match.group(1)}"
                awaiting.append(AwaitingOwner(
                    kind="terminal", pane_label=label, evidence="board",
                    text=f"A worker ({label}) is waiting for terminal permission.",
                    detail="Answer in that pane's terminal. Worker notices never mean the orchestrator is waiting."))
    for ask in asks:
        if ask.actionable:
            awaiting.append(AwaitingOwner(
                kind="ask", ask_key=ask.object_key,
                question=((ask.question_text or ask.snippet or "")[:4096] or None),
                evidence="record", text="Forge ask %s: %s" % (ask.ask_id, ask.snippet[:300]),
                detail=ask.text_label[:400]))

    # Conversational question (rule 2): newest PROVED human-facing completion; cleared only by
    # a later terminal or seat-dispatch turn start.
    seat_dids = {d["dispatch_id"] for d in pub.dispatches if d.get("sender") == "seat"}
    def human_facing(t: dict[str, Any]) -> bool:
        # Plan S2: an automation sender cannot establish or clear the obligation. A dispatch turn
        # is human-facing only when EVERY linked dispatch was sent by the seat.
        if t.get("origin") == "terminal":
            return True
        ids = [d for d in t.get("dispatch_ids") or [] if isinstance(d, str)]
        return t.get("origin") == "dispatch" and bool(ids) and all(d in seat_dids for d in ids)
    question_turn = next((t for t in reversed(pub.turns) if t.get("state") == "complete"
                          and t.get("association") == "proved" and human_facing(t)), None)
    if question_turn is not None and question_turn.get("looks_like_question"):
        done_at = _epoch(question_turn.get("completed_at")) or 0.0
        cleared = any((_epoch(t.get("started_at")) or 0.0) > done_at and human_facing(t)
                      for t in pub.turns)
        if not cleared:
            queued = [d for d in pub.dispatches if d.get("sender") == "seat"
                      and (_epoch(d.get("dispatched_at_precise")) or _epoch(d.get("dispatched_at")) or 0) > done_at
                      and d.get("delivery") in ("queued", "unconfirmed")]
            awaiting.append(AwaitingOwner(
                kind="message", evidence="exact",
                question=str(question_turn.get("question_snippet") or "")[:4096] or None,
                text="May be waiting for your reply.",
                detail="A reply is queued; delivery not yet confirmed." if queued else
                       "Reply with the composer below."))
    elif question_turn is None and board_fresh:
        for row in rows:                        # legacy hint, only when corroborated
            if row.condition == "NEEDS-REPLY" and pub.stop and pub.stop.get("looks_like_question"):
                awaiting.append(AwaitingOwner(kind="message", evidence="board",
                                              question=pub.stop.get("question_snippet"),
                                              text="May be waiting for your reply.",
                                              detail="From the legacy watcher row; turn pairing unproved."))
                break

    # ── 2-4. state ───────────────────────────────────────────────────────────────
    exact_any = bool(pub.turns) or open_turn is not None
    signals = []
    if open_at:
        signals.append(open_at)
    for perm in pub.perms:
        if perm["_identity"] == "exact" and perm_record_key(perm) not in retired:
            signals.append(_epoch(perm.get("emitted_at_precise")) or _epoch(perm.get("emitted_at")) or 0.0)
    # (No notify.<session>.json here: Claude's Notification hook also fires for idle "waiting for
    # your input" prompts. The record does carry `notification_type`, but which values mean
    # attributable work is unprobed per provider, so it is not used as a liveness signal.)
    for entry in feed:
        if entry.source == FeedSource.EVENT_LOG and entry.session_proof and entry.kind == "DISPATCH":
            signals.append(_epoch(entry.occurred_at) or 0.0)
            break
    newest_signal = max(signals, default=0.0)
    queued_count = len(_live_queued(pub, now))
    progress = _stage_progress(facts, feed, now)
    evidence_at = _iso(newest_signal) if newest_signal else None

    owed = any(a.kind in ("ask", "message") for a in awaiting)
    if exact_perm or board_dialog:
        state, activity = "waiting_terminal", "Waiting for you in the terminal."
    elif open_turn is not None and not pub.harness_open and now - newest_signal <= LIVENESS_S:
        # Operator decision O4 (2026-12-03): an open, fresh turn is shown as Working even while
        # an ask or a conversational question is outstanding. The obligation stays listed and is
        # named in the activity line. Only a proved pane-0 terminal dialog outranks it, because
        # then the orchestrator really is blocked.
        state = "working"
        activity = progress.text if progress and progress.phase == "running" else "Working on your request."
        if owed:
            activity = activity.rstrip(".") + " · also waiting for your reply."
    elif owed:
        state, activity = "waiting_owner", "Waiting for your reply."
    elif open_turn is not None and not pub.harness_open:
        state = "unknown"
        activity = "Turn started at %s · current activity unconfirmed." % _hhmm(open_at or now)
    elif queued_count:
        state, activity = "queued", "%d message(s) queued for the orchestrator." % queued_count
    elif exact_any:
        state, activity = "idle", "Idle · last turn complete."
    elif board_fresh and any(r.condition == "SESSION-WORKING" for r in rows) and pub.prompt \
            and now - (_epoch(pub.prompt.get("emitted_at")) or 0.0) <= LIVENESS_S:
        state, activity = "working", "Working (legacy watcher evidence)."
    elif board_fresh and any(r.condition == "SESSION-QUEUED" for r in rows):
        state, activity = "unknown", "Awaiting delivery confirmation."
    elif board_fresh and any(r.condition == "SESSION-DONE" for r in rows):
        state, activity = "idle", "Idle (legacy watcher evidence)."
    else:
        state, activity = "unknown", "No exact orchestrator activity recorded yet."

    # ── 5. latest update ─────────────────────────────────────────────────────────
    latest = None
    by_start = sorted(pub.turns + pub.harness_replies,
                      key=lambda t: (_epoch(t.get("started_at")) or 0.0, t.get("capture_id")))
    for t in reversed(by_start):
        if t.get("state") != "complete":
            continue
        rel = t.get("assistant_payload")
        text, clipped = _excerpt(pub, rel if isinstance(rel, str) and rel == os.path.join(
            PAYLOAD_DIR, "turn.%s.assistant.txt" % t["capture_id"]) else None)
        if not text:
            continue
        done = _epoch(t.get("completed_at"))
        latest = LatestUpdate(
            text=text, occurred_at=t.get("completed_at"), age=_ago(now - done) if done else None,
            text_state=TextState.TRUNCATED if clipped or t.get("assistant_text_state") == "truncated" else TextState.FULL,
            predates_open_turn=bool(open_turn and open_at and done and open_at > done),
            association="unresolved" if t.get("origin") in ("unmatched_stop", "harness") else "proved")
        break
    if latest is None and pub.stop and pub.stop.get("_identity"):
        for rel in pub.stop.get("response_paths") or []:
            if isinstance(rel, str) and rel.startswith(PAYLOAD_DIR + os.sep + "response."):
                text, clipped = _excerpt(pub, rel)
                if text:
                    latest = LatestUpdate(text=text, occurred_at=pub.stop.get("emitted_at"),
                                          text_state=TextState.SNIPPET if clipped else TextState.FULL,
                                          legacy=True, association="legacy")
                    break

    live_activity = _describe_live(
        pub, progress, now=now, owed=owed, fallback_state=state, fallback_line=activity,
        pane_known=pane_known, pane_present=pane_present, pane_command=pane_command,
    )
    if pub.open_turn is None and live_activity.conversation != "current":
        live_activity = live_activity.model_copy(update={
            "conversation": "current", "conversation_note": "", "text_as_of": None})
    summary = OrchestratorSummary(
        state=live_activity.state, activity=live_activity.line, live=live_activity,
        progress=progress, latest_update=latest,
        awaiting_owner=awaiting[:32], queued_count=queued_count, evidence_at=evidence_at,
        fresh=live_activity.state in ("working", "waiting_work"),
        evidence="exact" if exact_any else ("legacy" if rows or pub.stop else "none"))
    return OrchestratorView(
        summary=summary, transcript_messages=len(pub.items),
        transcript_coverage=pub.coverage, transcript_coverage_note=pub.coverage_note,
        transcript_revision=pub.revision)


def _accepted(pub: Published, did: str) -> bool:
    return did in pub.accepted or any(did in (t.get("dispatch_ids") or []) for t in pub.turns)


def _sender_key(record: dict[str, Any]) -> str | None:
    """Proved sender evidence (cc-idle-status-flicker D3): the RAW value only when it is a `str`,
    non-empty and already trimmed. Never coerced, trimmed or case-folded; anything else has no
    sender stream and can never supersede, or be superseded by, another dispatch."""
    sender = record.get("sender")
    if isinstance(sender, str) and sender and sender == sender.strip():
        return sender
    return None


def _live_queued(pub: Published, now: float) -> list[str]:
    """Queued dispatch ids that still count as queued (cc-idle-status-flicker DC2), in one linear
    pass. An unaccepted `queued` dispatch stops counting when (a) a STRICTLY later accepted
    dispatch carries the exact same proved sender key, or (b) its own valid, non-future timestamp
    is strictly older than TTL_S. Missing/malformed/future stamps and invalid senders stay queued
    until exact acceptance; acceptance by dispatch id (`_accepted`) remains authoritative."""
    accepted_ids = set(pub.accepted)
    for t in pub.turns:
        accepted_ids.update(d for d in t.get("dispatch_ids") or [] if isinstance(d, str))
    stamped: list[tuple[dict[str, Any], float | None, bool]] = []
    newest_accepted: dict[str, float] = {}
    for d in pub.dispatches:
        at = _epoch(d.get("dispatched_at_precise")) or _epoch(d.get("dispatched_at"))
        accepted = d.get("dispatch_id") in accepted_ids
        stamped.append((d, at, accepted))
        sender = _sender_key(d)
        if accepted and sender is not None and at is not None and at > newest_accepted.get(sender, float("-inf")):
            newest_accepted[sender] = at
    live: list[str] = []
    for d, at, accepted in stamped:
        if accepted or d.get("delivery") != "queued":
            continue
        if at is not None:
            sender = _sender_key(d)
            if sender is not None and newest_accepted.get(sender, float("-inf")) > at:
                continue                    # superseded by later accepted work from the same sender
            if at <= now and now - at > TTL_S:
                continue                    # aged out strictly after the attention retention window
        live.append(d["dispatch_id"])
    return live


def unavailable_view() -> OrchestratorView:
    return OrchestratorView(
        summary=OrchestratorSummary(
            state="unknown", activity="Orchestrator view unavailable for this session.",
            live=OrchestratorActivity(state="unknown", line="Orchestrator view unavailable for this session.",
                                      unknown_reason="unsupported"), evidence="none"),
        transcript_coverage="loading", transcript_coverage_note="Still loading retained history.")
