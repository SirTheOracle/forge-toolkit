"""cc-worker-live-activity: the collector's worker cycle — fixed slots, one writer, freshness,
and preservation of the fast tick and pane loop."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from forge_web import collector as collector_module
from forge_web import panes
from forge_web import workers as w
from forge_web.discovery import Inventory
from forge_web.models import WorkersBlock
from test_orchestrator import collector, root, sess  # noqa: F401  (root is a fixture)

SCALE = 0.1          # every slot constant scaled to 1/10 so a test runs in about a second


@pytest.fixture
def fast_slots(monkeypatch):
    monkeypatch.setattr(w, "WORKER_PERIOD_S", 2.0 * SCALE)
    monkeypatch.setattr(w, "PHASE_TIMEOUT_S", 0.8 * SCALE)
    monkeypatch.setattr(w, "PHASE_B_END_S", 1.6 * SCALE)
    monkeypatch.setattr(w, "PUBLISH_OFFSET_S", 2.0 * SCALE)


def rows_for(session_id, base=10):
    names = ["claude", "claude-opus", "claude-sonnet", "codex-a", "codex-b"]
    return [w.PaneRow(session_id, "@1", 0, i, "%%%d" % (base + i), 1000 + base + i, "zsh", False, 120, 40, n)
            for i, n in enumerate(names)]


def proc_table(base=10):
    table = {}
    for i in range(1, 5):
        shell = 1000 + base + i
        table[shell] = w.Proc(shell, 1, 1_800_000_000.0, "Ss", "-zsh")
        argv = "claude" if i < 3 else "codex"
        table[shell + 500] = w.Proc(shell + 500, shell, 1_800_000_000.0, "S", argv)
    return table


async def run_slots(c, seconds):
    published = []
    real = c._publish_workers

    def spy(computed, server_now):
        published.append((time.monotonic(), computed, server_now))
        real(computed, server_now)

    c._publish_workers = spy
    task = asyncio.create_task(c._worker_loop())
    try:
        await asyncio.sleep(seconds)
    finally:
        c._stopping.set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        c._worker_pool.shutdown(wait=False, cancel_futures=True)
    return published


def stub_io(monkeypatch, *, rows=None, procs=None, screen="idle\n> \n", hang=()):
    def maybe_hang(name, value):
        if name in hang:
            time.sleep(5 * w.PHASE_TIMEOUT_S)
        return value

    monkeypatch.setattr(w, "read_panes_wide", lambda cfg: maybe_hang("panes", rows))
    monkeypatch.setattr(w, "read_procs", lambda cfg: maybe_hang("ps", procs))
    monkeypatch.setattr(w, "capture", lambda cfg, pane_id: maybe_hang("capture", screen))


@pytest.mark.asyncio
async def test_slots_publish_on_their_offsets_even_when_every_read_hangs(checkout, root, monkeypatch, fast_slots):
    live = sess(root)
    c = collector(checkout)
    c._worker_sessions = [live]
    stub_io(monkeypatch, rows=rows_for(live.session_id), procs=proc_table(), hang=("panes", "ps", "capture"))
    published = await run_slots(c, 9 * w.WORKER_PERIOD_S)
    gaps = [b[0] - a[0] for a, b in zip(published, published[1:])]
    assert len(published) >= 6
    assert all(abs(g - w.WORKER_PERIOD_S) < 0.5 * w.WORKER_PERIOD_S for g in gaps), gaps
    # list-panes timed out every slot: no prior block -> no block (row 1 needs a prior seat list)
    assert all(computed[live.root + live.identity_version] is None for _, computed, _ in published)


@pytest.mark.asyncio
async def test_ps_and_capture_timeouts_still_publish_every_seat(checkout, root, monkeypatch, fast_slots):
    live = sess(root)
    c = collector(checkout)
    c._worker_sessions = [live]
    stub_io(monkeypatch, rows=rows_for(live.session_id), procs=proc_table(), hang=("ps", "capture"))
    published = await run_slots(c, 4 * w.WORKER_PERIOD_S)
    observed_at, ok, seats = published[-1][1][live.root + live.identity_version]
    assert ok and [s.label for s in seats] == list(w.SEAT_NAMES)
    assert {(s.state, s.reason) for s in seats} == {("unconfirmed", "unreadable")}   # row 9: never idle


@pytest.mark.asyncio
async def test_list_panes_failure_is_row_one_for_sessions_with_a_block(checkout, root, monkeypatch, fast_slots):
    live = sess(root)
    c = collector(checkout)
    c._worker_sessions = [live]
    stub_io(monkeypatch, rows=rows_for(live.session_id), procs=proc_table())
    first = await run_slots(c, 3 * w.WORKER_PERIOD_S)
    assert first[-1][1][live.root + live.identity_version][1] is True
    c._stopping.clear()
    c._worker_pool = collector_module.ThreadPoolExecutor(max_workers=4)
    stub_io(monkeypatch, rows=None, procs=proc_table())
    second = await run_slots(c, 3 * w.WORKER_PERIOD_S)
    observed_at, ok, seats = second[-1][1][live.root + live.identity_version]
    assert not ok and {(s.state, s.reason, s.witness) for s in seats} == {("unconfirmed", "unreadable", "inventory")}


@pytest.mark.asyncio
async def test_observed_at_advances_every_publish_while_discovery_is_down(checkout, root, monkeypatch, fast_slots):
    """Worker-block observed_at advances on every worker-loop publish regardless of
    discovery; it stalls only when the worker loop itself is stuck."""
    live = sess(root)
    c = collector(checkout)
    c._publish(Inventory(sessions=[live]))
    c._publish(Inventory(state="unavailable", detail="tmux list-panes timed out"))   # discovery down
    stub_io(monkeypatch, rows=rows_for(live.session_id), procs=proc_table())
    stamps = []
    real = c._publish_workers

    def spy(computed, server_now):
        real(computed, server_now)
        card = c.snapshot().fleet.sessions[0]
        stamps.append((card.workers.observed_at, card.workers.server_now))

    c._publish_workers = spy
    task = asyncio.create_task(c._worker_loop())
    await asyncio.sleep(6 * w.WORKER_PERIOD_S)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    observed = [a for a, _ in stamps]
    assert len(observed) >= 4 and observed == sorted(observed) and len(set(observed)) == len(observed)
    assert all(now >= at for at, now in stamps)          # fixed-width millisecond ISO, so lexical order is time order
    assert c.snapshot().fleet.tmux_state == "unavailable"


def test_fast_tick_only_copies_and_never_overwrites(checkout, root):
    live = sess(root)
    c = collector(checkout)
    key = live.root + live.identity_version
    block = WorkersBlock(observed_at="2026-12-14T00:00:00.000Z", server_now="2026-12-14T00:00:01.000Z",
                         inventory_ok=True, seats=[])
    c._workers = {key: block}
    c._publish(Inventory(sessions=[live]))
    snap = c.snapshot()
    card = snap.fleet.sessions[0]
    assert card.workers == block and snap.details[card.identity.key].workers == block
    # the unavailable early return keeps the published blocks exactly
    c._publish(Inventory(state="unavailable", detail="down"))
    assert c.snapshot().fleet.sessions[0].workers == block
    # a fast-tick exception path never writes a block either
    c._workers = {}
    with pytest.raises(Exception):
        c._publish(None)              # type: ignore[arg-type]
    assert c.snapshot().fleet.sessions[0].workers == block


def test_worker_publish_patches_the_current_snapshot_cards_and_details(checkout, root):
    live = sess(root)
    c = collector(checkout)
    c._publish(Inventory(sessions=[live]))
    key = live.root + live.identity_version
    seat = w.unconfirmed_seat("claude-opus", 1, "2026-12-14T00:00:00.000Z")
    c._publish_workers({key: ("2026-12-14T00:00:00.000Z", True, [seat])}, "2026-12-14T00:00:02.000Z")
    snap = c.snapshot()
    card = snap.fleet.sessions[0]
    assert card.workers.seats == [seat] and snap.details[card.identity.key].workers == card.workers
    assert card.workers.server_now == "2026-12-14T00:00:02.000Z"


def test_a_deferred_projection_still_carries_fresh_workers(checkout, root, monkeypatch):
    live = sess(root)
    c = collector(checkout)
    c._publish(Inventory(sessions=[live]))
    key = live.root + live.identity_version
    fresh = WorkersBlock(observed_at="2026-12-14T00:00:05.000Z", server_now="2026-12-14T00:00:06.000Z",
                         inventory_ok=True, seats=[])
    c._workers = {key: fresh}
    monkeypatch.setattr(collector_module, "REGULAR_PROJECTIONS_PER_TICK", 0)
    c._publish(Inventory(sessions=[live]))
    card = c.snapshot().fleet.sessions[0]
    assert card.sources and all(s.state.value == "stale" for s in card.sources)        # really deferred
    assert card.workers == fresh


def test_the_session_set_reaches_the_worker_loop(checkout, root):
    live = sess(root)
    c = collector(checkout)
    c._publish(Inventory(sessions=[live]))
    assert c._worker_sessions == [live]


@pytest.mark.asyncio
async def test_worker_slots_write_nothing_under_dev(checkout, root, monkeypatch, fast_slots):
    live = sess(root)
    before = {p: p.stat().st_mtime_ns for p in Path(root, ".dev").rglob("*")}
    c = collector(checkout)
    c._worker_sessions = [live]
    stub_io(monkeypatch, rows=rows_for(live.session_id), procs=proc_table())
    monkeypatch.setattr(panes, "read_panes", lambda *a: (_ for _ in ()).throw(AssertionError("pane loop is not the worker loop")))
    published = await run_slots(c, 3 * w.WORKER_PERIOD_S)
    observed_at, ok, seats = published[-1][1][live.root + live.identity_version]
    assert ok and len(seats) == 4
    assert {p: p.stat().st_mtime_ns for p in Path(root, ".dev").rglob("*")} == before


def test_read_panes_contract_is_unchanged():
    import inspect
    assert list(inspect.signature(panes.read_panes).parameters) == ["cfg", "session_id"]
    assert "import workers" not in inspect.getsource(panes)


# ── cc-worker-idle-since R1: an inventory outage is not a witnessed period ──

SCREENS = Path(__file__).parent / "fixtures" / "worker_screens" / "claude"


def _slot(c, live, n, screens_by_label):
    """One deterministic worker slot through the real plan/compute/publish path."""
    at = f"2026-12-14T00:00:{n:02d}.000Z"
    ok = screens_by_label is not None
    rows = rows_for(live.session_id) if ok else None
    plan = c._worker_plan([live], rows, {live.session_id: w.SEAT_NAMES})
    screens = {}
    if ok:
        for r in rows:
            screens[r.pane_id] = (SCREENS / f"{screens_by_label.get(r.receipt, 'idle')}-2.1.346-1.txt").read_text()
    computed = c._compute_workers(plan, ok, proc_table() if ok else None, screens, at)
    c._publish_workers(computed, at)
    block = computed[live.root + live.identity_version]
    return {s.label: s for s in block[2]}


def test_inventory_outage_drops_every_start_until_a_witnessed_change(checkout, root):
    live = sess(root)
    c = collector(checkout)
    c._publish(Inventory(sessions=[live]))
    _slot(c, live, 0, {"claude-opus": "busy", "claude-sonnet": "busy"})
    seen = _slot(c, live, 2, {"claude-opus": "idle", "claude-sonnet": "busy"})
    assert seen["claude-opus"].state == "idle" and seen["claude-opus"].since == "2026-12-14T00:00:02.000Z"
    for n in (4, 6, 8):                                   # list-panes fails for several slots
        out = _slot(c, live, n, None)
        assert all(s.state == "unconfirmed" and s.since is None for s in out.values())
    after = _slot(c, live, 10, {"claude-opus": "idle", "claude-sonnet": "idle"})
    assert after["claude-opus"].state == "idle" and after["claude-opus"].since is None      # same state
    assert after["claude-sonnet"].state == "idle" and after["claude-sonnet"].since is None  # changed unseen
    later = _slot(c, live, 12, {"claude-opus": "idle", "claude-sonnet": "busy"})
    assert later["claude-opus"].since is None
    assert later["claude-sonnet"].state == "working" and later["claude-sonnet"].since == "2026-12-14T00:00:12.000Z"


def test_two_sessions_read_independent_rosters_in_worker_and_context_views(checkout, root, monkeypatch):
    from dataclasses import replace

    cf = checkout.cfg()
    claude = sess(root, sid="$41", name="claude")
    mixed = sess(root, sid="$42", name="mixed")
    sessions = [claude, mixed]
    claude_names = ("claude-opus", "claude-sonnet")
    all_names = ("claude-opus", "claude-sonnet", "codex-a", "codex-b")
    tmux = checkout.tools / "tmux"
    capture_log = tmux.parent / "captures.log"
    tmux.write_text("""#!/bin/bash
case "$1" in
  -u) shift ;;
esac
case "$1" in
  show-environment)
    case "$3" in
      '$41') printf 'FORGE_WORKERS=claude-opus,claude-sonnet\\n' ;;
      '$42') printf 'unknown variable: FORGE_WORKERS\\n' >&2; exit 1 ;;
      *) printf 'FORGE_WORKERS=claude-opus,claude-opus\\n' ;;
    esac ;;
  list-panes) printf '0\\t%%10\\n1\\t%%11\\n2\\t%%12\\n3\\t%%13\\n4\\t%%14\\n' ;;
  capture-pane) printf '%s\\n' "$4" >> "$(dirname "$0")/captures.log"; printf 'ctx: 0k (0%%)\\n' ;;
esac
""")
    monkeypatch.setenv("FORGE_WORKERS", ",".join(all_names))
    rosters = {s.session_id: panes.read_roster(cf, s.session_id) for s in sessions}
    assert rosters == {"$41": claude_names, "$42": all_names}
    assert panes.read_roster(cf, "$43") is None

    expected = [0, 1, 2]
    contexts, pane0 = panes.read_panes(cf, claude.session_id)
    assert [pane.pane for pane in contexts] == expected
    assert pane0 is not None and pane0.pane_id == "%10"
    assert capture_log.read_text().splitlines() == ["%10", "%11", "%12"]
    contexts, _ = panes.read_panes(cf, mixed.session_id)
    assert [pane.pane for pane in contexts] == expected + [3, 4]

    c = collector(checkout)
    # Receipt-free fallback sees all five physical panes. Roster membership, not a
    # special placeholder label or missing screen, removes the absent Codex seats.
    rows = ([replace(r, receipt="") for r in rows_for(claude.session_id)]
            + rows_for(mixed.session_id, base=20))
    at = "2026-12-14T00:00:02.000Z"
    plan = c._worker_plan(sessions, rows, rosters)
    computed = c._compute_workers(plan, True, None, {}, at)
    assert {s.session_id: [seat.label for seat in computed[s.root + s.identity_version][2]]
            for s in sessions} == {"$41": list(claude_names), "$42": list(all_names)}
    c._publish_workers(computed, at)

    # Outage cards must keep only each incarnation's previously verified seats.
    outage = c._compute_workers(c._worker_plan(sessions, None, {}), False, None, {}, at)
    assert {s.session_id: [seat.label for seat in outage[s.root + s.identity_version][2]]
            for s in sessions} == {"$41": list(claude_names), "$42": list(all_names)}
    next_live = sess(root, sid="$41", name="claude", created="1800000000")
    assert c._compute_workers(c._worker_plan([next_live], None, {}), False, None, {}, at) == {
        next_live.root + next_live.identity_version: None
    }
    invalid = c._compute_workers(c._worker_plan(sessions, rows, {"$42": all_names}), True, None, {}, at)
    assert invalid[claude.root + claude.identity_version] is None
