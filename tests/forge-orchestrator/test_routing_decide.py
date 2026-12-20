"""Simulated coverage for the pure pipeline decision and frozen legacy oracle."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import unittest

TREE = Path(__file__).resolve().parents[2]


def module(relative):
    path = TREE / relative
    loader = importlib.machinery.SourceFileLoader(relative, str(path))
    spec = importlib.util.spec_from_loader(relative, loader)
    result = importlib.util.module_from_spec(spec)
    loader.exec_module(result)
    return result


routing = module("lib/forge_routing.py")
assets = module("lib/forge_assets.py")
POLICY, RUNTIME, ASSETS = assets.routing_config(TREE)
ROSTERS = {
    "full": assets.WORKERS, "claude-only": ("claude-opus", "claude-sonnet"),
    "codex-a-only": ("codex-a",), "codex-b-only": ("codex-b",),
}
NOW = 1800000000


def decide(stage, **overrides):
    args = dict(policy=POLICY, runtime=RUNTIME, assets=ASSETS, rollout="contain", roster=assets.WORKERS,
                mode="auto", observations={}, history={}, cursor=[], now=NOW)
    return routing.decide(stage, **(args | overrides))


def observation(headroom=90, **fields):
    current = {"incarnation": "1", "pane": "%4", "generation": 2}
    return current | {"reading": current | {"headroom": headroom, "measured_at": NOW, "confidence": "high"} | fields}


class RoutingDecide(unittest.TestCase):
    def test_baseline_oracle(self):
        target = TREE / "tests/fixtures/routing"
        baseline = json.loads((target / "baseline-b82b6ec.json").read_text())
        exceptions = json.loads((target / "intentional-changes.json").read_text())
        self.assertEqual(len(baseline), 23 * 5 * 4)
        for key, expected in baseline.items():
            stage, rollout, label = key.split("/")
            roster = ROSTERS[label]
            with self.subTest(subject=key):
                try:
                    decision = decide(stage, rollout=rollout, roster=roster,
                                      history={"latest_qa": "claude-sonnet", "proposal_provider": "claude"})
                except ValueError:
                    decision = {"status": "error"}
                fallback = [expected["status"], expected.get("selected_worker")]
                change = exceptions["empty-workload"].get(f"{stage}/{label}", fallback)
                self.assertEqual([decision["status"], decision.get("selected")], change)
        self.assertEqual(set(exceptions["new-stages"]), {"coding-author", "qa-fix-author", "fix-code-author"})
        for stage in exceptions["new-stages"]:
            self.assertTrue(decide(stage)["selected"].startswith("codex-"))

    def test_balance_equal_tasks(self):
        for stage, peers in (
            ("incorporate", ("claude-opus", "codex-a")),
            ("coding-author", ("claude-sonnet", "codex-b")),
        ):
            dispatched = []
            for _ in range(20):
                record = decide(stage, observations={w: observation() for w in peers},
                                history={"dispatched": dispatched})
                dispatched.append({"worker": record["selected"], "cost": record["cost"]})
            self.assertEqual([sum(r["worker"] == w for r in dispatched) for w in peers], [10, 10])
        dispatched = []
        for _ in range(20):
            result = decide(
                "coding-author", observations={w: observation() for w in ROSTERS["full"]},
                history={"dispatched": dispatched}, cursor=["coding", "qa", "qa-fix", "qa-retry", "verify"])
            # Replay is over 20 comparable pipeline prefixes: each Codex B assignment is
            # accompanied by its mandatory Sonnet integration and QA attempts.
            self.assertEqual(result["selected"], "codex-b")
            dispatched.extend(({"worker": "codex-b", "cost": result["cost"]},
                               {"worker": "claude-sonnet", "cost": 5}))

    def test_mixed_build_authoring_preserves_independent_qa_at_every_task_factor(self):
        sonnet, codex = "claude-sonnet", "codex-b"
        for stage, cursor in (("coding-author", ["coding", "qa"]), ("qa-fix-author", ["qa-fix", "qa-retry"])):
            for factor in (1, 2, 3):
                for reading, readiness in (({}, 2), (observation(60), 1), (observation(), 0)):
                    with self.subTest(stage=stage, factor=factor, readiness=readiness):
                        history = {"task_factor": factor, "dispatched": [{"worker": codex, "cost": 30}]}
                        observations = {sonnet: observation(), codex: reading}
                        author = decide(stage, cursor=cursor, observations=observations, history=history)
                        self.assertEqual((author["selected"], author["dispatch_stage"]), (codex, stage))
                        self.assertEqual(author["key_form"], "author-reservation-first")
                        self.assertEqual(author["inputs"][codex]["readiness"], readiness)
                        qa = decide(cursor[-1], history={"contributors": [author["selected"]]})
                        self.assertEqual((qa["selected"], qa["waived"]), (sonnet, []))
        fallback = decide("coding-author", cursor=["coding", "qa"], roster=ROSTERS["claude-only"])
        self.assertEqual((fallback["selected"], fallback["dispatch_stage"]), (sonnet, "coding"))

    def test_inputs_change_choice(self):
        opus, codex = "claude-opus", "codex-a"
        peers = {opus: observation(), codex: observation(60)}
        history = {"dispatched": [{"worker": opus, "cost": 10}]}
        small = decide("incorporate", observations=peers, history=history)
        self.assertEqual((small["selected"], small["reason"]), (codex, "rank:load"))
        self.assertEqual(small["inputs"][codex]["readiness"], 1)
        self.assertEqual(small["ranking"][0]["key"], [0, 1, 0])
        large = decide("implementation", observations=peers, history=history | {"task_factor": 2})
        self.assertEqual((large["selected"], large["reason"]), (opus, "rank:readiness"))
        unknown = decide("incorporate", observations={opus: observation(60)})
        self.assertEqual(unknown["selected"], opus)
        self.assertEqual(unknown["inputs"][codex]["readiness"], 2)
        low = decide("incorporate", observations={opus: observation(20), codex: observation(60)})
        self.assertEqual(low["inputs"][opus]["readiness"], 3)
        self.assertEqual(low["selected"], codex)
        self.assertEqual(decide("incorporate", cursor=["verify"])["inputs"][opus]["reserved"], 2)
        self.assertEqual(
            decide("incorporate", history={"dispatched": [{"worker": codex, "cost": 8, "response": "FORGE_SUPERSEDED"}]})["selected"],
            codex,
        )

    def test_readiness_currency(self):
        for field, value, reason in (("measured_at", NOW - 8 * 86400, "age"),
                                     ("incarnation", "old", "incarnation"),
                                     ("pane", "%3", "pane"), ("generation", 1, "generation")):
            with self.subTest(reason=reason):
                record = decide("incorporate", observations={"codex-a": observation(**{field: value})})
                self.assertEqual(record["inputs"]["codex-a"]["readiness"], 2)
                self.assertEqual(record["inputs"]["codex-a"]["readiness_reason"], reason)

    def test_unavailable_separate(self):
        result = decide("incorporate", observations={"claude-opus": {"busy": True},
                                                     "codex-a": {"pending": [["one", "timestamp"]]}})
        self.assertEqual(result["unavailable"], {"claude-opus": "busy:observed", "codex-a": "busy:pending"})
        self.assertFalse(set(result["restricted"]) & set(result["unavailable"]))
        self.assertEqual(result["inputs"]["claude-opus"]["reserved"], 0)
        self.assertEqual(result["inputs"]["codex-a"]["reserved"], 0)

    def test_independence(self):
        for stage in ("qa", "qa-retry", "fix-qa", "fix-qa-retry"):
            worker = "claude-sonnet" if stage.startswith("qa") else "claude-opus"
            author = "codex-b" if stage.startswith("qa") else "codex-a"
            mechanical = decide(stage, history={"contributors": [author]})
            self.assertEqual(mechanical["selected"], worker)
            self.assertEqual(mechanical["waived"], [])
            delta = decide(stage, history={"contributors": [author, worker]})
            self.assertEqual(delta["selected"], worker)
            self.assertEqual(delta["waived"], ["no-independent-qa-peer"])
        for provider, peer in (("claude", "codex-a"), ("codex", "claude-opus")):
            self.assertEqual(decide("review", history={"proposal_provider": provider})["selected"], peer)
        for mode in ("auto", "explicit", "assigned"):
            result = decide("verify", mode=mode, history={"latest_qa": "claude-opus",
                                                         "requested_worker": "claude-opus"})
            self.assertIn("claude-opus", result["restricted"])
            self.assertEqual(result["restricted"]["claude-opus"], "latest-qa-worker")
            self.assertIsNone(result["selected"])
        for mode in ("explicit", "assigned"):
            named = {"requested_worker": "claude-opus", "proposal_provider": "codex"}
            self.assertEqual(decide("review", mode=mode, history=named)["reason"], "provider-order")
            self.assertEqual(decide("review", mode=mode, history=named, roster=ROSTERS["claude-only"])["status"], "selected")

    def test_no_cross_tier(self):
        for mode in ("auto", "explicit", "assigned", "handoff", "blocked-continuation", "local-exception"):
            history = {"requested_worker": "claude-opus", "handoff_from": "D", "handoff_worker": "claude-opus"}
            result = decide("incorporate", mode=mode, history=history)
            self.assertIn(result["selected"], ("claude-opus", "codex-a"))
        with self.assertRaisesRegex(ValueError, "crosses reasoning tier"):
            decide("incorporate", mode="blocked-continuation", history={"requested_worker": "codex-b"})

    def test_prompt_stages_routable(self):
        self.assertNotIn("coding-fix", POLICY["stages"])
        self.assertNotIn("coding-fix", ASSETS["stages"])
        for stage in ASSETS["stages"]:
            with self.subTest(stage=stage):
                self.assertIn(decide(stage, history={"latest_qa": "claude-sonnet"})["status"],
                              ("selected", "wait", "local-prerequisites"))

    def test_preserved_modes(self):
        blocked = decide("incorporate", mode="blocked-continuation", history={"requested_worker": "claude-opus"},
                         observations={"claude-opus": observation(5)})
        self.assertEqual((blocked["selected"], blocked["reason"]), ("claude-opus", "blocked-continuation"))
        self.assertEqual(decide("proposal")["status"], "local-prerequisites")
        self.assertEqual(decide("qa", observations={"codex-b": {"busy": True},
                                                   "claude-sonnet": {"busy": True}})["status"], "local-prerequisites")

    def test_supersede_not_busy(self):
        for superseding in (["D"], ["timestamp"]):
            observations = {"codex-a": {"pending": [["D", "timestamp"]]}}
            history = {"requested_worker": "codex-a"}
            waiting = decide("incorporate", mode="explicit", history=history, observations=observations)
            self.assertEqual(waiting["unavailable"]["codex-a"], "busy:pending")
            admitted = decide("incorporate", mode="explicit", history=history, observations=observations,
                              superseding=superseding)
            self.assertEqual(admitted["status"], "selected")

    def test_quick_author_pin(self):
        history = {"pipeline": "fix-quick", "dispatched": [{"worker": "codex-a", "cost": 100}]}
        pinned = decide("fix-code-author", history=history)
        self.assertEqual((pinned["selected"], pinned["reason"]), ("codex-a", "quick-author-pin"))
        waiting = decide("fix-code-author", history=history, observations={"codex-a": {"busy": True}})
        self.assertEqual((waiting["status"], waiting["reason"]), ("wait", "author-peer-busy"))
        collapsed = decide("fix-code-author", history=history | {"author_wait_expired": True},
                           observations={"codex-a": {"busy": True}})
        self.assertEqual((collapsed["selected"], collapsed["dispatch_stage"], collapsed["reason"]),
                         ("claude-opus", "fix-code", "author-fallback:peer-busy-timeout"))