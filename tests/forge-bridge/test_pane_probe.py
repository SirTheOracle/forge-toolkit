#!/usr/bin/env python3
"""headless-start-update-prompts Phase 3: lib/forge_pane_probe.py (step 15) and
`forge cli-drift` (step 20). Process facts only, through the FORGE_PANE_EXE_FIXTURE seam;
the lsof parser is exercised with a patched subprocess."""

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("forge_pane_probe", ROOT / "lib/forge_pane_probe.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)

MANAGED_ARGS = ("/opt/homebrew/bin/codex -C {root} --strict-config --sandbox workspace-write --ask-for-approval never "
                "-c sandbox_workspace_write.network_access=false -c sandbox_workspace_write.writable_roots=[] "
                "-c check_for_update_on_startup=false -m gpt-6.2-sol")


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="forge-probe-")
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))
        self.present = self.base / "Caskroom/codex/0.175.0/codex"
        self.present.parent.mkdir(parents=True)
        self.present.write_text("")
        self.gone = self.base / "Caskroom/codex/0.173.0.upgrading/bin/codex"
        self.fixture = self.base / "exe.json"
        self.env = patch.dict(os.environ, {"FORGE_PANE_EXE_FIXTURE": str(self.fixture)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def write(self, procs, panes=None, error=False):
        self.fixture.write_text(json.dumps({"procs": procs, "panes": panes or {}, "error": error}))


class Probe(Fixture):
    def test_codex_child_of_the_pane_shell_whose_binary_was_replaced_is_stale(self):
        self.write([{"pid": 10, "ppid": 1, "comm": "/bin/zsh"},
                    {"pid": 11, "ppid": 10, "comm": "/opt/homebrew/bin/codex", "exe": str(self.gone)}])
        result = probe.probe(10)
        self.assertEqual((result["state"], result["pid"], result["exe"]), ("stale", "11", str(self.gone)))
        self.assertEqual(probe.verdict(result), "stale " + str(self.gone))

    def test_pane_process_that_is_codex_is_probed_itself(self):
        self.write([{"pid": 20, "ppid": 1, "comm": "/opt/homebrew/bin/codex", "exe": str(self.gone)}])
        self.assertEqual(probe.probe(20)["pid"], "20")

    def test_helper_children_are_ignored_and_one_result_per_pane(self):
        self.write([{"pid": 30, "ppid": 1, "comm": "/bin/zsh"},
                    {"pid": 31, "ppid": 30, "comm": "/opt/homebrew/bin/codex", "exe": str(self.present)},
                    {"pid": 32, "ppid": 31, "comm": "/opt/homebrew/Caskroom/codex/0.173.0/bin/codex-code-mode-host",
                     "exe": str(self.gone)},
                    {"pid": 33, "ppid": 31, "comm": "node"}])
        result = probe.probe(30)
        self.assertEqual((result["state"], result["pid"]), ("ok", "31"))

    def test_two_codex_processes_at_one_depth_are_unknown(self):
        self.write([{"pid": 40, "ppid": 1, "comm": "/bin/zsh"},
                    {"pid": 41, "ppid": 40, "comm": "/opt/homebrew/bin/codex", "exe": str(self.present)},
                    {"pid": 42, "ppid": 40, "comm": "/opt/homebrew/bin/codex", "exe": str(self.present)}])
        self.assertEqual(probe.probe(40)["state"], "unknown")

    def test_no_codex_in_the_tree_is_none(self):
        self.write([{"pid": 50, "ppid": 1, "comm": "/bin/zsh"}, {"pid": 51, "ppid": 50, "comm": "vim"}])
        self.assertEqual(probe.verdict(probe.probe(50)), "none")

    def test_any_probe_error_is_unknown_never_stale(self):
        self.write([], error=True)
        self.assertEqual(probe.verdict(probe.probe(60)), "unknown")
        self.fixture.write_text("{not json")
        self.assertEqual(probe.verdict(probe.probe(60)), "unknown")
        self.write([{"pid": 61, "ppid": 1, "comm": "/opt/homebrew/bin/codex"}])     # no mapped executable
        self.assertEqual(probe.verdict(probe.probe(61)), "unknown")

    def test_unmanaged_is_the_broker_needle_scan_and_information_only(self):
        root = "/work/root"
        self.write([{"pid": 70, "ppid": 1, "comm": "/opt/homebrew/bin/codex", "exe": str(self.present),
                     "args": MANAGED_ARGS.format(root=root)},
                    {"pid": 71, "ppid": 1, "comm": "/opt/homebrew/bin/codex", "exe": str(self.present),
                     "args": "codex"}])
        self.assertEqual(probe.verdict(probe.probe(70, root=root, check_managed=True)), "ok")
        bare = probe.probe(71, root=root, check_managed=True)
        self.assertEqual((bare["state"], bare["managed"], probe.verdict(bare)), ("ok", False, "unmanaged"))
        self.assertIsNone(probe.probe(71, root=root)["managed"], "managed is computed only when asked")

    def test_pending_aliases_equal_the_bridge_pending_check_map(self):
        source = (ROOT / "bin/forge-bridge").read_text()
        start = source.index("has_pending_log_for() {")
        body = source[source.index("ALIAS_TO_CANONICAL = {", start):]
        pairs = dict(re.findall(r"'([a-z-]+)': '([a-z-]+)'", body[:body.index("}")]))
        self.assertEqual(pairs, probe.PENDING_ALIASES)

    def test_needles_equal_the_broker_required_list(self):
        source = (ROOT / "bin/forge-broker").read_text()
        block = re.search(r"required = \[str\(root\), (.*?)\]\n", source, re.S).group(1)
        self.assertEqual(tuple(re.findall(r'"([^"]+)"', block)), probe.NEEDLES)

    def test_fixture_pane_key_stands_in_for_the_live_pane_pid(self):
        self.write([{"pid": 80, "ppid": 1, "comm": "/opt/homebrew/bin/codex", "exe": str(self.gone)}], panes={"3": 80})
        cp = subprocess.run(["python3", str(ROOT / "lib/forge_pane_probe.py"), "pane", "--pid", "99999", "--key", "3",
                             "--verdict"], text=True, capture_output=True, env=dict(os.environ))
        self.assertEqual(cp.stdout.strip(), "stale " + str(self.gone))


class Lsof(unittest.TestCase):
    def test_first_txt_name_row_is_the_mapped_executable(self):
        out = "p59024\nftxt\nn/opt/homebrew/Caskroom/codex/0.173.0.upgrading/bin/codex\nftxt\nn/usr/lib/dyld\n"
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FORGE_PANE_EXE_FIXTURE", None)
            with patch.object(probe.subprocess, "run", lambda argv, **_: SimpleNamespace(returncode=0, stdout=out)):
                self.assertEqual(probe.mapped_executable(59024), "/opt/homebrew/Caskroom/codex/0.173.0.upgrading/bin/codex")

    def test_lsof_failure_is_a_probe_error(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FORGE_PANE_EXE_FIXTURE", None)
            with patch.object(probe.subprocess, "run", lambda argv, **_: SimpleNamespace(returncode=1, stdout="")):
                with self.assertRaises(probe.ProbeError):
                    probe.mapped_executable(1)


class CliDrift(Fixture):
    def test_cli_drift_reports_stale_unmanaged_drift_and_ok_and_writes_nothing(self):
        claude_old = self.base / "claude/versions/2.1.335"
        claude_old.parent.mkdir(parents=True)
        claude_old.write_text("")
        root = self.base / "proj"
        root.mkdir()
        self.write([
            {"pid": 100, "ppid": 1, "comm": "/bin/zsh"},
            {"pid": 101, "ppid": 100, "comm": "/opt/homebrew/bin/codex", "exe": str(self.gone), "args": "x"},
            {"pid": 200, "ppid": 1, "comm": "/bin/zsh"},
            {"pid": 201, "ppid": 200, "comm": "/opt/homebrew/bin/codex", "exe": str(self.present), "args": "codex"},
            {"pid": 300, "ppid": 1, "comm": "/bin/zsh"},
            {"pid": 301, "ppid": 300, "comm": "claude", "exe": str(claude_old)},
            {"pid": 400, "ppid": 1, "comm": "/bin/zsh"},
            {"pid": 401, "ppid": 400, "comm": "/opt/homebrew/bin/codex", "exe": str(self.present),
             "args": MANAGED_ARGS.format(root=root)},
        ])
        shim = self.base / "shim"
        shim.mkdir()
        (shim / "tmux").write_text("#!/bin/bash\n[ \"$1\" = -u ] || exit 1\nprintf 'forge-1\\t3\\t100\\tcodex-a\\t\\nanimate\\t3\\t200\\tcodex-a\\t\\n"
                                   "animate\\t1\\t300\\tclaude-opus\\t\\nDFS\\t4\\t400\\tcodex-b\\t\\nother\\t0\\t500\\t\\t\\n'\n")
        (shim / "codex").write_text("#!/bin/bash\necho 'codex-cli 0.175.0'\n")
        (shim / "claude").write_text("#!/bin/bash\necho '2.1.337 (Claude Code)'\n")
        for name in ("tmux", "codex", "claude"):
            (shim / name).chmod(0o755)
        before = sorted(str(p) for p in self.base.rglob("*"))
        env = dict(os.environ, FORGE_TMUX_BIN=str(shim / "tmux"), FORGE_DRIFT_CODEX_BIN=str(shim / "codex"),
                   FORGE_DRIFT_CLAUDE_BIN=str(shim / "claude"))
        cp = subprocess.run([str(ROOT / "bin/forge"), "cli-drift", "--all", "--json"], text=True,
                            capture_output=True, env=env, timeout=60)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        rows = {(r["session"], r["pane"]): r for r in json.loads(cp.stdout)["rows"]}
        self.assertNotIn(("other", "0"), rows, "an unstamped pane is not a forge pane")
        self.assertEqual(rows[("forge-1", "3")]["status"], "stale")
        self.assertEqual(rows[("forge-1", "3")]["running"], "0.173.0")
        self.assertEqual(rows[("animate", "3")]["status"], "unmanaged")
        self.assertEqual((rows[("animate", "1")]["cli"], rows[("animate", "1")]["status"]), ("claude", "drift"),
                         "a Claude pane whose file exists is drift, never stale")
        self.assertEqual((rows[("DFS", "4")]["status"], rows[("DFS", "4")]["installed"]), ("ok", "0.175.0"))
        self.assertEqual(sorted(str(p) for p in self.base.rglob("*")), before, "cli-drift is read-only")
        text = subprocess.run([str(ROOT / "bin/forge"), "cli-drift", "--all"], text=True, capture_output=True,
                              env=env, timeout=60).stdout
        self.assertIn("forge-1\t3\tcodex-a\tcodex\t0.173.0\t0.175.0\tstale path=" + str(self.gone), text)


if __name__ == "__main__":
    unittest.main()
