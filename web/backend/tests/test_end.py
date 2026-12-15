"""End session backend tests: the unchanged paths (B08 Clear, B11 launch, fleet without ends,
Stop/Pause byte contracts), fleet notices across a restart, preview confirmability, the
worst-component table, the pending-action argv, the bounded project lock and Finish liveness.

BASELINE below was captured by running `contract()` against ccce4c3 (the commit before End).
"""
from __future__ import annotations

import asyncio
import datetime
import json
import os
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from forge_web import actions, readers
from forge_web.actions import ActionRunner, Plan
from forge_web.app import create_app
from forge_web.end_previews import UNCHECKABLE, EndPreviews
from forge_web.handles import ReceiptStore
from forge_web.models import FleetSnapshot, OperationReceipt, OperationState, SessionIdentity
from forge_web.sampler import BoardSampler

#: OutcomeComponents fields End added; on every non-End receipt they are null / empty.
END_FIELDS = {"end_components": [], "end_id": None, "end_key": None, "end_preview": None,
              "end_result": None, "refusal_code": None}
#: FleetSnapshot fields at ccce4c3.
BASELINE_FLEET_FIELDS = ['board', 'generated_at', 'mutations_detail', 'mutations_enabled', 'projects',
                         'revision', 'server_instance', 'sessions', 'tmux_detail', 'tmux_state']
#: ControlRequest JSON schema at ccce4c3.
BASELINE_CONTROL_SCHEMA = {'additionalProperties': False,
 'description': 'Pause / stop / clear context. No free text at all: the literal phrase is fixed server-side.',
 'properties': {'control': {'enum': ['pause', 'stop', 'clear'], 'title': 'Control', 'type': 'string'},
                'expected_server_instance': {'anyOf': [{'type': 'string'}, {'type': 'null'}],
                                             'default': None,
                                             'title': 'Expected Server Instance'},
                'request_id': {'pattern': '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$',
                               'title': 'Request Id',
                               'type': 'string'},
                'revision': {'minimum': 0, 'title': 'Revision', 'type': 'integer'}},
 'required': ['request_id', 'revision', 'control'],
 'title': 'ControlRequest',
 'type': 'object'}

BASELINE = {'clear': {'action': 'clear',
           'components': {'ack_applied_count': None,
                          'ack_outcome': None,
                          'branch_adopted': None,
                          'cleanup': None,
                          'delivered': True,
                          'finalize': None,
                          'launch_session': None,
                          'lock_release_state': None,
                          'offers_redispatch': False,
                          'park_result': None,
                          'recorded': None,
                          'source_ahead': None,
                          'source_tracked_dirty': None,
                          'source_untracked': None,
                          'spawn_result': None,
                          'worktree_resumed': None},
           'rc': 0,
           'state': 'exited',
           'stderr': '',
           'stdout': 'forge-x\t<T>/proj\t$4\t1700000000\n',
           'summary': 'Clear context sent to the orchestrator pane. It starts its next message with no '
                      'memory of this conversation.',
           'truncated_output': False,
           'uncertainty': ''},
 'pause': {'action': 'pause',
           'components': {'ack_applied_count': None,
                          'ack_outcome': None,
                          'branch_adopted': None,
                          'cleanup': 'not-applicable',
                          'delivered': False,
                          'finalize': None,
                          'launch_session': None,
                          'lock_release_state': None,
                          'offers_redispatch': False,
                          'park_result': None,
                          'recorded': None,
                          'source_ahead': None,
                          'source_tracked_dirty': None,
                          'source_untracked': None,
                          'spawn_result': None,
                          'worktree_resumed': None},
           'rc': 0,
           'state': 'exited',
           'stderr': '',
           'stdout': '',
           'summary': 'Pause was NOT delivered (rc 0).',
           'truncated_output': False,
           'uncertainty': ''},
 'plans': [{'action': 'stop',
            'argv': ['<C>/bin/forge',
                     'dispatch',
                     '@forge-x',
                     '--sender',
                     'seat',
                     '--expected-root',
                     '<T>/proj',
                     '--expected-session-id',
                     '$4',
                     '--expected-incarnation',
                     '1700000000',
                     '--',
                     'forge-stop'],
            'lock_key': '<session-key>',
            'lock_kind': 'session'},
           {'action': 'pause',
            'argv': ['<C>/bin/forge',
                     'dispatch',
                     '@forge-x',
                     '--sender',
                     'seat',
                     '--expected-root',
                     '<T>/proj',
                     '--expected-session-id',
                     '$4',
                     '--expected-incarnation',
                     '1700000000',
                     '--',
                     'forge-pause'],
            'lock_key': '<session-key>',
            'lock_kind': 'session'},
           {'action': 'clear',
            'argv': ['<T>/tools/tmux',
                     'if-shell',
                     '-F',
                     '-t',
                     '$4:0.0',
                     '#{pane_in_mode}',
                     "send-keys -t '$4:0.0' -X cancel",
                     ';',
                     'send-keys',
                     '-t',
                     '$4:0.0',
                     '-l',
                     '/clear',
                     ';',
                     'run-shell',
                     'sleep 0.3',
                     ';',
                     'send-keys',
                     '-t',
                     '$4:0.0',
                     'Enter'],
            'lock_key': '<session-key>',
            'lock_kind': 'session'},
           {'action': 'spawn', 'argv': [], 'lock_key': 'project:<id>', 'lock_kind': 'root'}],
 'spawn': {'action': 'spawn',
           'components': {'ack_applied_count': None,
                          'ack_outcome': None,
                          'branch_adopted': False,
                          'cleanup': None,
                          'delivered': None,
                          'finalize': None,
                          'launch_session': 'alpha-1',
                          'lock_release_state': None,
                          'offers_redispatch': False,
                          'park_result': None,
                          'recorded': None,
                          'source_ahead': 0,
                          'source_tracked_dirty': False,
                          'source_untracked': 0,
                          'spawn_result': 'spawned',
                          'worktree_resumed': False},
           'rc': 0,
           'state': 'exited',
           'stderr': '[forge worktree --dry-run]\n[forge worktree ensure]\n[forge spawn]\n',
           'stdout': '[forge worktree --dry-run]\n'
                     'PLAN worktree=<T>/alpha/.forge-worktrees/alpha-alpha-1\n'
                     'PLAN branch=forge/alpha-1\n'
                     'PLAN divergence tracked_dirty=no untracked=0 ahead=0\n'
                     '[forge worktree ensure]\n'
                     '<T>/alpha/.forge-worktrees/alpha-alpha-1\n'
                     '[forge spawn]\n'
                     'SPAWNED @alpha-1 root=<T>/alpha/.forge-worktrees/alpha-alpha-1\n',
           'summary': 'Started alpha-1 in a new worktree at <T>/alpha/.forge-worktrees/alpha-alpha-1.',
           'truncated_output': False,
           'uncertainty': ''},
 'stop': {'action': 'stop',
          'components': {'ack_applied_count': None,
                         'ack_outcome': None,
                         'branch_adopted': None,
                         'cleanup': 'not-applicable',
                         'delivered': False,
                         'finalize': None,
                         'launch_session': None,
                         'lock_release_state': None,
                         'offers_redispatch': False,
                         'park_result': None,
                         'recorded': None,
                         'source_ahead': None,
                         'source_tracked_dirty': None,
                         'source_untracked': None,
                         'spawn_result': None,
                         'worktree_resumed': None},
          'rc': 0,
          'state': 'exited',
          'stderr': '',
          'stdout': '',
          'summary': 'Stop was NOT delivered (rc 0).',
          'truncated_output': False,
          'uncertainty': ''}}


VOLATILE = {"operation_id", "request_id", "created_at", "finished_at", "started_at", "server_instance",
            "duplicate", "launch_root", "worktree", "branch"}

def _norm(value, tmp):
    if isinstance(value, dict):
        return {k: _norm(v, tmp) for k, v in sorted(value.items()) if k not in VOLATILE}
    if isinstance(value, list):
        return [_norm(v, tmp) for v in value]
    if isinstance(value, str):
        return value.replace(str(tmp), "<T>").replace(os.path.realpath(str(tmp)), "<T>")
    return value

def contract(checkout, tmp_path, monkeypatch):
    """Drive Stop, Pause, Clear and a New session launch over HTTP; return their plans (lock key,
    lock kind, argv) and settled receipts with volatile ids, times and tmp paths removed."""
    from launch_fixtures import git_project, install_launch_stub
    plans = []
    original = actions.ActionRunner._run
    async def recording(self, plan, receipt):
        plans.append({"action": plan.action, "lock_key": plan.lock_key, "lock_kind": plan.lock_kind,
                      "argv": [a.replace(str(checkout.root), "<C>") for a in plan.argv]})
        return await original(self, plan, receipt)
    monkeypatch.setattr(actions.ActionRunner, "_run", recording)
    install_launch_stub(checkout)
    root = tmp_path / "proj"; (root / ".dev/proposals").mkdir(parents=True); (root / ".dev/attention/payloads").mkdir(parents=True)
    repo = git_project(tmp_path.resolve() / "alpha")
    checkout.set_sessions([("forge-x", str(root), "$4", "1700000000")])
    out = {}
    with TestClient(create_app(checkout.cfg()), base_url="http://127.0.0.1:8765") as client:
        for _ in range(100):
            fleet = client.get("/api/fleet").json()
            if fleet["sessions"] and fleet["projects"]["state"] == "ok": break
            time.sleep(0.1)
        key = fleet["sessions"][0]["identity"]["key"]
        def settle(receipt):
            for _ in range(150):
                row = client.get("/api/operations/" + receipt["operation_id"]).json()
                if row["state"] not in ("queued", "running"): return row
                time.sleep(0.05)
            raise AssertionError("operation did not settle")
        for n, control in enumerate(("stop", "pause", "clear")):
            fleet = client.get("/api/fleet").json()
            body = {"request_id": "%08d-0000-4000-a000-000000000000" % (n + 1), "revision": fleet["revision"],
                    "expected_server_instance": fleet["server_instance"], "control": control}
            out[control] = settle(client.post("/api/sessions/%s/actions/%s" % (key, control), json=body).json())
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()
        fleet = client.get("/api/fleet").json()
        out["spawn"] = settle(client.post("/api/spawn", json={"project_id": project["id"],
            "request_id": "00000009-0000-4000-a000-000000000000", "expected_server_instance": fleet["server_instance"],
            "revision": fleet["revision"]}).json())
    out["plans"] = [p for p in plans]
    for p in out["plans"]:
        p["lock_key"] = p["lock_key"].split(":")[0] + ":<id>" if p["action"] == "spawn" else "<session-key>"
    return _norm(out, tmp_path)


def _strip(receipt: dict) -> dict:
    """A receipt minus the End fields (asserted null/empty) and the tmp-derived session key."""
    components = dict(receipt["components"])
    for name, empty in END_FIELDS.items():
        assert components.pop(name) == empty, (receipt["action"], name)
    return {k: (components if k == "components" else v) for k, v in receipt.items() if k != "session_key"}


def test_clear_unchanged(checkout, tmp_path, monkeypatch):
    from forge_web.models import ControlRequest
    assert ControlRequest.model_json_schema() == BASELINE_CONTROL_SCHEMA
    got = contract(checkout, tmp_path, monkeypatch)
    assert _strip(got["clear"]) == BASELINE["clear"]
    assert [p for p in got["plans"] if p["action"] == "clear"] == [p for p in BASELINE["plans"] if p["action"] == "clear"]


def test_stop_pause_argv_and_receipt_byte_identical(checkout, tmp_path, monkeypatch):
    got = contract(checkout, tmp_path, monkeypatch)
    for action in ("stop", "pause"):
        assert _strip(got[action]) == BASELINE[action]
        assert [p for p in got["plans"] if p["action"] == action] == [p for p in BASELINE["plans"] if p["action"] == action]


def test_spawn_without_end(checkout, tmp_path, monkeypatch):
    got = contract(checkout, tmp_path, monkeypatch)
    assert _strip(got["spawn"]) == BASELINE["spawn"]
    assert [p for p in got["plans"] if p["action"] == "spawn"] == [p for p in BASELINE["plans"] if p["action"] == "spawn"]


def _fleet(client):
    for _ in range(100):
        fleet = client.get("/api/fleet").json()
        if fleet["sessions"]:
            return fleet
        time.sleep(0.05)
    raise AssertionError("the collector never published a session")


def test_fleet_without_ends(checkout, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_END_DIR", str(tmp_path / "no-ends"))
    end_fields = {"ended", "ended_truncated", "ended_listing_incomplete"}
    assert sorted(set(FleetSnapshot.model_fields) - end_fields) == [
        *BASELINE_FLEET_FIELDS, "unattributed_prompt_rows",
    ]
    root = tmp_path / "proj"; (root / ".dev/proposals").mkdir(parents=True)
    checkout.set_sessions([("forge-x", str(root), "$4", "1700000000")])
    with TestClient(create_app(checkout.cfg())) as client:
        fleet = _fleet(client)
    assert fleet["unattributed_prompt_rows"] == []
    assert (fleet["ended"], fleet["ended_truncated"], fleet["ended_listing_incomplete"]) == ([], 0, False)
    assert not (tmp_path / "no-ends").exists()


def _journal(base, end_id, *, root, components, finished=None, session_key=None, tracking=None, process=None):
    path = base / end_id; path.mkdir(parents=True)
    (path / "END.json").write_text(json.dumps({"schema": "forge-end/1", "end_id": end_id,
        "identity": {"name": "gone", "session_id": "$9", "created": "1", "root": str(root)},
        "session_key": session_key, "started_at": "2026-12-01T00:00:00Z", "finished_at": finished,
        "components": components, "closed": [{"kind": "running", "slug": "s", "label": "s"}],
        "tracking": tracking, "process": process}))


def test_fleet_ended_carries_v6_changed_paths(checkout, tmp_path, monkeypatch):
    """V-6: the journal's own content-diffed `changed_paths` (not just a name-only membership
    diff) reaches the fleet notice, so the receipt can repeat what actually changed (plan 3.6)."""
    ends = tmp_path / "ends"; monkeypatch.setenv("FORGE_END_DIR", str(ends))
    root = tmp_path / "proj"; (root / ".dev/proposals").mkdir(parents=True)
    _journal(ends, "e-tracked", root=root, components={"tmux": {"state": "done", "detail": ""}},
              tracking={"mode": "tracked", "planned_paths": [".dev/forge-log.yml", ".dev/forge-tmp/"],
                        "changed_paths": [".dev/forge-log.yml"]})
    live = tmp_path / "live"; (live / ".dev/proposals").mkdir(parents=True)
    checkout.set_sessions([("forge-live", str(live), "$4", "1700000000")])
    with TestClient(create_app(checkout.cfg())) as client:
        fleet = _fleet(client)
    row = next(r for r in fleet["ended"] if r["end_id"] == "e-tracked")
    assert row["tracking"] == {"mode": "tracked", "planned_paths": [".dev/forge-log.yml", ".dev/forge-tmp/"],
                                "changed_paths": [".dev/forge-log.yml"]}


def test_fleet_ended_survives_restart(checkout, tmp_path, monkeypatch):
    ends = tmp_path / "ends"; monkeypatch.setenv("FORGE_END_DIR", str(ends))
    unregistered = tmp_path / "wt"; unregistered.mkdir()
    _journal(ends, "e-partial", root=unregistered, session_key="s-gone",
             components={"tmux": {"state": "done", "detail": ""}, "broker": {"state": "failed", "detail": "x"}})
    _journal(ends, "e-notmux", root=unregistered, components={"broker": {"state": "done", "detail": ""}})
    other = tmp_path / "proj"; (other / ".dev/proposals").mkdir(parents=True)
    checkout.set_sessions([("forge-x", str(other), "$4", "1700000000")])
    seen = []
    for _ in range(2):                      # two app lifetimes = a backend restart
        with TestClient(create_app(checkout.cfg())) as client:
            fleet = _fleet(client)
            seen.append({row["end_id"]: row["result"] for row in fleet["ended"]})
            keys = {row["end_id"]: row["end_key"] for row in fleet["ended"]}
            # Finish addresses the journal by handle only; a path or an unknown handle is refused.
            bad = client.post("/api/ends/%s/actions/finish" % "not-a-handle",
                              json={"request_id": "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa", "revision": fleet["revision"],
                                    "expected_server_instance": fleet["server_instance"]})
            assert bad.status_code >= 400
            assert keys["e-partial"] and "/" not in keys["e-partial"]
    # The last session at an unregistered worktree root is still listed after the restart;
    # a journal without a tmux component reads "unknown", never "ended".
    assert seen[0] == seen[1] == {"e-partial": "partial", "e-notmux": "unknown"}


def _own_process(pid):
    out = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True)
    return {"pid": pid, "started": out.stdout.strip()}


def test_fleet_ended_running_reflects_a_real_process_crossing_the_fence(checkout, tmp_path, monkeypatch):
    """V2-1: `running` is decided by re-checking the journal's recorded pid+start stamp against
    the real process table on every read -- a backend fact, not a frontend guess. A genuinely
    alive process reads `True`; the same journal reads `False` the moment that process exits."""
    ends = tmp_path / "ends"; monkeypatch.setenv("FORGE_END_DIR", str(ends))
    child = subprocess.Popen(["/bin/sleep", "20"])
    try:
        _journal(ends, "e-alive", root=tmp_path / "wt", session_key="s-gone",
                 components={"identity": {"state": "done", "detail": ""}}, process=_own_process(child.pid))
        other = tmp_path / "proj"; (other / ".dev/proposals").mkdir(parents=True)
        checkout.set_sessions([("forge-x", str(other), "$4", "1700000000")])
        with TestClient(create_app(checkout.cfg())) as client:
            fleet = _fleet(client)
            row = next(r for r in fleet["ended"] if r["end_id"] == "e-alive")
            assert row["running"] is True
    finally:
        child.terminate(); child.wait()
    # The recorded pid is now dead: the identical journal reads not-running.
    with TestClient(create_app(checkout.cfg())) as client:
        fleet = _fleet(client)
        row = next(r for r in fleet["ended"] if r["end_id"] == "e-alive")
        assert row["running"] is False


def test_fleet_ended_never_running_once_finished_even_with_a_live_pid(checkout, tmp_path, monkeypatch):
    """A finished journal (`finished_at` set) is never `running`, whatever stale pid its
    `process` field still names -- that journal can no longer change."""
    ends = tmp_path / "ends"; monkeypatch.setenv("FORGE_END_DIR", str(ends))
    child = subprocess.Popen(["/bin/sleep", "20"])
    recent = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        _journal(ends, "e-done", root=tmp_path / "wt", finished=recent,
                 components={"tmux": {"state": "done", "detail": ""}}, process=_own_process(child.pid))
        other = tmp_path / "proj"; (other / ".dev/proposals").mkdir(parents=True)
        checkout.set_sessions([("forge-x", str(other), "$4", "1700000000")])
        with TestClient(create_app(checkout.cfg())) as client:
            fleet = _fleet(client)
            row = next(r for r in fleet["ended"] if r["end_id"] == "e-done")
            assert row["running"] is False
    finally:
        child.terminate(); child.wait()


def test_process_running_liveness_cases(tmp_path):
    """Backend unit coverage for the exact four liveness cases the collector must tell apart
    (V2-1): alive pid + matching start stamp -> True; live pid under a different (recycled)
    start stamp -> False; a dead pid -> False; a missing/malformed record -> False."""
    from forge_web.collector import _process_running
    child = subprocess.Popen(["/bin/sleep", "20"])
    try:
        started = _own_process(child.pid)["started"]
        assert _process_running({"pid": child.pid, "started": started}) is True
        assert _process_running({"pid": child.pid, "started": "Mon Jan  1 00:00:00 1999"}) is False
    finally:
        child.terminate(); child.wait()
    assert _process_running({"pid": child.pid, "started": started}) is False     # dead pid
    for bad in (None, {}, {"pid": child.pid}, {"started": started}, {"pid": "not-an-int", "started": started},
                {"pid": child.pid, "started": ""}, "not-a-dict"):
        assert _process_running(bad) is False


def test_preview_all_unknown_is_confirmable_with_the_same_unknowns():
    table = EndPreviews("server"); ident = _identity()
    facts, closing, kept = EndPreviews.parse_child(-9, "", "timed out", False)
    assert {row["detail"] for row in facts.values()} == {UNCHECKABLE}
    record = table.take(table.issue(ident.key, ident, facts, closing, kept).preview_token)
    # Still uncheckable at confirm time (a different error text): same digest → End proceeds.
    assert table.compare_child(record, ident.key, ident, 127, "", "launch failed", False) is None
    # Checkable at confirm time: the facts changed → a refreshed preview, End does not proceed.
    record = table.take(table.issue(ident.key, ident, facts, closing, kept).preview_token)
    fresh = table.compare_child(record, ident.key, ident, 0, json.dumps({"facts": {
        name: {"state": "no", "detail": ""} for name in facts}, "will_close": [], "kept": []}), "", True)
    assert fresh is not None and fresh.notice


def test_parse_tracking_carries_mode_and_planned_paths():
    ok = json.dumps({"facts": {}, "tracking": {"mode": "tracked", "planned_paths": [".dev/forge-log.yml"]}})
    assert EndPreviews.parse_tracking(0, ok, True) == {"mode": "tracked", "planned_paths": [".dev/forge-log.yml"]}
    # Unreadable, timed out or missing the key: unknown with an empty list, never a guess.
    assert EndPreviews.parse_tracking(-9, "", False) == {"mode": "unknown", "planned_paths": []}
    assert EndPreviews.parse_tracking(0, json.dumps({"facts": {}}), True) == {"mode": "unknown", "planned_paths": []}
    assert EndPreviews.parse_tracking(0, "not json", True) == {"mode": "unknown", "planned_paths": []}


def test_preview_carries_tracking_through_issue_and_stale_refresh():
    table = EndPreviews("server"); ident = _identity()
    facts, closing, kept = EndPreviews.parse_child(0, json.dumps({"facts": {}, "will_close": [], "kept": []}), "", True)
    preview = table.issue(ident.key, ident, facts, closing, kept,
                          tracking={"mode": "tracked", "planned_paths": [".dev/forge-log.yml"]})
    assert preview.tracking.mode == "tracked" and preview.tracking.planned_paths == [".dev/forge-log.yml"]
    # Backward compatible: callers that never pass tracking still get a valid preview (tracking=None).
    bare = table.issue(ident.key, ident, facts, closing, kept)
    assert bare.tracking is None
    record = table.take(table.issue(ident.key, ident, facts, closing, kept, tracking={"mode": "ignored"}).preview_token)
    fresh = table.compare_child(record, ident.key, ident, 0, json.dumps({"facts": {"x": {"state": "no", "detail": ""}},
        "will_close": [], "kept": [], "tracking": {"mode": "tracked", "planned_paths": [".dev/.forge-session"]}}), "", True)
    assert fresh is not None and fresh.tracking.mode == "tracked" and fresh.tracking.planned_paths == [".dev/.forge-session"]


def test_preview_route_never_refuses_when_the_check_fails(checkout, tmp_path):
    root = tmp_path / "proj"; (root / ".dev/proposals").mkdir(parents=True)
    forge = checkout.root / "bin/forge"
    forge.write_text("#!/bin/bash\nif [ \"$1\" = web-contract-version ]; then echo forge-web-contract/1; exit 0; fi\n"
                     "[ \"$1\" = end ] && { echo boom >&2; exit 2; }\nexit 0\n"); forge.chmod(0o755)
    checkout.set_sessions([("forge-x", str(root), "$4", "1700000000")])
    with TestClient(create_app(checkout.cfg())) as client:
        key = _fleet(client)["sessions"][0]["identity"]["key"]
        preview = client.post("/api/sessions/%s/end-preview" % key)
    assert preview.status_code == 200
    body = preview.json(); assert body["preview_token"]
    assert {row["state"] for row in body["facts"].values()} == {"unknown"} and "dev_tracked" in body["facts"]


@pytest.mark.parametrize(("tmux", "other", "expected"), [
    ("done", "failed", "partial"), ("done", "pending", "partial"), ("unknown", "done", "unknown"),
    ("failed", "done", "not_ended"), ("done", "done", "ended")])
def test_worst_component(tmux, other, expected):
    report = json.dumps({"end_id": "e", "components": {"tmux": {"state": tmux, "detail": ""},
                                                       "broker": {"state": other, "detail": ""}}})
    assert actions.parse_end(report, "", actions_state="done", action_detail="").end_result == expected


def test_worst_component_keeps_the_journals_session_actions():
    report = json.dumps({"end_id": "e", "components": {"tmux": {"state": "done", "detail": ""},
        "session_actions": {"state": "pending", "detail": "stop:op1 pid 42"}}})
    rows = actions.parse_end(report, "", actions_state="done", action_detail="settled").end_components
    assert [(r.name, r.state) for r in rows if r.name == "session_actions"] == [("session_actions", "pending")]


def test_worst_component_rc3_refusals_are_refused_not_unknown():
    for reason in ("inside_target", "identity_live", "identity_unverifiable", "actions_still_running"):
        parsed = actions.parse_end("", json.dumps({"reason": reason, "detail": "d"}), actions_state="done",
                                   action_detail="", rc=3)
        assert (parsed.end_result, parsed.refusal_code) == ("refused", reason)


def _identity():
    return SessionIdentity(key="s-11111111", name="x", root="/tmp/r", session_id="$1", created="1",
                           label="x", label_source="root_basename")


def _runner(checkout, live=None):
    async def none(_name): return None
    return ActionRunner(checkout.cfg(), receipts=ReceiptStore(), sampler=BoardSampler(),
                        live_identity=live or none, mutations_enabled=lambda: (True, ""))


def _receipt(op, action, key="s-11111111"):
    return OperationReceipt(operation_id=op, server_instance="s", request_id="11111111-1111-4111-a111-111111111111",
                            session_key=key, action=action, state=OperationState.QUEUED, created_at="t", summary="q")


def test_argv_end_carries_session_key_and_still_running_children(checkout):
    runner = _runner(checkout)
    running = _receipt("op-stop", "stop"); running.state = OperationState.RUNNING
    runner._child_pids["op-stop"] = 4242
    assert runner._pending_actions([running]) == ["stop:op-stop=4242"]


def _forge_end_module():
    """The verb's library (lib/forge_end.py at the repository root), loaded by path."""
    import importlib.util, pathlib, sys
    path = pathlib.Path(__file__).resolve().parents[3] / "lib" / "forge_end.py"
    spec = importlib.util.spec_from_file_location("forge_end_under_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module          # its dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


def test_running_action_without_a_child_pid_is_unknown_never_settled(checkout, tmp_path, monkeypatch):
    # Round 3, N3: a running ack is in-process (no child), so the drain passes pid 0. The verb
    # records session_actions unknown (a partial result), never "settled"; Finish does not wait on
    # it, re-runs attention and verify, and still does not record it as settled.
    runner = _runner(checkout)
    ack = _receipt("op-ack", "ack"); ack.state = OperationState.RUNNING
    items = runner._pending_actions([ack])
    assert items == ["ack:op-ack=0"]
    fe = _forge_end_module()
    state, detail, data = fe.actions_component(items, "s-11111111")
    assert state == "unknown" and "ack:op-ack" in detail and "settled" not in detail
    assert data["actions"] == [{"label": "ack:op-ack", "pid": None, "started": None}]
    # Mixed with a live child: pending (Finish waits on the live one) and the unseen one is named.
    monkeypatch.setattr(fe, "ps", lambda: ({}, {4242: "Thu Dec 10 10:00:00 2026"}))
    state, detail, _ = fe.actions_component(["stop:op-stop=4242", *items], "s-11111111")
    assert state == "pending" and "stop:op-stop" in detail and "ack:op-ack" in detail
    report = {"components": {"session_actions": {"state": "unknown", "detail": detail, **data}}}
    assert fe.actions_running(report) == []                      # Finish does not wait on it
    # Finish: identity proven gone; the pid-less row stays unknown, attention/verify are forced.
    monkeypatch.setenv("FORGE_END_DIR", str(tmp_path))
    journal = {"schema": "forge-end/1", "end_id": "e3", "finished_at": None,
               "identity": {"name": "x", "session_id": "$1", "created": "1", "root": os.path.realpath(tmp_path)},
               "components": {"tmux": {"state": "done", "detail": "absent"},
                              "session_actions": {"state": "unknown", "detail": detail, **data}}}
    fe.write(journal)
    forced = []
    monkeypatch.setattr(fe, "liveness", lambda b, i: ("dead", "absent"))
    monkeypatch.setattr(fe, "cleanup", lambda b, r, i, finishing, force=frozenset(): forced.append(force))
    monkeypatch.setattr(fe, "prune", lambda: None)
    assert fe.finish(object(), "e3", str(tmp_path)) == 4
    after = json.loads(fe.jpath("e3").read_text())
    assert after["components"]["session_actions"]["state"] == "unknown"
    assert after["result"] == "partial" and after["finished_at"] is None
    assert forced == [frozenset({"attention", "verify"})]
    # The backend reads that journal as partial, never ended.
    parsed = actions.parse_end(json.dumps(after), "", actions_state="nothing", action_detail="")
    assert parsed.end_result == "partial"


def _finish_pidless(fe, tmp_path, monkeypatch, end_id, backend, caller):
    """Journal an End whose only open component is a pid-less ack launched by `backend`, then
    Finish it as `caller`; return the journal after Finish and Finish's exit code."""
    monkeypatch.setenv("FORGE_END_DIR", str(tmp_path))
    row = {"label": "ack:op-ack", "pid": None, "started": None}
    if backend: row["backend"] = backend
    fe.write({"schema": "forge-end/1", "end_id": end_id, "finished_at": None,
              "identity": {"name": "x", "session_id": "$1", "created": "1", "root": os.path.realpath(tmp_path)},
              "components": {"tmux": {"state": "done", "detail": "absent"},
                             "session_actions": {"state": "unknown", "detail": "ack:op-ack", "actions": [row]}}})
    monkeypatch.setattr(fe, "liveness", lambda b, i: ("dead", "absent"))
    monkeypatch.setattr(fe, "cleanup", lambda b, r, i, finishing, force=frozenset(): None)
    monkeypatch.setattr(fe, "prune", lambda: None)
    rc = fe.finish(object(), end_id, str(tmp_path), caller)
    return json.loads(fe.jpath(end_id).read_text()), rc


def test_pidless_action_is_settled_by_its_own_backend_or_its_exit(checkout, tmp_path, monkeypatch):
    # Round 4, N7: End journals the launching backend's pid and start time for a pid-less row and
    # keeps it unknown at End. Finish records it done when that backend launches Finish (it
    # refuses Finish while any of its operations for the session runs) or has exited; only a
    # different live backend leaves it unknown. A done row lets the journal finish, so the
    # "Session ended" card becomes dismissible.
    import subprocess
    fe = _forge_end_module()
    me = os.getpid()
    _, stamps = fe.ps()
    state, detail, data = fe.actions_component(["ack:op-ack=0"], "s-11111111", me)
    assert state == "unknown" and "settled" not in detail                      # unknown at End time
    assert data["actions"] == [{"label": "ack:op-ack", "pid": None, "started": None,
                                "backend": {"pid": me, "started": stamps[me]}}]
    # Same backend: Finish launched by the backend that ran the action -> done, ended, finished.
    after, rc = _finish_pidless(fe, tmp_path, monkeypatch, "same", data["actions"][0]["backend"], me)
    assert rc == 0 and after["components"]["session_actions"]["state"] == "done"
    assert "the backend that ran it launched this finish" in after["components"]["session_actions"]["detail"]
    assert after["result"] == "ended" and after["finished_at"]
    assert actions.parse_end(json.dumps(after), "", actions_state="nothing", action_detail="").end_result == "ended"
    # Dead backend: the recorded pid no longer carries the recorded start time -> done.
    after, rc = _finish_pidless(fe, tmp_path, monkeypatch, "dead", {"pid": me, "started": "Thu Jan  1 00:00:00 1970"}, None)
    assert rc == 0 and after["components"]["session_actions"]["state"] == "done"
    assert "its backend has exited" in after["components"]["session_actions"]["detail"]
    assert after["result"] == "ended" and after["finished_at"]
    # A different live backend (here a live process that is not this Finish's ancestor), even one
    # that names itself as the caller: unknown, partial, unfinished.
    other = subprocess.Popen(["/bin/sleep", "30"])
    try:
        _, stamps = fe.ps()
        live = {"pid": other.pid, "started": stamps[other.pid]}
        for caller in (me, other.pid):
            after, rc = _finish_pidless(fe, tmp_path, monkeypatch, f"other-{caller}", live, caller)
            assert rc == 4 and after["components"]["session_actions"]["state"] == "unknown"
            assert after["result"] == "partial" and after["finished_at"] is None
    finally:
        other.kill(); other.wait()
    # Unreadable process table: unknown, never settled (C6).
    def broken(): raise RuntimeError("process table unavailable")
    monkeypatch.setattr(fe, "ps", broken)
    after, rc = _finish_pidless(fe, tmp_path, monkeypatch, "blind", {"pid": me, "started": stamps[me]}, me)
    assert rc == 4 and after["components"]["session_actions"]["state"] == "unknown"
    # Finish's argv names this backend, so a Finish the app launches can settle its own actions.
    assert actions.CommandTable(checkout.cfg()).finish_end("e1", "/r")[-2:] == ["--backend-pid", str(me)]


@pytest.mark.asyncio
async def test_quiescence_child_pid_is_recorded_while_it_runs(checkout):
    runner = _runner(checkout); seen = []
    actions._CURRENT_OPERATION.set("op-x")
    async def probe():
        while "op-x" not in runner._child_pids: await asyncio.sleep(0.01)
        seen.append(runner._child_pids["op-x"])
    task = asyncio.create_task(probe())
    await runner.execute(["/bin/sleep", "0.3"], str(checkout.root))
    await task
    assert seen and seen[0] > 0


@pytest.mark.asyncio
async def test_finish_does_not_use_name_only_liveness(checkout, monkeypatch):
    # A NEW session reusing the ended name is live; Finish must still run the verb, which
    # decides liveness from the recorded (name, $N, created, root).
    async def reused(_name): return object()
    runner = _runner(checkout, reused); calls = []
    async def execute(argv, cwd):
        calls.append(argv)
        return 0, json.dumps({"end_id": "e", "components": {"tmux": {"state": "done", "detail": "proven gone"}}}), "", True
    monkeypatch.setattr(runner, "execute", execute)
    plan = Plan(action="finish", argv=["forge", "end", "--finish", "e"], cwd=str(checkout.root), lock_key="project:r",
                lock_kind="root", finish_identity={"key": "s-11111111", "name": "x", "root": "/r", "session_id": "$1", "created": "1"})
    receipt = _receipt("fin", "finish")
    await runner._run(plan, receipt)
    assert calls and receipt.components.end_result == "ended"


@pytest.mark.asyncio
async def test_finish_identity_live_from_the_verb_is_refused(checkout, monkeypatch):
    runner = _runner(checkout)
    async def execute(argv, cwd):
        return 3, "", json.dumps({"reason": "identity_live", "detail": "the recorded identity is live"}), True
    monkeypatch.setattr(runner, "execute", execute)
    plan = Plan(action="finish", argv=["forge"], cwd=str(checkout.root), lock_key="project:r", lock_kind="root",
                finish_identity={"key": "s-11111111", "name": "x", "root": "/r", "session_id": "$1", "created": "1"})
    receipt = _receipt("fin", "finish")
    await runner._run(plan, receipt)
    assert receipt.state == OperationState.REFUSED and receipt.components.refusal_code == "identity_live"
