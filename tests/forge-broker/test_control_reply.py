#!/usr/bin/env python3
"""A registration whose reply is lost must not leave the pane blocked."""

import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).resolve().parents[2] / "bin/forge-broker"
loader = importlib.machinery.SourceFileLoader("forge_broker_reply", str(path))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker = importlib.util.module_from_spec(spec)
loader.exec_module(broker)


class AbandonedReply(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.protected = self.root / "protected"
        for name in ("deliveries", "active", "audit"):
            (self.protected / name).mkdir(parents=True)
        self.delivery = {"delivery_id": "delivery-abc", "state": "open", "session": "forge-1", "pane_index": 2}
        self.file = self.protected / "deliveries/delivery-abc.json"
        self.file.write_text(json.dumps(self.delivery))
        self.active = self.protected / "active/forge-1.p2.json"
        self.active.write_text(json.dumps(self.delivery))

    def audit(self):
        return [json.loads(p.read_text()) for p in (self.protected / "audit").iterdir()]

    def test_lost_registration_reply_cancels_the_delivery(self):
        broker.abandon_registration(self.root, self.protected, {"action": "register-delivery"},
                                    {"status": "ok", "detail": dict(self.delivery)}, "[Errno 32] Broken pipe")
        self.assertEqual(json.loads(self.file.read_text())["state"], "cancelled")
        self.assertFalse(self.active.exists())
        event = self.audit()[0]
        self.assertEqual((event["event"], event["delivery_id"], event["rolled_back"]),
                         ("CONTROL_REPLY_ABANDONED", "delivery-abc", True))

    def test_other_lost_replies_change_nothing(self):
        for request, reply in (({"action": "reap-delivery"}, {"status": "ok", "detail": dict(self.delivery)}),
                               ({"action": "register-delivery"}, {"status": "error", "code": "X", "detail": "refused"}),
                               (None, {"status": "error", "code": "CONTROL_INVALID", "detail": "bad json"})):
            broker.abandon_registration(self.root, self.protected, request, reply, "gone")
        self.assertEqual(json.loads(self.file.read_text())["state"], "open")
        self.assertTrue(self.active.exists())
        self.assertEqual(len(self.audit()), 3)
        self.assertTrue(all("rolled_back" not in event for event in self.audit()))

    def test_control_wait_covers_a_queue_of_registrations(self):
        self.assertGreaterEqual(broker.CONTROL_TIMEOUT_S, 30)
        source = path.read_text()
        self.assertIn('else CONTROL_TIMEOUT_S)', source)
        self.assertIn("abandon_registration(root, protected, request, reply, str(exc))", source)


if __name__ == "__main__":
    unittest.main()
