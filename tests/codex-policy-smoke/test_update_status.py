#!/usr/bin/env python3
"""headless-start-update-prompts Phase 1 (final-plan.md steps 1, 3, 4).

Drives the REAL bin/forge against a copied toolkit whose runtime config names a fake codex
binary, so `codex-doctor` parses canned `codex doctor --json` output and `codex-launch` execs
the fake (which records its argv). Nothing here touches the real Codex, tmux or ~/.codex.
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FAKE_CODEX = """#!/bin/bash
case " $* " in
  *" doctor "*) cat "$FAKE_DOCTOR_JSON" ;;
  *" --version "*) echo "codex-cli 0.175.0" ;;
  *) printf '%s\\n' "$*" >> "$FAKE_EXEC_LOG" ;;
esac
exit 0
"""

FAKE_TMUX = """#!/bin/bash
printf '%s\\n' "$*" >> "$FAKE_TMUX_LOG"
case "$1" in
  list-panes) [ -n "${FAKE_PANES_FILE:-}" ] && cat "$FAKE_PANES_FILE" ;;
esac
exit 0
"""

UPDATES = {
    "newer": {"latest version": "0.176.0", "update action": "brew upgrade --cask codex"},
    "older": {"latest version": "0.174.9", "update action": "brew upgrade --cask codex"},
    "equal": {"latest version": "0.175.0", "update action": "brew upgrade --cask codex"},
    "malformed": {"latest version": "soon", "update action": "brew upgrade --cask codex"},
    "prerelease": {"latest version": "0.176.0-alpha.2", "update action": "brew upgrade --cask codex"},
}


class UpdateStatus(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="forge-upd-")
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))
        self.toolkit = self.base / "toolkit"
        for name in ("bin", "config", "lib"):
            (self.toolkit / name).mkdir(parents=True)
        shutil.copy2(ROOT / "bin/forge", self.toolkit / "bin/forge")
        self.shim = self.base / "shim"
        self.shim.mkdir()
        self.codex = self.shim / "codex"
        self.codex.write_text(FAKE_CODEX)
        self.codex.chmod(0o755)
        (self.shim / "tmux").write_text(FAKE_TMUX)
        (self.shim / "tmux").chmod(0o755)
        runtime = json.loads((ROOT / "config/codex-forge-runtime.json").read_text())
        runtime["codex"]["binary"] = str(self.codex)
        (self.toolkit / "config/codex-forge-runtime.json").write_text(json.dumps(runtime))
        self.root = self.base / "repo"
        self.root.mkdir()
        subprocess.run(["/usr/bin/git", "init", "-q", str(self.root)], check=True)
        self.attention = self.root / ".dev" / "attention"
        self.doctor_json = self.base / "doctor.json"
        self.exec_log = self.base / "exec.log"
        self.panes = self.base / "panes.txt"
        # 4 Codex panes in 3 sessions: two workers, one pane-0 Codex orchestrator (review M3,
        # stamped @forge-provider=codex, @forge-worker=claude), one worker in a third session.
        self.panes.write_text("s1|codex-a|\ns1|codex-b|\ns2|claude|codex\ns2|claude-opus|\ns3|codex-a|\n")
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        env.update(PATH=str(self.shim) + ":" + env.get("PATH", "/usr/bin:/bin"), HOME=str(self.base / "home"),
                   FAKE_DOCTOR_JSON=str(self.doctor_json), FAKE_EXEC_LOG=str(self.exec_log),
                   FAKE_TMUX_LOG=str(self.base / "tmux.log"), FAKE_PANES_FILE=str(self.panes),
                   FORGE_TMUX_BIN=str(self.shim / "tmux"), FORGE_WATCH_TRIGGER="0")
        self.env = env

    def write_doctor(self, updates):
        checks = {
            "sandbox.helpers": {"details": {"approval policy": "Never", "filesystem sandbox": "restricted",
                                            "network sandbox": "restricted"}},
            "config.load": {"details": {"cwd": str(self.root), "config.toml": "present", "mcp servers": "0"}},
            "installation": {"details": {"current executable": str(self.codex)}},
            "auth.credentials": {"details": {"auth storage mode": "file"}},
        }
        if updates in UPDATES:
            checks["updates.status"] = {"id": "updates.status", "status": "ok",
                                        "summary": "update configuration is locally consistent",
                                        "details": dict(UPDATES[updates], **{
                                            "latest version status": "newer version is available"})}
        self.doctor_json.write_text(json.dumps({"codexVersion": "0.175.0", "checks": checks}))

    def forge(self, *args):
        return subprocess.run([str(self.toolkit / "bin/forge"), *args], env=self.env, text=True,
                              capture_output=True, timeout=60)

    def doctor(self, updates):
        self.write_doctor(updates)
        cp = self.forge("codex-doctor", str(self.root))
        return {line.split("=", 1)[0]: line.split("=", 1)[1] for line in cp.stdout.splitlines()
                if "=" in line and not line.startswith("NOTICE")}

    def launch(self, updates, session="s1", pane="3"):
        if updates is not None:
            self.write_doctor(updates)
        args = ["codex-launch", "--root", str(self.root), "--effort", "high"]
        if session:
            args += ["--session", session, "--pane", pane]
        return self.forge(*args)

    def record(self, session="s1"):
        return self.attention / ("spawn-%s-codex-update-available.json" % session)

    # ── step 3: codex-doctor ─────────────────────────────────────────────

    def test_newer_version_is_reported_with_latest_and_action(self):
        d = self.doctor("newer")
        self.assertEqual((d["update_available"], d["update_latest"], d["update_action"]),
                         ("true", "0.176.0", "brew upgrade --cask codex"))

    def test_equal_and_older_are_false(self):
        self.assertEqual(self.doctor("equal")["update_available"], "false")
        self.assertEqual(self.doctor("older")["update_available"], "false")

    def test_missing_malformed_and_prerelease_are_unknown(self):
        for case in ("missing", "malformed", "prerelease"):
            with self.subTest(case=case):
                self.assertEqual(self.doctor(case)["update_available"], "unknown")
        self.assertEqual(self.doctor("missing")["update_latest"], "")

    def test_launch_ready_is_identical_in_every_case(self):
        verdicts = {case: self.doctor(case)["launch_ready"] for case in (*UPDATES, "missing")}
        self.assertEqual(set(verdicts.values()), {"true"}, verdicts)

    # ── steps 1 + 4: codex-launch ───────────────────────────────────────

    def test_exec_argv_carries_the_update_check_off(self):
        cp = self.launch("missing", session=None)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        argv = self.exec_log.read_text()
        self.assertIn("-c sandbox_workspace_write.writable_roots=[] -c check_for_update_on_startup=false -m gpt-6.2-sol", argv)

    def test_true_writes_one_record_with_installed_and_invalidation_count(self):
        cp = self.launch("newer")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        rec = json.loads(self.record().read_text())
        self.assertEqual((rec["schema"], rec["event"], rec["state"], rec["session"]),
                         ("cc-spawn/1", "spawn-state", "codex-update-available", "s1"))
        self.assertEqual((rec["installed"], rec["latest"], rec["action"]),
                         ("0.175.0", "0.176.0", "brew upgrade --cask codex"))
        for needle in ("Codex 0.176.0 is available (installed 0.175.0)", "brew upgrade --cask codex",
                       "Do not update from inside a pane", "4 running Codex pane(s) in 3 session(s)",
                       "PROVIDER_VERSION_CHANGED"):
            self.assertIn(needle, rec["detail"])

    def test_two_concurrent_launches_leave_one_valid_record(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.launch(None))) for _ in range(2)]
        self.write_doctor("newer")
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual([cp.returncode for cp in results], [0, 0])
        files = sorted(p.name for p in self.attention.iterdir())
        self.assertEqual(files, ["spawn-s1-codex-update-available.json"], files)
        json.loads(self.record().read_text())

    def test_false_removes_the_record_for_every_session_at_the_root(self):
        self.attention.mkdir(parents=True)
        for session in ("s1", "s2"):
            self.record(session).write_text("{}")
        other = self.attention / "spawn-s1-needs-repair.json"
        other.write_text("{}")
        cp = self.launch("equal")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertFalse(self.record("s1").exists())
        self.assertFalse(self.record("s2").exists())
        self.assertTrue(other.exists(), "only codex-update-available records are cleared")

    def test_unknown_leaves_the_record(self):
        self.attention.mkdir(parents=True)
        self.record().write_text('{"keep": true}')
        cp = self.launch("malformed")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(self.record().read_text()), {"keep": True})

    def test_no_session_writes_nothing(self):
        cp = self.launch("newer", session=None)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertFalse(self.attention.exists())


if __name__ == "__main__":
    unittest.main()
