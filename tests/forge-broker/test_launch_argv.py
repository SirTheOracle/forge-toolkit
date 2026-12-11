#!/usr/bin/env python3
"""headless-start-update-prompts review B4: the Codex launch argv forge emits with the
start-up update check turned off still passes the broker's ordered needle scan
(bin/forge-broker inspect_live_codex), so no LIVE_ARGV_MISMATCH is raised."""

import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
path = ROOT / "bin/forge-broker"
loader = importlib.machinery.SourceFileLoader("forge_broker_launch_argv", str(path))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker = importlib.util.module_from_spec(spec)
loader.exec_module(broker)

FLAG = "check_for_update_on_startup=false"


class LaunchArgvScan(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "root"
        self.root.mkdir()
        self.binary = self.base / "codex"
        self.binary.write_text("#!/bin/sh\n")
        self.binary.chmod(0o755)

    def inspect(self, command):
        fields = {"#{session_created}": "1", "#{pane_current_path}": str(self.root), "#{pane_pid}": "4242"}
        written = {}

        def run(argv, **_):
            return SimpleNamespace(stdout="777\n" if argv[0].endswith("pgrep") else "/bin/zsh\n", returncode=0)

        def check_output(argv, **_):
            return (command if "command=" in argv else "Thu Dec 10 12:00:00 2026") + "\n"

        with patch.object(broker, "tmux_field", lambda target, field: fields[field]), \
                patch.object(broker.subprocess, "run", run), \
                patch.object(broker.subprocess, "check_output", check_output), \
                patch.object(broker, "runtime_policy", lambda: {"codex": {"binary": str(self.binary)}}), \
                patch.object(broker, "atomic_json", lambda target, value: written.update(value)):
            try:
                broker.inspect_live_codex(self.root, self.base / "protected", {"session": "forge-1", "pane": "3"})
            except broker.Refusal as exc:
                return exc.code
        self.assertEqual(written.get("observed_command"), command)
        return "ATTESTED"

    def printed(self):
        """The real `forge codex-launch --print` line, re-pointed at the fixture binary and root."""
        out = subprocess.run([str(ROOT / "bin/forge"), "codex-launch", "--root", str(ROOT), "--print",
                              "--effort", "high"], text=True, capture_output=True, check=True).stdout.strip()
        top = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--show-toplevel"], text=True,
                             capture_output=True, check=True).stdout.strip()
        rest = out.split(" ", 1)[1]
        return str(self.binary) + " " + rest.replace(top, str(self.root), 1)

    def exec_form(self, flag=True):
        """The cmd_codex_launch exec argv as ps prints it (quotes removed by the shell)."""
        return " ".join([str(self.binary), "-C", str(self.root), "--strict-config", "--sandbox", "workspace-write",
                         "--ask-for-approval", "never", "-c", "sandbox_workspace_write.network_access=false",
                         "-c", "sandbox_workspace_write.writable_roots=[]", *(["-c", FLAG] if flag else []),
                         "-m", "gpt-6.2-sol", "-c", "model_reasoning_effort=high", "-c", "service_tier=fast",
                         "-c", 'tui.status_line=["model-with-reasoning","context-remaining","current-dir"]'])

    def test_printed_launch_line_carries_the_flag_and_passes_the_scan(self):
        command = self.printed()
        self.assertIn("-c sandbox_workspace_write.writable_roots=[] -c " + FLAG + " ", command)
        self.assertEqual(self.inspect(command), "ATTESTED")

    def test_exec_argv_with_the_flag_passes_the_scan(self):
        self.assertEqual(self.inspect(self.exec_form()), "ATTESTED")

    def test_exec_block_in_source_carries_the_flag_after_writable_roots(self):
        source = (ROOT / "bin/forge").read_text()
        block = source[source.index('    exec "$bin" -C "$root" --strict-config'):]
        block = block[:block.index("\n}\n")]
        self.assertIn("-c 'sandbox_workspace_write.writable_roots=[]' -c " + FLAG + " \\", block)

    def test_the_scan_is_live_a_missing_needle_still_refuses(self):
        broken = self.exec_form().replace(" -c sandbox_workspace_write.writable_roots=[]", "")
        self.assertEqual(self.inspect(broken), "LIVE_ARGV_MISMATCH")


if __name__ == "__main__":
    unittest.main()
