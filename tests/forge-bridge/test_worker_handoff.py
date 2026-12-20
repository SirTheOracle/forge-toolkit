from contextlib import redirect_stdout
import io
from pathlib import Path
import hashlib
import importlib.util
import tempfile
import unittest
from unittest.mock import patch

import yaml


MODULE = Path(__file__).resolve().parents[2] / "lib/forge_handoff.py"
SPEC = importlib.util.spec_from_file_location("forge_handoff", MODULE)
HANDOFF = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HANDOFF)


class HandoffProgressTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.delivery = "delivery-" + "1" * 32
        self.pipeline = self.root / ".dev/proposals/item"
        self.pipeline.mkdir(parents=True)
        self.row = {"stage": "implementation", "delivery_id": self.delivery,
                    "to": "codex-a", "session": "demo", "incarnation": 11,
                    "response": None, "timestamp": "2026-12-19T00:00:00Z"}
        (self.pipeline / "forge-log.yml").write_text(yaml.safe_dump({"entries": [self.row]}))
        (self.pipeline / "round-a.md").write_text("reviewed")
        mocked = patch.object(HANDOFF, "pipeline_stage", lambda _: True)
        mocked.start()
        self.addCleanup(mocked.stop)

    def progress(self, command, *args):
        return HANDOFF.update_progress(self.root, command, self.delivery, list(args))

    def test_latch_prevents_later_units_and_final_done(self):
        self.progress("units", "round-a", "round-b")
        self.progress("start", "round-a")
        HANDOFF.latch_low(self.root, self.delivery, "10", False)
        self.progress("checkpoint", "round-a", ".dev/proposals/item/round-a.md")
        with self.assertRaisesRegex(HANDOFF.Invalid, "unit may not start"):
            self.progress("start", "round-b")
        self.assertFalse(HANDOFF.done_allowed(self.root, self.delivery))

    def test_final_unit_can_finish_with_unchanged_checkpoint(self):
        self.progress("units", "round-a")
        self.progress("start", "round-a")
        HANDOFF.latch_low(self.root, self.delivery, "10", False)
        self.assertFalse(HANDOFF.done_allowed(self.root, self.delivery))
        self.progress("checkpoint", "round-a", ".dev/proposals/item/round-a.md")
        self.assertTrue(HANDOFF.done_allowed(self.root, self.delivery))
        (self.pipeline / "round-a.md").write_text("altered")
        self.assertFalse(HANDOFF.done_allowed(self.root, self.delivery))

    def test_reject_changed_evidence_or_constraint_version(self):
        digest = hashlib.sha256(b"reviewed").hexdigest()
        path = HANDOFF.packet_path(self.root, "item", self.delivery)
        path.parent.mkdir()
        packet = {
            "schema": "forge-handoff/1", "delivery": self.delivery, "stage": "implementation",
            "from_worker": "codex-a", "notes": "", "open_findings": [], "next_unit": "round-b",
            "constraints": {"ledger": ".dev/proposals/item/constraints.yml", "ledger_hash": "c" * 16},
            "completed_units": [],
            "evidence": [{"path": ".dev/proposals/item/round-a.md", "sha256": digest}],
        }
        path.write_text(yaml.safe_dump(packet))
        self.assertEqual(HANDOFF.validate_packet(self.root, self.delivery, "c" * 16)[0], path)
        with self.assertRaisesRegex(HANDOFF.Invalid, "stale or missing constraints"):
            HANDOFF.validate_packet(self.root, self.delivery, "d" * 16)
        (self.pipeline / "round-a.md").write_text("altered")
        with self.assertRaisesRegex(HANDOFF.Invalid, "handoff evidence changed"):
            HANDOFF.validate_packet(self.root, self.delivery, "c" * 16)

    def test_send_classifies_only_the_exact_blocked_delivery(self):
        callbacks = self.root / ".dev/forge-tmp/callbacks"
        callbacks.mkdir(parents=True)
        callback = callbacks / "item-implementation.demo.11.callback"
        for delivery, classification in ((self.delivery, "blocked"), ("delivery-other", "pending")):
            callback.write_text(yaml.safe_dump({"status": "BLOCKED", "delivery_id": delivery}))
            result = io.StringIO()
            with redirect_stdout(result):
                HANDOFF.find_send(self.root, "demo", "11", "codex-a", "")
            self.assertEqual(result.getvalue().strip().split(), [self.delivery, "item", classification])
        result = io.StringIO()
        with redirect_stdout(result):
            HANDOFF.find_send(self.root, "demo", "12", "codex-a", "")
        self.assertEqual(result.getvalue(), "")

    def test_coverage_missing_and_stale_are_in_denominator(self):
        ledger = self.root / ".dev/forge-usage.demo.yml"
        events = self.root / ".dev/forge-tmp/orchestrator-events.log"
        events.parent.mkdir()
        events.write_text(
            f"CALLBACK: pipeline=item worker=codex-a status=BLOCKED delivery_id={self.delivery} "
            "event_at=2026-12-19T00:01:00Z event_session=demo\n"
            f"USAGE_BOUNDARY: worker=codex-a delivery_id={self.delivery} kind=continuation "
            "generation=10 event_at=2026-12-19T00:02:00Z event_session=demo\n"
        )
        ledger.write_text(yaml.safe_dump({"boundaries": {
            f"{self.delivery}/dispatch": {"confidence": "high"},
            f"{self.delivery}/terminal": {"confidence": "none", "reason": "stale-generation"},
        }}))
        result = HANDOFF.usage_coverage(self.root, ledger, "demo", "")["codex-a"]
        self.assertEqual(result["dispatch"]["fraction"], 1)
        self.assertEqual(result["terminal"]["uncovered"], {"stale-generation": 1})
        self.assertEqual(result["continuation"]["uncovered"], {"missing": 1})


if __name__ == "__main__":
    unittest.main()
