"""S14: exercise the bridge lifecycle with filesystem-backed simulated deliveries."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

import yaml

from test_worker_routing_bridge import function


ROOT = Path(__file__).resolve().parents[2]
SOURCE = "delivery-" + "1" * 32
SUCCESSOR = "delivery-" + "2" * 32
DECISION = "d" * 32
LEDGER = "c" * 16
STAMP = "2026-12-19T00:00:00Z"
STEPS = ("packet-validated", "decided", "intent-written", "row-closed",
         "broker-terminal", "lock-kept", "successor-dispatched")


class HandoffLifecycleTests(unittest.TestCase):
    def fixture(self, *, stage="implementation", worker="codex-a", ready=True, remaining=True):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.pipeline = self.root / ".dev/proposals/task"
        self.pipeline.mkdir(parents=True)
        self.log = self.pipeline / "forge-log.yml"
        self.stage, self.worker = stage, worker
        self.set_rows([self.row()])
        self.trace = self.root / "trace"
        self.trace.touch()
        self.journal_path = self.root / f".dev/forge-handoff/{SOURCE}/journal.json"
        self.packet = self.pipeline / f"handoff/{SOURCE}.yml"
        self.protected = self.root / "protected"
        self.saved_delivery = self.protected / f"deliveries/{SOURCE}.json"
        self.active = self.protected / "active/demo.p3.json"
        for path in (self.saved_delivery, self.active):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(dict(
                schema="forge-delivery/1", delivery_id=SOURCE, slug="task",
                stage=stage, worker=worker, state="open",
                session="demo", session_incarnation="11", pane_index=3, root_identity="root",
                physical_code_root=str(self.root), expires_at="2099-01-01T00:00:00Z",
                capability_class="live-qa" if stage == "fix-qa" else "workspace",
            )))
        checkpoint = self.pipeline / "checkpoint.md"
        checkpoint.write_text("finished first unit\n")
        units = ["first", "second"] if remaining else ["first"]
        self.handoff_tool("units", SOURCE, *units)
        self.handoff_tool("start", SOURCE, "first")
        self.handoff_tool("latch", SOURCE, "10", "sample")
        self.handoff_tool("checkpoint", SOURCE, "first", str(checkpoint.relative_to(self.root)))
        if ready:
            self.packet.parent.mkdir()
            self.packet.write_text(yaml.safe_dump(dict(
                schema="forge-handoff/1", delivery=SOURCE, stage=stage, from_worker=worker,
                constraints={"ledger": ".dev/proposals/task/constraints.yml", "ledger_hash": LEDGER},
                completed_units=[], evidence=[], open_findings=[], next_unit="second",
            )))
            self.handoff_tool("journal", SOURCE, "packet-ready", "fixture")

    def row(self, **changes):
        return dict(dict(delivery_id=SOURCE, stage=self.stage, to=self.worker, session="demo",
                         incarnation=11, timestamp=STAMP, response=None), **changes)

    def rows(self):
        return yaml.safe_load(self.log.read_text())["entries"]

    def set_rows(self, rows):
        write_log(self.log, rows)

    def journal(self):
        return json.loads(self.journal_path.read_text())["steps"]

    def handoff_tool(self, action, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "lib/forge_handoff.py"), action, str(self.root), *args],
            check=True, capture_output=True, text=True,
        )

    def bridge(self, action, *args, **extra):
        env = dict(os.environ, FIXTURE=str(self.root), PACKAGE=str(ROOT), TEST_FILE=__file__,
                   TEST_PYTHON=sys.executable, TEST_STAGE=self.stage, TEST_WORKER=self.worker,
                   SOURCE=SOURCE, SUCCESSOR=SUCCESSOR, DECISION=DECISION, LEDGER=LEDGER, STAMP=STAMP,
                   ID_target_session="demo", ID_target_incarnation="11",
                   FORGE_HANDOFF_PACKET_WAIT_S="0", FORGE_HANDOFF_PEER_WAIT_S="0",
                   FORGE_WORKER_HYGIENE_MODE="enforce", TMUX="")
        env.update(extra)
        names = ("cmd_handoff", "_handoff_source", "_handoff_packet_ready",
                 "_handoff_dispatch_replay", "cmd_callback")
        code = "\n".join((*map(function, names), STUBS, action + ' "$@"'))
        return subprocess.run(["/bin/bash", "-c", code, "handoff-test", *args],
                              cwd=self.root, env=env, capture_output=True, text=True, timeout=20)

    def done(self):
        return self.bridge("cmd_callback", "--slug", "task", "--stage", self.stage,
                           "--worker", self.worker, "--delivery-id", SOURCE,
                           "--status", "DONE", "--quiet")

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("command not found", result.stderr)

    def assert_exactly_one_transition(self):
        self.assertEqual([item["delivery_id"] for item in self.rows()], [SOURCE, SUCCESSOR])
        self.assertEqual(self.rows()[0]["response"], "HANDED_OFF")
        self.assertEqual(json.loads(self.saved_delivery.read_text())["state"], "handed-off")
        self.assertTrue(all(step in self.journal() for step in STEPS))
        counts = self.trace.read_text().splitlines()
        self.assertEqual(counts.count("close:HANDED_OFF"), 1)
        self.assertEqual(counts.count("successor-send"), 1)
        self.assertNotIn("unexpected-tmux", counts)

    def test_resume_after_each_journal_step_is_exact_once(self):
        for step in STEPS:
            with self.subTest(interrupted_after=step):
                self.fixture()
                result = self.bridge("cmd_handoff", "--execute", SOURCE, STOP_AFTER=step)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(step, self.journal())
                self.assert_success(self.bridge("cmd_handoff", "--resume", SOURCE))
                self.assert_exactly_one_transition()

    def test_resume_corroborates_send_before_successor_journal_write(self):
        self.fixture()
        result = self.bridge("cmd_handoff", "--execute", SOURCE, STOP_AFTER_SEND="1")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("successor-dispatched", self.journal())
        self.assert_success(self.bridge("cmd_handoff", "--resume", SOURCE))
        self.assert_exactly_one_transition()

    def test_late_done_before_and_after_source_row_close(self):
        self.fixture()
        before = self.done()
        self.assertEqual(before.returncode, 1, before.stdout + before.stderr)
        self.assertIn("HANDOFF_IN_PROGRESS", before.stderr)
        self.assertIsNone(self.rows()[0]["response"])
        self.assert_success(self.bridge("cmd_handoff", "--execute", SOURCE))
        after = self.done()
        self.assertEqual(after.returncode, 1)
        self.assertEqual(self.rows()[0]["response"], "HANDED_OFF")
        self.assertIn("event:LATE_DONE_AFTER_HANDOFF", self.trace.read_text())
        self.assertFalse(list((self.root / ".dev/forge-tmp/callbacks").glob("*.callback")))

    def test_late_done_before_row_close_abandons_handoff_if_no_unit_remains(self):
        self.fixture(remaining=False)
        self.assert_success(self.done())
        self.assertEqual(self.journal()["abandoned"], ["source-done"])
        self.assertTrue(self.rows()[0]["response"].startswith("FORGE_DONE"))
        self.assertIn("event:HANDOFF_ABANDONED", self.trace.read_text())
        self.assertNotEqual(self.bridge("cmd_handoff", "--resume", SOURCE).returncode, 0)
        self.assertEqual(len(self.rows()), 1)

    def test_expired_source_is_recorded_without_successor(self):
        self.fixture()
        for file in (self.saved_delivery, self.active):
            record = json.loads(file.read_text())
            record["expires_at"] = "2000-01-01T00:00:00Z"
            file.write_text(json.dumps(record))
        result = self.bridge("cmd_handoff", "--execute", SOURCE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("event:HANDOFF_EXPIRED", self.trace.read_text())
        self.assertIsNone(self.rows()[0]["response"])

    def test_busy_peer_asks_without_reassigning_source(self):
        self.fixture()
        result = self.bridge("cmd_handoff", "--execute", SOURCE, ROUTE_CASE="busy")
        self.assertEqual(result.returncode, 1)
        self.assertIn("event:HANDOFF_WAIT", self.trace.read_text())
        self.assertIn("ask", self.trace.read_text().splitlines())
        self.assertIsNone(self.rows()[0]["response"])
        self.assertNotIn("decided", self.journal())

    def test_fix_self_resume_retains_infra_lock_and_disposition(self):
        self.fixture(stage="fix-qa", worker="claude-opus")
        lock = self.root / "infra.lock"
        lock.write_text("demo\n")
        self.assert_success(self.bridge("cmd_handoff", "--execute", SOURCE, ROUTE_CASE="self"))
        self.assert_exactly_one_transition()
        self.assertEqual(self.journal()["lock-kept"], ["demo"])
        self.assertEqual(lock.read_text(), "demo\n")
        self.assertEqual(self.rows()[1]["to"], "claude-opus")
        self.assertEqual(self.journal()["decided"][-1], "handoff-self:live-qa")

    def test_invalid_packets_block_without_closing_source(self):
        for invalid in ("sha", "unreachable", "ledger"):
            with self.subTest(invalid=invalid):
                self.fixture()
                packet = yaml.safe_load(self.packet.read_text())
                if invalid == "sha":
                    packet["evidence"] = [{"path": ".dev/proposals/task/checkpoint.md",
                                           "sha256": "0" * 64}]
                elif invalid == "unreachable":
                    subprocess.run(["git", "init", "-q", str(self.root)], check=True)
                    packet["completed_units"] = [{"unit": "first", "commit": "0" * 40}]
                else:
                    packet["constraints"]["ledger_hash"] = "0" * 16
                self.packet.write_text(yaml.safe_dump(packet))
                result = self.bridge("cmd_callback", "--slug", "task", "--stage", self.stage,
                                     "--worker", self.worker, "--delivery-id", SOURCE,
                                     "--status", "HANDOFF", "--quiet")
                self.assert_success(result)
                callback = self.root / f".dev/forge-tmp/callbacks/task-{self.stage}.demo.11.callback"
                doc = yaml.safe_load(callback.read_text())
                self.assertEqual((doc["status"], doc["message"]), ("BLOCKED", "handoff-invalid"))
                self.assertIsNone(self.rows()[0]["response"])

    def test_packet_turn_timeout_reconstructs_evidence_once(self):
        self.fixture(ready=False)
        self.assert_success(self.bridge("cmd_handoff", "--request", SOURCE))
        self.assert_success(self.bridge("cmd_handoff", "--request", SOURCE))
        source, turn = self.rows()
        self.assertEqual(turn["parent_delivery"], source["delivery_id"])
        self.assertNotEqual(turn["delivery_id"], source["delivery_id"])
        self.assertEqual(turn["delivery_id"], self.journal()["packet-turn"][0])
        self.assertEqual(turn["stage"], "handoff-packet")
        self.assertEqual(turn["response"], "HANDOFF_PACKET_TIMEOUT")
        self.assertIsNone(source["response"])
        self.assertEqual(self.trace.read_text().splitlines().count("packet-send"), 1)
        packet = yaml.safe_load(self.packet.read_text())
        self.assertEqual(packet["open_findings"], {"reconstructed": True})
        self.assertEqual(packet["next_unit"], {"reconstructed": True})
        self.assertEqual(packet["completed_units"], [{"unit": "first"}])
        self.assertEqual(packet["evidence"][0]["path"], ".dev/proposals/task/checkpoint.md")
        self.assert_success(self.bridge("cmd_handoff", "--execute", SOURCE))
        self.assertEqual(self.rows()[-1]["delivery_id"], SUCCESSOR)


STUBS = r"""
trace() { printf '%s\n' "$*" >> "$FIXTURE/trace"; }
fixture() { "$TEST_PYTHON" "$TEST_FILE" fixture "$@"; }
resolve() { printf '%s\n' "$FIXTURE"; }
_resolve_project_root() { resolve; }
ownership_root() { resolve; }
root_identity() { printf 'root\n'; }
require_identity() { :; }
_require_root_cwd() { :; }
_orchestrator_admission() { :; }
_lifecycle_lock() { :; }
_lifecycle_unlock() { :; }
_handoff_ledger_hash() { printf '%s\n' "$LEDGER"; }
_handoff_tool() {
    "$TEST_PYTHON" "$PACKAGE/lib/forge_handoff.py" "$@" || return $?
    if [ "$1" = journal ] && [ "$4" = "${STOP_AFTER:-}" ] && [ "$#" -gt 4 ]; then
        return 73
    fi
}
_hygiene_worker_ok() { :; }
_worker_lock() { :; }
_worker_unlock() { :; }
_hygiene_write() { :; }
_usage_record_headroom() { printf '9 high\n'; }
_hygiene_file() { printf 'hygiene.yml\n'; }
_stage_capability_class() {
    if [ "$1" = fix-qa ]; then printf 'live-qa\n'; else printf 'workspace\n'; fi
}
_infra_lock_owned_by_me() { test "$(cat "$FIXTURE/infra.lock")" = demo; }
_emit_event() { trace "event:$1"; }
_route() {
    case "$1:${ROUTE_CASE:-}" in
        ask:*) trace ask ;;
        route:busy) printf '{"reason":"handoff-wait:claude-opus"}\n' ;;
        route:self) printf '{"selected":"%s","decision_id":"%s","reason":"handoff-self:live-qa"}\n' "$TEST_WORKER" "$DECISION" ;;
        route:*) printf '{"selected":"claude-opus","decision_id":"%s","reason":"handoff:%s"}\n' "$DECISION" "$SOURCE" ;;
    esac
}
FORGE_FORGE_BIN=_route
_broker() { fixture broker; }
FORGE_BROKER_BIN=_broker
cmd_log() { fixture packet-turn "$_FORGE_P_DELIVERY_ID" "$_HANDOFF_PARENT"; }
cmd_send() { trace packet-send; }
_patch_response_by_ts() { fixture close "$2" "$3" && trace "close:$3"; }
cmd_dispatch() {
    local result=0
    _handoff_dispatch_replay "$FIXTURE" "$2" "$4" "${10}" "$8" "${12}" || result=$?
    case "$result" in 0) return 0 ;; 1) ;; *) return "$result" ;; esac
    fixture successor "${10}" "$8" "${12}" || return 1
    trace successor-send
    [ "${STOP_AFTER_SEND:-0}" != 1 ]
}
timestamp() { printf '%s\n' "$STAMP"; }
canonical_pane_name() { printf '%s\n' "$1"; }
pane_index() { printf '3\n'; }
_callback_pending_select_exact() { fixture pending "$2" "$3"; }
yaml_escape() { printf '"%s"\n' "$1"; }
_callback_prelock_barrier() { :; }
_callback_verify_live_incarnation() { _CALLBACK_INCARNATION_RESULT=match; }
_hygiene_release_all() { :; }
_hygiene_current_gen() { printf '10\n'; }
update_context() { :; }
_archive_resolved_asks() { :; }
_usage_file() { printf 'usage.yml\n'; }
_usage_record_hash() { :; }
_observe_usage() { :; }
_ev_record_callback() { :; }
_render_status_file() { :; }
tmux() { trace unexpected-tmux; return 1; }
"""


def write_log(path, rows):
    lines = ["entries:\n"]
    for row in rows:
        lines.append(f'  - timestamp: "{row["timestamp"]}"\n')
        remaining = {key: value for key, value in row.items() if key != "timestamp"}
        lines.extend("    " + line for line in yaml.safe_dump(remaining).splitlines(keepends=True))
    path.write_text("".join(lines))


def fixture_cli(action, *args):
    root = Path(os.environ["FIXTURE"])
    log = root / ".dev/proposals/task/forge-log.yml"
    doc = yaml.safe_load(log.read_text())
    rows = doc["entries"]
    source = rows[0]
    protected = root / "protected"
    if action == "broker":
        request = json.load(sys.stdin)
        broker = runpy.run_path(str(ROOT / "bin/forge-broker"))
        try:
            # Exercise the real protected transitions with no live broker or panes.
            print(json.dumps(broker["handle_control"](
                root, root / ".git", root / ".git", "root", protected,
                dict(request, control_token="fixture"), "contain", "fixture",
            )))
        except broker["Refusal"] as error:
            print(error.code)
            return 1
        return 0
    if action == "pending":
        matching = [row for row in rows if (row["stage"], row["to"]) == args and not row["response"]]
        if len(matching) != 1:
            return 1
        print(matching[0]["timestamp"])
        return 0
    if action == "close":
        matches = [row for row in rows if row["timestamp"] == args[0] and not row["response"]]
        if len(matches) != 1:
            return 1
        matches[0]["response"] = args[1]
    elif action == "packet-turn":
        rows.append(dict(source, delivery_id=args[0], parent_delivery=args[1],
                         stage="handoff-packet", timestamp=STAMP.replace(":00Z", ":01Z"),
                         kind="handoff-packet"))
    elif action == "successor":
        worker, parent, decision = args
        stamp = STAMP.replace(":00Z", ":02Z")
        rows.append(dict(source, delivery_id=SUCCESSOR, parent_delivery=parent,
                         to=worker, response=None, timestamp=stamp,
                         route={"decision_id": decision}))
        record = dict(json.loads((protected / f"deliveries/{SOURCE}.json").read_text()),
                      delivery_id=SUCCESSOR, decision_id=decision, worker=worker, state="open")
        for path in (protected / f"deliveries/{SUCCESSOR}.json", protected / "active/demo.p3.json"):
            path.write_text(json.dumps(record))
        (root / "hygiene.yml").write_text(yaml.safe_dump(
            {"workers": {worker: {"delivery": {"pending_timestamp": stamp, "state": "delivered"}}}},
        ))
    else:
        raise AssertionError(action)
    write_log(log, rows)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["fixture"]:
        sys.exit(fixture_cli(*sys.argv[2:]))
    unittest.main()
