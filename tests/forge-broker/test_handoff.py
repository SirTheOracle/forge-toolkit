import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest


BROKER = runpy.run_path(str(Path(__file__).resolve().parents[2] / "bin/forge-broker"))
HANDOFF = BROKER["handoff_control"]
REFUSAL = BROKER["Refusal"]
WRITE = BROKER["atomic_json"]
READ = BROKER["load_json"]


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.protected = self.root / "protected"
        self.id = "delivery-" + "a" * 32
        self.active = self.protected / "active/demo.p3.json"
        self.deliveries = self.protected / "deliveries" / f"{self.id}.json"
        self.packet = self.root / ".dev/proposals/task/handoff" / f"{self.id}.yml"
        self.packet.parent.mkdir(parents=True)
        self.packet.write_bytes(b"packet\n")
        self.delivery = {
            "schema": BROKER["DELIVERY_SCHEMA"], "state": "open", "delivery_id": self.id,
            "physical_code_root": str(self.root), "root_identity": "root",
            "slug": "task", "session": "demo", "session_incarnation": "1",
            "pane_index": 3, "expires_at": "2099-12-31T23:00:00Z",
        }
        WRITE(self.active, self.delivery)
        WRITE(self.deliveries, self.delivery)
        self.intent = {
            "action": "write-handoff-intent", "delivery_id": self.id,
            "packet_path": str(self.packet), "packet_sha256": hashlib.sha256(b"packet\n").hexdigest(),
            "session_incarnation": "1", "decision_id": "route-1",
        }
        self.close = {"action": "handoff-delivery", "delivery_id": self.id}

    def request(self, request):
        return HANDOFF(self.root, "root", self.protected, request)

    def refused(self, request, expected):
        with self.assertRaises(REFUSAL) as captured:
            self.request(request)
        self.assertEqual(captured.exception.code, expected)

    def test_intent_binding_and_repeat_repairs_active(self):
        self.refused(self.close, "HANDOFF_INTENT_MISSING")
        self.refused(dict(self.intent, packet_sha256="0" * 64), "HANDOFF_PACKET_CHANGED")
        self.request(self.intent)
        self.refused(dict(self.intent, decision_id="route-other"), "HANDOFF_INTENT_MISMATCH")
        self.packet.write_text("edited")
        self.refused(self.close, "HANDOFF_PACKET_CHANGED")
        self.packet.write_bytes(b"packet\n")
        terminal = self.request(self.close)
        self.assertEqual(terminal["state"], "handed-off")
        self.assertFalse(self.active.exists())
        self.assertEqual(READ(self.deliveries), terminal)
        WRITE(self.active, self.delivery)  # interrupted after terminal write
        self.assertEqual(self.request(self.close), terminal)
        self.assertFalse(self.active.exists())
        newer = dict(self.delivery, delivery_id="delivery-" + "b" * 32)
        WRITE(self.active, newer)
        self.assertEqual(self.request(self.close), terminal)
        self.assertEqual(READ(self.active), newer)

    def test_strict_and_permissive_terminalizers_cannot_assign_handoff(self):
        control = BROKER["handle_control"]
        for action, expected in (
            ("handoff-delivery", "CONTROL_AUTH_DENIED"),
            ("terminalize-delivery", "TERMINAL_STATE_INVALID"),
            ("reconcile-delivery", "TERMINAL_STATE_INVALID"),
        ):
            payload = {"action": action, "delivery_id": self.id}
            if action != "handoff-delivery":
                payload.update(terminal="handed-off", control_token="host-token")
            with self.assertRaises(REFUSAL) as captured:
                control(self.root, self.root / ".git", self.root / ".git",
                        "root", self.protected, payload, "contain", "host-token")
            self.assertEqual(captured.exception.code, expected)
        self.assertEqual(READ(self.deliveries)["state"], "open")

    def test_expired_and_commit_result_refused(self):
        self.request(self.intent)
        WRITE(self.deliveries, dict(self.delivery, expires_at="2000-01-01T00:00:00Z"))
        self.refused(self.close, "DELIVERY_EXPIRED")
        WRITE(self.deliveries, self.delivery)
        WRITE(self.protected / "results/record.json", {"delivery_id": self.id, "status": "ok"})
        self.refused(self.close, "HANDOFF_RESULT_EXISTS")

    def test_fails_closed_when_packet_is_symlink(self):
        target = self.root / "target"
        target.write_bytes(self.packet.read_bytes())
        self.packet.unlink()
        self.packet.symlink_to(target)
        self.refused(self.intent, "HANDOFF_PACKET_INVALID")


if __name__ == "__main__":
    unittest.main()
