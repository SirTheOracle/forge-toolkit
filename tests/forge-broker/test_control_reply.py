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


class LiveCodexPane(unittest.TestCase):
    """A packaged host runs codex as the pane process itself, not under a shell."""

    class Reached(Exception):
        pass

    def inspect(self, pgrep, comm):
        from types import SimpleNamespace
        from unittest.mock import patch
        root = Path(tempfile.mkdtemp()).resolve()
        fields = {"#{session_created}": "1", "#{pane_current_path}": str(root), "#{pane_pid}": "4242"}
        seen = []

        def run(argv, **_):
            return SimpleNamespace(stdout=pgrep if argv[0].endswith("pgrep") else comm, returncode=0)

        def check_output(argv, **_):
            seen.append(argv[argv.index("-p") + 1])
            raise self.Reached()

        with patch.object(broker, "tmux_field", lambda target, field: fields[field]), \
                patch.object(broker.subprocess, "run", run), \
                patch.object(broker.subprocess, "check_output", check_output):
            try:
                broker.inspect_live_codex(root, root / "protected", {"session": "forge-1", "pane": "3"})
            except self.Reached:
                return seen[0]
            except broker.Refusal as exc:
                return exc.code

    def test_pane_process_that_is_codex_is_the_worker(self):
        self.assertEqual(self.inspect("", "/opt/homebrew/Caskroom/codex/0.173.0/bin/codex\n"), "4242")
        self.assertEqual(self.inspect("777\n", "/bin/zsh\n"), "777")
        self.assertEqual(self.inspect("", "/bin/zsh\n"), "CODEX_PROCESS_AMBIGUOUS")
        self.assertEqual(self.inspect("777\n778\n", "/bin/zsh\n"), "CODEX_PROCESS_AMBIGUOUS")


if __name__ == "__main__":
    unittest.main()
