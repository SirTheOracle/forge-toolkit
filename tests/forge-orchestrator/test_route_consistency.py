"""Simulated CLI/decide/protected broker parity."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_routing_decide import ASSETS, ROSTERS, RUNTIME, TREE, assets, decide, module

broker = module("bin/forge-broker")
REFUSALS = {
    "reasoning-tier": "ROUTE_TIER_DENIED", "worker-skill-unsupported": "PROVIDER_UNSUPPORTED",
    "provider-order": "PROVIDER_ORDER_DENIED", "reviewed-host-required": "LANE_REQUIRED",
    "latest-qa-worker": "LATEST_QA_WORKER", "worker-absent": "WORKER_ABSENT",
}


class RouteConsistency(unittest.TestCase):
    def test_lane_parity(self):
        for stage in RUNTIME["stage_capabilities"]:
            for rollout in RUNTIME["rollouts"]:
                for worker in assets.WORKERS:
                    with self.subTest(stage=stage, rollout=rollout, worker=worker):
                        expected = assets.capability_lane(stage, worker, rollout)
                        self.assertEqual(broker.derive_lane(stage, worker, rollout),
                                         (expected["capability_class"], expected["lane"]))
                        out = subprocess.run([TREE / "bin/forge", "codex-lane", "--root", TREE,
                                              "--stage", stage, "--worker", worker],
                                             capture_output=True, text=True, check=True,
                                             env={**os.environ, "FORGE_CODEX_ROLLOUT": rollout})
                        self.assertEqual(dict(line.split("=", 1) for line in out.stdout.splitlines()), expected)

    def test_registration_parity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            proposal = root / ".dev/proposals/sample"
            proposal.mkdir(parents=True)
            log = proposal / "forge-log.yml"
            prompt = root / ".dev/forge-tmp/prompt.txt"
            prompt.parent.mkdir(parents=True)
            prompt.write_text("fixture")
            def qa_log(worker, response="FORGE_DONE: qa"):
                data = {"entries": [{"stage": "qa", "to": worker, "timestamp": "2026-09-23T10:00:00Z",
                                     "response": response}]}
                log.write_text(json.dumps(data))
            qa_log("claude-sonnet")
            def tmux_field(target, fmt):
                return {"#{@forge-provider}": "", "#{session_created}": "1", "#{pane_current_path}": str(root)}[fmt]
            def git(_root, _protected, command, *_):
                return SimpleNamespace(stdout=("refs/heads/main" if command == "symbolic-ref" else "a" * 40))
            with (patch.object(broker, "tmux_field", side_effect=tmux_field),
                  patch.object(broker, "inspect_live_codex", return_value={"session_incarnation": "1", "contained_ready": True}),
                  patch.object(broker, "git", side_effect=git), patch.object(broker, "atomic_json")):
                for stage in ASSETS["stages"]:
                    if stage == "proposal":
                        continue
                    for rollout in RUNTIME["rollouts"]:
                        for label in ("full", "claude-only"):
                            roster = ROSTERS[label]
                            with patch.object(broker, "broker_routing_roster", return_value=roster):
                                for index, worker in enumerate(assets.WORKERS, 1):
                                    with self.subTest(stage=stage, rollout=rollout, roster=label, worker=worker):
                                        request = dict(slug="sample", stage=stage, worker=worker, session="fixture",
                                                       pane=str(index), prompt_file=str(prompt),
                                                       prompt_sha256=broker.sha(prompt.read_bytes()),
                                                       decision_id="test-decision", policy_sha256="test-hash")
                                        expected = decide(stage, rollout=rollout, roster=roster, mode="explicit",
                                                          history={"requested_worker": worker, "latest_qa": "claude-sonnet"})
                                        if expected["status"] == "selected":
                                            value = broker.register_delivery(root, root, root, "x", root / "protected", request, rollout)
                                            self.assertEqual(value["decision_id"], "test-decision")
                                            self.assertEqual(value["policy_sha256"], "test-hash")
                                        else:
                                            with self.assertRaises(broker.Refusal) as refused:
                                                broker.register_delivery(root, root, root, "x", root / "protected", request, rollout)
                                            self.assertEqual(refused.exception.code, REFUSALS[expected["reason"]])
                with patch.object(broker, "broker_routing_roster", return_value=ROSTERS["full"]):
                    qa_log("claude-opus")
                    with self.assertRaises(broker.Refusal) as independent:
                        broker.broker_routing_admission(root, "fixture", "verify", "claude-opus", "sample", "contain", False)
                    self.assertEqual(independent.exception.code, "LATEST_QA_WORKER")
                    qa_log("claude-opus", None)
                    with self.assertRaises(broker.Refusal) as pending:
                        broker.broker_routing_admission(root, "fixture", "verify", "claude-opus", "sample", "contain", False)
                    self.assertEqual(pending.exception.code, "QA_HISTORY_INVALID")
                    self.assertIn("pending", pending.exception.detail)
                    broker.broker_routing_admission(root, "fixture", "review", "claude-opus", "sample", "contain", True)
