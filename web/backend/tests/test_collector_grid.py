"""F-015 regression grid (retry pass, scope item 1): collector fairness across session shapes.

Ported from .dev/qa/orchestrator-live-activity/retry/evidence/synth-C/test_collector_grid.py — that
file stays untouched as QA evidence; this is the shipped regression test. For every (busy, quiet)
shape a new ask is written for every session at the same moment, while busy sessions keep changing
a stamped file; every session must still be refreshed within the base bound (ceil(n / 8) + 1 ticks).
"""
from __future__ import annotations

import json
import math
import os
import random
import time
from pathlib import Path

import pytest

from conftest import write_json
from forge_web import orchestrator as orch
from forge_web.discovery import Inventory
from test_orchestrator import collector, iso, root, sess  # noqa: F401  (root is a fixture)

LIMIT = 40
P = float(os.environ.get("QA_P", "1"))

SHAPES = sorted({(b, q) for b in range(0, 13) for q in range(0, 7)}
                | {(1, 15), (2, 14), (4, 12), (6, 10), (0, 16), (1, 23), (3, 13), (5, 11), (16, 0), (8, 8)})
SHAPES = [s for s in SHAPES if s[0] + s[1] >= 1]


def _touch(root, s, n):
    key = orch.inc_key(os.path.realpath(s.root), s.name, s.session_id, s.created)
    path = Path(root) / ".dev/attention/turns" / ("current.%s.json" % key)
    path.write_text(json.dumps({"n": n}))
    stamp = time.time_ns() + n * 1000
    os.utime(path, ns=(stamp, stamp))


def _counts(c):
    return {card.identity.name: card.open_ask_count for card in c.snapshot().fleet.sessions}


@pytest.mark.asyncio
async def test_real_fast_loop_drops_needs_you_within_five_seconds(checkout, root, monkeypatch):
    import asyncio, contextlib, importlib.util, sys, time
    from forge_web import collector as module
    live=sess(root,name="forge-x",sid="$9"); inv=Inventory(sessions=[live]); c=collector(checkout)
    monkeypatch.setattr(module,"collect",lambda _cfg:inv); monkeypatch.setattr(module,"FAST_TICK_S",.02)
    ask=Path(root)/".dev/attention/ask-poll.json"
    write_json(ask,{"schema":"cc-attention/1","event":"ask","ask_id":"ask-poll","session":"forge-x",
      "root":str(root),"role":"orchestrator","pane_index":"0","emitted_at":iso(0),"mode":"session-scope",
      "question_sha256":"abc","question_text":"Reply?","question_snippet":"Reply?"})
    task=asyncio.create_task(c._fast_loop())
    try:
        for _ in range(100):
            cards={card.identity.name:card for card in c.snapshot().fleet.sessions}
            if _counts(c).get("forge-x")==1 and cards["forge-x"].status=="waiting_owner": break
            await asyncio.sleep(.02)
        assert cards["forge-x"].status=="waiting_owner"
        revision=c.snapshot().revision
        spec=importlib.util.spec_from_file_location("poll_forge_ask",Path(__file__).resolve().parents[3]/"lib/forge_ask.py")
        lifecycle=importlib.util.module_from_spec(spec); sys.modules[spec.name]=lifecycle; spec.loader.exec_module(lifecycle)
        result=lifecycle.close(root,"ask-poll",kind="answered_in_terminal",via="terminal_reply",
          actor={"who":"owner","tool":"test"},reason="owner replied")
        assert result.status=="CLOSED"; started=time.monotonic()
        for _ in range(150):
            cards={card.identity.name:card for card in c.snapshot().fleet.sessions}
            if (_counts(c).get("forge-x")==0 and cards["forge-x"].status!="waiting_owner"
                    and c.snapshot().revision>revision): break
            await asyncio.sleep(.02)
        assert time.monotonic()-started <= module.FAST_TICK_S+1
        assert _counts(c)["forge-x"]==0 and cards["forge-x"].status!="waiting_owner"
        assert c.snapshot().revision>revision
    finally:
        c._stopping.set(); task.cancel()
        with contextlib.suppress(asyncio.CancelledError): await task


@pytest.mark.parametrize("busy_n,quiet_n", SHAPES)
def test_every_session_is_refreshed_within_the_base_bound(checkout, root, busy_n, quiet_n):
    rng = random.Random(busy_n * 100 + quiet_n)
    busy = [sess(root, name="busy-%02d" % n, sid="$%d" % (n + 10)) for n in range(busy_n)]
    quiet = [sess(root, name="quiet-%02d" % n, sid="$%d" % (n + 60)) for n in range(quiet_n)]
    everyone = busy + quiet
    inv = Inventory(sessions=everyone)
    c = collector(checkout)
    n_touch = 0
    for _ in range(6):                           # warm up, nothing changing
        c._publish(inv)
    for _ in range(4):                           # load already running before the asks appear
        for s in busy:
            if rng.random() < P:
                n_touch += 1
                _touch(root, s, n_touch)
        c._publish(inv)
    assert all(v == 0 for v in _counts(c).values())
    for s in everyone:
        write_json(Path(root) / ".dev/attention" / ("ask-%s.json" % s.name), {
            "schema": "cc-ask/1", "event": "ask", "ask_id": "ask-" + s.name, "session": s.name,
            "root": str(root), "emitted_at": iso(0), "slug": "alpha", "stage": "coding",
            "mode": "session-scope", "question_sha256": "abc", "question_text": "Late question",
            "question_snippet": "Late question"})
    seen = {}
    for tick in range(1, LIMIT + 1):
        for s in busy:
            if rng.random() < P:
                n_touch += 1
                _touch(root, s, n_touch)
        c._publish(inv)
        for name, count in _counts(c).items():
            if count >= 1 and name not in seen:
                seen[name] = tick
        if len(seen) == len(everyone):
            break
    total = len(everyone)
    bound = math.ceil(total / 8) + 1
    never = sorted(s.name for s in everyone if s.name not in seen)
    worst = max(seen.values()) if seen else None
    assert not never and worst is not None and worst <= bound, {
        "busy": busy_n, "quiet": quiet_n, "n": total, "never": never, "worst": worst, "bound": bound}


# ── cc-idle-status-flicker: independent regular / ephemeral projection lanes (D1, D2, D5) ────────

from forge_web import collector as collector_module                     # noqa: E402
from forge_web import ephemeral as ephemeral_module                     # noqa: E402
from forge_web.discovery import LiveSession                             # noqa: E402
from forge_web.handles import HandleTable                               # noqa: E402
from forge_web.models import PaneContext                                # noqa: E402
from test_orchestrator import CREATED, current, turn                    # noqa: E402


def _temp(tmp_path, monkeypatch):
    temp = tmp_path / "T"
    temp.mkdir(exist_ok=True)
    monkeypatch.setattr(ephemeral_module, "temp_prefixes", lambda: (os.path.realpath(temp),))
    return temp


def _eph(temp, n):
    er = temp / ("fbid.%d" % n) / "rootA"
    (er / ".dev/attention/turns").mkdir(parents=True, exist_ok=True)
    return LiveSession("fbid-%d" % n, os.path.realpath(er), "$%d" % (n + 60), str(CREATED), True)


def _spy(c, monkeypatch):
    calls: list[str] = []
    orig = c._project_session

    def wrapped(session, *a, **k):
        calls.append(session.name)
        return orig(session, *a, **k)
    monkeypatch.setattr(c, "_project_session", wrapped)
    return calls


def _budgets(monkeypatch, regular=60.0, ephemeral=60.0, regular_cap=None):
    monkeypatch.setattr(collector_module, "REGULAR_BUDGET_S", regular)
    monkeypatch.setattr(collector_module, "EPHEMERAL_BUDGET_S", ephemeral)
    if regular_cap is not None:
        monkeypatch.setattr(collector_module, "REGULAR_PROJECTIONS_PER_TICK", regular_cap)


def _regular_trace(checkout, regular, extra, ticks, monkeypatch):
    c = collector(checkout)
    calls = _spy(c, monkeypatch)
    inv = Inventory(sessions=regular + extra)
    trace = []
    for _ in range(ticks):
        calls.clear()
        c._publish(inv)
        trace.append([n for n in calls if not n.startswith("fbid")])
    return trace


def test_regular_and_ephemeral_projection_lanes_are_independent_and_bounded(checkout, root, tmp_path, monkeypatch):
    temp = _temp(tmp_path, monkeypatch)
    _budgets(monkeypatch)
    regular = [sess(root, name="reg-%02d" % n, sid="$%d" % (n + 10)) for n in range(11)]
    ephemeral = [_eph(temp, n) for n in range(5)]
    # Adversarial order: test sessions interleaved ahead of and among the regular ones.
    everyone = [ephemeral[0], ephemeral[1]] + regular[:4] + [ephemeral[2]] + regular[4:] + ephemeral[3:]
    c = collector(checkout)
    calls = _spy(c, monkeypatch)
    inv = Inventory(sessions=everyone)
    last: dict[str, int] = {}
    gaps = {"reg": [], "fbid": []}
    for tick in range(1, 13):
        calls.clear()
        c._publish(inv)
        lane = ["fbid" if n.startswith("fbid") else "reg" for n in calls]
        assert lane.count("reg") == 8 and lane.count("fbid") == 2 and len(calls) <= 10
        assert lane == sorted(lane, key=lambda x: x == "fbid"), "regular lane runs first"
        for name in calls:
            if name in last:
                gaps[name.split("-")[0]].append(tick - last[name])
            last[name] = tick
        if tick == math.ceil(5 / 2):
            assert set(last) == {s.name for s in everyone}, "every identity projected within its lane bound"
    assert max(gaps["reg"]) <= math.ceil(11 / 8) and max(gaps["fbid"]) <= math.ceil(5 / 2)
    assert len(c.snapshot().fleet.sessions) == len(everyone)                # cached retention
    # Independence: the regular lane's schedule is identical with and without test sessions.
    assert _regular_trace(checkout, regular, ephemeral, 6, monkeypatch) == \
        _regular_trace(checkout, regular, [], 6, monkeypatch)
    # Controlled wall budgets: an exhausted lane takes exactly its one guaranteed projection and
    # never borrows from, or lends to, the other lane.
    for reg_budget, eph_budget, expect in ((0.0, 60.0, (1, 2)), (60.0, 0.0, (8, 1))):
        _budgets(monkeypatch, reg_budget, eph_budget)
        c2 = collector(checkout)
        calls2 = _spy(c2, monkeypatch)
        c2._publish(inv)
        assert (sum(not n.startswith("fbid") for n in calls2), sum(n.startswith("fbid") for n in calls2)) == expect


def test_cached_idle_suppression_ends_on_bounded_refresh_with_new_work(checkout, root, monkeypatch):
    _budgets(monkeypatch)
    target = sess(root)                                                   # forge-a
    others = [sess(root, name="reg-%02d" % n, sid="$%d" % (n + 10)) for n in range(8)]
    turn(root, 1, owner="hi", assistant="done")
    inv = Inventory(sessions=[target] + others)
    c = collector(checkout)
    for _ in range(2):
        c._publish(inv)

    def tgt():
        return next(d for d in c.snapshot().details.values() if d.identity.name == "forge-a")
    s = tgt().orchestrator.summary
    assert collector_module._settled_idle(tgt().orchestrator) and s.state == "idle"
    _budgets(monkeypatch, regular_cap=0)
    for _ in range(2):
        c._publish(inv)
        assert tgt().orchestrator.collection == "ok" and {x.state.value for x in tgt().sources} == {"stale"}
    # Genuine new work arrives while the cached view still says idle.
    cap = turn(root, 2, state="working", owner="go", started=3530)
    current(root, cap)
    c._publish(inv)
    d = tgt()
    assert d.orchestrator.summary.state == "idle" and d.orchestrator.collection == "ok"
    assert {x.state.value for x in d.sources} == {"stale"}               # deferral stays visible
    _budgets(monkeypatch, regular_cap=8)
    calls = _spy(c, monkeypatch)
    for tick in range(1, math.ceil(9 / 8) + 2):
        calls.clear()
        c._publish(inv)
        if "forge-a" in calls:
            break
    assert "forge-a" in calls and tick <= math.ceil(9 / 8) + 1, "bounded next refresh"
    d = tgt()
    assert d.orchestrator.summary.state == "working" and not collector_module._settled_idle(d.orchestrator)
    _budgets(monkeypatch, regular_cap=0)
    flags = []
    for _ in range(3):
        c._publish(inv)
        flags.append(tgt().orchestrator.collection)
    assert flags == ["ok", "ok", "stale"]                                # non-idle hysteresis follows


def test_two_lane_publish_preserves_snapshot_side_channels_and_departure_cleanup(checkout, root, tmp_path, monkeypatch):
    temp = _temp(tmp_path, monkeypatch)
    _budgets(monkeypatch)
    regular = [sess(root)] + [sess(root, name="reg-%02d" % n, sid="$%d" % (n + 10)) for n in range(8)]
    ephemeral = [_eph(temp, n) for n in range(3)]
    everyone = regular + ephemeral
    for s in everyone:                                    # seeds _last_reads (context) per session
        (Path(s.root) / ".dev").mkdir(exist_ok=True)
        (Path(s.root) / (".dev/forge-context.%s.yml" % s.name)).write_text("active_pipeline: alpha\n")
    turn(root, 1, owner="hi", assistant="hello")          # transcript for forge-a
    write_json(Path(root) / ".dev/attention/ask-forge-a.json", {
        "schema": "cc-ask/1", "event": "ask", "ask_id": "ask-forge-a", "session": "forge-a",
        "root": str(root), "emitted_at": iso(0), "slug": "alpha", "stage": "coding",
        "mode": "session-scope", "question_sha256": "abc", "question_text": "Q?", "question_snippet": "Q?"})
    log = Path(root) / ".dev/proposals/alpha/forge-log.yml"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('entries:\n  - timestamp: "%s"\n    stage: coding\n    session: forge-a\n'
                   '    incarnation: "%s"\n    response: "done"\n' % (iso(0)[:19] + "Z", CREATED))
    c = collector(checkout)
    c._pane_ctx = {s.session_id + "|" + s.created: [PaneContext(pane=1, label=s.name[:64], used_pct=10)]
                   for s in everyone}
    built, roots_seen = [], []
    orig_build = c._build_projects
    monkeypatch.setattr(c, "_build_projects", lambda cards: (built.append({x.identity.key for x in cards}),
                                                              orig_build(cards))[1])
    orig_spawn = collector_module.spawn_roots
    monkeypatch.setattr(collector_module, "spawn_roots", lambda inv: (roots_seen.append(inv), orig_spawn(inv))[1])
    inv = Inventory(sessions=everyone)
    for _ in range(3):                                    # warm: every identity projected
        c._publish(inv)
    calls = _spy(c, monkeypatch)
    prior = {k: v[1].model_copy(deep=True) for k, v in c._projected.items()}
    c._publish(inv)                                       # one regular + one ephemeral deferral
    deferred = {s.name for s in everyone} - set(calls)
    assert len(deferred) == 2 and sum(n.startswith("fbid") for n in deferred) == 1
    snap = c.snapshot()
    assert {x.identity.name for x in snap.fleet.sessions} == {s.name for s in everyone}
    for card in snap.fleet.sessions:
        k = card.identity.key
        d = snap.details[k]
        assert d.identity == card.identity and d.revision == snap.revision
        assert k in snap.scopes and d.ack_scope == snap.scopes[k]
        for src in card.sources:
            if not src.key.endswith(":collection-budget"):
                assert src.key in snap.sources
        assert [p.label for p in card.pane_context] == [card.identity.name] == [p.label for p in d.pane_context]
        assert c.handles.resolve(k, expect_kind="session") is not None
        if card.identity.name in deferred:
            cache_key = card.identity.root + "%s|%s|%s" % (card.identity.name, card.identity.session_id, card.identity.created)
            assert {x.state.value for x in card.sources} == {"stale"}
            keep = {"sources", "pane_context"}
            assert card.model_dump(exclude=keep) == prior[cache_key].model_dump(exclude=keep)
    assert {t for t, _ in c._pane_targets} == {s.session_id + "|" + s.created for s in everyone}
    a_key = next(x.identity.key for x in snap.fleet.sessions if x.identity.name == "forge-a")
    assert a_key in snap.transcripts and c.transcript(a_key, None).messages
    (ask_card,) = snap.details[a_key].asks
    assert c.handles.resolve(ask_card.object_key, expect_kind="ask") is not None
    # Project semantics: membership from the published (incl. cached deferred) cards only;
    # shortcut roots from the FULL inventory.
    assert built[-1] == {x.identity.key for x in snap.fleet.sessions} and roots_seen[-1] is inv
    cold = sess(root, name="cold-x", sid="$99")
    cold_inv = Inventory(sessions=everyone + [cold])
    _budgets(monkeypatch, regular_cap=0)
    c._publish(cold_inv)
    names = {x.identity.name for x in c.snapshot().fleet.sessions}
    assert "cold-x" not in names and names == {s.name for s in everyone}  # cold absent, cached kept
    assert roots_seen[-1] is cold_inv                                    # full inventory, incl. cold
    _budgets(monkeypatch, regular_cap=8)
    c._publish(cold_inv); c._publish(cold_inv)
    assert "cold-x" in {x.identity.name for x in c.snapshot().fleet.sessions}
    # Departure: seeded caches hold the leaving identities (non-vacuous) ...
    leaving = [regular[1], ephemeral[0]]
    lkeys = {s.root + s.identity_version for s in leaving}
    lhandles = {HandleTable.compute_key("session", None, s.root, s.identity_version) for s in leaving}

    def holds():
        return {
            "_projected": lkeys <= set(c._projected), "_projection_stamps": lkeys <= set(c._projection_stamps),
            "_feeds": lkeys <= set(c._feeds), "_orch": lkeys <= set(c._orch),
            "_last_reads": lhandles <= {k[0] for k in c._last_reads},
            "_log_cache": lhandles <= set(c._log_cache), "_ask_cache": lhandles <= set(c._ask_cache)}
    assert all(holds().values()), holds()
    c._publish(Inventory(state="unavailable", detail="tmux timeout"))   # unconfirmed: nothing evicted
    assert all(holds().values()), holds()
    staying = [s for s in everyone + [cold] if s not in leaving]
    c._publish(Inventory(sessions=staying))                              # confirmed departure
    assert not any(lkeys & set(m) for m in (c._projected, c._projection_stamps, c._feeds, c._orch, c._deferrals))
    assert not (lhandles & ({k[0] for k in c._last_reads} | set(c._log_cache) | set(c._ask_cache)))
    assert {x.identity.name for x in c.snapshot().fleet.sessions} <= {s.name for s in staying}
    assert {s.root + s.identity_version for s in staying} <= set(c._projected)


# ── cc-initiative-progress-bar S7: the selected initiative on the card and the detail ───────────

import importlib.util as _ilu                                            # noqa: E402
import sys as _sys                                                       # noqa: E402

import yaml as _yaml                                                     # noqa: E402

_wspec = _ilu.spec_from_file_location("forge_initiative_writer_grid",
                                      Path(__file__).resolve().parents[3] / "lib/forge_initiative.py")
_writer = _ilu.module_from_spec(_wspec)
_sys.modules[_wspec.name] = _writer
_wspec.loader.exec_module(_writer)
_INIT_KEYS = ("initiative-selection", "initiative", "initiative-log")


def _plan(root, s, slug="init-x"):
    rc = _writer.main(["--root", str(root), "--session", s.name, "--incarnation", s.created, "start",
                       "--slug", slug, "--kind", "adhoc", "--title", "Initiative X", "--end-result", "shipped",
                       "--step", "s1=Step one:adhoc", "--task", "t2=Step two"])
    assert rc == 0
    return slug


def _append_row(root, slug, s, response):
    log = Path(root) / ".dev/proposals" / slug / "forge-log.yml"
    log.parent.mkdir(parents=True, exist_ok=True)
    doc = _yaml.safe_load(log.read_text()) if log.exists() else {"entries": []}
    doc["entries"].append({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60)),
                           "stage": "adhoc", "to": "codex-a", "session": s.name, "incarnation": s.created,
                           "response": response})
    log.write_text(_yaml.safe_dump(doc))


def _one(c):
    (card,) = c.snapshot().fleet.sessions
    return card, c.snapshot().details[card.identity.key]


def test_initiative_is_on_the_card_and_the_detail_with_three_source_rows(checkout, root):
    s = sess(root)
    c = collector(checkout)
    c._publish(Inventory(sessions=[s]))
    card, detail = _one(c)
    assert card.initiative is None and detail.initiative is None                  # C6: nothing selected
    rows = {x.key.split(":", 1)[1]: x for x in card.sources if x.key.split(":", 1)[1] in _INIT_KEYS}
    assert set(rows) == set(_INIT_KEYS) and rows["initiative-selection"].state.value == "absent"
    slug = _plan(root, s)
    c._publish(Inventory(sessions=[s]))
    card, detail = _one(c)
    assert card.initiative is not None and card.initiative == detail.initiative
    assert (card.initiative.slug, card.initiative.done, card.initiative.total) == (slug, 0, 3)
    assert card.initiative.condition == "planned"


def test_the_selected_slug_log_is_read_every_tick_without_rotation(checkout, root):
    s = sess(root)
    for n in range(20):                                                   # far more than 8 rotating names
        (Path(root) / (".dev/proposals/aaa-%02d" % n)).mkdir(parents=True)
        (Path(root) / (".dev/proposals/aaa-%02d/forge-log.yml" % n)).write_text("entries: []\n")
    slug = _plan(root, s)
    c = collector(checkout)
    c._publish(Inventory(sessions=[s]))
    assert _one(c)[0].initiative.done == 0
    _append_row(root, slug, s, None)
    c._publish(Inventory(sessions=[s]))
    assert _one(c)[0].initiative.condition == "running"
    log = Path(root) / (".dev/proposals/%s/forge-log.yml" % slug)
    doc = _yaml.safe_load(log.read_text())
    doc["entries"][0]["response"] = "FORGE_DONE: adhoc — step one shipped"   # the row closes
    log.write_text(_yaml.safe_dump(doc))
    c._publish(Inventory(sessions=[s]))                                   # the very next tick
    assert _one(c)[0].initiative.done == 1


def test_a_budget_deferred_tick_keeps_the_initiative_with_stale_source_rows(checkout, root, monkeypatch):
    s = sess(root)
    slug = _plan(root, s)
    c = collector(checkout)
    c._publish(Inventory(sessions=[s]))
    before = _one(c)[0].initiative
    assert before is not None
    assert _writer.main(["--root", str(root), "--session", s.name, "--incarnation", s.created,
                         "step", "done", "--slug", slug, "--step", "t2"]) == 0
    _budgets(monkeypatch, regular_cap=0)
    c._publish(Inventory(sessions=[s]))
    card, detail = _one(c)
    assert card.initiative == before and detail.initiative == before       # kept as last read
    for x in card.sources:
        if x.key.split(":", 1)[1] in _INIT_KEYS:
            assert x.state.value == "stale"
    _budgets(monkeypatch, regular_cap=8)
    c._publish(Inventory(sessions=[s]))
    assert _one(c)[0].initiative.done == 1


# ── cc-start-session-picker: the read-only confirmed-inventory accessor (review finding 3) ──────


def test_live_inventory_starts_unavailable_and_empty(checkout):
    assert collector(checkout).live_inventory() == collector_module.LiveInventory(state="unavailable", sessions=(),
                                                                                    revision=0)


def test_live_inventory_includes_a_session_the_projector_deferred_and_never_carded(checkout, root, monkeypatch):
    _budgets(monkeypatch, regular_cap=0)
    s = sess(root, name="never-carded")
    c = collector(checkout)
    c._publish(Inventory(sessions=[s]))
    assert c.snapshot().fleet.sessions == [], "no cached card, so the projection omits it"
    inv = c.live_inventory()
    assert inv.state == "ok" and inv.sessions == (("never-carded", os.path.realpath(s.root)),)


def test_live_inventory_revision_is_the_published_snapshots(checkout, root):
    c = collector(checkout)
    for _ in range(3):
        c._publish(Inventory(sessions=[sess(root)]))
        assert c.live_inventory().revision == c.snapshot().revision == c.snapshot().fleet.revision


def test_an_unavailable_tick_flips_live_inventory_to_unavailable_and_keeps_its_sessions(checkout, root):
    c = collector(checkout)
    c._publish(Inventory(sessions=[sess(root)]))
    ok = c.live_inventory()
    c._publish(Inventory(state="unavailable", detail="tmux timed out"))
    flipped = c.live_inventory()
    assert flipped.state == "unavailable" and flipped.sessions == ok.sessions and flipped.revision == ok.revision
    assert ok.state == "ok", "a published value is never mutated"
    c._publish(Inventory(sessions=[]))
    assert c.live_inventory().state == "ok" and c.live_inventory().sessions == ()


def test_the_accessor_changes_nothing_in_the_published_snapshot(checkout, root):
    def dump(c) -> str:
        fleet = c.snapshot().fleet.model_dump(mode="json")
        fleet.pop("generated_at")
        fleet["board"].pop("last_success_age_s", None)
        for card in fleet["sessions"]:
            card.pop("generated_at", None)
        return json.dumps(fleet, sort_keys=True)

    inv = Inventory(sessions=[sess(root), sess(root, name="forge-b", sid="$22")])
    reading, quiet = collector(checkout), collector(checkout)
    for _ in range(2):
        reading._publish(inv)
        reading.live_inventory()
        quiet._publish(inv)
    assert dump(reading) == dump(quiet)
    assert "live_inventory" not in dump(reading)
