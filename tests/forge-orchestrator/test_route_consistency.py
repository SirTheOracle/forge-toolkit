"""Simulated CLI/decide/protected broker parity."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_routing_decide import ASSETS, ROSTERS, RUNTIME, TREE, assets, decide, module, routing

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


class SourceAdmission(unittest.TestCase):
    """D1/T2: the broker derives source contracts and lanes independently of the bridge."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / ".dev/proposals/sample").mkdir(parents=True)
        self.prompt = self.root / ".dev/forge-tmp/prompt.txt"
        self.prompt.parent.mkdir(parents=True)
        self.prompt.write_text("fixture")

    def request(self, broker_module, stage, worker, requested):
        return dict(slug="sample", stage=stage, worker=worker, requested_worker=requested, session="fixture",
                    pane=str(assets.WORKERS.index(worker) + 1), prompt_file=str(self.prompt),
                    prompt_sha256=broker_module.sha(self.prompt.read_bytes()))

    def register(self, broker_module, stage, worker, requested, roster, rollout="contain"):
        def tmux_field(target, fmt):
            return {"#{@forge-provider}": "", "#{session_created}": "1", "#{pane_current_path}": str(self.root)}[fmt]
        def git(_root, _protected, command, *_):
            return SimpleNamespace(stdout=("refs/heads/main" if command == "symbolic-ref" else "a" * 40))
        with (patch.object(broker_module, "tmux_field", side_effect=tmux_field),
              patch.object(broker_module, "inspect_live_codex", return_value={"session_incarnation": "1", "contained_ready": True}),
              patch.object(broker_module, "git", side_effect=git), patch.object(broker_module, "atomic_json"),
              patch.object(broker_module, "broker_routing_roster", return_value=tuple(roster))):
            return broker_module.register_delivery(self.root, self.root, self.root, "x", self.root / "protected",
                                                   self.request(broker_module, stage, worker, requested), rollout)

    def test_source_auto_and_named_registration_parity(self):
        for stage in ("adhoc", "avatar-lock-ltx23"):
            for rollout in RUNTIME["rollouts"]:
                for label in ("full", "claude-only"):
                    roster = ROSTERS[label]
                    absent = [w for w in assets.WORKERS if w not in roster]
                    for worker in assets.WORKERS:
                        with self.subTest(stage=stage, rollout=rollout, roster=label, worker=worker, mode="auto"):
                            entry = assets.stage_entry(stage)
                            policy, runtime, spec = assets.routing_config(TREE)
                            effective = assets.source_route_inputs(stage, entry, policy, runtime, spec)
                            restricted, _ = routing.structural(stage, policy=effective[0], runtime=effective[1],
                                                               assets=effective[2], rollout=rollout, roster=roster,
                                                               mode="auto", history={})
                            lane = assets.capability_lane(stage, worker, rollout)
                            if worker in absent:
                                expected = "WORKER_ABSENT"
                            elif worker in restricted:
                                expected = REFUSALS[restricted[worker]]
                            elif worker.startswith("codex") and lane["lane"] != "codex":
                                expected = "LANE_REQUIRED"
                            else:
                                expected = None
                            if expected is None:
                                value = self.register(broker, stage, worker, "auto", roster, rollout)
                                self.assertEqual((value["stage"], value["capability_class"], value["requested_worker"]),
                                                 (stage, "workspace", "auto"))
                            else:
                                with self.assertRaises(broker.Refusal) as refused:
                                    self.register(broker, stage, worker, "auto", roster, rollout)
                                self.assertEqual(refused.exception.code, expected)
                        with self.subTest(stage=stage, rollout=rollout, roster=label, worker=worker, mode="named"):
                            # Explicit/assigned: no auto tier; the actual worker's roster and lane only.
                            lane = assets.capability_lane(stage, worker, rollout)
                            if worker in absent:
                                with self.assertRaises(broker.Refusal) as refused:
                                    self.register(broker, stage, worker, worker, roster, rollout)
                                self.assertEqual(refused.exception.code, "WORKER_ABSENT")
                            elif worker.startswith("codex") and lane["lane"] != "codex":
                                with self.assertRaises(broker.Refusal) as refused:
                                    self.register(broker, stage, worker, worker, roster, rollout)
                                self.assertEqual(refused.exception.code, "LANE_REQUIRED")
                            else:
                                value = self.register(broker, stage, worker, worker, roster, rollout)
                                self.assertEqual((value["worker"], value["lane"]), (worker, lane["lane"]))
        # A reserved label never becomes ordinary workspace at the broker either.
        for stage in ("fix-verify", "coding-fix", "made-author"):
            with self.subTest(stage=stage), self.assertRaises(broker.Refusal) as refused:
                self.register(broker, stage, "claude-sonnet", "auto", assets.WORKERS)
            self.assertEqual(refused.exception.code, "CAPABILITY_UNKNOWN")

    def copied_broker(self, policy):
        toolkit = Path(tempfile.mkdtemp(dir=self.root, prefix="toolkit-"))
        for relative in ("bin/forge-broker", "bin/forge-orchestrator-host"):
            (toolkit / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(TREE / relative, toolkit / relative)
        shutil.copytree(TREE / "lib", toolkit / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(TREE / "config", toolkit / "config")
        policy_path = toolkit / "config/forge-routing.json"
        if policy is None:
            policy_path.unlink()
        elif policy != "unchanged":
            policy_path.write_text(policy)
        path = toolkit / "bin/forge-broker"
        loader = importlib.machinery.SourceFileLoader("copied_broker_" + toolkit.name, str(path))
        spec = importlib.util.spec_from_loader("copied_broker_" + toolkit.name, loader)
        result = importlib.util.module_from_spec(spec)
        loader.exec_module(result)
        return result

    def test_pre_routing_package_keeps_runtime_map_lanes(self):
        # T-BROKER-PRE-ROUTING: real registration against a trusted toolkit with only the
        # routing policy absent: open delivery, runtime-map lane, no source classifier.
        old = self.copied_broker(None)
        value = self.register(old, "incorporate", "claude-sonnet", "auto", assets.WORKERS)
        self.assertEqual((value["state"], value["capability_class"], value["lane"]), ("open", "workspace", "claude"))
        self.assertEqual(value["prompt_sha256"], old.sha(self.prompt.read_bytes()))
        adhoc = self.register(old, "adhoc", "claude-sonnet", "claude-sonnet", assets.WORKERS)
        self.assertEqual((adhoc["capability_class"], adhoc["lane"]), ("workspace", "claude"))
        for stage in ("avatar-lock-ltx23", "fix-verify"):
            with self.subTest(stage=stage), self.assertRaises(old.Refusal) as refused:
                self.register(old, stage, "claude-sonnet", "auto", assets.WORKERS)
            self.assertEqual(refused.exception.code, "CAPABILITY_UNKNOWN")
        request = self.request(old, "adhoc", "claude-sonnet", "claude-sonnet")
        request["prompt_sha256"] = "0" * 64
        with self.assertRaises(old.Refusal) as wrong_digest:
            self.register_raw(old, request)
        self.assertEqual(wrong_digest.exception.code, "PROMPT_DIGEST_MISMATCH")
        current = self.copied_broker("unchanged")
        with self.assertRaises(current.Refusal) as tier:
            self.register(current, "incorporate", "claude-sonnet", "auto", assets.WORKERS)
        self.assertEqual(tier.exception.code, "ROUTE_TIER_DENIED")
        malformed = self.copied_broker("{not json")
        for stage in ("adhoc", "avatar-lock-ltx23"):
            with self.subTest(stage=stage), self.assertRaises(malformed.Refusal) as invalid:
                self.register(malformed, stage, "claude-sonnet", "auto", assets.WORKERS)
            self.assertEqual(invalid.exception.code, "INVALID_JSON")

    def register_raw(self, broker_module, request):
        def tmux_field(target, fmt):
            return {"#{@forge-provider}": "", "#{session_created}": "1", "#{pane_current_path}": str(self.root)}[fmt]
        def git(_root, _protected, command, *_):
            return SimpleNamespace(stdout=("refs/heads/main" if command == "symbolic-ref" else "a" * 40))
        with (patch.object(broker_module, "tmux_field", side_effect=tmux_field),
              patch.object(broker_module, "git", side_effect=git), patch.object(broker_module, "atomic_json"),
              patch.object(broker_module, "broker_routing_roster", return_value=assets.WORKERS)):
            return broker_module.register_delivery(self.root, self.root, self.root, "x", self.root / "protected",
                                                   request, "contain")


if __name__ == "__main__":
    unittest.main()
