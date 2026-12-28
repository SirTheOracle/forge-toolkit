"""Exercise bridge routing and continuation functions with simulated boundary I/O."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
BRIDGE = (ROOT / "bin/forge-bridge").read_text(encoding="utf-8")
DELIVERY = "delivery-" + "1" * 32


def function(name):
    match = re.search(rf"(?ms)^{re.escape(name)}\(\) \{{[^\n]*\n.*?^(?:\); )?\}}", BRIDGE)
    if not match:
        raise AssertionError(f"missing bridge function {name}")
    return match.group()


class BridgeWorkerRoutingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.trace = self.root / "trace"
        self.prompts = self.root / "prompts"
        self.prompts.mkdir()
        self.prompt = self.prompts / "implementation.txt"
        self.prompt.write_bytes((ROOT / "prompts/implementation.txt").read_bytes())

    def run_bridge(self, entry, args, **extra):
        self.trace.write_text("")
        env = os.environ.copy()
        env.update(
            TEST_PROJECT=str(self.root),
            TEST_PACKAGE=str(ROOT),
            TRACE=str(self.trace),
            TEST_CASE="nominal",
            WINDOW="0",
            SESSION="demo",
            ID_target_session="demo",
            ID_host_session="demo",
            ID_host_incarnation="11",
            ID_target_incarnation="11",
            DEV_DIR=str(self.root / ".dev"),
            FORGE_PROMPTS_DIR=str(self.prompts),
            FORGE_ASSETS_REQUIRED="0",
            FORGE_WORKER_HYGIENE_MODE="enforce",
            FORGE_SEND_MIN_HEADROOM="0",
            FORGE_SEND_SLUG="",
            FORGE_HANDOFF_MODE="observe",
            FORGE_ROUTING_MODE="observe",
        )
        env.update(extra)
        selected_functions = [function(entry)]
        if entry == "cmd_dispatch":
            selected_functions.append(function("_route_dispatch_fields"))
        if entry in {"_observe_usage", "_usage_wait_boundary"}:
            selected_functions.append(function("_usage_upsert"))
        if entry == "_usage_wait_boundary":
            selected_functions.append(function("_observe_usage"))
        shell = "\n".join([STUBS, *selected_functions, entry + ' "$@"'])
        result = subprocess.run(
            ["/bin/bash", "-c", shell, "test", *args],
            env=env, capture_output=True, text=True, check=False,
        )
        return result, self.trace.read_text().splitlines()

    def test_auto_resolved_before_pane_validation_and_drift_warned(self):
        self.prompt.write_text("installed prompt differs")
        result, trace = self.run_bridge(
            "cmd_dispatch", ["--slug", "work", "--stage", "implementation", "--worker", "auto", "--dry-run"],
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(trace[:2], ["route:auto", "identity:dispatch:codex-a"])
        self.assertIn("ASSET_DRIFT", result.stderr)
        self.assertEqual(result.stdout, "installed prompt differs")

    def test_phase_one_refuses_in_both_routing_modes(self):
        # C10: a named (explicit) worker keeps its pre-routing behaviour — phase one's
        # own "reasoning-tier" refusal has no legacy precedent, so it is dropped and the
        # dispatch falls through to the legacy Hard Rule 22 tier guard, which refuses on
        # its own terms (rc 1, its own message) rather than phase one's (rc 3).
        for mode in ("observe", "enforce"):
            with self.subTest(mode=mode):
                result, trace = self.run_bridge(
                    "cmd_dispatch", ["--slug", "work", "--stage", "implementation",
                                     "--worker", "claude-sonnet", "--dry-run"],
                    TEST_CASE="refuse", FORGE_ROUTING_MODE=mode,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("HIGH-reasoning tier (Hard Rule 22)", result.stderr)
                self.assertEqual(
                    trace, ["route:claude-sonnet", "identity:dispatch:claude-sonnet", "event:ERROR"])

    def test_missing_policy_and_lock_revalidation(self):
        result, trace = self.run_bridge(
            "cmd_dispatch", ["--slug", "work", "--stage", "implementation", "--worker", "auto", "--dry-run"],
            TEST_CASE="missing",
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("ROUTING_POLICY_MISSING", result.stderr)
        self.assertFalse(trace)
        result, trace = self.run_bridge(
            "cmd_dispatch", ["--slug", "work", "--stage", "implementation", "--worker", "codex-a"],
            TEST_CASE="busy-after-lock",
        )
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertIn("busy:pending", result.stderr)
        self.assertLess(trace.index("lock:codex-a"), trace.index("route:locked"))
        self.assertNotIn("send", trace)

    def test_missing_policy_refuses_named_dispatch_after_legacy_guard_removal(self):
        args = ["--slug", "work", "--stage", "implementation", "--worker", "claude-sonnet", "--dry-run"]
        for mode in ("observe", "enforce"):
            with self.subTest(mode=mode):
                result, trace = self.run_bridge("cmd_dispatch", args, TEST_CASE="missing", FORGE_ROUTING_MODE=mode)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("ROUTING_POLICY_MISSING", result.stderr)
                self.assertFalse(trace)

    def test_only_policy_and_explicit_override_after_legacy_guard_removal(self):
        args = ["--slug", "work", "--stage", "implementation", "--worker"]
        observe, trace = self.run_bridge(
            "cmd_dispatch", [*args, "auto", "--dry-run"], TEST_CASE="disagree",
        )
        self.assertEqual(observe.returncode, 0, observe.stderr)
        self.assertNotIn("event:ROUTE_DISAGREE", trace)
        enforce, trace = self.run_bridge(
            "cmd_dispatch", [*args, "auto", "--dry-run"],
            TEST_CASE="disagree", FORGE_ROUTING_MODE="enforce",
        )
        self.assertEqual(enforce.returncode, 0, enforce.stderr)
        self.assertNotIn("event:ROUTE_DISAGREE", trace)
        _, trace = self.run_bridge("cmd_dispatch", [*args, "codex-a"], TEST_CASE="override")
        self.assertIn("event:ROUTE_OVERRIDE", trace)
        self.assertNotIn("send", trace)

    def test_decision_record_is_written_and_invalid_id_is_refused(self):
        record = {"decision_id": "decision-1", "selected": "codex-a", "reason": "rank:load"}
        result, _ = self.run_bridge("_route_publish", [str(self.root), "work", json.dumps(record)])
        self.assertEqual(result.returncode, 0, result.stderr)
        directory = self.root / ".dev/forge-routing/work"
        self.assertEqual(json.loads((directory / "decision-1.json").read_text()), record)
        result, _ = self.run_bridge(
            "_route_publish", [str(self.root), "work", '{"decision_id":"../escaped"}'],
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([p.name for p in directory.iterdir()], ["decision-1.json"])

    def continuation(self, *, mode, force, stage="implementation", blocked=False, **extra):
        pipeline = self.root / ".dev/proposals/work"
        pipeline.mkdir(parents=True, exist_ok=True)
        pending = {"entries": [{"stage": stage, "to": "codex-a", "session": "demo",
                                "incarnation": 11, "delivery_id": DELIVERY, "response": None}]}
        (pipeline / "forge-log.yml").write_text(yaml.safe_dump(pending))
        callback = self.root / ".dev/forge-tmp/callbacks" / f"work-{stage}.demo.11.callback"
        callback.parent.mkdir(parents=True, exist_ok=True)
        if blocked:
            callback.write_text(yaml.safe_dump({"status": "BLOCKED", "delivery_id": DELIVERY}))
        args = (["--force"] if force else []) + ["codex-a", "Continue current task"]
        result, trace = self.run_bridge("cmd_send", args, FORGE_HANDOFF_MODE=mode, **extra)
        latch = self.root / ".dev/forge-tmp" / f"handoff-request.{DELIVERY}.json"
        return result, trace, latch

    def test_enforce_refuses_ordinary_and_forced_pipeline_continuations(self):
        for force in (False, True):
            with self.subTest(force=force):
                result, trace, latch = self.continuation(mode="enforce", force=force)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("HANDOFF_REQUIRED", result.stderr)
                self.assertTrue(latch.exists())
                self.assertNotIn("hygiene:next-gen", trace)
                self.assertNotIn("send", trace)

    def test_observe_blocked_and_nonpipeline_continuations_send(self):
        result, trace, latch = self.continuation(mode="observe", force=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("event:HANDOFF_SKIPPED_OBSERVE", trace)
        self.assertIn("send", trace)
        self.assertFalse(latch.exists())
        result, trace, latch = self.continuation(mode="enforce", force=True, blocked=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("event:LOW_CONTEXT_BLOCKED_CONTINUATION", trace)
        self.assertIn("send", trace)
        self.assertFalse(latch.exists())
        result, trace, latch = self.continuation(mode="enforce", force=True, stage="adhoc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("event:HANDOFF_ADVISED", trace)
        self.assertIn("send", trace)
        self.assertFalse(latch.exists())

    def test_prior_source_done_cannot_close_same_worker_successor(self):
        pipeline = self.root / ".dev/proposals/work"
        pipeline.mkdir(parents=True)
        source = DELIVERY
        successor = "delivery-" + "2" * 32
        (pipeline / "forge-log.yml").write_text(yaml.safe_dump({"entries": [{
            "timestamp": "2026-12-19T00:00:01Z", "stage": "implementation",
            "to": "codex-a", "session": "demo", "incarnation": 11,
            "delivery_id": successor, "parent_delivery": source, "response": None,
        }]}))
        args = ["--slug", "work", "--stage", "implementation", "--worker", "codex-a", "--status", "DONE"]
        unbound, trace = self.run_bridge("cmd_callback", args)
        self.assertEqual(unbound.returncode, 1, unbound.stderr)
        self.assertIn("CALLBACK_DELIVERY_REQUIRED", unbound.stderr)
        delayed, trace = self.run_bridge("cmd_callback", [*args, "--delivery-id", source])
        self.assertEqual(delayed.returncode, 1, delayed.stderr)
        self.assertIn("CALLBACK_DELIVERY_MISMATCH", delayed.stderr)
        self.assertIn("event:LATE_DONE_AFTER_HANDOFF", trace)
        self.assertIsNone(yaml.safe_load((pipeline / "forge-log.yml").read_text())["entries"][0]["response"])
        self.assertFalse(list((self.root / ".dev/forge-tmp/callbacks").glob("*.callback")))

    def test_codex_callback_sample_preserves_last_good_snapshot(self):
        capture = self.root / "footer"
        capture.write_text("capture fixture")
        hygiene = self.root / "hygiene.yml"
        hygiene.write_text("untouched journal fixture")
        args = ["codex-a", "work", "implementation", "3", str(self.root),
                str(capture), "sample", "callback"]
        result, _ = self.run_bridge("_observe_usage", args)
        self.assertEqual(result.returncode, 0, result.stderr)
        ledger = self.root / "usage.yml"
        prior = ledger.read_bytes()
        result, _ = self.run_bridge("_observe_usage", args, TEST_CASE="capture-failed")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(ledger.read_bytes(), prior)
        self.assertEqual(hygiene.read_text(), "untouched journal fixture")

    def test_wait_deduplicates_and_records_stale_boundary_without_capture(self):
        capture = self.root / "footer"
        capture.write_text("capture fixture")
        hygiene = self.root / "hygiene.yml"
        hygiene.write_text("untouched journal fixture")
        callback = self.root / "result"
        callback.write_text("usage_generation: 9\n")
        args = [str(self.root), "work", "implementation", "codex-a", str(callback), DELIVERY]
        result, trace = self.run_bridge("_usage_wait_boundary", args, FORGE_USAGE_FIXTURE=str(capture))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("capture", trace)
        ledger = self.root / "usage.yml"
        first = ledger.read_bytes()
        result, trace = self.run_bridge("_usage_wait_boundary", args, FORGE_USAGE_FIXTURE=str(capture))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("capture", trace)
        self.assertEqual(ledger.read_bytes(), first)
        callback.write_text("usage_generation: 8\n")
        stale_delivery = "delivery-" + "2" * 32
        result, trace = self.run_bridge(
            "_usage_wait_boundary", [*args[:-1], stale_delivery], FORGE_USAGE_FIXTURE=str(capture),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("capture", trace)
        usage = yaml.safe_load(ledger.read_text())
        self.assertEqual(usage["workers"]["codex-a"]["confidence"], "high")
        self.assertEqual(usage["boundaries"][f"{stale_delivery}/terminal"]["reason"], "stale-generation")
        self.assertEqual(hygiene.read_text(), "untouched journal fixture")

    def test_terminal_state_guard_precedes_handoff(self):
        result, trace, latch = self.continuation(
            mode="enforce", force=True, TEST_CASE="terminal",
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("terminal state blocks all worker sends", result.stderr)
        self.assertNotIn("event:HANDOFF_ADVISED", trace)
        self.assertFalse(latch.exists())


STUBS = r"""
trace() { printf '%s\n' "$*" >> "$TRACE"; }
_forge_sibling_bin() {
    if [ "$TEST_CASE" = missing ]; then
        printf '%s\n' "$TEST_PROJECT/bin/forge"
    else
        printf '%s\n' "$TEST_PACKAGE/bin/forge"
    fi
}
_forge_identity() { _FORGE_ID_ROSTER="claude-opus claude-sonnet codex-a codex-b"; }
require_identity() { trace "identity:$1:$3"; }
_resolve_project_root() { printf '%s\n' "$TEST_PROJECT"; }
_resolve_session() { printf 'demo\n'; }
_toolkit_root() { printf '%s\n' "$TEST_PACKAGE"; }
canonical_pane_name() { printf '%s\n' "$1"; }
pane_index() { printf '3\n'; }
_require_root_cwd() { return 0; }
_orchestrator_admission() { return 0; }
_route_dispatch_decide() {
    if [ "$TEST_CASE" = busy-after-lock ] && [ "$LOCKED" = 1 ]; then
        trace route:locked
        printf '{"reason":"busy:pending"}\n'
        return 3
    fi
    trace "route:$4"
    if [ "$TEST_CASE" = refuse ]; then
        printf '{"reason":"reasoning-tier"}\n'
        return 3
    fi
    if [ "$TEST_CASE" = disagree ]; then
        printf '{"selected":"claude-sonnet","dispatch_stage":"implementation"}\n'
        return 0
    fi
    printf '{"selected":"codex-a","dispatch_stage":"implementation","decision_id":"decision-1","policy_sha256":"digest","default_would_be":"claude-opus","reason":"explicit"}\n'
}
_render_template() { cat "$1"; }
_constraint_carrier_stage() { return 1; }
_constraint_mode() { printf 'observe\n'; }
_constraints_mode() { printf 'observe\n'; }
_initiative_plan_check() { return 0; }
_stage_capability_class() { printf 'workspace\n'; }
forge_lane() { printf 'capability_class=workspace\nlane=codex\nrollout=contain\n'; }
FORGE_FORGE_BIN=forge_lane
_work_start_guard() { return 0; }
_stale_binary_guard() { return 0; }
_snapshot_qa_findings() { return 2; }
_hygiene_mode() { printf 'enforce\n'; }
_hygiene_release_all() { return 0; }
_terminal_state() { if [ "$TEST_CASE" = terminal ]; then printf 'outbox-pending\n'; fi; }
timestamp() { printf '2026-12-19T00:00:01Z\n'; }
_callback_pending_select_exact() { timestamp; }
has_pending_log_for() { return 0; }
_worker_lock() { LOCKED=1; trace "lock:$1"; }
_worker_unlock() { LOCKED=0; trace "unlock:$1"; }
_duplicate_send_guard() { return 0; }
_hygiene_current_gen() { printf '9\n'; }
_usage_file() { printf 'usage.yml\n'; }
_hygiene_file() { printf 'hygiene.yml\n'; }
tmux() { if [ "$1" = display-message ]; then printf '%%3\n'; fi; }
_usage_parse_capture() {
    trace capture
    if [ "$TEST_CASE" = capture-failed ]; then
        printf 'null\tnull\tunknown\tnone\tcapture-failed\tnull\n'
    else
        printf '93\tnull\t7\thigh\tnull\tfixture\n'
    fi
}
_observe_usage() { printf '7 high\n'; }
_context_alert_headroom() { printf '25\n'; }
_emit_event() { trace "event:$1"; }
_handoff_tool() { python3 "$TEST_PACKAGE/lib/forge_handoff.py" "$@"; }
_hygiene_write() { trace "hygiene:$2"; if [ "$2" = next-gen ]; then printf '10\n'; fi; return 0; }
_hygiene_crash_at() { return 0; }
_worker_send_locked() { trace send; }
_record_send() { return 0; }
"""


if __name__ == "__main__":
    unittest.main()
