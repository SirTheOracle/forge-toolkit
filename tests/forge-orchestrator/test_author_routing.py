"""Simulated route coordination for author handoffs and fallbacks."""
import unittest

from test_routing_decide import decide


class AuthorRouting(unittest.TestCase):
    def test_build_author_waits_before_collapsing(self):
        observations = {"codex-b": {"busy": True}}
        waiting = decide("coding-author", observations=observations)
        self.assertEqual((waiting["status"], waiting["reason"]), ("wait", "author-peer-busy"))
        landed = decide("coding-author", observations=observations, history={"author_wait_expired": True})
        self.assertEqual((landed["selected"], landed["dispatch_stage"], landed["reason"]),
                         ("claude-sonnet", "coding", "author-fallback:peer-busy-timeout"))

    def test_serial_in_place_collapse_preserves_decision_reason(self):
        fallback = "author-fallback:in-place-serial-infeasible"
        record = decide("coding-author", history={"author_fallback": fallback})
        self.assertEqual((record["selected"], record["dispatch_stage"], record["reason"]),
                         ("claude-sonnet", "coding", fallback))
        self.assertEqual(record["stage"], "coding-author")
        named = decide("coding-author", mode="explicit",
                       history={"requested_worker": "codex-b", "author_fallback": fallback})
        self.assertEqual((named["status"], named["reason"]), ("refused", fallback))

    def test_handoff_preserves_author_stage(self):
        for source, replacement, stage in (("codex-b", "claude-sonnet", "coding-author"),
                                            ("codex-a", "claude-opus", "fix-code-author")):
            with self.subTest(stage=stage):
                record = decide(stage, mode="handoff", history={"handoff_worker": source, "handoff_from": "D"})
                self.assertEqual((record["selected"], record["dispatch_stage"], record["reason"]),
                                 (replacement, stage, "handoff:D"))