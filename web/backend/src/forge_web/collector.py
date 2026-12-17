"""One lifespan-owned collector with TWO INDEPENDENT LOOPS.

This split is the direct answer to R14's last requirement. The board scan costs seconds and
is rate-limited to a cooldown measured in tens of seconds; the tmux inventory, the file
readers and the feed cost milliseconds and must keep their 2 s cadence. One loop doing both
would make every inventory update wait behind a board scan — and under sustained contention,
behind a 60 s backoff.

    _fast_loop   every 2 s: tmux inventory, bounded file reads, feed cursors, projection.
                 Never runs `forge board`. Never blocks on the board loop.
    _board_loop  scheduled entirely by BoardSampler. Publishes into `_board` and nothing else.

They share only `_board` (a plain reference swap) and the snapshot publish, so neither can
stall the other. READ HANDLERS TOUCH NEITHER: they return the last published snapshot.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import json
import os
import signal
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any

from . import readers
from . import panes
from .ack import ack_scope
from .config import Config, child_env
from .discovery import (Inventory, LiveSession, collect, label_for, list_sessions, session_parent, spawn_roots,
                        unowned_roots)
from .feed import FeedState, LogCursor, RoundRobin, attention_entries, events_to_entries, response_for_dispatch, current_session_reply, structured_entries
from .handles import HandleTable
from .models import (
    AckScope,
    AskCard,
    AskTextState,
    BoardFreshness,
    BoardItem,
    EndComponent,
    EndNotice,
    EndTracking,
    FleetSnapshot,
    LabelSource,
    PROMPT_SOURCES,
    SessionCard,
    SessionDetailView,
    SessionIdentity,
    SourceState,
    SourceStatus,
    ProjectsView,
    UnattributedPromptRow,
    WorkersBlock,
)
from . import directories as directories_lib
from . import initiative as initiative_lib
from . import ephemeral as ephemeral_lib
from . import orchestrator
from . import projects as projects_lib
from . import workers as workers_lib
from .handles import HandleError
from .projection import stage_facts
from .sampler import BoardOutcome, BoardSampler, MAX_SCAN_S

FAST_TICK_S = 2.0
PANE_TICK_S = 6.0
BOARD_TICK_S = 0.25
#: cc-idle-status-flicker D1: two independent projection lanes per fast tick. Regular sessions keep
#: the shipped budget; ephemeral (test) sessions get their own small lane and cursor so hidden test
#: debris can never consume regular capacity. Nominal total ceiling: 10 sessions / 300 ms.
REGULAR_PROJECTIONS_PER_TICK = 8
REGULAR_BUDGET_S = 0.25
EPHEMERAL_PROJECTIONS_PER_TICK = 2
EPHEMERAL_BUDGET_S = 0.05
#: D2: consecutive budget deferrals before a NON-settled-idle cached view says collection "stale".
NONIDLE_STALE_AFTER_MISSES = 3


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _worker_key(identity: SessionIdentity) -> str:
    """The PHYSICAL session key (root + identity_version) the worker loop stores blocks under."""
    return identity.root + "%s|%s|%s" % (identity.name, identity.session_id, identity.created)


def _process_running(record: Any) -> bool:
    """V2-1: is the forge_end.py (or Finish) process a journal's `process` field named --
    pid plus its `ps lstart` start stamp -- alive RIGHT NOW? Checked fresh on every read, so
    it survives a backend restart, unlike the in-memory `_child_pids` the backend keeps only
    for its own current process. A missing/malformed record, a dead pid, or a live pid whose
    start stamp no longer matches (a recycled pid) are all "not running"; only an exact
    pid+stamp match reads `True`."""
    if not isinstance(record, dict):
        return False
    pid = record.get("pid")
    started = record.get("started")
    if not isinstance(pid, int) or pid <= 0 or not isinstance(started, str) or not started:
        return False
    try:
        proc = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)],
                               capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.strip() == started


def _settled_idle(view: Any) -> bool:
    """D2: a last-good orchestrator view whose idle status line is safe to keep through deferral."""
    if view is None:
        return False
    summary = view.summary
    return (summary.state == "idle" and summary.queued_count == 0 and not summary.awaiting_owner
            and (summary.progress is None or summary.progress.phase == "completed"))


def _unattributed_prompt_rows(board: dict[str, Any], fresh: bool) -> list[UnattributedPromptRow]:
    if not fresh:
        return []
    notices = []
    for row in board.get("hot") or []:
        if (not isinstance(row, dict) or row.get("condition") != "NEEDS-PERMISSION"
                or row.get("root_path_known") is not False):
            continue
        session, pane, window, pane_id, source, text = (
            row.get(key) for key in ("session", "pane", "window", "pane_id", "source", "prompt_text")
        )
        if not all(isinstance(value, str) and value for value in (session, pane, window, pane_id, text)):
            continue
        if not pane.isdecimal() or not window.isdecimal() or not (pane_id.startswith("%") and pane_id[1:].isdecimal()):
            continue
        if source in PROMPT_SOURCES:
            notices.append(UnattributedPromptRow(session=session, pane=pane, window=window, pane_id=pane_id,
                                                  source=source, prompt_text=text))
    return notices


@dataclass(frozen=True)
class LiveInventory:
    """The collector's last CONFIRMED raw tmux inventory (cc-start-session-picker), as
    (name, realpath root) pairs, published with the snapshot of the same `revision`. Unlike
    `fleet.sessions` (projection cards) it includes sessions the projector budget-deferred and
    never carded. `state` "unavailable" means the latest inventory failed: the retained sessions
    are diagnostics only and prove nothing about what is running. Never mutated after publish."""

    state: str = "unavailable"
    sessions: tuple[tuple[str, str], ...] = ()
    revision: int = 0


@dataclass
class Snapshot:
    revision: int
    generated_at: str
    fleet: FleetSnapshot
    details: dict[str, SessionDetailView] = field(default_factory=dict)
    scopes: dict[str, AckScope] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)      # source_key -> absolute path
    #: session handle -> orchestrator.Published (immutable). Swapped with the snapshot, so a
    #: transcript GET pages exactly the index the detail's transcript_revision came from.
    transcripts: dict[str, Any] = field(default_factory=dict)


class Collector:
    def __init__(self, cfg: Config, *, handles: HandleTable, sampler: BoardSampler,
                 server_instance: str, mutations_enabled: bool, mutations_detail: str,
                 projects: "projects_lib.ProjectStore | None" = None) -> None:
        self.cfg = cfg
        self.handles = handles
        self.sampler = sampler
        self.server_instance = server_instance
        self.mutations_enabled = mutations_enabled
        self.mutations_detail = mutations_detail
        #: Command Center projects (projects.py). None in tests that do not exercise them.
        self.projects = projects
        #: Folder-browser shortcuts [(name, main checkout, repo id)], rebuilt every publish.
        self._shortcut_roots: list[tuple[str, str, str | None]] = []
        self._revision = 0
        self._board: dict[str, Any] | None = None
        self._board_fresh = BoardFreshness()
        self._feeds: dict[str, FeedState] = {}
        self._rr = RoundRobin()
        self._log_cache: dict[str, dict[str, Any]] = {}
        self._ask_cache: dict[str, dict[str, Any]] = {}
        self._last_reads: dict[tuple[str, str], readers.ReadResult] = {}
        self._projected: dict[str, Any] = {}
        self._projection_stamps: dict[str, tuple[int, int, int]] = {}
        self._project_index = 0                      # regular-lane cursor
        self._ephemeral_index = 0                    # ephemeral-lane cursor (D1)
        #: Consecutive budget deferrals per PHYSICAL session (root + identity_version) (D2).
        self._deferrals: dict[str, int] = {}
        #: Per PHYSICAL session (root + identity_version): a recreated session gets a new index.
        self._orch: dict[str, orchestrator.ConversationIndex] = {}
        #: Test-session provenance per PHYSICAL session: (parent root, parent session), read once.
        self._parents: dict[str, tuple[str | None, str | None]] = {}
        self._last_success_mono: float | None = None
        self._snapshot = Snapshot(
            revision=0,
            generated_at=_now_iso(),
            fleet=FleetSnapshot(
                revision=0, generated_at=_now_iso(), server_instance=server_instance,
                mutations_enabled=mutations_enabled, mutations_detail=mutations_detail,
                board=BoardFreshness(),
            ),
        )
        #: session id + incarnation -> pane context, refreshed by its own slow loop.
        self._pane_ctx: dict[str, list[Any]] = {}
        self._pane0_obs: dict[str, dict[str, Any]] = {}
        self._pane_targets: list[tuple[str, str]] = []
        self._tasks: list[asyncio.Task] = []
        self._stopping = asyncio.Event()
        # cc-worker-live-activity: `_worker_loop` is the ONLY writer of worker blocks. The fast
        # tick copies `_workers` onto the cards it builds; both sides hold `_snap_lock` around the
        # copy/patch and the snapshot swap, so a published block is never replaced by an older one.
        self._snap_lock = threading.Lock()
        self._workers: dict[str, WorkersBlock | None] = {}
        #: The session set of the latest SUCCESSFUL inventory (retained when discovery fails).
        self._worker_sessions: list[LiveSession] = []
        #: cc-start-session-picker: read-only view of the confirmed inventory (live_inventory()).
        self._live_inventory = LiveInventory()
        self._worker_orch_panes: dict[str, str] = {}
        self._worker_mem: dict[tuple[str, str], workers_lib.SeatMemory] = {}
        self._worker_pool = ThreadPoolExecutor(max_workers=workers_lib.CAPTURE_CONCURRENCY + 2,
                                               thread_name_prefix="forge-web-workers")

    # -- lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        self._tasks = [
            asyncio.create_task(self._fast_loop(), name="forge-web-fast"),
            asyncio.create_task(self._board_loop(), name="forge-web-board"),
            asyncio.create_task(self._pane_loop(), name="forge-web-panes"),
            asyncio.create_task(self._worker_loop(), name="forge-web-workers"),
        ]

    async def stop(self) -> None:
        self._stopping.set()
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks = []
        self._worker_pool.shutdown(wait=False, cancel_futures=True)

    # -- reads ---------------------------------------------------------------

    def snapshot(self) -> Snapshot:
        self.sampler.note_client_read(time.monotonic())
        if self._last_success_mono is not None:
            self._snapshot.fleet.board.last_success_age_s = time.monotonic() - self._last_success_mono
        return self._snapshot

    def transcript(self, key: str, cursor: str | None):
        """READ-ONLY transcript page for a live session handle. Never reads a directory, never
        spawns a process; pages the immutable index published with the current snapshot."""
        from .models import TranscriptPage

        snapshot = self.snapshot()
        if key not in snapshot.details:
            raise HandleError("unknown_session", "no live session for handle %s" % key)
        pub = snapshot.transcripts.get(key)
        if pub is None:
            if cursor:
                raise HandleError("cursor_invalid", "the transcript index was rebuilt; reload the newest page")
            return TranscriptPage(coverage="loading", coverage_note="Still loading retained history.",
                                  transcript_revision="0" * 16)
        return orchestrator.page(pub, self.handles, key, self.server_instance, cursor)

    def live_inventory(self) -> LiveInventory:
        """READ-ONLY: the last confirmed raw inventory (frozen; never a subprocess, never a
        scan). The dormant-sessions listing decides "not running" from this, not from cards."""
        with self._snap_lock:
            return self._live_inventory

    def request_refresh(self) -> None:
        self.sampler.request_refresh(time.monotonic())

    def board(self) -> dict[str, Any] | None:
        """The last GOOD board payload, or None if there has never been one. Read-only;
        callers must not mutate it."""
        return self._board

    async def live_identity(self, name: str) -> dict[str, str] | None:
        """A FRESH tmux probe for the revalidation step. Deliberately not the cached
        inventory: revalidation exists precisely because the cache may be two seconds old."""
        loop = asyncio.get_running_loop()
        sessions, state, _ = await loop.run_in_executor(None, list_sessions, self.cfg)
        if state != "ok":
            return None
        for session in sessions:
            if session.name == name:
                return {
                    "name": session.name,
                    "root": session.root,
                    "session_id": session.session_id,
                    "created": session.created,
                }
        return None

    # -- loops ---------------------------------------------------------------

    async def _fast_loop(self) -> None:
        while not self._stopping.is_set():
            started = time.monotonic()
            try:
                loop = asyncio.get_running_loop()
                inventory = await loop.run_in_executor(None, collect, self.cfg)
                await loop.run_in_executor(None, self._publish, inventory)
            except Exception as exc:                       # noqa: BLE001 - never die
                self._snapshot.fleet.tmux_detail = "collection error: %s" % exc
            elapsed = time.monotonic() - started
            await asyncio.sleep(max(0.0, FAST_TICK_S - elapsed))

    async def _pane_loop(self) -> None:
        """Context usage per pane. Slower than the fast tick and off its work budget: it is a
        handful of tmux reads per session and nothing else depends on it."""
        while not self._stopping.is_set():
            try:
                loop = asyncio.get_running_loop()
                targets = list(self._pane_targets)
                fresh: dict[str, list[Any]] = {}
                pane0: dict[str, dict[str, Any]] = {}
                for cache_key, session_id in targets:
                    contexts, observed = await loop.run_in_executor(None, panes.read_panes, self.cfg, session_id)
                    fresh[cache_key] = contexts
                    if observed is not None:
                        prior = self._pane0_obs.get(cache_key)
                        changed = (prior or {}).get("changed_at") if prior and prior.get("digest") == observed.digest else observed.captured_at
                        pane0[cache_key] = {"pane_id": observed.pane_id, "digest": observed.digest,
                                            "changed_at": changed, "captured_at": observed.captured_at}
                self._pane_ctx = fresh
                self._pane0_obs = pane0
            except Exception:                              # noqa: BLE001 - never die
                pass
            await asyncio.sleep(PANE_TICK_S)

    # -- worker seats (cc-worker-live-activity) --------------------------------------------------

    @staticmethod
    async def _bounded(future: Any, deadline: float) -> Any:
        """The future's result by `deadline`, else None (a failed or late read is "not read")."""
        try:
            return await asyncio.wait_for(asyncio.shield(future),
                                          timeout=max(0.0, deadline - time.monotonic()))
        except Exception:                                  # noqa: BLE001 - TimeoutError included
            return None

    async def _worker_loop(self) -> None:
        """The ONLY writer of worker blocks. Independent of the fast tick, of `discovery.collect`
        and its 5 s timeouts. Slot k starts at start_0 + 2.0 k and publishes at its end."""
        loop = asyncio.get_running_loop()
        start = time.monotonic()
        while not self._stopping.is_set():
            try:
                await self._worker_slot(loop, start)
            except Exception:                              # noqa: BLE001 - never die
                pass
            start += workers_lib.WORKER_PERIOD_S
            now = time.monotonic()
            if now > start + 0.1:          # compute overran its slot: publish was late; restart now
                start = now
            elif now < start:
                await asyncio.sleep(start - now)

    async def _worker_slot(self, loop: asyncio.AbstractEventLoop, start: float) -> None:
        w = workers_lib
        sessions = list(self._worker_sessions)
        # Phase A [start, start + 0.8]: list-panes, fleet ps and each session roster.
        deadline_a = start + w.PHASE_TIMEOUT_S
        panes_f = loop.run_in_executor(self._worker_pool, w.read_panes_wide, self.cfg)
        procs_f = loop.run_in_executor(self._worker_pool, w.read_procs, self.cfg)
        roster_f = {s.session_id: loop.run_in_executor(self._worker_pool, panes.read_roster,
                    self.cfg, s.session_id, w.PHASE_TIMEOUT_S) for s in sessions}
        rows = await self._bounded(panes_f, deadline_a)
        procs = await self._bounded(procs_f, deadline_a)
        rosters = {sid: await self._bounded(f, deadline_a) for sid, f in roster_f.items()}
        # Phase B [end of A, <= start + 1.6]: every seat's capture, concurrently.
        observed_mono, observed_at = time.monotonic(), w.iso_now()
        plan = self._worker_plan(sessions, rows, rosters)
        targets = sorted({pane.pane_id for _, seats, _ in plan if seats
                          for pane in seats.values() if isinstance(pane, w.PaneRow)})
        deadline_b = min(observed_mono + w.PHASE_TIMEOUT_S, start + w.PHASE_B_END_S)
        futures = {pid: loop.run_in_executor(self._worker_pool, w.capture, self.cfg, pid) for pid in targets}
        screens = {pid: await self._bounded(fut, deadline_b) for pid, fut in futures.items()}
        # Compute: classify and describe.
        computed = await loop.run_in_executor(self._worker_pool, self._compute_workers, plan,
                                              rows is not None, procs, screens, observed_at)
        # Publish at exactly start + 2.0.
        await asyncio.sleep(max(0.0, start + w.PUBLISH_OFFSET_S - time.monotonic()))
        self._publish_workers(computed, w.iso_now())

    def _worker_plan(self, sessions: list[LiveSession], rows: Any,
                     rosters: dict[str, tuple[str, ...] | None]) -> list[tuple[LiveSession, Any, Any]]:
        plan: list[tuple[LiveSession, Any, Any]] = []
        for session in sessions:
            roster = rosters.get(session.session_id)
            seats = None
            if rows is not None and roster is not None:
                mine = [r for r in rows if r.session_id == session.session_id]
                key = session.root + session.identity_version
                seats = workers_lib.resolve_seats(mine, self._worker_orch_panes.get(key), roster)
            plan.append((session, seats, roster))
        return plan

    def _compute_workers(self, plan: list[tuple[LiveSession, Any, Any]], inventory_ok: bool, procs: Any,
                         screens: dict[str, str | None],
                         observed_at: str) -> dict[str, tuple[str, bool, list[Any]] | None]:
        w = workers_lib
        out: dict[str, tuple[str, bool, list[Any]] | None] = {}
        alive: set[tuple[str, str]] = set()
        for session, seats, roster in plan:
            key = session.root + session.identity_version
            if not inventory_ok:
                # Row 1 for every seat of a session that already had a block; none for the rest.
                prior = self._workers.get(key)
                # Reuse only this exact session incarnation's previously verified seat list
                # if both inventory and roster are unavailable.
                retained = [x for x in prior.seats if roster is None or x.label in roster] if prior else []
                out[key] = ((observed_at, False, [w.unconfirmed_seat(x.label, x.pane, observed_at) for x in retained])
                            if retained else None)
                alive.update((key, x.label) for x in retained)
                # The outage is not a witnessed period: no start carries across it.
                for x in retained:
                    mem = self._worker_mem.get((key, x.label))
                    if mem is not None:
                        w.forget_witness(mem)
                continue
            if seats is None:
                out[key] = None
                continue
            result = []
            for label, pane in seats.items():
                screen = "unknown"
                if isinstance(pane, w.PaneRow):
                    screen = w.classify(w.SEAT_PROVIDER[label], screens.get(pane.pane_id), pane.width)
                mem = self._worker_mem.setdefault((key, label), w.SeatMemory())
                alive.add((key, label))
                result.append(w.describe(w.SeatInput(label=label, inventory_ok=True, pane=pane,
                                                     procs=procs, screen=screen), mem, observed_at))
            out[key] = (observed_at, True, result)
        self._worker_mem = {k: v for k, v in self._worker_mem.items() if k in alive}
        return out

    def _publish_workers(self, computed: dict[str, tuple[str, bool, list[Any]] | None], server_now: str) -> None:
        """Store the slot's blocks and patch the CURRENT snapshot's cards and details."""
        blocks = {key: (None if value is None else WorkersBlock(
            observed_at=value[0], server_now=server_now, inventory_ok=value[1], seats=value[2]))
            for key, value in computed.items()}
        with self._snap_lock:
            self._workers = blocks
            snapshot = self._snapshot
            for card in snapshot.fleet.sessions:
                block = blocks.get(_worker_key(card.identity))
                card.workers = block
                detail = snapshot.details.get(card.identity.key)
                if detail is not None:
                    detail.workers = block

    async def _board_loop(self) -> None:
        while not self._stopping.is_set():
            now = time.monotonic()
            allowed, reason = self.sampler.should_start(now)
            if not allowed:
                self._board_fresh.collection_state = (
                    "suspended" if "suspended" in reason else self._board_fresh.collection_state
                )
                self._board_fresh.next_attempt_in_s = max(
                    0.0, self.sampler.state.next_attempt_at - now
                )
                await asyncio.sleep(BOARD_TICK_S)
                continue
            self.sampler.started(now)
            outcome, duration, payload, rc = await self._scan_board()
            delay = self.sampler.record(outcome, duration, time.monotonic())
            self._apply_board(outcome, payload, rc, delay)

    async def _scan_board(self) -> tuple[BoardOutcome, float, dict[str, Any] | None, int | None]:
        started = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.cfg.board_cmd,
                cwd=str(self.cfg.checkout),
                env=child_env(self.cfg),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError:
            return BoardOutcome.ERROR, time.monotonic() - started, None, None
        total = 0
        async def capture(stream):
            nonlocal total
            chunks = []
            while True:
                block = await stream.read(65536)
                if not block:
                    return b"".join(chunks)
                total += len(block)
                if total > readers.SUBPROCESS_MAX:
                    raise ValueError("board output exceeds 4 MiB")
                chunks.append(block)

        async def reap():
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            async def discard(stream):
                while await stream.read(65536):
                    pass
            await asyncio.gather(discard(proc.stdout), discard(proc.stderr))
            await proc.wait()

        jobs = [asyncio.create_task(capture(proc.stdout)), asyncio.create_task(capture(proc.stderr))]
        try:
            out, _err = await asyncio.wait_for(asyncio.gather(*jobs), timeout=MAX_SCAN_S)
            await proc.wait()
        except (asyncio.TimeoutError, ValueError) as exc:
            await reap()
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            return (BoardOutcome.TIMEOUT if isinstance(exc, asyncio.TimeoutError) else BoardOutcome.INVALID,
                    time.monotonic() - started, None, None)
        except asyncio.CancelledError:
            await reap()
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            raise
        duration = time.monotonic() - started
        rc = proc.returncode
        try:
            payload = json.loads(out.decode("utf-8", "replace"))
        except ValueError:
            payload = None
        if rc == 75 and isinstance(payload, dict) and payload.get("busy"):
            return BoardOutcome.BUSY, duration, payload, rc
        if rc != 0:
            return BoardOutcome.ERROR, duration, payload, rc
        if not isinstance(payload, dict) or payload.get("schema") != "cc-board/1":
            return BoardOutcome.INVALID, duration, None, rc
        return BoardOutcome.SUCCESS, duration, payload, rc

    def _apply_board(self, outcome: BoardOutcome, payload: dict[str, Any] | None,
                     rc: int | None, delay: float) -> None:
        fresh = self._board_fresh
        fresh.exit_code = rc
        fresh.last_attempt_at = _now_iso()
        fresh.next_attempt_in_s = delay
        if outcome is BoardOutcome.SUCCESS and payload is not None:
            self._board = payload
            self._last_success_mono = time.monotonic()
            fresh.schema_name = str(payload.get("schema") or "")
            fresh.generated_at = payload.get("generated_at")
            fresh.heartbeat = payload.get("heartbeat")
            fresh.heartbeat_age_s = payload.get("heartbeat_age_s")
            fresh.stale = payload.get("stale")
            fresh.busy = False
            fresh.unavailable_reason = None
            fresh.last_success_at = _now_iso()
            fresh.last_success_age_s = 0.0
            fresh.collection_state = "ok"
            return
        # BUSY / INVALID / TIMEOUT / ERROR all RETAIN the last good board, VISIBLY STALE.
        # No prior success means UNAVAILABLE, never "clear".
        if outcome is BoardOutcome.BUSY and payload is not None:
            fresh.busy = True
            # `stale` is deliberately ABSENT from a busy payload; do not invent a value.
            fresh.unavailable_reason = str(payload.get("unavailable_reason") or "state_lock_busy")
        else:
            fresh.busy = False
            fresh.unavailable_reason = {
                BoardOutcome.INVALID: "invalid_board_output",
                BoardOutcome.TIMEOUT: "board_scan_timeout",
                BoardOutcome.ERROR: "board_exit_%s" % rc,
            }.get(outcome, "unknown")
        fresh.collection_state = "unavailable" if self._board is None else (
            "busy" if fresh.busy else "stale"
        )
        if self.sampler.state.last_success_at is not None:
            fresh.last_success_age_s = time.monotonic() - self.sampler.state.last_success_at

    # -- projection ----------------------------------------------------------

    def _publish(self, inventory: Inventory) -> None:
        board = self._board or {}
        board_ok = self._board_fresh.collection_state == "ok" and not self._board_fresh.stale
        unattributed_prompts = _unattributed_prompt_rows(board, board_ok)
        if inventory.state != "ok":
            self._snapshot.fleet.unattributed_prompt_rows = unattributed_prompts
            self._snapshot.fleet.tmux_state = "unavailable"
            self._snapshot.fleet.tmux_detail = inventory.detail + "; retaining last successful inventory"
            self._snapshot.fleet.board = self._board_fresh.model_copy()
            with self._snap_lock:
                self._live_inventory = replace(self._live_inventory, state="unavailable")
            # Saved projects stay listed while tmux cannot be read (C1: a project does not
            # depend on live sessions); members come from the retained inventory.
            self.refresh_projects()
            return
        # One-time project seeding (plan §3.3): only on an OK inventory ("unavailable" is not
        # "empty"), only when the launcher enabled mutations, only against an ABSENT file.
        if (self.projects is not None and self.cfg.mutations_enabled_at_launch
                and self.projects.load()[0] == "unseeded"):
            try:
                self.projects.seed_once(inventory.sessions)
            except (OSError, projects_lib.ProjectError) as exc:
                projects_lib.log.warning("command-center projects not seeded: %s", exc)
        self._refresh_parents(inventory.sessions)
        rows_by_root: dict[str, list[BoardItem]] = {}
        for key in ("hot", "active", "parked"):
            for row in board.get(key) or []:
                if not isinstance(row, dict):
                    continue
                if row.get("condition") == "NEEDS-PERMISSION" and row.get("root_path_known") is False:
                    continue
                item = BoardItem(
                    condition=str(row.get("condition") or ""),
                    row_class=str(row.get("class") or key),
                    state=row.get("state"),
                    msg=str(row.get("msg") or ""),
                    slug=row.get("slug"),
                    stage=row.get("stage"),
                    acked=bool(row.get("acked")),
                    session=row.get("session"),
                    incarnation=str(row["incarnation"]) if row.get("incarnation") is not None else None,
                    root=os.path.realpath(str(row.get("root") or "")),
                    label=row.get("label"),
                    pane=str(row["pane"]) if isinstance(row.get("pane"), (str, int)) else None,
                    window=str(row["window"]) if isinstance(row.get("window"), (str, int)) else None,
                    pane_id=row["pane_id"] if isinstance(row.get("pane_id"), str) else None,
                    source=row["source"] if row.get("source") in PROMPT_SOURCES else None,
                    prompt_text=row["prompt_text"] if isinstance(row.get("prompt_text"), str) else None,
                )
                rows_by_root.setdefault(item.root, []).append(item)

        cards: list[SessionCard] = []
        details: dict[str, SessionDetailView] = {}
        scopes: dict[str, AckScope] = {}
        sources: dict[str, str] = {}
        fleet_roots = {s.root for s in inventory.sessions}

        feed_keys = [s.root + s.identity_version for s in inventory.sessions]
        due = set(self._rr.take(feed_keys))

        started = time.monotonic()
        sessions = inventory.sessions
        changed: list[LiveSession] = []
        pending_stamps: dict[str, tuple[int, ...]] = {}
        for candidate in sessions:
            cache_key = candidate.root + candidate.identity_version
            adir = os.path.join(candidate.root, ".dev", "attention", "turns")
            key = orchestrator.inc_key(os.path.realpath(candidate.root), candidate.name,
                                       candidate.session_id, candidate.created)
            paths = (
                os.path.join(adir, "live.%s.json" % key),
                os.path.join(adir, "current.%s.json" % key),
                os.path.join(candidate.root, ".dev", "forge-tmp", "orchestrator-events.log"),
            )
            stamp = tuple(os.stat(path).st_mtime_ns if os.path.isfile(path) else 0 for path in paths)
            if self._projection_stamps.get(cache_key) != stamp:
                changed.append(candidate)
            pending_stamps[cache_key] = stamp
        # F-015 (regression vs 93d25f5, retry pass): "changed first" reordering plus a cap on how
        # much of the budget `changed` could take still starved sessions past the cap with 7+
        # always-changing sessions, and — because `rotated`'s own cursor advanced over the QUIET
        # list only — could skip a quiet session forever once there were 16+ sessions (see
        # retry/issues.md, cause 3). Restore the base rotation over ALL sessions; `changed` now
        # only decides `refresh_feed` below, and a session's stamp is recorded only once it is
        # actually projected this tick (not merely seen), so a deferred session is re-checked
        # next tick instead of being wrongly marked steady.
        # cc-idle-status-flicker D1: regular then ephemeral lane, each rotated by its own cursor and
        # bounded by its own count/wall budget, through one loop that delegates to _project_session.
        regular = [s for s in sessions if not ephemeral_lib.is_ephemeral_root(s.root)]
        ephemeral = [s for s in sessions if ephemeral_lib.is_ephemeral_root(s.root)]
        self._project_index %= max(1, len(regular))
        self._ephemeral_index %= max(1, len(ephemeral))
        lanes = {
            "regular": (REGULAR_PROJECTIONS_PER_TICK, REGULAR_BUDGET_S),
            "ephemeral": (EPHEMERAL_PROJECTIONS_PER_TICK, EPHEMERAL_BUDGET_S),
        }
        ordered = ([("regular", s) for s in regular[self._project_index:] + regular[:self._project_index]]
                   + [("ephemeral", s) for s in ephemeral[self._ephemeral_index:] + ephemeral[:self._ephemeral_index]])
        changed_keys = {candidate.root + candidate.identity_version for candidate in changed}
        refreshed = {"regular": 0, "ephemeral": 0}
        lane_started: dict[str, float] = {}
        for lane, session in ordered:
            cache_key = session.root + session.identity_version
            cap, budget = lanes[lane]
            lane_started.setdefault(lane, time.monotonic())
            done = refreshed[lane]
            if done >= cap or (done and time.monotonic() - lane_started[lane] > budget):
                cached = self._projected.get(cache_key)
                if cached is not None:
                    identity, prior_card, prior_detail, scope, source_map = cached
                    card = prior_card.model_copy(deep=True)
                    detail = prior_detail.model_copy(deep=True)
                    for source in card.sources:
                        source.state = SourceState.STALE
                        source.detail = "Collection budget deferred this source; last good retained"
                    detail.sources = card.sources
                    misses = self._deferrals.get(cache_key, 0) + 1
                    self._deferrals[cache_key] = misses
                    if detail.orchestrator is not None:
                        # D2: a settled-idle view keeps its status line through any number of
                        # misses; any other view says "stale" only from the third miss on.
                        detail.orchestrator.collection = (
                            "ok" if _settled_idle(prior_detail.orchestrator)
                            or misses < NONIDLE_STALE_AFTER_MISSES else "stale")
                    cards.append(card)
                    details[identity.key] = detail
                    scopes[identity.key] = scope
                    sources.update(source_map)
                continue
            refreshed[lane] += 1
            identity, card, detail, scope, source_map = self._project_session(
                session, inventory, [r for r in rows_by_root.get(session.root, [])
                    if r.session == session.name and (not r.incarnation or r.incarnation == session.created)],
                refresh_feed=(cache_key in due or cache_key in changed_keys),
                fleet_roots=fleet_roots, board=board,
            )
            self._projected[cache_key] = (identity, card, detail, scope, source_map)
            self._projection_stamps[cache_key] = pending_stamps[cache_key]
            self._deferrals.pop(cache_key, None)
            cards.append(card)
            details[identity.key] = detail
            scopes[identity.key] = scope
            sources.update(source_map)

        self._pane_targets = [(s.session_id + "|" + s.created, s.session_id) for s in sessions]
        for card in cards:
            ctx = self._pane_ctx.get(card.identity.session_id + "|" + card.identity.created, [])
            card.pane_context = list(ctx)
            if card.identity.key in details:
                details[card.identity.key].pane_context = list(ctx)
        self._project_index = (self._project_index + refreshed["regular"]) % max(1, len(regular))
        self._ephemeral_index = (self._ephemeral_index + refreshed["ephemeral"]) % max(1, len(ephemeral))
        transcripts: dict[str, Any] = {}
        for card in cards:
            ident = card.identity
            index = self._orch.get(ident.root + "%s|%s|%s" % (ident.name, ident.session_id, ident.created))
            if index is not None and index.published is not None:
                transcripts[ident.key] = index.published
        keep_projection = {s.root + s.identity_version for s in sessions}
        self._projected = {k: v for k, v in self._projected.items() if k in keep_projection}
        self._projection_stamps = {k: v for k, v in self._projection_stamps.items()
                                   if k in keep_projection}
        self._deferrals = {k: v for k, v in self._deferrals.items() if k in keep_projection}
        # Evict departed sessions ONLY after a SUCCESSFUL inventory.
        if inventory.state == "ok":
            keep = {s.root + s.identity_version for s in inventory.sessions}
            for key in [k for k in self._feeds if k not in keep]:
                self._feeds.pop(key, None)
            for key in [k for k in self._orch if k not in keep]:
                self._orch.pop(key, None)

        live_handles = {HandleTable.compute_key("session", None, s.root, s.identity_version)
                        for s in inventory.sessions}
        # Manual assignments outlive a forge-web restart (handles are deterministic) but not their
        # session. Pruned ONLY here, from a confirmed inventory (the unavailable branch returned
        # above), never from `cards` (a budget-deferred session can be absent from them).
        if (self.projects is not None and self.cfg.mutations_enabled_at_launch
                and any(k not in live_handles for k in self.projects.assignments())):
            try:
                self.projects.prune_assignments(live_handles)
            except (OSError, projects_lib.ProjectError) as exc:
                projects_lib.log.warning("command-center assignments not pruned: %s", exc)
        self._last_reads = {k: v for k, v in self._last_reads.items() if k[0] in live_handles}
        self._log_cache = {k: v for k, v in self._log_cache.items() if k in live_handles}
        self._ask_cache = {k: v for k, v in self._ask_cache.items() if k in live_handles}
        self._revision += 1
        raw_ends, ended_truncated, ended_listing_incomplete = readers.end_journals(
            os.path.expanduser(os.environ.get("FORGE_END_DIR", "~/.local/state/forge/ends"))
        )
        ended = [self._end_notice(value) for value in raw_ends]
        fleet = FleetSnapshot(
            revision=self._revision,
            generated_at=_now_iso(),
            server_instance=self.server_instance,
            mutations_enabled=self.mutations_enabled,
            mutations_detail=self.mutations_detail,
            tmux_state="ok" if inventory.state == "ok" else "unavailable",
            tmux_detail=inventory.detail,
            board=self._board_fresh.model_copy(),
            sessions=cards,
            unattributed_prompt_rows=unattributed_prompts,
            projects=self._projects_view(cards, inventory),
            ended=ended,
            ended_truncated=ended_truncated,
            ended_listing_incomplete=ended_listing_incomplete,
        )
        for card in cards:
            details[card.identity.key].revision = self._revision
        # cc-worker-live-activity: hand the worker loop the confirmed session set and the
        # orchestrator's recorded pane ids (pre-receipt layout fallback). The unavailable early
        # return above never reaches here, so the worker loop keeps the last confirmed set.
        self._worker_sessions = list(inventory.sessions)
        orch_panes: dict[str, str] = {}
        for session in inventory.sessions:
            key = session.root + session.identity_version
            index = self._orch.get(key)
            live = index.published.live if index is not None and index.published is not None else None
            if live and isinstance(live.get("tmux_pane"), str):
                orch_panes[key] = live["tmux_pane"]
        self._worker_orch_panes = orch_panes
        live_pairs = tuple((s.name, os.path.realpath(s.root)) for s in inventory.sessions)
        with self._snap_lock:
            self._live_inventory = LiveInventory(state="ok", sessions=live_pairs, revision=self._revision)
            for card in cards:
                block = self._workers.get(_worker_key(card.identity))
                card.workers = block
                details[card.identity.key].workers = block
            self._snapshot = Snapshot(
                revision=self._revision, generated_at=fleet.generated_at, fleet=fleet,
                details=details, scopes=scopes, sources=sources, transcripts=transcripts,
            )

    def _end_notice(self, value: dict[str, Any]) -> EndNotice:
        identity = value["identity"]
        raw = value.get("components") if isinstance(value.get("components"), dict) else {}
        components = [EndComponent(name=name, state=str(row.get("state", "unknown")),
                                   detail=str(row.get("detail", "")))
                      for name, row in raw.items() if isinstance(row, dict)]
        tmux = next((row for row in components if row.name == "tmux"), None)
        dirty = any(row.state in ("failed", "unknown", "pending") for row in components)
        result = "unknown" if tmux is None or tmux.state == "unknown" else (
            "not_ended" if tmux.state == "failed" else "partial" if dirty else "ended")
        key = self.handles.issue("end", None, str(identity["root"]), str(value["end_id"]),
            payload={"root": str(identity["root"]), "end_id": str(value["end_id"]),
                     "name": str(identity["name"]), "session_id": str(identity["session_id"]),
                     "created": str(identity["created"]),
                     "key": value.get("session_key")})
        raw_tracking = value.get("tracking") if isinstance(value.get("tracking"), dict) else None
        tracking = None
        if raw_tracking and raw_tracking.get("mode") in ("tracked", "ignored", "unknown"):
            changed = raw_tracking.get("changed_paths")
            planned = raw_tracking.get("planned_paths")
            tracking = EndTracking(mode=str(raw_tracking["mode"]),
                planned_paths=[str(p) for p in planned] if isinstance(planned, list) else [],
                changed_paths=[str(p) for p in changed] if isinstance(changed, list) else [])
        finished_at = value.get("finished_at")
        # V2-1: "still running" is a backend fact, re-checked on every read (so it survives a
        # backend restart), never guessed from how many of the 12 named components a mid-run
        # journal happens to have written so far. Only an unfinished journal is worth the
        # check; a finished one is never "running" regardless of what its `process` says.
        running = (not finished_at) and _process_running(value.get("process"))
        return EndNotice(end_id=str(value["end_id"]), end_key=key, name=str(identity["name"]),
                         root=str(identity["root"]), finished_at=finished_at,
                         result=result, components=components, running=running,
                         closed=value.get("closed") if isinstance(value.get("closed"), list) else [],
                         next_start=value.get("next_start") if isinstance(value.get("next_start"), dict) else None,
                         tracking=tracking)

    def _projects_view(self, cards: list[SessionCard], inventory: Inventory) -> ProjectsView:
        """Saved projects with their live members (recomputed every publish; only manual
        overrides are stored), and the folder-browser shortcut cache. File reads only."""
        self._shortcut_roots = directories_lib.shortcut_roots(spawn_roots(inventory))
        return self._build_projects(cards)

    def _build_projects(self, cards: list[SessionCard]) -> ProjectsView:
        if self.projects is None:
            state, records, detail, assignments = "unavailable", [], "no project store is configured", {}
        else:
            state, records, detail = self.projects.load()
            assignments = self.projects.assignments()
        sessions = [(c.identity.key, c.identity.root) for c in cards]
        parents = {c.identity.key: c.identity.parent_root for c in cards if c.identity.parent_root}
        return ProjectsView.model_validate(projects_lib.view(state, detail, records, sessions,
                                                             assignments=assignments, parents=parents))

    def refresh_projects(self) -> None:
        """After a project or assignment write: rebuild `fleet.projects` IN PLACE from the
        cached cards so the next GET reflects it. Reads only; no revision bump."""
        fleet = self._snapshot.fleet
        fleet.projects = self._build_projects(fleet.sessions)

    def _refresh_parents(self, sessions: list[LiveSession]) -> None:
        """D3 provenance, read ONCE per physical session and only for test (ephemeral) sessions,
        so a regular fleet costs no extra tmux call. A failed probe is retried next tick."""
        live = {s.root + s.identity_version for s in sessions}
        self._parents = {k: v for k, v in self._parents.items() if k in live}
        for session in sessions:
            key = session.root + session.identity_version
            if key in self._parents or not ephemeral_lib.is_ephemeral_root(session.root):
                continue
            found = session_parent(self.cfg, session.session_id)
            if found is not None:
                self._parents[key] = found

    def shortcuts(self) -> list[tuple[str, str, str | None]]:
        return list(self._shortcut_roots)

    def _project_session(
        self, session: LiveSession, inventory: Inventory, rows: list[BoardItem],
        *, refresh_feed: bool, fleet_roots: set[str], board: dict[str, Any],
    ) -> tuple[SessionIdentity, SessionCard, SessionDetailView, AckScope, dict[str, str]]:
        projection_now = time.time()             # one projection clock per session (D4)
        label, label_source, alias, repo_id = label_for(session.root, inventory.registry)
        parent_root, parent_session = self._parents.get(session.root + session.identity_version, (None, None))
        key = self.handles.issue(
            "session", None, session.root, session.identity_version,
            payload={"name": session.name, "root": session.root,
                     "session_id": session.session_id, "created": session.created},
        )
        identity = SessionIdentity(
            key=key, name=session.name, root=session.root, session_id=session.session_id,
            created=session.created, label=label, label_source=LabelSource(label_source),
            repo_alias=alias, repo_id=repo_id, has_dev=session.has_dev,
            ephemeral=ephemeral_lib.is_ephemeral_root(session.root),
            parent_root=parent_root, parent_session=parent_session,
        )

        statuses: list[SourceStatus] = []
        source_map: dict[str, str] = {}

        def note(skey: str, label_text: str, result: readers.ReadResult) -> None:
            statuses.append(SourceStatus(
                key="%s:%s" % (key, skey), label=label_text,
                state=SourceState(result.state if result.state in
                                  {s.value for s in SourceState} else "malformed"),
                detail=result.detail, observed_at=result.observed_at,
                source_at=result.source_at, size_bytes=result.size_bytes,
                read_limit_hit=result.limit_hit,
            ))
            source_map["%s:%s" % (key, skey)] = result.path

        def retained(kind, result):
            cache_key = (key, kind)
            if result.state == "ok":
                self._last_reads[cache_key] = result
            elif result.state != "absent" and readers.safe_source(result.path) and cache_key in self._last_reads:
                old = self._last_reads[cache_key]
                result.text, result.data = old.text, old.data
                result.state = "stale"
                result.detail += "; showing last successful read at " + old.observed_at
            elif result.state == "absent" or not readers.safe_source(result.path):
                self._last_reads.pop(cache_key, None)
            return result

        context = retained("context", readers.context_for(session.root, session.name))
        note("context", ".dev/forge-context.%s.yml" % session.name, context)
        status = retained("status", readers.status_for(session.root, session.name))
        note("status", ".dev/forge-status.%s.md" % session.name, status)
        usage = retained("usage", readers.usage_for(session.root, session.name))
        note("usage", ".dev/forge-usage.%s.yml" % session.name, usage)

        context_data = context.data if isinstance(context.data, dict) else {}
        active_slug = str(context_data.get("active_pipeline") or "") or None

        logs: dict[str, tuple[list[dict[str, Any]], bool]] = self._log_cache.setdefault(key, {})
        # Active slug plus rotating bounded proposals: no full history walk per tick.
        slug_names = readers.rotating_names(os.path.join(session.root, ".dev", "proposals"), 8, "logs:" + key)
        for slug in dict.fromkeys(([active_slug] if active_slug else []) + slug_names):
            entries, clean, result = readers.read_log_entries(session.root, slug)
            if result.state == "ok":
                logs[slug] = (entries, clean)
            elif result.state == "absent" or (result.path and not readers.safe_source(result.path)):
                logs.pop(slug, None)
            elif slug not in logs:
                logs[slug] = (entries, False)
            else:
                result.state = "stale"
                result.detail += "; retaining previously read log"
            if slug == active_slug:
                note("log", ".dev/proposals/%s/forge-log.yml" % slug, result)

        while len(logs) > 64:
            victim = next(k for k in logs if k != active_slug)
            logs.pop(victim)

        facts = stage_facts(
            session=session, session_key=key, handles=self.handles, logs=logs,
            context=context_data, board_rows=rows,
            status_excerpt=(status.text or "")[:2000] if status.text else None,
            now=projection_now,
        )

        # cc-initiative-progress-bar S7: the session's explicit selection, its record and the
        # selected slug's own log, read directly every tick (no rotation lag). Never a fallback to
        # another slug; any failure is None plus the reason on the most specific source row (C6).
        try:
            initiative_read = initiative_lib.collect(session.root, session, facts)
        except Exception as exc:                          # noqa: BLE001 - fail closed, never take the card down
            failed = readers.ReadResult("", "malformed", "initiative projection failed: %s" % str(exc)[:160])
            initiative_read = initiative_lib.InitiativeRead(failed, failed, failed)
        init_slug = initiative_read.slug or "(none selected)"
        note("initiative-selection", ".dev/initiatives/selection.%s.yml" % session.name, initiative_read.selection)
        note("initiative", ".dev/initiatives/%s.yml" % init_slug, initiative_read.record)
        note("initiative-log", ".dev/proposals/%s/forge-log.yml (initiative)" % init_slug, initiative_read.log)
        initiative = initiative_read.progress

        objective, objective_source = (None, None)
        if active_slug:
            objective, objective_source = readers.objective_excerpt(session.root, active_slug)

        created_epoch = int(session.created) if session.created.isdigit() else None
        ask_cache = self._ask_cache.setdefault(key, {})
        for record in readers.open_asks(session.root, session.name, created_epoch):
            ask_cache[record["_path"]] = record
        for path in list(ask_cache):
            if not os.path.isfile(path) or not readers.safe_source(path):
                ask_cache.pop(path)
        if len(ask_cache) > 200:
            ask_cache = dict(list(ask_cache.items())[-200:])
            self._ask_cache[key] = ask_cache
        asks = [self._ask_card(key, record) for record in ask_cache.values()]

        feed_key = session.root + session.identity_version
        state = self._feeds.get(feed_key)
        if state is None:
            state = FeedState(cursor=LogCursor(
                path=os.path.join(session.root, ".dev", "forge-tmp", "orchestrator-events.log")
            ))
            self._feeds[feed_key] = state
        if refresh_feed:
            lines = state.cursor.read_new()
            entries, omitted = events_to_entries(
                lines, state.cursor, name=session.name,
                session_id=session.session_id, created=session.created,
            )
            state.omitted_without_proof += omitted
            state.extend(entries)
            state.extend(attention_entries(
                session.root, name=session.name, created_epoch=created_epoch,
                seen=state.attention_seen,
            ))

            structured = []
            for record in readers.callbacks_for(session.root, None):
                if not record.get("_overflow") and not record.get("_invalid"):
                    structured.append(("callback:" + str(record.get("callback_id") or ""),
                                       {**record, "root": session.root}))
            for kind in ("tasks", "episodes"):
                for record in (board.get(kind) or [])[:200]:
                    source_identity = record.get("task_id" if kind == "tasks" else "episode_id") if isinstance(record, dict) else None
                    if source_identity and record.get("root"):
                        structured.append((kind + ":" + os.path.realpath(str(record["root"])) + ":" + str(source_identity), record))
            state.extend(structured_entries(session.root, name=session.name, created_epoch=created_epoch,
                         records=structured, seen=state.attention_seen))

        responses = []
        for entry in reversed(state.entries):
            did = entry.detail.get("dispatch_id")
            if not did:
                continue
            card = response_for_dispatch(session.root, session.name, did, created_epoch)
            if card is not None:
                responses.append(card)
            if len(responses) >= 20:
                break

        latest = current_session_reply(session.root, session.name, created_epoch)
        if latest and not any(r.dispatch_id in latest.attributed_dispatch_ids for r in responses):
            responses.append(latest)

        scopes = {kind: ack_scope(board or None, target, kind, fleet_roots)
            for kind, target in (("session", session.name), ("root", session.root),
                                 ("root_basename", os.path.basename(session.root)))}
        if active_slug:
            scopes['slug'] = ack_scope(board or None, active_slug, 'slug', fleet_roots)
        scope = scopes["session"]

        statuses.append(SourceStatus(key=key + ":collection-budget", label="Collection budget",
            state=SourceState.OK, detail="Regular sessions: at most 8 / 250 ms of completed work per tick; test sessions: at most 2 / 50 ms, projected after regular sessions; independent rotation cursors; up to 10 sessions / 300 ms per tick in total. 8 proposal and 128 attention names per session. Large inventories rotate; cached sources may lag."))
        card = SessionCard(
            identity=identity, objective_excerpt=objective, objective_source=objective_source,
            stage=facts, attention_count=sum(1 for r in rows if not r.acked and r.row_class == "hot"), open_ask_count=sum(1 for a in asks if a.actionable),
            board_items=rows, sources=statuses,
            partial_startup=not session.has_dev, initiative=initiative,
        )
        # Orchestrator view (plan Step 7): built AFTER asks, rows, stage facts and the feed so it
        # can only cite what this tick already validated. Fail-closed to an "unavailable" view:
        # a projection bug can never take down the rest of the session detail.
        board_ok = self._board_fresh.collection_state == "ok" and not self._board_fresh.stale
        meta = board.get("meta")
        retired = meta.get("retired_records") if isinstance(meta, dict) else None
        try:
            index = self._orch.get(feed_key)
            if index is None:
                index = self._orch[feed_key] = orchestrator.ConversationIndex(
                    session=session, transcript_roots=self.cfg.transcript_roots)
            pub = index.refresh()
            # F-014/F-017: look the pane up by the pane ID the live record carries, never by
            # index 0 — tmux renumbers panes after a kill, and a second window can also have its
            # own index-0 pane, so an index lookup can silently resolve to the wrong pane.
            panes_for_session = inventory.pane_commands.get(session.session_id, []) if inventory.pane_commands is not None else []
            recorded_pane_id = pub.live.get("tmux_pane") if pub.live else None
            pane_match = next((cmd for (_idx, pid, cmd) in panes_for_session if pid == recorded_pane_id), None) \
                if recorded_pane_id else None
            orch_view = orchestrator.project_view(
                pub, asks=asks, rows=rows, facts=facts,
                feed=index.note_milestones(state.entries[-200:]), board_fresh=board_ok,
                retired_records=retired if isinstance(retired, list) else None,
                # F-038: a live record that has never recorded a pane id (empty string) is "pane
                # not known", not "gone" — only an INVENTORY with no pane id FOR THIS live record
                # counts as known-and-absent.
                pane_known=inventory.pane_commands is not None and bool(recorded_pane_id),
                pane_present=pane_match is not None,
                pane_command=pane_match, now=projection_now,
                handles=self.handles, session_key=key)
        except Exception:
            orch_view = orchestrator.unavailable_view()
        summary = orch_view.summary
        card.activity = summary.live
        card.status = summary.live.state
        card.status_text = summary.live.line
        summary.state = summary.live.state
        summary.activity = summary.live.line
        card.awaiting_count = len(summary.awaiting_owner)
        card.last_update_age = summary.latest_update.age if summary.latest_update else None
        detail = SessionDetailView(
            revision=self._revision, generated_at=_now_iso(), identity=identity,
            objective_excerpt=objective, objective_source=objective_source, stage=facts,
            asks=asks, board_items=rows, feed=list(reversed(state.entries[-200:])),
            feed_backlog=state.cursor.backlog, feed_backlog_detail=state.cursor.backlog_detail,
            responses=responses, sources=statuses,
            callbacks=facts.parked, ack_scope=scope, ack_scopes=scopes,
            orchestrator=orch_view, initiative=initiative,
        )
        return identity, card, detail, scope, source_map

    def _ask_card(self, session_key: str, record: dict[str, Any]) -> AskCard:
        text, text_state, label, saved, full = readers.ask_text_projection(record)
        ask_id = str(record.get("ask_id") or "")
        object_key = self.handles.issue(
            "ask", session_key, ask_id,
            str(record.get("question_sha256") or "") + "|" + str(record.get("answered_at") or ""),
            payload={"ask_id": ask_id, "slug": str(record.get("slug") or ""),
                     "stage": str(record.get("stage") or ""),
                     "path": str(record.get("_path") or "")},
        )
        return AskCard(
            object_key=object_key, ask_id=ask_id, mode=str(record.get("mode") or ""),
            emitted_at=str(record.get("emitted_at") or ""),
            slug=record.get("slug"), stage=record.get("stage"), worker=record.get("worker"),
            snippet=str(record.get("question_snippet") or ""),
            question_text=text, text_state=AskTextState(text_state), text_label=label,
            saved_bytes=saved, full_redacted_bytes=full,
            actionable=bool(record.get("_actionable")),
            ownership_note=str(record.get("_ownership_note") or ""),
        )