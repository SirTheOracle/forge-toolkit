"""First-run CLI and parser regressions. Run with python3 tests/forge-bridge/test_fresh_runtime.py."""
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "bin/forge-bridge"
CAPABILITY = ROOT / "config/reset-capability.yml"
ROSTER = "claude-opus,claude-sonnet"


def run(*args, **kwargs):
    return subprocess.run([str(arg) for arg in args], capture_output=True, text=True, **kwargs)


class FreshParsers(unittest.TestCase):
    def test_statusline_parsers(self):
        src = BRIDGE.read_text()
        functions = ("_worker_health", "_usage_parse_capture", "_reset_proof_probe", "_reset_proof_timeout")
        script = "\n".join(re.search(rf"(?ms)^{name}\(\).*?^}}", src)[0] for name in functions)
        with tempfile.TemporaryDirectory() as d:
            cap = Path(d) / "capture.txt"
            shell = Path(d) / "parsers.sh"
            shell.write_text(script + """
case "$1" in
  health) _worker_health fixture 1 "$2" ;;
  usage) _usage_parse_capture "$FORGE_HEALTH_FIXTURE" claude ;;
  proof) _reset_proof_probe fixture 1 claude baseline 0 '' ;;
esac
""")
            env = dict(os.environ, FORGE_HEALTH_FIXTURE=str(cap), FORGE_RESET_PROOF_FIXTURE=str(cap),
                       FORGE_IDLE_PROMPTS_FILE=str(ROOT / "config/idle-prompts.yml"),
                       FORGE_RESET_CAPABILITY_FILE=str(CAPABILITY), FORGE_WORKER_RESET_PROOF_TIMEOUT_S="1")
            for worker, model in (("claude-opus", "Opus 5.5"), ("claude-sonnet", "Sonnet 5")):
                for usage, footer, pct in (
                    ({"total_input_tokens": 1, "used_percentage": .25}, "1k (1%)", "1"),
                    ({"total_input_tokens": 0, "used_percentage": 0}, "0k (0%)", "0"),
                    ({"total_input_tokens": 0, "used_percentage": None}, "0k (0%)", "0"),
                    ({"total_input_tokens": 350, "used_percentage": None}, "--", "null"),
                    ({"used_percentage": 0}, "--", "null"),
                ):
                    with self.subTest(worker=worker, usage=usage):
                        out = run("bash", ROOT / "config/claude-statusline.sh", input=json.dumps(
                            {"model": {"display_name": model}, "context_window": usage}), check=True)
                        self.assertEqual(out.stdout, f"[{model}] ctx: {footer}\n")
                        cap.write_text(("  [Opus 5.5] ctx: 0k (0%)\n" if pct != "0" else "") +
                                       "  " + out.stdout)
                        sample = run("bash", shell, "usage", env=env, check=True)
                        self.assertEqual(sample.stdout.split("\t")[0], pct)
                        # Historical usage above must never substitute for an unknown current footer.
                        health = run("bash", shell, "health", worker, env=env, check=True)
                        self.assertEqual(health.stdout, "unknown" if pct == "null" else "idle")
                        proof = run("bash", shell, "proof", env=env)
                        self.assertEqual(proof.returncode == 0, pct == "0", proof.stdout)
                        if pct == "0":
                            self.assertIn("kind=pristine-state", proof.stdout)

    def test_preamble(self):
        src = BRIDGE.read_text()
        script = re.search(r"(?ms)^_render_preamble\(\).*?^}", src)[0]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / ".claude").mkdir()
            (root / ".claude/forge-project.yml").write_text("forge: {}\n")
            expected = f"Environment setup (run before any other commands):\n  Working directory: {root}\n"
            call = ["bash", "-c", script + '\n_render_preamble "$1"', "test", str(root)]
            self.assertEqual(run(*call, check=True).stdout, expected +
                             "  Environment: use the project's environment as its README describes.\n")
            (root / ".envrc").touch()
            self.assertEqual(run(*call, check=True).stdout, expected +
                             "  Environment: direnv is already active; run commands directly, never source activation files.\n")


@unittest.skipUnless(shutil.which("tmux"), "tmux required for pane integration")
class FreshRuntime(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="forge-fresh-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        run("git", "init", "-q", self.root, check=True)
        self.home = self.root / "home"
        self.config = self.home / ".config/forge"
        self.config.mkdir(parents=True)
        self.local_cap = self.config / CAPABILITY.name
        shutil.copyfile(CAPABILITY, self.local_cap)
        shutil.copyfile(ROOT / "config/claude-pane-settings.json", self.config / "claude-pane-settings.json")
        repo = self.root / ".claude"
        repo.mkdir()
        (repo / "forge-project.yml").write_text("forge:\n  name: fresh\n")
        prompts = self.root / "prompts"
        prompts.mkdir()
        (prompts / "adhoc.txt").write_text("first-delivery\n")
        (prompts / "review.txt").write_text("<<<INCLUDE _preamble>>>\nSkill: {worker_skill}\n")
        self.fixture = self.root / "screen"
        self.fixture.write_text("  [Opus 5.5] ctx: 0k (0%)\n  gpt-5 · ready\n")
        tools = self.home / "bin"
        tools.mkdir()
        for cli in ("claude", "codex"):
            tool = tools / cli
            tool.write_text(f"#!/bin/bash\nprintf '%s\\n' '{cli} 1.2.3'\n")
            tool.chmod(0o755)
        broker = tools / "forge-broker-stub"
        broker.write_text('''#!/bin/bash
[ "$1" = control ] || exit 2
action="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["action"])')" || exit 2
case "$action" in
  register-delivery) printf '%s\n' '{"delivery_id":"delivery-test","session_incarnation":"test-incarnation"}' ;;
  active-delivery) printf '%s\n' '{"delivery_id":"delivery-test","state":"open","capability_class":"workspace"}' ;;
  delivery-result) printf '%s\n' '{"delivery_id":"delivery-test","status":"ok"}' ;;
  reconcile-delivery) printf '%s\n' '{"delivery_id":"delivery-test","state":"completed"}' ;;
  *) printf '%s\n' '{"status":"ok"}' ;;
esac
''')
        broker.chmod(0o755)
        codex_runtime = self.root / "codex-runtime.json"
        codex_runtime.write_text(json.dumps({"codex": {"binary": str(tools / "codex")}}))
        self.env = {key: val for key, val in os.environ.items() if not key.startswith(("FORGE_", "TMUX"))}
        self.env.update(HOME=str(self.home), PATH=str(tools) + os.pathsep + os.environ["PATH"],
                        FORGE_BROKER_BIN=str(broker), FORGE_WATCH_TRIGGER="0", FORGE_INITIATIVE_MODE="observe", FORGE_CODEX_RUNTIME_CONFIG=str(codex_runtime), FORGE_RESET_CAPABILITY_FILE=str(self.local_cap),
                        FORGE_HEALTH_FIXTURE=str(self.fixture), FORGE_RESET_BASELINE_FIXTURE=str(self.fixture),
                        FORGE_RESET_PROOF_FIXTURE=str(self.fixture), FORGE_PROMPTS_DIR=str(prompts),
                        FORGE_DIGESTS_DIR=str(ROOT / "digests"), FORGE_CLAUDE_SKILLS_DIR=str(ROOT / "skills"),
                        FORGE_IDLE_PROMPTS_FILE=str(ROOT / "config/idle-prompts.yml"),
                        FORGE_WORKER_RESET_PROOF_TIMEOUT_S="1", FORGE_WORKER_LOCK_WAIT_S="1",
                        FORGE_SEND_COMMIT_WAIT_S="0.05")
        self.tmux_bin = shutil.which("tmux")
        self.socket = self.root / "tmux"
        self.addCleanup(self.tmux, "kill-server", check=False)
        self.tmux("new-session", "-d", "-s", "fresh", "-c", str(self.root), "-x", "120", "-y", "55", "/bin/bash --noprofile --norc")
        for _ in range(4):
            self.tmux("split-window", "-d", "-t", "fresh:0", "-c", str(self.root), "/bin/bash --noprofile --norc")
            self.tmux("select-layout", "-t", "fresh:0", "tiled")
        self.tmux("set-environment", "-t", "fresh", "FORGE_LAYOUT", "2")
        self.tmux("set-environment", "-t", "fresh", "FORGE_WORKERS", ROSTER)
        for idx, worker in enumerate(("claude", "claude-opus", "claude-sonnet", "codex-a", "codex-b")):
            self.tmux("set-option", "-p", "-t", f"fresh:0.{idx}", "@forge-worker", worker)
        for idx in (3, 4):
            self.tmux("set-option", "-p", "-t", f"fresh:0.{idx}", "@forge-absent", "1")
        self.env.update(TMUX=self.tmux("display-message", "-p", "-t", "fresh:0.0", "#{socket_path},#{pid},0").strip(),
                        TMUX_PANE=self.tmux("display-message", "-p", "-t", "fresh:0.0", "#{pane_id}").strip())
        self.inc = self.tmux("display-message", "-p", "-t", "fresh", "#{session_created}").strip()
        self.journal = self.root / ".dev" / f"forge-hygiene.fresh.{self.inc}.yml"
        self.events = self.root / ".dev/forge-tmp/orchestrator-events.log"

    def tmux(self, *args, **kwargs):
        return run(self.tmux_bin, "-S", self.socket, "-f", "/dev/null", *args, env=self.env,
                   **{"check": True, **kwargs}).stdout

    def bridge(self, *args, **overrides):
        return run(BRIDGE, *args, cwd=self.root, env={**self.env, **overrides}, timeout=20)

    def seed_terminal(self, state="terminal-cleanup"):
        self.journal.parent.mkdir(exist_ok=True)
        report = self.root / ".dev/qa/smoke/verification-report.yaml"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("verdict: CLEAR\nsummary: smoke\n")
        import hashlib
        original = yaml.safe_load(self.journal.read_text()) if self.journal.exists() else {}
        original.update(session="fresh", incarnation=self.inc, terminal={
            "slug": "smoke", "state": state, "verify_callback_id": "verify-1",
            "verify_pending_ts": "2026-01-01T00:00:00Z", "report_sha256": hashlib.sha256(report.read_bytes()).hexdigest()})
        self.journal.write_text(yaml.safe_dump(original))
        (self.root / ".dev/forge-context.fresh.yml").write_text("active_pipeline: smoke\nnext_stage: terminal-cleanup\n")

    def test_roster_admission_and_health(self):
        before = self.tmux("capture-pane", "-p", "-t", "fresh:0.3")
        for args in (("send", "--force", "codex-a", "test no send"),
                     ("dispatch", "--slug", "smoke", "--stage", "adhoc", "--worker", "codex-a"),
                     ("dispatch", "--slug", "smoke", "--stage", "review", "--worker", "codex-a", "--dry-run")):
            cp = self.bridge(*args)
            self.assertNotEqual(cp.returncode, 0)
            self.assertIn("REFUSED worker-absent codex-a", cp.stderr)
        self.assertFalse(self.journal.exists())
        self.assertFalse(self.events.exists())
        self.assertEqual(self.tmux("capture-pane", "-p", "-t", "fresh:0.3"), before)
        cp = self.bridge("dispatch", "--slug", "smoke", "--stage", "review", "--worker", "claude-opus", "--dry-run")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("proposal-reviewer", cp.stdout)
        self.assertIn("Environment: use the project's environment as its README describes.", cp.stdout)
        (self.root / ".envrc").touch()
        cp = self.bridge("dispatch", "--slug", "smoke", "--stage", "review", "--worker", "claude-opus", "--dry-run")
        self.assertIn("  Environment: direnv is already active; run commands directly, never source activation files.", cp.stdout)
        self.tmux("set-environment", "-u", "-t", "fresh", "FORGE_WORKERS")
        args = ("dispatch", "--slug", "smoke", "--stage", "review")
        cp = self.bridge(*args, "--worker", "claude-opus", "--dry-run")
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("unsupported worker route", cp.stderr)
        (self.root / "prompts/review.txt").write_text("custom review instructions\n")
        for stamp in (None, ROSTER + ",codex-a,codex-b"):
            if stamp:
                self.tmux("set-environment", "-t", "fresh", "FORGE_WORKERS", stamp)
            for flags in ((), ("--dry-run",)):
                cp = self.bridge(*args, "--worker", "claude-opus", *flags)
                self.assertNotEqual(cp.returncode, 0)
                self.assertIn("unsupported worker route", cp.stderr)
            codex = self.bridge(*args, "--worker", "codex-a", "--dry-run")
            self.assertEqual(codex.returncode, 0, codex.stderr)
            self.assertIn("custom review instructions", codex.stdout)
        self.assertFalse((self.root / ".dev/proposals/smoke/forge-log.yml").exists())
        self.tmux("set-environment", "-t", "fresh", "FORGE_WORKERS", ROSTER)
        self.tmux("new-session", "-d", "-s", "mixed", "-c", str(self.home))
        panes = ROOT / "lib/forge_panes.py"
        self.assertEqual(run("python3", panes, "roster", "mixed", env=self.env, check=True).stdout.strip(),
                         "claude-opus,claude-sonnet,codex-a,codex-b")
        for roster in ("", "claude-opus,claude-opus", "unrecognized"):
            self.tmux("set-environment", "-t", "fresh", "FORGE_WORKERS", roster)
            cp = self.bridge("send", "--force", "claude-opus", "test no send")
            self.assertIn("ROSTER_INVALID fresh", cp.stderr)
        for missing in ("nonexistent", "mix"):
            cp = run("python3", panes, "roster", missing, env=self.env)
            self.assertNotEqual(cp.returncode, 0)
            self.assertIn("ROSTER_INVALID", cp.stderr)
        cp = self.bridge("health")
        self.assertIn("ROSTER_INVALID fresh", cp.stderr)
        self.assertIn("SUMMARY total=5", cp.stdout)
        self.assertNotIn("state=absent", cp.stdout)
        self.tmux("set-environment", "-t", "fresh", "FORGE_WORKERS", ROSTER)
        cp = self.bridge("health")
        self.assertIn("OK pane=codex-a idx=3 kind=codex state=absent", cp.stdout)
        self.assertIn("OK pane=codex-b idx=4 kind=codex state=absent", cp.stdout)
        process_fixture = self.root / "processes.json"
        process_fixture.write_text(json.dumps({"panes": {"3": 100, "4": 200}, "procs": [
            {"pid": 100, "ppid": 1, "comm": "/bin/bash"}, {"pid": 101, "ppid": 100, "comm": "/bin/sh"},
            {"pid": 102, "ppid": 101, "comm": "/opt/homebrew/bin/node"},
            {"pid": 200, "ppid": 1, "comm": "/bin/zsh"},
        ]}))
        cp = self.bridge("health", FORGE_PANE_EXE_FIXTURE=str(process_fixture))
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("WRONG_PROCESS pane=codex-a idx=3 expected=absent got=node", cp.stdout)

    def test_proof_first_dispatch_finalize_retry(self):
        proof = self.bridge("reset-prove", "--worker", "claude-opus", "--record")
        self.assertEqual(proof.returncode, 0, proof.stderr)
        self.assertEqual(proof.stdout.strip(), "RESET_PROOF family=claude result=confirmed proof_kind=pristine generation=0")
        self.assertIs(yaml.safe_load(self.local_cap.read_text())["families"]["claude"]["proven"], True)
        self.assertIs(yaml.safe_load(CAPABILITY.read_text())["families"]["claude"]["proven"], False)
        result = self.bridge("dispatch", "--slug", "smoke", "--stage", "adhoc", "--worker", "claude-opus")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        state = yaml.safe_load(self.journal.read_text())
        self.assertGreater(state["workers"]["claude-opus"]["latest_generation"], 0)
        # Close the delivered task before constructing the terminal fixture.
        log = self.root / ".dev/proposals/smoke/forge-log.yml"
        doc = yaml.safe_load(log.read_text())
        doc["entries"][-1]["response"] = "FORGE_DONE: adhoc"
        log.write_text(yaml.safe_dump(doc))
        self.seed_terminal()
        crash = self.bridge("finalize", "--slug", "smoke", FORGE_HYGIENE_TEST="1",
                            FORGE_HYGIENE_CRASH_AT="fin-resets-confirmed")
        self.assertEqual(crash.returncode, 99, crash.stdout + crash.stderr)
        snap = yaml.safe_load(self.journal.read_text())["terminal"]["finalization"]
        self.assertEqual(set(snap["workers"]), {"claude-opus"})
        self.assertEqual(snap["roster"], ROSTER)
        self.assertNotIn("COMPLETE:", self.events.read_text())
        bad_tree = self.root / "agents.json"
        bad_tree.write_text(json.dumps({"panes": {"3": 1, "4": 4}, "procs": [
            {"pid": 1, "ppid": 0, "comm": "bash"}, {"pid": 2, "ppid": 1, "comm": "sh"},
            {"pid": 3, "ppid": 2, "comm": "claude"}, {"pid": 4, "ppid": 0, "comm": "bash"},
        ]}))
        fixture = self.root / "boundary-agents.json"
        known_good = json.loads(bad_tree.read_text())
        known_good["procs"] = [p for p in known_good["procs"] if p["comm"] != "claude"]
        fixture.write_text(json.dumps(known_good))
        shim = self.home / "bin/tmux"
        shim.write_text("""#!/bin/bash
case "${@: -1}" in
    '#{pane_pid}')
        if grep -q 'phase: event-pending' "$PROOF_TEST_JOURNAL"; then
            cp "$PROOF_TEST_BAD_TREE" "$FORGE_PANE_EXE_FIXTURE"
        fi ;;
esac
exec "$PROOF_TEST_REAL_TMUX" "$@"
""")
        shim.chmod(0o755)
        refused = self.bridge("finalize", "--slug", "smoke", FORGE_PANE_EXE_FIXTURE=str(fixture),
                              PROOF_TEST_JOURNAL=str(self.journal), PROOF_TEST_BAD_TREE=str(bad_tree),
                              PROOF_TEST_REAL_TMUX=shutil.which("tmux"))
        shim.unlink()
        self.assertEqual(yaml.safe_load(self.journal.read_text())["terminal"]["finalization"]["phase"], "event-pending")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("WRONG_PROCESS pane=codex-a", refused.stderr)
        self.assertNotIn("COMPLETE:", self.events.read_text())
        retry = self.bridge("finalize", "--slug", "smoke")
        self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
        self.assertEqual(yaml.safe_load(self.journal.read_text())["terminal"]["finalization"]["workers"], snap["workers"])
        done = [line for line in self.events.read_text().splitlines() if line.startswith("COMPLETE: pipeline=smoke ")]
        self.assertEqual(len(done), 1)
        self.assertNotIn("qualifier=", done[0])

    def test_existing_placeholder_session_commands(self):
        # Keep the actual four-seat loops under test. The shim observes keystrokes
        # and delegates the calls to the same isolated tmux server.
        real_tmux = self.tmux_bin
        capture = {idx: self.tmux("capture-pane", "-p", "-t", f"fresh:0.{idx}") for idx in (3, 4)}
        calls = self.home / "tmux-keys"
        shim = self.home / "bin/tmux"
        shim.write_text('''#!/bin/bash
if [ "$1" = send-keys ]; then printf '%s\n' "$*" >> "$FORGE_TEST_TMUX_KEYS"; fi
exec "$FORGE_TEST_REAL_TMUX" "$@"
''')
        shim.chmod(0o755)
        env = dict(FORGE_TEST_REAL_TMUX=real_tmux, FORGE_TEST_TMUX_KEYS=str(calls),
                   FORGE_USAGE_FIXTURE=str(self.fixture))
        dry = self.bridge("reset-idle", "--all", "--dry-run", **env)
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        workers = {"claude-opus", "claude-sonnet", "codex-a", "codex-b"}
        self.assertEqual(set(re.findall(r"(?m)^DRY-RUN (\S+)", dry.stdout)), workers)
        for args in (("status",), ("hygiene-status",), ("usage", "--refresh")):
            with self.subTest(args=args):
                result = self.bridge(*args, **env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(result.stdout.strip())
        usage = self.bridge("usage", "--json", **env)
        self.assertEqual(usage.returncode, 0, usage.stderr)
        self.assertTrue(json.loads(usage.stdout)["workers"])
        self.seed_terminal()
        abandon = self.bridge("hygiene-abandon", "--slug", "smoke", "--reason", "fixture", **env)
        self.assertEqual(abandon.returncode, 0, abandon.stdout + abandon.stderr)
        state = yaml.safe_load(self.journal.read_text())
        self.assertEqual(state["terminal"]["state"], "cleanup-abandoned")
        self.assertEqual(set(state["workers"]), workers)
        for worker in workers:
            lockfile = self.root / ".dev/forge-tmp/hygiene-locks" / f"fresh.{self.inc}.{worker}.lock"
            self.assertTrue(lockfile.is_file())
            with lockfile.open("r+") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertFalse(calls.exists(), calls.read_text() if calls.exists() else "")
        for idx, previous in capture.items():
            self.assertEqual(self.tmux("capture-pane", "-p", "-t", f"fresh:0.{idx}"), previous)

    def test_proof_refusals_and_parallel_records(self):
        self.assertNotEqual(self.bridge("reset-prove", "--worker", "codex-a").returncode, 0)
        self.assertNotEqual(run(BRIDGE, "reset-prove", "--worker", "claude-opus", env={k: v for k, v in self.env.items() if not k.startswith("TMUX")}, cwd=self.home).returncode, 0)
        bundle = self.config / "claude-pane-settings.json"
        original = bundle.read_bytes()
        bundle.unlink()
        cp = self.bridge("reset-prove", "--worker", "claude-opus")
        self.assertIn("install the Forge pane settings", cp.stderr)
        bundle.write_bytes(original)
        for state in ("awaiting-verify-decision", "verified-incomplete", "terminal-cleanup", "outbox-pending"):
            self.seed_terminal(state)
            cp = self.bridge("reset-prove", "--worker", "claude-opus")
            self.assertIn("terminal state blocks proof", cp.stderr)
        self.journal.unlink()
        directory = self.root / ".dev/forge-tmp/hygiene-locks"
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / f"fresh.{self.inc}.claude-opus.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            cp = self.bridge("reset-prove", "--worker", "claude-opus")
            self.assertIn("busy worker=claude-opus", cp.stderr)
        unknown = self.root / "unknown"
        unknown.write_text("  [Opus 5.5] ctx: --\n")
        for seam in ("FORGE_HEALTH_FIXTURE", "FORGE_RESET_PROOF_FIXTURE"):
            fail = self.bridge("reset-prove", "--worker", "claude-opus", "--record", **{seam: str(unknown)})
            self.assertIn("result=failed", fail.stdout)
            self.assertIs(yaml.safe_load(self.local_cap.read_text())["families"]["claude"]["proven"], False)
        self.tmux("set-environment", "-u", "-t", "fresh", "FORGE_WORKERS")
        codex = self.root / "codex-proven"
        codex.write_text("  gpt-5 · ready\ncodex resume abcdef01-0123\n")
        with concurrent.futures.ThreadPoolExecutor() as pool:
            one = pool.submit(self.bridge, "reset-prove", "--worker", "claude-opus", "--record")
            two = pool.submit(self.bridge, "reset-prove", "--worker", "codex-a", "--record", FORGE_RESET_PROOF_FIXTURE=str(codex))
            for proof in [one.result(), two.result()]:
                self.assertEqual(proof.returncode, 0, proof.stdout + proof.stderr)
        after = self.local_cap.read_text()
        for family in ("claude", "codex"):
            self.assertIs(yaml.safe_load(after)["families"][family]["proven"], True)
            self.assertIn(f"reset-prove {family}:", after)
        cp = self.bridge("reset-prove", "--worker", "claude-opus", "--record")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.local_cap.read_text(), after)


if __name__ == "__main__":
    unittest.main()
