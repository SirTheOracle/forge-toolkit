"""Pin existing broker terminal transitions with filesystem-only fixtures."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
import json

import test_handoff
from test_handoff import BROKER, REFUSAL, READ, WRITE
import unittest
from unittest.mock import patch


class DeliveryTransitionCallers(unittest.TestCase):
    setUp = test_handoff.HandoffTests.setUp

    def control(self, action, **kwargs):
        return BROKER["handle_control"](
            self.root, self.root / ".git", self.root / ".git", "root",
            self.protected, dict(action=action, control_token="host", **kwargs), "contain", "host",
        )

    def seed_delivery(self, **changes):
        envelope = self.root / ".dev/forge-broker/envelopes" / f"{self.id}.json"
        self.delivery.update(stage="coding", worker="claude-sonnet",
                             opened_at="2000-01-01T00:00:00Z", **changes)
        for target in (self.deliveries, self.active, envelope):
            WRITE(target, self.delivery)
        return envelope

    def assert_terminal(self, envelope, state):
        record = READ(self.deliveries)
        self.assertEqual(record["state"], state)
        self.assertFalse(self.active.exists())
        self.assertEqual(READ(envelope), record)
        return record

    def callback(self, status, response):
        stamp = "2000-01-01T00:00:01Z"
        target = self.root / ".dev/forge-tmp/callbacks/task-coding.demo.1.callback"
        target.parent.mkdir(parents=True)
        target.write_text(f"slug: task\nstage: coding\nworker: claude-sonnet\n"
                          f"session: demo\nincarnation: 1\ndelivery_id: {self.id}\n"
                          f"status: {status}\nselected_pending_timestamp: {stamp}\n")
        log = self.root / ".dev/proposals/task/forge-log.yml"
        log.write_text(f'entries:\n  - timestamp: "{stamp}"\n    stage: coding\n    response: {response}\n')
        return {"delivery_id": self.id, "callback_path": str(target),
                "callback_sha256": BROKER["sha"](target.read_bytes())}

    def test_abandoned_queue_registration_cancels_open_delivery(self):
        envelope = self.seed_delivery()
        BROKER["abandon_registration"](
            self.root, self.protected, {"action": "register-delivery"},
            {"status": "ok", "detail": {"delivery_id": self.id}}, "reply lost",
        )
        self.assert_terminal(envelope, "cancelled")
        audit = [READ(path) for path in (self.protected / "audit").glob("*.json")]
        self.assertEqual([(item["event"], item["rolled_back"]) for item in audit],
                         [("CONTROL_REPLY_ABANDONED", True)])

    def test_strict_reconcile_done_gate_and_idempotent_replay(self):
        envelope = self.seed_delivery(capability_class="commit")
        request = self.callback("DONE", "FORGE_DONE: coding")
        with self.assertRaises(REFUSAL) as exc:
            self.control("reconcile-delivery", terminal="completed", **request)
        self.assertEqual(exc.exception.code, "LIFECYCLE_DELIVERY_RESULT_NOT_OK")
        self.assertEqual(READ(self.deliveries)["state"], "open")
        WRITE(self.protected / "results/success.json",
              {"delivery_id": self.id, "status": "ok"})
        self.control("reconcile-delivery", terminal="completed", **request)
        original = self.assert_terminal(envelope, "completed")
        WRITE(self.active, self.delivery)
        WRITE(envelope, self.delivery)
        replay = self.control("reconcile-delivery", terminal="completed", **request)
        self.assertIs(replay["replayed"], True)
        self.assertEqual(self.assert_terminal(envelope, "completed"), original)

    def test_reap_preserves_default_expiry_gate_and_audit(self):
        envelope = self.seed_delivery()
        with self.assertRaises(REFUSAL) as exc:
            self.control("reap-delivery", session="demo", pane=3)
        self.assertEqual(exc.exception.code, "DELIVERY_NOT_EXPIRED")
        WRITE(self.deliveries, dict(self.delivery, expires_at="2000-01-01T00:01:00Z"))
        self.control("reap-delivery", session="demo", pane=3)
        self.assert_terminal(envelope, "cancelled")
        audit = [READ(path) for path in (self.protected / "audit").glob("*.json")]
        self.assertEqual([(item["event"], item["forced"], item["expired"]) for item in audit],
                         [("DELIVERY_REAPED", False, True)])

    def test_permissive_terminalize_can_supersede_without_callback(self):
        envelope = self.seed_delivery(capability_class="commit")
        self.control("terminalize-delivery", delivery_id=self.id, terminal="superseded")
        self.assert_terminal(envelope, "superseded")

    def test_incarnation_retirement_keeps_other_epochs(self):
        envelope = self.seed_delivery()
        sibling_id = "delivery-" + "b" * 32
        sibling = dict(self.delivery, delivery_id=sibling_id, pane_index=1, session_incarnation="2")
        sibling_active = self.protected / "active/demo.p1.json"
        WRITE(sibling_active, sibling)
        WRITE(self.protected / "deliveries" / f"{sibling_id}.json", sibling)
        args = argparse.Namespace(session="demo", incarnation="1", dry_run=False, root=str(self.root))
        stream = StringIO()
        with redirect_stdout(stream):
            self.assertEqual(BROKER["end_deliveries"](args, self.protected), 0)
        self.assertEqual(json.loads(stream.getvalue())["deliveries"],
                         [{"delivery_id": self.id, "state": "cancelled"}])
        self.assert_terminal(envelope, "cancelled")
        self.assertEqual(READ(sibling_active), sibling)

    def test_protected_handoff_intent_prevents_new_effects_without_result(self):
        self.seed_delivery(capability_class="commit", prompt_sha256="prompt")
        self.control("write-handoff-intent", **{key: value for key, value in self.intent.items()
                                                if key != "action"})
        request = {key: self.delivery[key] for key in
                   ("delivery_id", "stage", "physical_code_root", "root_identity",
                    "session_incarnation", "capability_class", "prompt_sha256")}
        path = self.root / "operation.json"
        WRITE(path, dict(request, schema=BROKER["SCHEMA"], operation_id="test-operation",
                         operation="commit"))
        process = BROKER["process"]
        state = self.protected
        git = self.root / ".git"
        with patch.dict(process.__globals__, {
            "resolve_root": lambda _: (self.root, git, git, "root"),
            "state_paths": lambda *_: (state, state / "txn", state / "queue", state / "responses"),
        }):
            with self.assertRaises(REFUSAL) as exc:
                process(str(self.root), path, trusted_host=True)
        self.assertEqual(exc.exception.code, "HANDOFF_IN_PROGRESS")
        self.assertFalse((state / "results/test-operation.json").exists())
        self.assertEqual(self.control("handoff-delivery", delivery_id=self.id)["state"], "handed-off")

    def test_startup_sweep_uses_strict_callback_for_expired_delivery(self):
        envelope = self.seed_delivery(expires_at="2000-01-01T00:01:00Z")
        self.callback("ERROR", "FORGE_ERROR: coding")
        BROKER["sweep_terminal_callbacks"](self.root, self.root / ".git", self.root / ".git",
                                           "root", self.protected)
        self.assert_terminal(envelope, "failed")
        audit = [READ(path) for path in (self.protected / "audit").glob("*.json")]
        self.assertEqual([(item["event"], item["caller"]) for item in audit],
                         [("RECONCILED_EXPIRED", "startup")])


if __name__ == "__main__":
    unittest.main()
