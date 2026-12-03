"""One admission guard call verifies each input once; nothing is kept across calls."""

import importlib.machinery
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

TREE = Path(__file__).resolve().parents[2]
loader = importlib.machinery.SourceFileLoader("host_admission_pass", str(TREE / "bin/forge-orchestrator-host"))
spec = importlib.util.spec_from_loader(loader.name, loader)
host = importlib.util.module_from_spec(spec)
loader.exec_module(host)

CANDIDATE = {"inputs": {"package": {"path": "/store/candidates/abc/package/package.json", "sha256": "a" * 64}}}


class Stop(Exception):
    pass


class AdmissionPass(unittest.TestCase):
    def verifier(self):
        calls = []
        control = SimpleNamespace(verify=lambda package: calls.append(package) or {"environment": {}})
        return calls, mock.patch.multiple(host, module=lambda name, path: control, verify_file=lambda item: None)

    def test_package_is_verified_once_inside_a_pass_and_every_time_outside(self):
        calls, patched = self.verifier()
        with patched:
            host.candidate_package(CANDIDATE)
            host.candidate_package(CANDIDATE)
            self.assertEqual(len(calls), 2)
            with mock.patch.object(host, "_ADMISSION_PASS", {}):
                first = host.candidate_package(CANDIDATE)
                self.assertIs(host.candidate_package(CANDIDATE), first)
                changed = {"inputs": {"package": dict(CANDIDATE["inputs"]["package"], sha256="b" * 64)}}
                host.candidate_package(changed)
            self.assertEqual(len(calls), 4)

    def test_pass_never_outlives_the_guard_call(self):
        seen = []

        def guard(ctx, session, observed_broker=None):
            seen.append(host._ADMISSION_PASS)
            raise host.Refusal("X", "refused")

        with mock.patch.object(host, "_admission_guard", guard):
            for _ in range(2):
                with self.assertRaises(host.Refusal):
                    host.admission_guard(None, "forge-1")
        self.assertEqual(seen, [{}, {}])
        self.assertIsNot(seen[0], seen[1])
        self.assertIsNone(host._ADMISSION_PASS)

    def live(self, admitted):
        record = {"seat": {"provider": "codex"}, "state": "ready", "profile_hash": "h1"}
        rt = SimpleNamespace(at_root=mock.Mock(side_effect=Stop))
        with mock.patch.object(host, "admitted_profile") as admit, self.assertRaises(Stop):
            host.live_binding(None, rt, {"record": record}, admitted=admitted)
        return admit.call_count

    def test_live_binding_repeats_admission_unless_this_snapshot_was_just_admitted(self):
        self.assertEqual(self.live({"sha256": "h1"}), 0)
        self.assertEqual(self.live({"sha256": "other"}), 1)
        self.assertEqual(self.live(None), 1)

    def test_broker_runtime_files_are_verified_exactly_once(self):
        runtime = {"protocol": "p", "interpreter": "/py", "entry": "/pkg/bin/forge-broker", "sha256": "r"}
        reply = {"detail": {"runtime_identity": runtime, "pid": 7, "pid_started": "t"}}
        observed = {"started": "t", "executable": "/py", "argv": ["/py", "/pkg/bin/forge-broker"]}
        rt = SimpleNamespace(ctx=SimpleNamespace(protected=Path("/p")),
                             candidate={"tools": {"broker": "/pkg/bin/forge-broker"}})
        for expected, verifications in (("r", 0), (None, 1)):
            with mock.patch.object(host.broker, "control_call", return_value=reply) as call, \
                    mock.patch.object(host.broker, "verify_runtime_files") as verify, \
                    mock.patch.object(host, "process", return_value=observed):
                host.Runtime.broker_binding(rt, expected)
            self.assertEqual(call.call_args.kwargs["expected_runtime"], expected)
            self.assertEqual(verify.call_count, verifications)
        source = (TREE / "bin/forge-broker").read_text()
        guarded = source[source.index("if expected_runtime is not None:"):][:400]
        self.assertIn("verify_runtime_files(runtime)", guarded)


class ReloadWording(unittest.TestCase):
    def test_a_new_request_is_not_a_reinvocation(self):
        for name in ("skills/forge-orchestrator/SKILL.md", "skills/forge-orchestrator/references/codex.md",
                     "bin/forge-orchestrator-package"):
            text = " ".join((TREE / name).read_text().split())
            self.assertRegex(text, r"same live conversation is not (one|a reinvocation)", name)


if __name__ == "__main__":
    unittest.main()
