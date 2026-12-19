"""Worker panes run on the operator's own profiles, like legacy forge-start.

Only the orchestrator seat uses the isolated native namespace; the four worker
panes must share the operator's normal Claude/Codex subscription login.
"""

import importlib.machinery
import importlib.util
import os
from pathlib import Path
import pwd
import re
from types import SimpleNamespace
import unittest

TREE = Path(__file__).resolve().parents[2]
loader = importlib.machinery.SourceFileLoader("host_worker_profile", str(TREE / "bin/forge-orchestrator-host"))
spec = importlib.util.spec_from_loader(loader.name, loader)
host = importlib.util.module_from_spec(spec)
loader.exec_module(host)

ISOLATED = {"HOME": "/protected/home", "CLAUDE_CONFIG_DIR": "/protected/auth/claude",
            "CODEX_HOME": "/protected/auth/codex", "PATH": "/pkg/runtime/bin", "LANG": "C", "LC_ALL": "C",
            "GIT_CONFIG_GLOBAL": "/dev/null"}
OPERATOR = ("PATH=/opt/homebrew/bin:/usr/bin:/bin\nLANG=en_US.UTF-8\nSSH_AUTH_SOCK=/tmp/agent\n"
            "TMUX=/stale,1,0\n-REMOVED\nSHLVL=3\n")


def env_of(argv):
    assert argv[:2] == ["/usr/bin/env", "-i"]
    pairs = [a for a in argv[2:] if re.match(r"^[A-Z_][A-Z0-9_]*=", a)]
    return dict(a.split("=", 1) for a in pairs)


class WorkerProfile(unittest.TestCase):
    def runtime(self):
        def tmux(*args, check=True):
            if args[:2] == ("show-environment", "-g"):
                return SimpleNamespace(returncode=0, stdout=OPERATOR)
            return SimpleNamespace(returncode=0, stdout="/sock,1,0\n")
        rt = SimpleNamespace(env=dict(ISOLATED, FORGE_BRIDGE_BIN="/pkg/bin/forge-bridge"),
                             ctx=SimpleNamespace(root=Path("/root")), tmux=tmux)
        rt.operator_env = lambda: host.Runtime.operator_env(rt)
        return rt

    def test_orchestrator_seat_keeps_isolated_namespace(self):
        env = env_of(host.Runtime.child_argv(self.runtime(), "s", ["codex"], pane="%0", role="orchestrator"))
        self.assertEqual(env["HOME"], ISOLATED["HOME"])
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], ISOLATED["CLAUDE_CONFIG_DIR"])
        self.assertEqual(env["CODEX_HOME"], ISOLATED["CODEX_HOME"])
        self.assertNotIn("LC_ALL", env)
        self.assertEqual(env["LANG"], "en_US.UTF-8")

    def test_workers_use_operator_profiles(self):
        env = env_of(host.Runtime.child_argv(self.runtime(), "s", ["claude"], pane="%1", role="worker",
                                             operator_profile=True))
        self.assertEqual(env["HOME"], pwd.getpwuid(os.getuid()).pw_dir)
        self.assertNotIn("CLAUDE_CONFIG_DIR", env)
        self.assertNotIn("CODEX_HOME", env)
        self.assertEqual(env["FORGE_ROLE"], "worker")
        # Operator PATH (keychain via /usr/bin/security), UTF-8 locale, real git config.
        self.assertEqual(env["PATH"], "/opt/homebrew/bin:/usr/bin:/bin")
        self.assertEqual(env["LANG"], "en_US.UTF-8")
        self.assertNotIn("LC_ALL", env)
        self.assertNotIn("GIT_CONFIG_GLOBAL", env)
        self.assertEqual(env["SSH_AUTH_SOCK"], "/tmp/agent")
        self.assertEqual(env["TMUX"], "/sock,1,0")
        self.assertNotIn("SHLVL", env)
        self.assertNotIn("REMOVED", env)
        self.assertEqual(env["FORGE_BRIDGE_BIN"], "/pkg/bin/forge-bridge")

    def test_every_worker_launch_opts_into_operator_profile(self):
        source = (TREE / "bin/forge-orchestrator-host").read_text()
        claude = source[source.index('rt.candidate["tools"]["claude_worker"]'):][:400]
        codex = source[source.index('"codex-launch", "--root"'):][:400]
        # The packaged forge wrapper re-pins the isolated environment; workers run its body.
        self.assertIn('worker_forge(', source[source.index('"codex-launch", "--root"') - 200:][:200])
        self.assertIn("operator_profile=True", claude)
        self.assertIn("operator_profile=True", codex)

    def test_claude_workers_may_run_the_packaged_tools_without_a_prompt(self):
        source = (TREE / "bin/forge-orchestrator-host").read_text()
        self.assertIn('packaged_tools = "Bash(" + str(Path(rt.candidate["tools"]["bridge"]).parent) + "/*)"', source)
        launch = source[source.index('"--permission-mode", "acceptEdits"'):][:200]
        self.assertIn('"--allowedTools", packaged_tools', launch)

    def test_worker_forge_runs_packaged_body(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            forge = Path(tmp) / "forge"
            forge.write_text("#!/bin/sh\n")
            self.assertEqual(host.worker_forge(str(forge)), [str(forge)])
            (Path(tmp) / ".forge-body").write_text("#!/bin/bash\n")
            self.assertEqual(host.worker_forge(str(forge)), ["/bin/bash", str(Path(tmp) / ".forge-body")])


class SessionSize(unittest.TestCase):
    """The host's tmux has no tty; the session must be born at the terminal size."""

    def test_terminal_size_reads_first_terminal_fd(self):
        from unittest import mock
        def fake(fd):
            if fd == 1:
                raise OSError("not a tty")
            return os.terminal_size((203, 61))
        with mock.patch.object(host.os, "get_terminal_size", fake):
            self.assertEqual(host.terminal_size(), (203, 61))
        with mock.patch.object(host.os, "get_terminal_size", side_effect=OSError):
            self.assertIsNone(host.terminal_size())

    def test_new_session_is_created_at_terminal_size(self):
        from unittest import mock
        seen = []
        class Stop(Exception):
            pass
        def tmux(*args, check=True):
            seen.append(args)
            raise Stop()
        rt = SimpleNamespace(at_root=lambda: False, ctx=SimpleNamespace(root=Path("/root")), tmux=tmux,
                             candidate={"tools": {"shell": "/bin/bash"}},
                             child_argv=lambda session, argv: ["/usr/bin/env", "-i", *argv])
        with mock.patch.object(host, "terminal_size", return_value=(203, 61)), self.assertRaises(Stop):
            host.Runtime.new_shell(rt, "forge-1", "codex")
        args = list(seen[0])
        self.assertEqual(args[0], "new-session")
        self.assertEqual(args[args.index("-x") + 1], "203")
        self.assertEqual(args[args.index("-y") + 1], "61")

    def new_session_args(self, size, env):
        from unittest import mock
        import contextlib
        import io
        seen = []
        class Stop(Exception):
            pass
        def tmux(*args, check=True):
            seen.append(args)
            raise Stop()
        rt = SimpleNamespace(at_root=lambda: False, ctx=SimpleNamespace(root=Path("/root")), tmux=tmux,
                             candidate={"tools": {"shell": "/bin/bash"}},
                             child_argv=lambda session, argv: ["/usr/bin/env", "-i", *argv])
        err = io.StringIO()
        clean = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_DETACHED_")}
        with mock.patch.object(host, "terminal_size", return_value=size), \
                mock.patch.dict(host.os.environ, dict(clean, **env), clear=True), \
                contextlib.redirect_stderr(err), self.assertRaises(Stop):
            host.Runtime.new_shell(rt, "forge-1", "codex")
        args = list(seen[0])
        return args[args.index("-x") + 1], args[args.index("-y") + 1], err.getvalue()

    def test_new_session_without_a_tty_uses_the_detached_size(self):
        self.assertEqual(self.new_session_args(None, {}), ("200", "60", ""))
        self.assertEqual(self.new_session_args(None, {"FORGE_DETACHED_COLS": "220", "FORGE_DETACHED_ROWS": "66"}),
                         ("220", "66", ""))

    def test_new_session_with_a_tty_ignores_the_detached_size(self):
        self.assertEqual(self.new_session_args((150, 49), {"FORGE_DETACHED_COLS": "220"}), ("150", "49", ""))

    def test_invalid_detached_override_falls_back_with_one_warning(self):
        cols, rows, err = self.new_session_args(None, {"FORGE_DETACHED_COLS": "9999", "FORGE_DETACHED_ROWS": "-5"})
        self.assertEqual((cols, rows), ("200", "60"))
        self.assertEqual(err.count("FORGE_DETACHED_COLS=9999 is not an integer in 80..500; using 200"), 1)
        self.assertEqual(err.count("FORGE_DETACHED_ROWS=-5 is not an integer in 40..200; using 60"), 1)
        self.assertEqual(len(err.strip().splitlines()), 2)

    def test_layout_rebalance_hooks_go_through_the_shared_forge_command(self):
        from unittest import mock
        calls = []
        def run(argv, **kw):
            calls.append((argv, kw))
            return SimpleNamespace(returncode=0)
        rt = SimpleNamespace(socket="/sock", binary="/pkg/tmux", env={"PATH": "/pkg/bin"},
                             ctx=SimpleNamespace(root=Path("/root")), candidate={"tools": {"forge": "/pkg/bin/forge"}})
        with mock.patch.object(host.subprocess, "run", run):
            host.install_rebalance(rt, "forge-1", "%0")
        argv, kw = calls[0]
        self.assertEqual(argv, ["/pkg/bin/forge", "layout-rebalance", "--install", "--session", "forge-1", "--socket", "/sock"])
        self.assertEqual(kw["env"]["FORGE_TMUX_BIN"], "/pkg/tmux")


class AttachClient(unittest.TestCase):
    def test_attach_client_is_utf8(self):
        rt = SimpleNamespace(binary="/pkg/tmux", socket="/sock", env=dict(ISOLATED))
        argv, env = host.attach_command(rt, "attach-session", "forge-1")
        self.assertEqual(argv, ["/pkg/tmux", "-u", "-S", "/sock", "attach-session", "-t", "=forge-1"])
        self.assertNotIn("LC_ALL", env)
        self.assertEqual(env["LANG"], "en_US.UTF-8")
        self.assertEqual(env["LC_CTYPE"], "en_US.UTF-8")
        self.assertEqual(env["HOME"], ISOLATED["HOME"])

    def test_launch_attach_uses_attach_command(self):
        source = (TREE / "bin/forge-orchestrator-host").read_text()
        self.assertIn("argv, env = attach_command(rt, verb, args.session)", source)
        self.assertIn("os.execve(rt.binary, argv, env)", source)


if __name__ == "__main__":
    unittest.main()
