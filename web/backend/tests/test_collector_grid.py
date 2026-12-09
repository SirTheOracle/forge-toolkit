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
