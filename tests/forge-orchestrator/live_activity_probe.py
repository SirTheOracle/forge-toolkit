#!/usr/bin/env python3
"""G0 capability probe for orchestrator-live-activity (final-plan.md Step 0, M1-M13).

    live_activity_probe.py dry-run [--claude BIN]
        Builds and checks the sandbox, starts the private tmux server with two plain shells,
        sends one synthetic hook event through the real hook into the scratch root, prints the
        launch command and the scenario list, then tears everything down. Launches no agent.
    live_activity_probe.py run [--claude BIN] [--codex BIN | --no-codex] [--out DIR] [--keep]
        The real probe: one Claude Code session, one `codex exec` run. Writes g0-evidence.json and
        g0-evidence.md (public-safe: timings, counts, key names; no text, no absolute paths).
        Exit 0 done (every scripted prompt accepted and stopped, script completed), 2 stop rule (M2 and
        M3 ingest both measured and both FAIL), 3 inconclusive (startup: a project-trust dialog whose Yes
        row could not be verified selected, any other dialog, or no recognised ready screen; preflight: no first-turn Stop within
        120 s; a prompt not accepted, or accepted but not stopped within its own bound; the agent exited
        early; the wall-clock cap; M2 or M3 ingest NOT-MEASURED; or the analysis failed: nothing
        written to --out, scratch root kept with the raw records, rerun), 1 refused (isolation check),
        130 interrupted by a signal.
        --keep keeps the scratch root (raw records, startup-screen.txt); the server is always killed.
    live_activity_probe.py analyze --raw DIR [--out DIR]
        Re-analyses a raw directory kept with --keep.

Isolation (checked before anything is launched; any failure aborts with exit 1):
- scratch root is a new directory under the system temp directory, outside this checkout;
- a PRIVATE tmux server on a socket inside the scratch root (`tmux -S <scratch>/tmux.sock -f
  /dev/null`, refused if that path exists), exact targets, an in-session kill deadline; cleanup kills
  only a server whose pid it recorded, and runs on SIGINT/SIGTERM/SIGHUP from before allocation;
- the agent and every hook run with a scrubbed environment: no inherited TMUX, TMUX_PANE,
  FORGE_*, CLAUDE_*, ANTHROPIC_* or CODEX_* variable; the hook's TMUX/TMUX_PANE name the probe's
  own pane and FORGE_CC_PANE_META pins its session/root to the scratch root;
- Claude Code loads only the scratch project's settings (`--setting-sources project`) plus the
  probe's own --settings file, runs in `dontAsk` mode with a narrow allow-list, cwd = scratch.
  No statusLine is configured and no user command is copied or run (orchestrator ruling R2); every
  hook command is the interpreter plus files staged inside scratch;
- never `forge register`, never forge-web or forge-watch (FORGE_WATCH_BIN=/usr/bin/true).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HOOK = ROOT / "bin/forge-cc-hook"
STALL = ROOT / "skills/forge-orchestrator/references/stall-detection.md"
CODEX_TRACE = HERE / "evidence/2026-12-03-pane0-turn-probe-codex.json"
DEFAULT_OUT = HERE / "evidence"
SCHEMA = "forge-live-activity-g0/1"
MODEL = "claude-sonnet-5-5"
WALL_CAP_S = 1800
DEADLINE_GRACE_S = 120   # the in-session kill deadline fires at WALL_CAP_S + this, without the supervisor
CODEX_CAP_S = 180
EXIT_DONE, EXIT_REFUSED, EXIT_STOP_RULE, EXIT_INCONCLUSIVE, EXIT_INTERRUPTED = 0, 1, 2, 3, 130
FIRST_PROMPT_S = 60      # every prompt must be recorded within this, else the run aborts (inconclusive)
FIRST_TURN_S = 120       # preflight: the first turn's Stop must arrive within this, else inconclusive
# Test runs shrink pacing with --time-scale; a failure bound (acceptance, Stop, survival, /exit) is never
# scaled below this floor, so on a loaded machine the scenario under test, not a shrunken window, ends the
# run. The floor never exceeds a bound's own value, so at scale 1.0 (the real probe) every bound is unchanged.
SCALED_BOUND_FLOOR_S = 30
STAGED = ("hook_capture.py", "live_activity_work_model.py", "live_activity_async_hook.py")
STATUSES = ("PASS", "FAIL", "NOT-MEASURED", "HUMAN-REQUIRED", "INFO")
WORKER_NOTE = ("INFO: the candidate worker no-op is a prefix of the PostToolUse path, so it cannot fail; "
               "its cost is recorded, it selects nothing")
PROJECT_EVENTS = ("UserPromptSubmit", "Stop", "PreToolUse", "PostToolUse", "SubagentStop",
                  "Notification", "PermissionRequest")
EXTRA_EVENTS = ("SubagentStart",)          # in the --settings file: if rejected, only it is lost
EXTRA_MARKER = "UserPromptSubmit"          # also captured from the --settings file, to prove it loaded
TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PermissionRequest"}
ALLOW = ["Bash(printf:*)", "Bash(./probe-sleep:*)", "Bash(false)", "Read(./probe-input.txt)",
         "Agent", "Task"]
ENV_KEEP = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "TMPDIR")
ADAPTER_FORGE_KEYS = {"FORGE_CC_PANE_META", "FORGE_ROLE", "FORGE_WATCH_TRIGGER", "FORGE_WATCH_BIN"}
SCRUB_PREFIXES = ("TMUX", "FORGE_", "CLAUDE", "ANTHROPIC", "CODEX", "OPENAI")
SHELLS = {"zsh", "bash", "sh", "fish", "dash", "ksh", "tcsh"}
COST_BOUND = ("Claude Code, model %s, about 25 turns in at most %d s wall clock (an in-session deadline "
              "kills the server at %d s even if the supervisor dies): worst case about 2.5 M input tokens "
              "(mostly prompt-cache reads) and 60 k output tokens, about US$9 at Sonnet-class list prices if "
              "nothing is cached; under a subscription it is plan usage. codex exec: one short turn, at most "
              "%d s. Worker replay: about 60 hook runs, under 2 min. Worst-case total duration about 38 min."
              % (MODEL, WALL_CAP_S, WALL_CAP_S + DEADLINE_GRACE_S, CODEX_CAP_S))
RESIDUE = (
    "~/.claude/projects/<scratch-root slug>/<session-id>.jsonl: Claude Code's own transcript of the probe session",
    "~/.claude.json: Claude Code's project entry for the scratch root, including the folder-trust answer",
    "~/.claude/history.jsonl: Claude Code's prompt history lines for the probe prompts",
    "other ~/.claude per-session bookkeeping a normal logged-in session writes (for example shell-snapshots, "
    "todos, session-env, telemetry caches)",
    "~/.codex/sessions/.../rollout-*.jsonl and Codex's own log/state bookkeeping for the one codex exec turn",
)
ISOLATION_CONTRACT = (
    "The probe runs only in a disposable tmux session on a private tmux server whose socket it creates "
    "inside a new scratch root under the system temp directory. It never sends keys to, captures, kills "
    "or restarts any pane, session or server it did not create; it never restarts forge-web or "
    "forge-watch; it never runs `forge register`; it never creates or modifies settings, hooks, config, "
    "credentials or Forge state under ~/.claude, ~/.codex or ~/.config. The agent and the hooks run "
    "with a scrubbed environment whose tmux and Forge variables name only the probe's own pane and "
    "scratch root. The providers' own session residue is listed separately.")

# id, pass criterion, branch on PASS, branch otherwise (NOT-MEASURED selects the fallback too).
OUTCOME_CONTRACT = (
    ("M1", "PreToolUse carries transcript_path, tool_name, tool_input, tool_use_id on every event (>= 3 events)",
     "tool-in-flight label possible (CAP_TOOL_START also needs M3)", "no tool-in-flight label; 'last ran' from PostToolUse"),
    ("M2", "a completed text block is on disk <= 1 s after its own timestamp for >= 95% of >= 5 blocks",
     "BUILD_G5 = true", "BUILD_G5 = false: hook-only mid-turn text plus the 'as of' line"),
    ("M3", "G1+G2 work model median <= 150 ms on pane 0's PreToolUse (ingest); the worker-pane replay cost is INFO "
           "(its no-op is a prefix of PostToolUse, so it cannot fail)",
     "HOOK_INGEST = true; with M1 PASS also REGISTER_PRETOOLUSE and CAP_TOOL_START",
     "ingest FAIL or NOT-MEASURED: HOOK_INGEST, REGISTER_PRETOOLUSE, CAP_TOOL_START false (G5 is the mid-turn path); "
     "ingest on PostToolUse/SubagentStop/Stop"),
    ("M4", "child tool events reach pane 0's hook and carry exactly one key the parent's lack",
     "CHILD_EVENT_KEY = <key>: child events become heartbeats", "CHILD_EVENT_KEY = none: marked events exit as today"),
    ("M5", "SubagentStart and SubagentStop share an id, and SubagentStop follows the main Stop, 3 of 3 runs",
     "CAP_SUBAGENTS = true", "CAP_SUBAGENTS = false: accepted stated limit (Idle while a background agent runs, said on the line)"),
    ("M6", "per launch type, a value at one PostToolUse key path reappears in the later task-notification, every run",
     "CAP_BG_REQUESTED / CAP_BG_AUTO = true with BG_LAUNCH_ID_PATH", "that type off: accepted stated limit"),
    ("M7", "last_assistant_message equals the turn's last text block, every Stop (>= 3)",
     "FINAL_DEDUPE = equality", "FINAL_DEDUPE = equality-or-containment (after redaction)"),
    ("M8", "INFO while the status-line part is NOT-MEASURED (no statusLine in the probe, ruling R2): records idle and "
           "post-Esc stability and the working gap without a status line",
     "none while unmeasured (a later probe with the operator's status line could set CAP_PANE_CHURN and PANE_QUIET_S)",
     "CAP_PANE_CHURN = false, PANE_QUIET_S unset: phase 2 uses the plan's no-churn fallback windows (stated limit)"),
    ("M9", "pane_current_command is a shell name only after the agent exits",
     "CAP_AGENT_EXIT = true", "CAP_AGENT_EXIT = false"),
    ("M10", "per harness tag, 3 of 3 tagged turns end in a Stop",
     "that tag joins WORK_HARNESS_TAGS", "WORK_HARNESS_TAGS keeps task-notification, agent-message"),
    ("M11", "informational: which events a failed and a denied tool produce",
     "recorded", "stale open tools are cleared at Stop"),
    ("M12", "Codex PostToolUse carries transcript_path, and a Codex transcript has agent_message records before a later tool call",
     "CODEX_MID_TEXT = true", "CODEX_MID_TEXT = false"),
    ("M13", "informational: bridge wait, Bash max, stall-table maximum, longest background agent",
     "measured values replace defaults", "900 s, 6 h and 2 h stay, labelled unmeasured"),
)


class Refused(Exception):
    pass


class Deadline(Exception):
    pass


class Interrupted(BaseException):
    pass


class LaunchFailed(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


# Machine-readable abort reasons (report field `reason_code`, raw field `abort_code`).
ABORT_CODES = ("prompt-not-accepted", "prompt-not-stopped", "agent-exited", "exit-not-taken", "wall-cap",
               "dialog-open")
# Launch-phase reasons raised while answering the project-trust dialog (LaunchFailed codes, p1r8).
TRUST_CODES = ("trust-dialog-unrecognised", "trust-dialog-outside-scratch", "trust-selection-unverified",
               "trust-dialog-not-dismissed", "agent-exited", "wall-cap")
READY_CODE = "ready-screen-unrecognised"      # LaunchFailed: no positively recognised ready screen (p1r9)
TRUST_RE = re.compile(r"trust (the files in )?this folder", re.I)
TRUST_YES = ("Yes, I trust this folder", "Yes, proceed")
TRUST_NO = ("No, exit",)
TRUST_ROW = re.compile(r"^\s*(?P<mark>[❯›])?\s*(?:\d+\.\s*)?(?P<label>%s)\s*$"
                       % "|".join(re.escape(x) for x in TRUST_YES + TRUST_NO))
MARKED_ROW = re.compile(r"^\s*[❯›]\s*\S")
# The trust dialog's first line: the block it heads ends at its last option row (p1r9). Anything above it,
# such as the shell's echo of the launch line, is scrollback and is never read as part of the dialog.
TRUST_HEAD = re.compile(r"Quick safety check|Do you trust the files in this folder|"
                        r"Is this a project you created or one you trust", re.I)
SHOWN_PATH = re.compile(r"(?<![\w.~])(~?/[^\s'\"()]+)")
TRUST_STEP_S = 30        # each trust-dialog step (recognise, move, dismiss) must verify within this, else abort
# A selection dialog (login, settings error, approval, update...): never type a prompt or an Enter into one.
DIALOG_RE = re.compile(r"Enter to (confirm|select|continue)|Press Enter to continue|Select login method|"
                       r"Do you want to (proceed|continue)\?|^\s*[❯›]\s*1\.\s", re.I | re.M)
# The agent's ready screen, recognised positively before the first prompt is typed (p1r9): an input-prompt
# row (`>` or `❯` at the start of a line, optionally inside the input box's border) and no dialog marker.
READY_RE = re.compile(r"^\s*[│|]?\s*[>❯](\s|$)", re.M)


class ScriptAborted(Exception):
    """A scripted prompt was not accepted or not stopped, or the agent exited before the script finished."""

    def __init__(self, code, message):
        assert code in ABORT_CODES, code
        super().__init__(message)
        self.code = code


def iso(ts=None):
    value = dt.datetime.fromtimestamp(ts if ts is not None else time.time(), dt.timezone.utc)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def inside(path, root):
    return Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(root)))


def scrubbed_env():
    env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
    env["TERM"] = "xterm-256color"
    env.setdefault("LANG", "en_US.UTF-8")
    return env


# --------------------------------------------------------------------------- sandbox
def build_sandbox(claude, codex, guard=None):
    tmpbase = Path(tempfile.gettempdir()).resolve()
    scratch = Path(tempfile.mkdtemp(prefix="forge-g0-", dir=tmpbase)).resolve()
    if guard is not None:
        guard.sb = {"scratch": scratch}    # owned from this instant, before anything else is made
    label = "forge-g0-" + secrets.token_hex(5)
    sb = {"scratch": scratch, "root": scratch / "root", "raw": scratch / "raw", "label": label,
          "session": label, "token": secrets.token_hex(3).upper(), "claude": claude, "codex": codex,
          "session_id": str(uuid.uuid4())}
    if guard is not None:
        guard.sb = sb
    sb["hooks"] = sb["raw"] / "hooks"
    sb["async"] = sb["raw"] / "async"
    sb["work"] = sb["raw"] / "work"
    sb["hooks_extra"] = sb["raw"] / "hooks-extra"
    sb["bin"] = scratch / "bin"
    sb["socket"] = scratch / "tmux.sock"
    sb["codex_root"] = scratch / "codex-root"
    sb["replay_root"] = scratch / "replay-root"
    for key in ("hooks", "hooks_extra", "async", "work", "bin"):
        sb[key].mkdir(parents=True)
    for name in STAGED:      # hook commands run only files inside scratch (ruling R2)
        shutil.copyfile(HERE / "fixtures" / name, sb["bin"] / name)
    for key in ("root", "codex_root", "replay_root"):
        (sb[key] / ".dev").mkdir(parents=True)
    (sb["root"] / ".claude").mkdir()
    (sb["root"] / "probe-input.txt").write_text("G0 probe input file. Nothing else is in it.\n")
    sleeper = sb["root"] / "probe-sleep"
    sleeper.write_text("#!%s\nimport sys, time\nprint('PROBE-SLEEP-START', time.time_ns(), flush=True)\n"
                       "time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 0)\n"
                       "print('PROBE-SLEEP-END', time.time_ns(), flush=True)\n" % sys.executable)
    sleeper.chmod(0o755)
    return sb


def display_settings():
    """Only `tui`, and only when it is a plain word; never statusLine or any command (ruling R2)."""
    try:
        value = json.loads((Path.home() / ".claude/settings.json").read_text()).get("tui")
    except (OSError, ValueError, AttributeError):
        return {}
    return {"tui": value} if isinstance(value, str) and re.fullmatch(r"[a-z-]{1,24}", value) else {}


def capture_command(sb, cfg):
    return shlex.join([sys.executable, str(sb["bin"] / "hook_capture.py"), str(cfg)])


def hook_entry(command, event, **extra):
    entry = {"hooks": [dict({"type": "command", "command": command, "timeout": 10}, **extra)]}
    if event in TOOL_EVENTS:
        entry["matcher"] = "*"
    return entry


def write_settings(sb, display):
    command = capture_command(sb, sb["capture_cfg"])
    project = {"permissions": {"allow": ALLOW, "defaultMode": "dontAsk"},
               "hooks": {e: [hook_entry(command, e)] for e in PROJECT_EVENTS}}
    project.update(display)
    extra = {"hooks": {e: [hook_entry(command, e)] for e in EXTRA_EVENTS}}
    extra["hooks"][EXTRA_MARKER] = [hook_entry(capture_command(sb, sb["capture_extra_cfg"]), EXTRA_MARKER)]
    extra["hooks"]["PreToolUse"] = [{"matcher": "Bash", "hooks": [{
        "type": "command", "timeout": 5, "async": True,
        "command": shlex.join([sys.executable, str(sb["bin"] / "live_activity_async_hook.py"), str(sb["async"])])}]}]
    sb["settings"] = sb["root"] / ".claude/settings.json"
    sb["extra_settings"] = sb["scratch"] / "probe-settings.json"
    sb["settings"].write_text(json.dumps(project, indent=2))
    sb["extra_settings"].write_text(json.dumps(extra, indent=2))
    return [project, extra]


def adapter_env(base, meta, tmux_value, pane_id):
    return dict(base, FORGE_CC_PANE_META=meta, FORGE_ROLE="orchestrator", FORGE_WATCH_TRIGGER="0",
                FORGE_WATCH_BIN="/usr/bin/true", TMUX=tmux_value, TMUX_PANE=pane_id)


def write_capture_config(sb, env, provider="claude", name="capture.json", root=None, evidence=None):
    cfg = sb["scratch"] / name
    cfg.write_text(json.dumps({
        "python": sys.executable, "adapter": str(HOOK), "provider": provider,
        "root": str(root or sb["root"]), "evidence": str(evidence or sb["hooks"]), "environment": env,
        "probe": {"work_model": str(sb["bin"] / "live_activity_work_model.py"), "work_state": str(sb["work"])}},
        indent=2))
    return cfg


def launch_argv(sb):
    return [sb["claude"], "--setting-sources", "project", "--settings", str(sb["extra_settings"]),
            "--strict-mcp-config", "--model", MODEL, "--permission-mode", "dontAsk",
            "--session-id", sb["session_id"]]


def confine(sb, cfg_path, settings, env, pane):
    """Abort before launch unless every path the probe or its hooks can write is in scratch."""
    scratch = sb["scratch"]
    if not inside(scratch, tempfile.gettempdir()):
        raise Refused("scratch is not under the system temp directory")
    if inside(scratch, ROOT) or inside(ROOT, scratch):
        raise Refused("scratch overlaps this checkout")
    if inside(scratch, Path.home() / ".claude") or inside(scratch, Path.home() / ".codex"):
        raise Refused("scratch is inside a provider home")
    cfg = json.loads(Path(cfg_path).read_text())
    for key in ("root", "evidence"):
        if not inside(cfg[key], scratch):
            raise Refused("capture %s outside scratch" % key)
    if not inside(cfg["probe"]["work_state"], scratch) or not inside(cfg["probe"]["work_model"], scratch):
        raise Refused("work model or its state outside scratch")
    if cfg["environment"] != env:
        raise Refused("capture environment differs from the checked environment")
    stray = [k for k in env if k.startswith(SCRUB_PREFIXES) and k not in ADAPTER_FORGE_KEYS | {"TMUX", "TMUX_PANE"}]
    if stray:
        raise Refused("inherited variables in the hook environment: " + ", ".join(sorted(stray)))
    parts = env["FORGE_CC_PANE_META"].split("\t")
    if len(parts) != 6 or not inside(parts[2], scratch) or parts[1] != sb["session"]:
        raise Refused("pane meta does not pin the scratch session and root")
    if env["FORGE_WATCH_BIN"] != "/usr/bin/true" or env["FORGE_WATCH_TRIGGER"] != "0":
        raise Refused("watch trigger not disabled")
    if not env["TMUX"].startswith(str(sb["socket"]) + ",") or os.path.realpath(pane["socket_path"]) != os.path.realpath(sb["socket"]):
        raise Refused("TMUX does not name the probe's private socket")
    if env["TMUX_PANE"] != pane["pane_id"] or not re.fullmatch(r"%\d+", pane["pane_id"]):
        raise Refused("TMUX_PANE is not the probe pane")
    check_settings(sb, settings)
    if any(k.startswith(SCRUB_PREFIXES) for k in sb["pane_env"]):
        raise Refused("inherited variables in the agent environment")


def check_settings(sb, settings):
    """No statusLine; every hook command is the interpreter plus paths inside scratch (ruling R2)."""
    for doc in settings:
        if "statusLine" in doc:
            raise Refused("settings carry a statusLine")
        for groups in doc.get("hooks", {}).values():
            for group in groups:
                for hook in group["hooks"]:
                    argv = shlex.split(hook["command"])
                    if not argv or argv[0] != sys.executable:
                        raise Refused("hook command does not start with the probe interpreter")
                    for arg in argv[1:]:
                        if not inside(arg, sb["scratch"]):
                            raise Refused("hook argument outside scratch: " + arg)


# --------------------------------------------------------------------------- tmux
class Tmux:
    """A tmux server on a socket the probe creates inside its scratch root. Never any other server."""

    def __init__(self, binary, socket, env):
        self.binary, self.socket, self.env = binary, Path(socket), env
        self.base = [binary, "-S", str(self.socket), "-f", "/dev/null"]
        self.pid = None
        self.created = False
        self.armed = self.socket.parent / "deadline.armed"
        self.deadline_pid = self.socket.parent / "deadline.pid"

    def __call__(self, *args, check=True):
        done = subprocess.run(self.base + list(args), env=self.env, text=True,
                              capture_output=True, timeout=10)
        if check and done.returncode != 0:
            raise Refused("tmux %s failed: %s" % (args[0], done.stderr.strip()[:200]))
        return done.stdout

    def start(self, session, cwd, deadline_s):
        if os.path.lexists(self.socket):
            raise Refused("tmux socket path already exists; refusing to reuse it")
        if len(str(self.socket)) > 100:
            raise Refused("tmux socket path too long for a unix socket")
        self.created = True      # the path was absent and is inside our new scratch root: ours from here
        self("new-session", "-d", "-s", session, "-x", "200", "-y", "50", "-c", str(cwd), "/bin/zsh -f")
        self.pid = self("display-message", "-p", "-t", "=%s:0" % session, "#{pid}").strip()
        self("split-window", "-t", "=%s:0" % session, "-c", str(cwd), "/bin/zsh -f")
        # In-session deadline: the server kills itself at deadline_s even if the supervisor is gone.
        # The sleep's pid is recorded so cleanup can cancel it; it fires only while the armed file exists
        # and the server on the socket still has the recorded pid. `##{pid}` reaches the shell as
        # `#{pid}` (run-shell expands formats once), so the identity is read when the deadline fires.
        self.armed.write_text("armed\n")
        tm, sock = shlex.quote(self.binary), shlex.quote(str(self.socket))
        script = ("sleep %d & echo $! > %s; wait $!; [ -e %s ] && "
                  "[ \"$(%s -S %s display-message -p '##{pid}')\" = %s ] && %s -S %s kill-server"
                  % (int(deadline_s), shlex.quote(str(self.deadline_pid)), shlex.quote(str(self.armed)),
                     tm, sock, self.pid, tm, sock))
        self("run-shell", "-b", script)
        fields = ("pane_id", "pane_index", "session_name", "session_path", "window_panes",
                  "session_id", "session_created", "socket_path", "pid")
        row = self("display-message", "-p", "-t", "=%s:0.0" % session,
                   "\t".join("#{%s}" % f for f in fields)).strip().split("\t")
        pane = dict(zip(fields, row))
        if len(row) != len(fields) or pane["pane_index"] != "0" or pane["pid"] != self.pid:
            raise Refused("could not read the probe pane")
        return pane

    def owned(self):
        """True only while the server answering on our socket is the one we started."""
        if not self.pid:
            return self.created      # interrupted between new-session and reading its pid

        try:
            done = subprocess.run(self.base + ["display-message", "-p", "#{pid}"], env=self.env,
                                  text=True, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return False
        return done.returncode == 0 and done.stdout.strip() == self.pid

    def disarm(self):
        """Cancel the in-session deadline: remove the armed file, then end the recorded sleep, but only if
        that pid is still a `sleep` (never signal a recycled pid)."""
        try:
            self.armed.unlink()
        except FileNotFoundError:
            pass
        for _ in range(20):          # run-shell -b writes the pid file asynchronously
            try:
                pid = int(self.deadline_pid.read_text().strip())
                break
            except (OSError, ValueError):
                if not self.created:
                    return
                time.sleep(0.05)
        else:
            return
        try:
            comm = subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True,
                                  timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return
        if os.path.basename(comm) == "sleep":
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def kill(self):
        """Cancel the deadline, kill the server only if it is the one we started, remove our socket file."""
        if self.created:
            self.disarm()
        try:
            if self.owned():
                subprocess.run(self.base + ["kill-server"], env=self.env, capture_output=True, timeout=10)
            alive = subprocess.run(self.base + ["list-sessions"], env=self.env, capture_output=True,
                                   timeout=10).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return
        if not alive and self.created:
            try:
                os.unlink(self.socket)
            except FileNotFoundError:
                pass


# --------------------------------------------------------------------------- evidence readers
class Records:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.cache = {}

    def all(self):
        for path in sorted(self.directory.glob("*.json")):
            if path.name not in self.cache:
                try:
                    self.cache[path.name] = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
        return sorted(self.cache.values(), key=lambda r: r.get("time_ns", 0))


def event_of(rec):
    return (rec.get("payload") or {}).get("hook_event_name")


def received(rec):
    return ((rec.get("probe") or {}).get("received_ns") or rec.get("time_ns") or 0) / 1e9


class Sampler(threading.Thread):
    """Screen digest + foreground command every 2 s; transcript size every 0.25 s."""

    def __init__(self, tmux, pane_id, scale):
        super().__init__(daemon=True)
        self.tmux, self.pane_id, self.scale = tmux, pane_id, scale
        self.phase = "startup"
        self.transcript = None
        self.screens, self.sizes = [], []
        self.stop_event = threading.Event()

    def run(self):
        next_screen = 0.0
        while not self.stop_event.is_set():
            now = time.time()
            if self.transcript:
                try:
                    self.sizes.append([now, os.stat(self.transcript).st_size])
                except OSError:
                    pass
            if now >= next_screen:
                screen = self.tmux("capture-pane", "-p", "-t", self.pane_id, check=False)
                command = self.tmux("display-message", "-p", "-t", self.pane_id,
                                    "#{pane_current_command}", check=False).strip()
                self.screens.append({"t": now, "phase": self.phase, "command": command,
                                     "digest": hashlib.sha256(screen.encode()).hexdigest()})
                next_screen = now + max(0.05, 2.0 * self.scale)
            self.stop_event.wait(max(0.01, 0.25 * self.scale))


# --------------------------------------------------------------------------- driver
class Driver:
    def __init__(self, tmux, pane_id, records, sampler, scale, deadline):
        self.tmux, self.pane_id, self.records = tmux, pane_id, records
        self.sampler, self.scale, self.deadline = sampler, scale, deadline
        self.log = []
        self.completed = False
        self.agent_exited = False
        self.raw_dir = None      # where require_agent saves the screen of a dialog it refused to type into

    def count(self, event, pred=None):
        return sum(1 for r in self.records.all() if event_of(r) == event and (pred is None or pred(r)))

    def bound(self, seconds):
        """A failure bound in real seconds: scaled for test runs, never below the floor (or its own value)."""
        return max(seconds * self.scale, min(seconds, SCALED_BOUND_FLOOR_S))

    def wait(self, predicate, seconds, bound=False):
        """Poll until predicate() or the window ends. Pacing windows scale with --time-scale; a failure
        bound (bound=True) uses self.bound(), so a slow machine cannot end it before its scenario does."""
        end = time.monotonic() + (self.bound(seconds) if bound else seconds * self.scale)
        while time.monotonic() < end:
            if time.monotonic() > self.deadline:
                raise Deadline()
            if predicate():
                return True
            time.sleep(max(0.02, 0.5 * self.scale))
        return predicate()

    def hold(self, seconds):
        self.wait(lambda: False, seconds)

    def agent_alive(self):
        cmd = self.tmux("display-message", "-p", "-t", self.pane_id, "#{pane_current_command}", check=False).strip()
        return bool(cmd) and cmd not in SHELLS

    def require_agent(self, what):
        """Never type into the probe pane's shell, nor into a dialog: a prompt typed into the shell would run
        as a command, and its Enter in a dialog would pick whatever row the dialog selected by default."""
        if not self.agent_alive():
            self.agent_exited = True
            raise ScriptAborted("agent-exited", "the agent exited before %s" % what)
        screen = self.tmux("capture-pane", "-p", "-t", self.pane_id, check=False)
        if DIALOG_RE.search(screen):
            if self.raw_dir is not None:
                (Path(self.raw_dir) / "dialog-screen.txt").write_text(screen)
            raise ScriptAborted("dialog-open", "a dialog was open before %s; nothing was typed into it" % what)

    def type_line(self, text):
        self.tmux("send-keys", "-t", self.pane_id, "-l", text)
        self.tmux("send-keys", "-t", self.pane_id, "Enter")

    def prompt(self, name, text, seconds=180, must_stop=True):
        """Every scripted prompt must be accepted within FIRST_PROMPT_S and reach its Stop within
        `seconds` (its per-prompt bound); otherwise the run aborts at once (inconclusive)."""
        self.require_agent("prompt " + name)
        ups, stops = self.count("UserPromptSubmit"), self.count("Stop")
        sent = time.time()
        self.type_line(text)
        accepted = self.wait(lambda: self.count("UserPromptSubmit") > ups, FIRST_PROMPT_S, bound=True)
        stopped = accepted and self.wait(lambda: self.count("Stop") > stops, seconds, bound=True)
        if self.sampler.transcript is None:
            for rec in self.records.all():
                path = (rec.get("payload") or {}).get("transcript_path")
                if isinstance(path, str) and path:
                    self.sampler.transcript = path
                    break
        self.log.append({"name": name, "sent_at": sent, "accepted": accepted, "stopped": bool(stopped),
                         "prompt": True})
        if (not accepted or (must_stop and not stopped)) and not self.agent_alive():
            self.agent_exited = True        # the bound ran out because the agent died: say so
            raise ScriptAborted("agent-exited", "the agent exited before prompt %s %s"
                                % (name, "reached its Stop" if accepted else "was accepted"))
        if not accepted:        # abort at once instead of running on to the wall-clock cap
            raise ScriptAborted("prompt-not-accepted", "prompt %s was not accepted within %d s"
                                % (name, int(self.bound(FIRST_PROMPT_S))))
        if must_stop and not stopped:
            raise ScriptAborted("prompt-not-stopped", "prompt %s was accepted but did not reach its Stop within %d s"
                                % (name, int(self.bound(seconds))))
        return accepted, stopped

    def notifications(self):
        return self.count("UserPromptSubmit", lambda r: str(r["payload"].get("prompt", "")).lstrip().startswith("<"))


def scenarios(d, token, only=None):
    """The scripted session. Every prompt is synthetic; tokens are random hex."""
    t = token
    steps = []

    def step(name):
        def wrap(fn):
            steps.append((name, fn))
            return fn
        return wrap

    @step("s1")
    def _(d):
        for k in (1, 2):
            d.sampler.phase = "busy"
            d.prompt("s1-%d" % k,
                     "G0-%s-S1-%d. Write one short sentence before each tool call. Run `printf 'PARENT-%s\\n'` "
                     "with Bash. Read probe-input.txt. Run `./probe-sleep 2` with Bash. Run "
                     "`./probe-sleep 0 ASYNC-CAL` with Bash. Then reply with exactly: S1-%d-DONE" % (t, k, t, k))

    @step("s2")
    def _(d):
        d.sampler.phase = "busy"
        d.prompt("s2", "G0-%s-S2. Run `false` with Bash. Then run `touch probe-denied` with Bash. "
                       "Then reply with exactly: S2-DONE" % t)

    @step("s3")
    def _(d):
        d.sampler.phase = "busy"
        d.prompt("s3", "G0-%s-S3. Use the Agent tool once, in the foreground, with this task for the "
                       "subagent: run `printf 'CHILD-%s\\n'` with Bash and reply OK. When it returns, "
                       "reply with exactly: S3-DONE" % (t, t), seconds=240)

    @step("s4")
    def _(d):
        for k in (1, 2, 3):
            d.sampler.phase = "busy"
            stops = d.count("SubagentStop")
            notes = d.notifications()
            d.prompt("s4-%d" % k,
                     "G0-%s-S4-%d. Use the Agent tool once with run_in_background set to true, with this "
                     "task for the subagent: run `./probe-sleep 25` with Bash, then reply DONE. Do not "
                     "wait for it. Reply immediately with exactly: S4-%d-STARTED" % (t, k, k))
            d.sampler.phase = "idle-bg"
            d.wait(lambda: d.count("SubagentStop") > stops and d.notifications() > notes, 150)
            d.wait(lambda: d.count("Stop") >= d.count("UserPromptSubmit"), 120)

    @step("s5")
    def _(d):
        for k in (1, 2, 3):
            d.sampler.phase = "busy"
            notes = d.notifications()
            d.prompt("s5-%d" % k,
                     "G0-%s-S5-%d. Run `./probe-sleep 20` with Bash with run_in_background set to true. "
                     "Do not wait for it. Reply immediately with exactly: S5-%d-STARTED" % (t, k, k))
            d.sampler.phase = "idle-bg"
            d.wait(lambda: d.notifications() > notes, 90)
            d.wait(lambda: d.count("Stop") >= d.count("UserPromptSubmit"), 120)

    @step("s6")
    def _(d):
        d.sampler.phase = "busy"
        notes = d.notifications()
        d.prompt("s6", "G0-%s-S6. Run `./probe-sleep 150` with Bash in the foreground; do not set "
                       "run_in_background. When it finishes reply with exactly: S6-DONE" % t, seconds=300)
        d.wait(lambda: d.notifications() > notes and d.count("Stop") >= d.count("UserPromptSubmit"), 200)

    @step("m8")
    def _(d):
        d.sampler.phase = "idle"
        d.hold(60)
        d.sampler.phase = "thinking"
        d.prompt("m8-think", "G0-%s-M8. Without using any tool, write a 500-word essay about tide pools. "
                             "End with exactly: M8-DONE" % t)
        d.sampler.phase = "command"
        d.prompt("m8-command", "G0-%s-M8C. Run `./probe-sleep 60` with Bash in the foreground, then reply "
                               "with exactly: M8C-DONE" % t)
        d.sampler.phase = "busy"
        ups = d.count("UserPromptSubmit")
        running = lambda r: r["payload"].get("tool_name") == "Bash" and "probe-sleep 60" in json.dumps(r["payload"].get("tool_input"))
        pre = d.count("PreToolUse", running)
        d.require_agent("prompt m8-escape")
        sent = time.time()
        d.type_line("G0-%s-M8E. Run `./probe-sleep 60` with Bash in the foreground, then reply with "
                    "exactly: M8E-DONE" % t)
        stops = d.count("Stop")
        accepted = d.wait(lambda: d.count("UserPromptSubmit") > ups, FIRST_PROMPT_S, bound=True)
        entry = {"name": "m8-escape-prompt", "sent_at": sent, "accepted": accepted, "stopped": False, "prompt": True}
        d.log.append(entry)
        if not accepted:
            raise ScriptAborted("prompt-not-accepted", "prompt m8-escape-prompt was not accepted")
        proved = d.wait(lambda: d.count("PreToolUse", running) > pre, 60, bound=True)   # the command is running
        if proved:        # Escape only into a command proved running (impl scope p1r4 item 4)
            d.hold(5)
            d.tmux("send-keys", "-t", d.pane_id, "Escape")
            d.sampler.phase = "after-esc"
        else:
            d.sampler.phase = "after-esc-unproved"
        d.log.append({"name": "m8-escape", "command_proved_running": proved, "escape_sent": proved})
        if proved:
            # Completion of a deliberately interrupted turn: Escape was sent into its running command and,
            # after the 30 s post-Esc hold, the agent is still running and its prompt is accepting input
            # (a Stop may or may not fire on an interrupt; either way the turn is over).
            d.hold(30)
            entry["completion"] = "interrupted-by-escape"
            entry["stopped"] = d.count("Stop") > stops or d.agent_alive()
            if not entry["stopped"]:
                d.agent_exited = True
                raise ScriptAborted("agent-exited", "the agent did not survive the M8 Escape")
        else:
            # No Escape was sent, so the turn must end normally within its own bound (60 s command + reply).
            entry["completion"] = "stop"
            entry["stopped"] = d.wait(lambda: d.count("Stop") > stops, 180, bound=True)
            if not entry["stopped"]:
                raise ScriptAborted("prompt-not-stopped", "prompt m8-escape-prompt was accepted but did not reach "
                                    "its Stop within %d s" % int(d.bound(180)))
            d.hold(30)
        d.sampler.phase = "typing"
        d.require_agent("the typing phase")
        for ch in "probe typing check":
            d.tmux("send-keys", "-t", d.pane_id, "-l", ch)
            d.hold(1)
        d.tmux("send-keys", "-t", d.pane_id, "C-u")
        d.sampler.phase = "idle"
        d.hold(10)

    @step("exit")
    def _(d):
        d.sampler.phase = "exiting"
        d.require_agent("/exit")
        d.type_line("/exit")
        exited = d.wait(lambda: not d.agent_alive(), 30, bound=True)
        d.log.append({"name": "exit", "agent_exited_on_exit": exited})
        if not exited:
            raise ScriptAborted("exit-not-taken", "the agent did not exit on /exit within 30 s")
        d.sampler.phase = "after-exit"
        d.hold(8)

    for name, fn in steps:
        if only and name not in only:
            continue
        fn(d)
        d.log.append({"name": "step-" + name, "done_at": time.time()})
    d.completed = True


def trust_block(screen):
    """The trust dialog's own lines, from its header (the nearest TRUST_HEAD line at or above its first option
    row) to its last option row, and the index of that header in the screen. None if it cannot be delimited."""
    lines = screen.splitlines()
    options = [i for i, line in enumerate(lines) if TRUST_ROW.match(line)]
    if not options:
        return None
    head = next((i for i in range(options[0], -1, -1) if TRUST_HEAD.search(lines[i])), None)
    if head is None:
        return None
    return lines[head:options[-1] + 1], head


def trust_rows(screen):
    """A recognised project-trust dialog as (rows, selected): rows are "yes"/"no" in screen order and
    selected is the index of the one row carrying the selection marker. None unless the dialog block can be
    delimited, it has exactly one Yes row and one No row, and from its header down exactly one line carries
    the selection marker, one of the two rows. Scrollback above the header is never read."""
    found = trust_block(screen)
    if found is None:
        return None
    block, head = found
    rows, marked = [], []
    for line in block:
        m = TRUST_ROW.match(line)
        if m:
            rows.append("yes" if m.group("label") in TRUST_YES else "no")
            if m.group("mark"):
                marked.append(len(rows) - 1)
    every_marked = sum(1 for line in screen.splitlines()[head:] if MARKED_ROW.match(line))
    if sorted(rows) != ["no", "yes"] or len(marked) != 1 or every_marked != 1:
        return None
    return rows, marked[0]


def trust_paths_ok(screen, cwd, sb):
    """The dialog is about the probe's own folder: the pane's cwd is the scratch project root and every
    absolute path inside the dialog block is inside the scratch root. Scrollback above the block (the shell's
    echo of the launch line names the agent binary, outside scratch) is not the dialog and is not read.
    Fails closed: a block that cannot be delimited is never accepted."""
    if not cwd or not inside(cwd, sb["root"]):
        return False
    found = trust_block(screen)
    if found is None:
        return False
    shown = SHOWN_PATH.findall("\n".join(found[0]))
    return all(inside(os.path.expanduser(p), sb["scratch"]) for p in shown)


def ready_screen(screen):
    """Positively the agent's ready screen: an input-prompt row and no dialog marker (p1r9)."""
    return bool(READY_RE.search(screen)) and not DIALOG_RE.search(screen)


def answer_trust(d, tmux, sb):
    """Answer the project-trust dialog by selecting its Yes row explicitly: read which row carries the
    marker, move it one key at a time (each move verified on a fresh capture), verify Yes is selected,
    then confirm, then verify the dialog is gone. Never an Enter on an unverified selection. Only for the
    probe's own scratch folder. Any step not verified within TRUST_STEP_S raises LaunchFailed."""
    state = {"screen": "", "parsed": None}
    keys = []

    def fresh():
        state["screen"] = tmux("capture-pane", "-p", "-t", d.pane_id, check=False)
        state["parsed"] = trust_rows(state["screen"])
        return state["parsed"]

    def fail(code, why):
        (sb["raw"] / "startup-screen.txt").write_text(state["screen"])
        raise LaunchFailed("startup: %s" % why, code)

    if not d.wait(lambda: fresh() is not None, TRUST_STEP_S, bound=True):
        if not d.agent_alive():
            fail("agent-exited", "the agent exited while its trust dialog was open")
        fail("trust-dialog-unrecognised", "the trust dialog does not show exactly one Yes row, one No row and "
             "one selection marker; no key was sent")
    cwd = tmux("display-message", "-p", "-t", d.pane_id, "#{pane_current_path}", check=False).strip()
    if not trust_paths_ok(state["screen"], cwd, sb):
        fail("trust-dialog-outside-scratch", "the trust dialog is not for the probe's scratch folder; no key was sent")
    rows, selected = state["parsed"]
    default, target = rows[selected], rows.index("yes")
    while selected != target:
        key, want = ("Down", selected + 1) if target > selected else ("Up", selected - 1)
        tmux("send-keys", "-t", d.pane_id, key)
        keys.append(key)
        if not d.wait(lambda: (fresh() or (None, None))[1] == want, TRUST_STEP_S, bound=True):
            fail("trust-selection-unverified", "the selection did not move to row %d after %s" % (want, key))
        selected = want
    parsed = fresh()          # verified on a fresh capture immediately before confirming
    if parsed is None or parsed[0][parsed[1]] != "yes":
        fail("trust-selection-unverified", "the Yes row is not the selected row; Enter was not sent")
    tmux("send-keys", "-t", d.pane_id, "Enter")
    keys.append("Enter")

    def dismissed():
        fresh()
        return not TRUST_RE.search(state["screen"]) or not d.agent_alive()
    if not d.wait(dismissed, TRUST_STEP_S, bound=True):
        fail("trust-dialog-not-dismissed", "the trust dialog was still open after Yes was confirmed")
    if not d.agent_alive():
        fail("agent-exited", "the agent exited after Yes was confirmed in its trust dialog")
    return {"trust_dialog_answered": True, "trust_default": default, "trust_keys": keys}


def agent_drawn(screen, launch):
    """True once the screen shows a line that is not the shell's echo of the launch line (whole, or one of
    its wrapped pieces): only then has the agent drawn its own screen."""
    for line in screen.splitlines():
        text = line.rstrip()
        if not text.strip() or launch in text or text.strip() in launch:
            continue
        k = text.find(launch[:24])
        if k >= 0 and launch.startswith(text[k:]):
            continue
        return True
    return False


def start_agent(d, tmux, sb):
    """Type the launch line into the probe pane's own shell; answer a project-trust dialog in that pane by
    selecting its Yes row explicitly (answer_trust). Any other dialog gets no key: the first require_agent()
    sees it and aborts the run as inconclusive, with the screen saved. The screen counts as settled only once
    the agent has drawn something (agent_drawn): the shell's echo of the launch line is never taken for the
    agent's ready screen, so no prompt is typed before a dialog is drawn."""
    launch = "cd %s && %s" % (shlex.quote(str(sb["root"])), shlex.join(launch_argv(sb)))
    tmux("send-keys", "-t", d.pane_id, "-l", launch)
    tmux("send-keys", "-t", d.pane_id, "Enter")
    last, stable_since = None, time.monotonic()
    end = time.monotonic() + d.bound(90)     # ends early once the agent's screen settles
    entry = {"name": "startup", "trust_dialog_answered": False, "trust_default": None, "trust_keys": []}
    while time.monotonic() < end:
        screen = tmux("capture-pane", "-p", "-t", d.pane_id, check=False)
        if not entry["trust_dialog_answered"] and TRUST_RE.search(screen):
            try:
                entry.update(answer_trust(d, tmux, sb))
            except Deadline:
                (sb["raw"] / "startup-screen.txt").write_text(screen)
                raise LaunchFailed("startup: wall-clock cap reached while answering the trust dialog", "wall-cap")
            last = None       # re-read the screen the agent shows after the dialog
            continue
        if screen != last:
            last, stable_since = screen, time.monotonic()
        elif (time.monotonic() - stable_since >= 3 * d.scale and agent_drawn(screen, launch)
              and d.agent_alive()):
            break             # the agent has replaced the shell, drawn its screen, and the screen has settled
        time.sleep(max(0.02, 0.5 * d.scale))
    d.log.append(entry)
    # Positive check before the first prompt is typed (p1r9). A dead agent is left to the preflight
    # (agent-exited) and a known dialog to require_agent (dialog-open); anything else not recognised as the
    # ready screen aborts here with its screen saved, so no prompt is typed into an unknown screen.
    screen = tmux("capture-pane", "-p", "-t", d.pane_id, check=False)
    if d.agent_alive() and not DIALOG_RE.search(screen) and not ready_screen(screen):
        (sb["raw"] / "startup-screen.txt").write_text(screen)
        raise LaunchFailed("startup: the agent's ready screen was not recognised; nothing was typed",
                           READY_CODE)


# --------------------------------------------------------------------------- side measurements
ADMISSION_ANCHOR = "if event not in ('userpromptsubmit', 'stop', 'permissionrequest', 'notification', 'posttooluse'):"
WORKER_ANCHOR = "if role != 'orchestrator':\n"
CANDIDATE_NOOP = ("if role != 'orchestrator':\n"
                  "    if event == 'pretooluse':   # G0 candidate: final-plan G1.4, the worker writes nothing\n"
                  "        if os.environ.get('G0_TRACE'):\n"
                  "            open(os.environ['G0_TRACE'], 'a').write('w\\n')\n"
                  "        done()\n")


def candidate_hook(source, dest):
    """A scratch-only copy of bin/forge-cc-hook that ADMITS pretooluse and returns at the top of the
    worker branch (final-plan G1.1 and G1.4). Today's hook exits on pretooluse before attribution
    (`event not in (...)`), so replaying it would time a no-op; this copy walks the real admission,
    pane attribution and payload checks, then does the plan's worker no-op. None if an anchor moved."""
    text = Path(source).read_text()
    if text.count(ADMISSION_ANCHOR) != 1 or text.count(WORKER_ANCHOR) != 1:
        return None
    text = text.replace(ADMISSION_ANCHOR, ADMISSION_ANCHOR.replace("'posttooluse')", "'posttooluse', 'pretooluse')"))
    text = text.replace(WORKER_ANCHOR, CANDIDATE_NOOP)
    Path(dest).write_text(text)
    Path(dest).chmod(0o700)
    return dest


def replay_worker(sb, recs, repeats=10, source=None):
    """M3 worker half: worker-pane meta, scratch replay root, captured payloads, candidate hook.
    `traversed` counts pretooluse runs that reached the worker no-op; anything less is not a
    measurement of the future worker path."""
    hook = candidate_hook(source or HOOK, sb["scratch"] / "forge-cc-hook-candidate")
    out = {"candidate": "applied" if hook else "anchor-missing", "traversed": 0, "PreToolUse": [], "PostToolUse": []}
    if hook is None:
        return out
    trace = sb["scratch"] / "replay-trace.txt"
    env = dict(scrubbed_env(), FORGE_CC_PANE_META="\t".join(
        ["1", sb["session"], str(sb["replay_root"]), "2", "$1", "1"]),
        FORGE_WATCH_TRIGGER="0", FORGE_WATCH_BIN="/usr/bin/true", G0_TRACE=str(trace))
    for event in ("PreToolUse", "PostToolUse"):
        payloads = [r["payload"] for r in recs if event_of(r) == event][:3]
        for _ in range(repeats if payloads else 0):
            for payload in payloads:
                started = time.monotonic_ns()
                subprocess.run([sys.executable, str(hook), event.lower()], input=json.dumps(payload),
                               text=True, capture_output=True, env=env, cwd=sb["replay_root"], timeout=15)
                out[event].append((time.monotonic_ns() - started) / 1e6)
    try:
        out["traversed"] = len(trace.read_text().splitlines())
    except OSError:
        out["traversed"] = 0
    return out


def run_codex(sb, codex):
    """M12 second half: one `codex exec` turn in scratch; returns the rollout path's record counts."""
    if not codex:
        return {"ran": False, "reason": "codex disabled or not installed"}
    argv = [codex, "exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
            "-s", "read-only", "-C", str(sb["codex_root"]),
            "Write one short sentence. Then run `printf CODEX-%s-1` in the shell. Then write one short "
            "sentence. Then run `printf CODEX-%s-2` in the shell. Then reply with exactly: CODEX-DONE"
            % (sb["token"], sb["token"])]
    started = time.time()
    try:
        done = subprocess.run(argv, env=scrubbed_env(), cwd=sb["codex_root"], text=True,
                              capture_output=True, timeout=CODEX_CAP_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ran": False, "reason": "codex exec failed: %s" % type(exc).__name__}
    thread = None
    for line in done.stdout.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        thread = thread or item.get("thread_id") or (item.get("msg") or {}).get("session_id")
    rollout = None
    if thread:
        hits = [p for p in (Path.home() / ".codex/sessions").rglob("rollout-*%s*.jsonl" % thread)
                if p.stat().st_mtime >= started - 5]
        rollout = hits[0] if hits else None
    return {"ran": True, "returncode": done.returncode, "thread_found": bool(thread),
            "rollout": str(rollout) if rollout else None, "version": version(codex)}


def codex_rollout_order(path):
    """Kinds in order, from a Codex rollout: 'text' for agent_message, 'tool' for a tool call."""
    kinds = []
    try:
        lines = Path(path).read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
        kind = payload.get("type")
        if rec.get("type") == "event_msg" and kind == "agent_message":
            kinds.append("text")
        elif kind in ("function_call", "local_shell_call", "custom_tool_call", "exec_command_begin"):
            kinds.append("tool")
    return kinds


def version(binary):
    try:
        return subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=20,
                              env=scrubbed_env(), stdin=subprocess.DEVNULL,
                              cwd=tempfile.gettempdir()).stdout.strip()[:80]
    except (OSError, subprocess.SubprocessError, TypeError):
        return None


def read_transcript(path):
    """Main-chain assistant text blocks: end offset, own timestamp, text (scratch-only raw)."""
    blocks = []
    try:
        data = Path(path).read_bytes()
    except (OSError, TypeError):
        return None
    offset = 0
    for line in data.split(b"\n"):
        end = offset + len(line) + 1
        offset_end, offset = end, end
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("type") != "assistant" or rec.get("isSidechain"):
            continue
        content = (rec.get("message") or {}).get("content")
        texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"
                 and isinstance(b.get("text"), str) and b["text"].strip()] if isinstance(content, list) else []
        if not texts:
            continue
        stamp = None
        try:
            stamp = dt.datetime.fromisoformat(str(rec.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
        for text in texts:
            blocks.append({"end": offset_end, "ts": stamp, "text": text})
    return blocks


def static_m13():
    table = STALL.read_text()
    values = [int(v) for v in re.findall(r"^\s*-\s*[a-z, -]+:\s+(\d+)", table, re.M)]
    skill = (ROOT / "skills/forge-orchestrator/SKILL.md").read_text()
    settings_env = {}
    try:
        settings_env = json.loads((Path.home() / ".claude/settings.json").read_text()).get("env") or {}
    except (OSError, ValueError):
        pass
    bash_max = settings_env.get("BASH_MAX_TIMEOUT_MS")
    return {"stall_table_max_s": max(values) if values else None,
            "stall_table_values_s": sorted(set(values)),
            "wait_documented_as": "foreground blocking call with optional --timeout"
            if "Blocks until the worker callback arrives" in skill else None,
            "bash_max_timeout_ms_setting": int(bash_max) if str(bash_max or "").isdigit() else None,
            "longest_background_agent_s": None,
            "wait_runtime_mode": None}


# --------------------------------------------------------------------------- analysis
def flatten(value, prefix=""):
    out = {}
    if isinstance(value, dict):
        for key, item in value.items():
            out.update(flatten(item, prefix + "." + str(key) if prefix else str(key)))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            out.update(flatten(item, "%s[%d]" % (prefix, i)))
    elif isinstance(value, (str, int)) and not isinstance(value, bool):
        out[prefix] = str(value)
    return out


def result(status, observed=None, reason=None, **extra):
    assert status in STATUSES
    out = {"status": status, "observed": observed or {}}
    if reason:
        out["reason"] = reason
    out.update(extra)
    return out


def main_session(recs):
    for r in recs:
        if event_of(r) == "UserPromptSubmit" and r["payload"].get("session_id"):
            return r["payload"]["session_id"]
    return None


def turns(recs, sid):
    """Main-session UserPromptSubmit records, each with its following Stop (or None)."""
    main = [r for r in recs if r["payload"].get("session_id") == sid and event_of(r) in ("UserPromptSubmit", "Stop")]
    out = []
    for i, r in enumerate(main):
        if event_of(r) != "UserPromptSubmit":
            continue
        nxt = main[i + 1] if i + 1 < len(main) else None
        out.append({"ups": r, "stop": nxt if nxt is not None and event_of(nxt) == "Stop" else None})
    return out


def prompt_of(r):
    return str(r["payload"].get("prompt") or "")


def scenario_turn(ts, marker):
    return next((t for t in ts if marker in prompt_of(t["ups"])), None)


def window(recs, start, end):
    return [r for r in recs if start <= received(r) and (end is None or received(r) < end)]


def m1(recs, sid):
    pre = [r for r in recs if event_of(r) == "PreToolUse" and r["payload"].get("session_id") == sid]
    keys = ("transcript_path", "tool_name", "tool_input", "tool_use_id")
    if len(pre) < 3:
        return result("NOT-MEASURED", {"pretooluse_events": len(pre)}, "fewer than 3 PreToolUse events were recorded")
    missing = sorted({k for r in pre for k in keys if k not in r["payload"]})
    return result("PASS" if not missing else "FAIL", {"pretooluse_events": len(pre), "missing_keys": missing,
                                                     "payload_keys": sorted({k for r in pre for k in r["payload"]})})


def m2(raw):
    blocks, sizes = raw.get("transcript_blocks"), raw.get("sizes") or []
    if blocks is None:
        return result("NOT-MEASURED", {}, "the transcript could not be read")
    if not sizes:
        return result("NOT-MEASURED", {}, "the transcript size was never sampled")
    first = sizes[0][1]
    stamped = [b for b in blocks if b["end"] > first]
    if any(b["ts"] is None for b in stamped):
        return result("NOT-MEASURED", {}, "transcript records carry no parseable timestamp")
    delays = []
    for b in stamped:
        hit = next((t for t, size in sizes if size >= b["end"]), None)
        if hit is not None:
            delays.append(round(hit - b["ts"], 3))
    incoherent = [d for d in delays if d < 0]
    delays = [d for d in delays if d >= 0]
    if incoherent and len(incoherent) > 0.05 * (len(delays) + len(incoherent)):
        return result("NOT-MEASURED", {"blocks_timed": len(delays), "negative_delays": len(incoherent)},
                      "more than 5% of blocks were on disk before their own timestamp (clocks incoherent)")
    if len(delays) < 5:
        return result("NOT-MEASURED", {"blocks_timed": len(delays)}, "fewer than 5 text blocks were timed")
    share = sum(d <= 1.0 for d in delays) / len(delays)
    return result("PASS" if share >= 0.95 else "FAIL",
                  {"blocks_timed": len(delays), "negative_delays_excluded": len(incoherent),
                   "share_within_1s": round(share, 3),
                   "median_s": round(statistics.median(delays), 3), "max_s": max(delays),
                   "sample_period_s": 0.25, "note": "delays include up to one sample period of quantisation"})


def median_ms(values):
    return round(statistics.median(values), 1) if values else None


def m3(recs, raw):
    work = [(r.get("probe") or {}).get("work_model") or {} for r in recs if event_of(r) == "PreToolUse"]
    work_ms = [w["ns"] / 1e6 for w in work if w.get("ns") is not None]
    errors = sorted({w["error"].split(":")[0] for w in work if w.get("error")})
    post_ms = [(r.get("adapter_result") or {}).get("duration_ns", 0) / 1e6 for r in recs
               if event_of(r) == "PostToolUse" and (r.get("adapter_result") or {}).get("duration_ns")]
    replay = raw.get("replay") or {}
    pre_w, post_w = replay.get("PreToolUse") or [], replay.get("PostToolUse") or []
    traversed = replay.get("traversed", 0) == len(pre_w) > 0 and replay.get("candidate") == "applied"
    observed = {"work_model_median_ms": median_ms(work_ms), "work_model_max_ms": round(max(work_ms), 1) if work_ms else None,
                "work_model_samples": len(work_ms), "work_model_errors": errors,
                "pane0_posttooluse_hook_median_ms": median_ms(post_ms),
                "worker_pretooluse_median_ms": median_ms(pre_w), "worker_posttooluse_median_ms": median_ms(post_w)}
    ingest = "NOT-MEASURED" if len(work_ms) < 3 or errors else ("PASS" if statistics.median(work_ms) <= 150 else "FAIL")
    observed["worker_candidate"] = replay.get("candidate")
    observed["worker_runs_traversed"] = "%s/%s" % (replay.get("traversed", 0), len(pre_w))
    if len(pre_w) < 5 or len(post_w) < 5 or not traversed:
        worker = "NOT-MEASURED"
    else:   # recorded cost only: the candidate no-op cannot fail (impl scope p1r4 item 2)
        observed["worker_delta_ms"] = round(statistics.median(pre_w) - statistics.median(post_w), 1)
        worker = "INFO"
    observed["worker_note"] = WORKER_NOTE
    gaps = []
    for a in raw.get("async") or []:
        start = next((int(m.group(1)) for r in recs if event_of(r) == "PostToolUse"
                      for m in [re.search(r"PROBE-SLEEP-START (\d+)", json.dumps(r["payload"].get("tool_response")))]
                      if m and "ASYNC-CAL" in json.dumps(r["payload"].get("tool_input"))
                      and int(m.group(1)) >= a["hook_start_ns"]), None)
        if start is not None:
            gaps.append((start - a["hook_start_ns"]) / 1e6)
    observed["async_gap_ms"] = [round(g, 1) for g in gaps]
    observed["async"] = ("NOT-MEASURED" if not gaps or not raw.get("extra_settings_loaded", True) else "HONOURED" if max(gaps) < 500
                         else "NOT-HONOURED" if min(gaps) >= 900 else "MIXED")
    status = ingest      # only the ingest half can fail; the worker half is INFO
    reason = None if status != "NOT-MEASURED" else (
        "too few timed PreToolUse events for the work model (%d), or the work model failed" % len(work_ms))
    return result(status, observed, reason, parts={"ingest": ingest, "worker": worker})


def m4(recs, raw):
    t = raw["token"]
    tool = [r for r in recs if event_of(r) in ("PreToolUse", "PostToolUse")]
    bash = [r for r in tool if r["payload"].get("tool_name") == "Bash"]
    child = [r for r in bash if "CHILD-" + t in json.dumps(r["payload"].get("tool_input"))]
    parent = [r for r in bash if "PARENT-" + t in json.dumps(r["payload"].get("tool_input"))]
    agent_ran = any(r["payload"].get("tool_name") in ("Agent", "Task") and event_of(r) == "PostToolUse" for r in tool)
    if not child:
        if not agent_ran:
            return result("NOT-MEASURED", {}, "the model did not run the S3 subagent")
        return result("FAIL", {"child_tool_events": 0}, "child tool events did not reach pane 0's hook")
    if not parent:
        return result("NOT-MEASURED", {"child_tool_events": len(child)}, "no parent tool event to compare")
    child_keys = set.intersection(*[set(r["payload"]) for r in child])
    parent_keys = set.union(*[set(r["payload"]) for r in parent])
    only = sorted(child_keys - parent_keys)
    return result("PASS" if len(only) == 1 else "FAIL",
                  {"child_tool_events": len(child), "child_only_keys": only}, child_key=only[0] if len(only) == 1 else None)


AGENT_ID = re.compile(r"(?i)(^|\.)((sub)?agent|task)_?id$")
LAUNCH_ID = re.compile(r"(?:^|[._])id$|[a-z0-9]Id$")     # x_id, x.id, id, fooId; never stdout
TOKEN = re.compile(r"[A-Za-z0-9_.:-]{4,80}")


def m5(recs, raw, ts):
    """Pass only on an agent-id-shaped key, equal on each start/stop pair, distinct across agents."""
    if not raw.get("extra_settings_loaded", True):
        return result("NOT-MEASURED", {}, "the probe's --settings file (SubagentStart) was not loaded")
    runs = []
    for k in (1, 2, 3):
        turn = scenario_turn(ts, "S4-%d." % k)
        if turn is None:
            runs.append({"run": k, "sent": False})
            continue
        nxt = scenario_turn(ts, "S4-%d." % (k + 1)) or scenario_turn(ts, "S5-1.")
        part = window(recs, received(turn["ups"]), received(nxt["ups"]) if nxt else None)
        starts = [r for r in part if event_of(r) == "SubagentStart"]
        stops = [r for r in part if event_of(r) == "SubagentStop"]
        runs.append({"run": k, "sent": True,
                     "agent_called": any(r["payload"].get("tool_name") in ("Agent", "Task")
                                         for r in part if event_of(r) == "PreToolUse"),
                     "start": flatten(starts[0]["payload"]) if starts else None,
                     "stop": flatten(stops[-1]["payload"]) if stops else None,
                     "stop_after_main": bool(stops and turn["stop"] and received(stops[-1]) > received(turn["stop"]))})
    observed = {"runs": [{"run": r["run"], "sent": r["sent"], "agent_called": r.get("agent_called"),
                          "start": bool(r.get("start")), "stop": bool(r.get("stop")),
                          "stop_after_main_stop": r.get("stop_after_main")} for r in runs]}
    if not all(r["sent"] for r in runs) or not any(r.get("agent_called") for r in runs):
        return result("NOT-MEASURED", observed, "not all three S4 runs were sent, or the model never called the Agent tool")
    candidates = None
    for r in runs:
        pair = {p for p, v in (r.get("start") or {}).items()
                if AGENT_ID.search(p) and TOKEN.fullmatch(v) and (r.get("stop") or {}).get(p) == v}
        candidates = pair if candidates is None else candidates & pair
    good = sorted(p for p in candidates or ()
                  if len({r["start"][p] for r in runs}) == 3)          # a different id per agent
    observed["agent_id_paths"] = good
    ok = bool(good) and all(r.get("stop_after_main") for r in runs)
    return result("PASS" if ok else "FAIL", observed, agent_id_path=good[0] if ok else None)


def m6(recs, ts):
    """Per launch type: every planned run present and notified, and one id-shaped key path whose
    token value appears in that run's notification and differs across runs. Never stdout."""
    sid = main_session(recs)

    def launch(marker, nxt_marker):
        turn = scenario_turn(ts, marker)
        if turn is None:
            return None
        nxt = scenario_turn(ts, nxt_marker) if nxt_marker else None
        part = window(recs, received(turn["ups"]), received(nxt["ups"]) if nxt else None)
        post = next((r for r in part if event_of(r) == "PostToolUse" and "probe-sleep" in json.dumps(
            r["payload"].get("tool_input"))), None)
        notes = [prompt_of(r) for r in part if event_of(r) == "UserPromptSubmit"
                 and prompt_of(r).lstrip().startswith("<task-notification")]
        if post is None:
            return {"post": False, "notified": bool(notes), "ids": {}}
        flat = flatten({"tool_response": post["payload"].get("tool_response"), "top": {
            k: v for k, v in post["payload"].items() if k not in ("tool_input", "tool_response")}})
        ids = {p: v for p, v in flat.items()
               if LAUNCH_ID.search(p) and TOKEN.fullmatch(v) and v not in (sid, post["payload"].get("transcript_path"))
               and any(v in n for n in notes)}
        return {"post": True, "notified": bool(notes), "ids": ids}

    out = {}
    for kind, markers in (("requested", [("S5-1.", "S5-2."), ("S5-2.", "S5-3."), ("S5-3.", "S6.")]),
                          ("auto", [("S6.", "M8.")])):
        runs = [launch(a, b) for a, b in markers]
        if any(r is None or not r["post"] or not r["notified"] for r in runs):
            out[kind] = {"status": "NOT-MEASURED", "planned_runs": len(markers),
                         "complete_runs": sum(1 for r in runs if r and r["post"] and r["notified"]),
                         "reason": "a planned run is missing, made no Bash call, or was not followed by a task-notification"}
            continue
        common = set(runs[0]["ids"])
        for r in runs[1:]:
            common &= set(r["ids"])
        good = sorted(p for p in common if len({r["ids"][p] for r in runs}) == len(runs))
        out[kind] = {"status": "PASS" if good else "FAIL", "planned_runs": len(markers),
                     "complete_runs": len(runs), "launch_id_path": good[0] if good else None}
    statuses = {v["status"] for v in out.values()}
    status = "PASS" if statuses == {"PASS"} else "FAIL" if "FAIL" in statuses else "NOT-MEASURED"
    return result(status, out, None if status != "NOT-MEASURED" else "a launch type had a missing or un-notified run")


def m7(raw, ts):
    blocks = raw.get("transcript_blocks")
    if blocks is None:
        return result("NOT-MEASURED", {}, "the transcript could not be read")
    equal = contained = other = 0
    for t in ts:
        stop = t["stop"]
        if stop is None or not isinstance(stop["payload"].get("last_assistant_message"), str):
            continue
        lo, hi = received(t["ups"]), received(stop) + 2.0
        before = [b for b in blocks if b["ts"] is not None and lo <= b["ts"] <= hi]
        if not before:
            continue
        last, final = before[-1]["text"].strip(), stop["payload"]["last_assistant_message"].strip()
        if last == final:
            equal += 1
        elif last in final or final in last:
            contained += 1
        else:
            other += 1
    n = equal + contained + other
    if n < 3:
        return result("NOT-MEASURED", {"stops_compared": n}, "fewer than 3 Stops could be compared")
    return result("PASS" if equal == n else "FAIL", {"stops_compared": n, "equal": equal,
                                                     "contained": contained, "other": other})


def phase_runs(screens, phase):
    runs, cur = [], []
    for s in screens:
        if s["phase"] == phase:
            cur.append(s)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return runs


def m8(raw):
    screens = raw.get("screens") or []
    stable = {}
    for phase in ("idle", "after-esc"):
        samples = [s for run in phase_runs(screens, phase) for s in run if s["t"] - run[0]["t"] >= 4]
        stable[phase] = None if len(samples) < 5 else len({s["digest"] for s in samples}) == 1
    gaps = []
    for phase in ("thinking", "command"):
        for run in phase_runs(screens, phase):
            last_change = run[0]["t"]
            for a, b in zip(run, run[1:]):
                if a["digest"] != b["digest"]:
                    gaps.append(b["t"] - last_change)
                    last_change = b["t"]
            if len(run) > 1:
                gaps.append(run[-1]["t"] - last_change)
    typing = [s for run in phase_runs(screens, "typing") for s in run]
    observed = {"status_line": "absent: none configured (orchestrator ruling R2)",
                "after_esc_proved": any(s["phase"] == "after-esc" for s in screens),
                "idle_stable": stable["idle"], "after_esc_stable": stable["after-esc"],
                "working_max_gap_s": round(max(gaps), 1) if gaps else None,
                "typing_distinct_screens": len({s["digest"] for s in typing})}
    if None in stable.values() or not gaps:
        return result("NOT-MEASURED", observed, "too few samples in an idle, post-Esc or working phase "
                      "(post-Esc is unmeasured when Escape was not sent because the command was not seen running)")
    ok = stable["idle"] and stable["after-esc"] and max(gaps) <= 10
    observed["without_status_line_would_pass"] = ok
    observed["candidate_pane_quiet_s"] = max(90, 6 * int((3 * max(gaps) + 5) // 6)) if ok else None
    # INFO, never PASS: the status-line part is NOT-MEASURED by construction (no user statusLine in the
    # probe, ruling R2), so CAP_PANE_CHURN stays false and PANE_QUIET_S is not set (impl scope p1r4 item 3).
    return result("INFO", observed, "status-line churn not measured (no statusLine in the probe, ruling R2)",
                  parts={"without_status_line": "INFO", "with_operator_status_line": "NOT-MEASURED"})


def m9(raw):
    screens = raw.get("screens") or []
    running = {s["command"] for s in screens if s["phase"] in ("idle", "busy", "thinking", "command", "idle-bg")}
    after = {s["command"] for s in screens if s["phase"] == "after-exit"}
    observed = {"while_running": sorted(running), "after_exit": sorted(after)}
    if not running or not after:
        return result("NOT-MEASURED", observed, "no samples while running or after exit")
    ok = after <= SHELLS and not (running & SHELLS)
    return result("PASS" if ok else "FAIL", observed, shells=sorted(after) if ok else None)


def m10(ts):
    tags = {}
    for t in ts:
        m = re.match(r"\s*<([a-z][a-z-]*)", prompt_of(t["ups"]))
        if m:
            row = tags.setdefault(m.group(1), {"turns": 0, "stopped": 0})
            row["turns"] += 1
            row["stopped"] += t["stop"] is not None
    proved = sorted(k for k, v in tags.items() if v["turns"] >= 3 and v["stopped"] == v["turns"])
    broken = sorted(k for k, v in tags.items() if v["stopped"] < v["turns"])
    status = "FAIL" if broken else "PASS" if proved else "NOT-MEASURED"
    return result(status, {"tags": tags}, None if status != "NOT-MEASURED" else "no tag reached 3 turns",
                  proved_tags=proved)


def m11(recs, ts):
    turn = scenario_turn(ts, "S2.")
    if turn is None:
        return result("INFO", {}, "S2 was not run")
    end = received(turn["stop"]) + 0.01 if turn["stop"] else None
    span = window(recs, received(turn["ups"]), end)
    seen = {}
    for name, needle in (("failed", '"false"'), ("denied", "probe-denied")):
        events = sorted({event_of(r) for r in span if needle in json.dumps(r["payload"].get("tool_input"))})
        seen[name] = events
    seen["other_events_in_turn"] = sorted({event_of(r) for r in span} - {"UserPromptSubmit", "Stop", "PreToolUse", "PostToolUse"})
    return result("INFO", seen)


def m12(raw):
    trace = {}
    try:
        data = json.loads(CODEX_TRACE.read_text())
        post = [e for e in data["events"] if e["event"] == "PostToolUse"]
        trace = {"trace_version": data.get("provider_version"), "posttooluse_events": len(post),
                 "all_have_transcript_path": bool(post) and all(e["has_transcript_path"] for e in post)}
    except (OSError, ValueError, KeyError):
        trace = {"trace_version": None}
    codex = raw.get("codex") or {}
    installed = codex.get("version")
    part_a = ("NOT-MEASURED" if not trace.get("posttooluse_events") or installed != trace.get("trace_version")
              else "PASS" if trace["all_have_transcript_path"] else "FAIL")
    kinds = codex.get("rollout_kinds")
    if kinds is None:
        part_b = "NOT-MEASURED"
    else:
        tools = [i for i, k in enumerate(kinds) if k == "tool"]
        part_b = "PASS" if tools and any(k == "text" for k in kinds[:tools[-1]]) else "FAIL"
    observed = {"posttooluse_transcript_path": trace, "installed_version": installed,
                "rollout_found": kinds is not None, "rollout_kinds": kinds, "codex_ran": codex.get("ran", False)}
    status = "PASS" if part_a == part_b == "PASS" else "FAIL" if "FAIL" in (part_a, part_b) else "NOT-MEASURED"
    reason = None
    if status == "NOT-MEASURED":
        reason = "; ".join(x for x in (
            "installed Codex version unknown or different from the committed trace (%s)"
            % trace.get("trace_version") if part_a == "NOT-MEASURED" else "",
            codex.get("reason") or ("no Codex rollout found" if part_b == "NOT-MEASURED" else "")) if x)
    return result(status, observed, reason, parts={"transcript_path": part_a, "agent_message": part_b})


def m13(raw):
    s = raw.get("static") or static_m13()
    return result("INFO", s)


def analyze(raw):
    recs = raw["records"]
    sid = main_session(recs)
    ts = turns(recs, sid) if sid else []
    if not sid:
        empty = result("NOT-MEASURED", {}, raw.get("abort") or "no hook event was recorded")
        out = {m: dict(empty) for m in ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10", "M11", "M12")}
        out["M8"], out["M9"] = m8(raw), m9(raw)
        out["M12"], out["M13"] = m12(raw), m13(raw)
        return out
    return {"M1": m1(recs, sid), "M2": m2(raw), "M3": m3(recs, raw), "M4": m4(recs, raw),
            "M5": m5(recs, raw, ts), "M6": m6(recs, ts), "M7": m7(raw, ts), "M8": m8(raw), "M9": m9(raw),
            "M10": m10(ts), "M11": m11(recs, ts), "M12": m12(raw), "M13": m13(raw)}


def decisions(m):
    """Outcome -> branch. Anything but PASS selects the fallback (final-plan.md Step 0)."""
    ok = lambda key: m[key]["status"] == "PASS"
    parts3 = m["M3"].get("parts") or {}
    ingest = parts3.get("ingest") == "PASS"
    m2_fail, ingest_fail = m["M2"]["status"] == "FAIL", parts3.get("ingest") == "FAIL"
    m6 = m["M6"]["observed"] if isinstance(m["M6"].get("observed"), dict) else {}
    req, auto = m6.get("requested") or {}, m6.get("auto") or {}
    s13 = m["M13"]["observed"]
    bash_max = s13.get("bash_max_timeout_ms_setting")
    return {
        # selected by results that can fail: M1 (payload keys) and M3 ingest (per-event cost)
        "CAP_TOOL_START": ok("M1") and ingest,
        "REGISTER_PRETOOLUSE": ok("M1") and ingest,
        "HOOK_INGEST": ingest,
        "BUILD_G5": ok("M2"),
        # stop only on two measured FAILs; anything else without a mid-turn path is inconclusive
        "STOP_BEFORE_G1": m2_fail and ingest_fail,
        # M2 or M3 ingest unmeasured: the run cannot decide the mid-turn path (impl scope p1r5 item 1)
        "INCONCLUSIVE": m["M2"]["status"] == "NOT-MEASURED" or parts3.get("ingest") == "NOT-MEASURED",
        "HOOK_ASYNC": (m["M3"]["observed"] or {}).get("async") == "HONOURED",
        "CHILD_EVENT_KEY": m["M4"].get("child_key") if ok("M4") else None,
        "CAP_SUBAGENTS": ok("M5"),
        "AGENT_ID_PATH": m["M5"].get("agent_id_path") if ok("M5") else None,
        "CAP_BG_REQUESTED": req.get("status") == "PASS",
        "CAP_BG_AUTO": auto.get("status") == "PASS",
        "BG_LAUNCH_ID_PATH": {"requested": req.get("launch_id_path"), "auto": auto.get("launch_id_path")},
        "FINAL_DEDUPE": "equality" if ok("M7") else "equality-or-containment",
        # M8 is INFO while its status-line part is NOT-MEASURED (ruling R2): churn is not used and no
        # quiet window is set; phase 2 uses the plan's no-churn fallback windows (impl scope p1r4 item 3)
        "CAP_PANE_CHURN": False,
        "PANE_QUIET_S": None,
        "CAP_AGENT_EXIT": ok("M9"),
        "AGENT_EXIT_SHELLS": m["M9"].get("shells") if ok("M9") else None,
        "WORK_HARNESS_TAGS": sorted({"task-notification", "agent-message"} | set(m["M10"].get("proved_tags") or [])),
        "STALE_TOOL_CLEAR": "stop",
        "CODEX_MID_TEXT": ok("M12"),
        "TOOL_OPEN_MAX_S": (bash_max // 1000 + 300) if bash_max else 900,
        "STAGE_WAIT_MAX_S": s13.get("stall_table_max_s") or 21600,
        "INFLIGHT_MAX_S": s13.get("longest_background_agent_s") or 7200,
        "UNMEASURED_CONSTANTS": sorted(k for k, v in (("TOOL_OPEN_MAX_S", bash_max),
                                                       ("INFLIGHT_MAX_S", s13.get("longest_background_agent_s"))) if not v),
    }


def inconclusive_reasons(raw, measured):
    """Any one makes the run INCONCLUSIVE (exit 3, nothing on the committed evidence path)."""
    reasons = []
    if raw.get("abort"):
        reasons.append("aborted: %s" % raw["abort"])
    if raw.get("agent_exited_early"):
        reasons.append("the agent exited before the script finished")
    refused = [e["name"] for e in raw.get("scenarios", []) if e.get("prompt") and not e.get("accepted")]
    if refused:
        reasons.append("prompts not accepted: %s" % ", ".join(refused))
    unstopped = [e["name"] for e in raw.get("scenarios", []) if e.get("prompt") and e.get("accepted")
                 and not e.get("stopped")]
    if unstopped:
        reasons.append("prompts accepted but not stopped: %s" % ", ".join(unstopped))
    if not raw.get("completed"):
        reasons.append("the scripted session did not complete")
    if measured["M2"]["status"] == "NOT-MEASURED":
        reasons.append("M2 NOT-MEASURED: %s" % measured["M2"].get("reason"))
    if (measured["M3"].get("parts") or {}).get("ingest") == "NOT-MEASURED":
        reasons.append("M3 ingest NOT-MEASURED: %s" % measured["M3"].get("reason"))
    return reasons


STATED_LIMITS = (
    ("CAP_SUBAGENTS", "Background agents after the main Stop are not tracked: Idle while one runs, stated on the line (C6 ruling 3)."),
    ("CAP_BG_REQUESTED", "Requested background commands are not tracked: Idle while one runs, stated on the line (C6 ruling 3)."),
    ("CAP_BG_AUTO", "Auto-backgrounded commands are not tracked: Idle while one runs, stated on the line (C6 ruling 3)."),
    ("CAP_PANE_CHURN", "Pane-screen churn is not used as a working signal: its status-line part is not measured "
                       "(no statusLine in the probe, ruling R2); phase 2 uses the plan's no-churn fallback windows."),
)


def public_summary(raw, measured, decided, meta):
    human = ["%s: %s" % (k, v.get("reason")) for k, v in sorted(measured.items()) if v["status"] == "HUMAN-REQUIRED"]
    return {
        "schema": SCHEMA, "ran_at": meta["ran_at"], "versions": meta["versions"], "model": MODEL,
        "wall_clock_s": meta["wall_clock_s"], "cost_bound": COST_BOUND, "isolation_contract": ISOLATION_CONTRACT,
        "statusline_sha256": meta.get("statusline_sha256"),
        "extra_settings_loaded": raw.get("extra_settings_loaded"),
        "completed": bool(raw.get("completed")) and all(
            e.get("accepted") and e.get("stopped") for e in raw.get("scenarios", []) if e.get("prompt")),
        "prompts": [{"name": e["name"], "accepted": bool(e.get("accepted")), "stopped": bool(e.get("stopped")),
                     "completion": e.get("completion", "stop")}
                    for e in raw.get("scenarios", []) if e.get("prompt")],
        "inconclusive_reasons": inconclusive_reasons(raw, measured),
        "scenario_log": [{k: v for k, v in e.items()
                          if k in ("name", "accepted", "stopped", "trust_dialog_answered", "trust_default",
                                   "trust_keys", "command_proved_running", "escape_sent")}
                         for e in raw.get("scenarios", [])],
        "measurements": measured, "decisions": decided,
        "stated_limits": [text for key, text in STATED_LIMITS if not decided[key]],
        "stop_rule": {"triggered": decided["STOP_BEFORE_G1"], "inconclusive": decided["INCONCLUSIVE"],
                      "rule": "M2 and M3 ingest both measured and both FAIL: stop before G1 and run forge ask; "
                              "M2 or M3 ingest NOT-MEASURED, or the script incomplete: inconclusive, rerun"},
        "not_measured": {k: v.get("reason") for k, v in measured.items() if v["status"] == "NOT-MEASURED"},
        "human_required": human,
        "outcome_contract": [{"id": i, "pass_criterion": c, "pass_branch": p, "fallback_branch": f}
                             for i, c, p, f in OUTCOME_CONTRACT],
        "residue": meta.get("residue", []),
    }


def render_markdown(summary):
    lines = ["# G0 evidence — orchestrator live activity", "",
             "Generated by `tests/forge-orchestrator/live_activity_probe.py` at %s. Versions: %s. Model: %s. "
             "Wall clock: %s s." % (summary["ran_at"], json.dumps(summary["versions"], sort_keys=True),
                                    summary["model"], summary["wall_clock_s"]), "",
             "## Isolation contract", "", summary["isolation_contract"], "", "## Cost bound", "",
             summary["cost_bound"], "", "## Measurements", "",
             "| ID | Status | Pass criterion | Branch selected |", "|---|---|---|---|"]
    for row in summary["outcome_contract"]:
        m = summary["measurements"][row["id"]]
        branch = row["pass_branch"] if m["status"] == "PASS" else (
            "recorded" if m["status"] == "INFO" else row["fallback_branch"])
        lines.append("| %s | %s | %s | %s |" % (row["id"], m["status"], row["pass_criterion"], branch))
    lines += ["", "## Branch-decision table", "", "| Constant | Value |", "|---|---|"]
    lines += ["| `%s` | `%s` |" % (k, json.dumps(v)) for k, v in sorted(summary["decisions"].items())]
    lines += ["", "## Stop rule", "", "%s — %s." % ("TRIGGERED" if summary["stop_rule"]["triggered"] else "not triggered",
                                                  summary["stop_rule"]["rule"]), "",
              "## Stated limits (C6 ruling 3)", ""]
    lines += ["- " + s for s in summary["stated_limits"]] or ["- none"]
    lines += ["", "## Not measured", ""]
    lines += ["- %s: %s" % (k, v) for k, v in sorted(summary["not_measured"].items())] or ["- none"]
    lines += ["", "## Human required", ""] + (["- " + h for h in summary["human_required"]] or ["- none"])
    lines += ["", "## Residue outside the scratch root", ""] + (["- " + r for r in summary["residue"]] or ["- none"])
    lines += ["", "## Observed values", "", "```json", json.dumps(summary["measurements"], indent=2, sort_keys=True), "```", ""]
    return "\n".join(lines)


def assert_public(text):
    for needle in (str(Path.home()), tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir())):
        if needle and needle in text:
            raise Refused("evidence would contain a local path")


def write_evidence(out, summary):
    """Publish the pair as one unit: both staged, then md renamed, then json (the commit marker).

    A g0-evidence.json that exists is never overwritten. A g0-evidence.md without its json is a
    partial pair left by a crash between the two renames; it is replaced.
    """
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    text = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    md = render_markdown(summary)
    assert_public(text)
    assert_public(md)
    final_json, final_md = out / "g0-evidence.json", out / "g0-evidence.md"
    if final_json.exists():
        raise FileExistsError(str(final_json))
    stage = Path(tempfile.mkdtemp(prefix=".g0-staging-", dir=out))
    try:
        (stage / "g0-evidence.json").write_text(text)
        (stage / "g0-evidence.md").write_text(md)
        os.replace(stage / "g0-evidence.md", final_md)
        os.replace(stage / "g0-evidence.json", final_json)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return [final_json, final_md]


# --------------------------------------------------------------------------- entry points
class Guard:
    """Owns everything the probe allocates. Signal handlers are installed before any allocation."""
    SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

    def __init__(self, keep=False):
        self.keep, self.sb, self.tmux, self.old = keep, None, None, {}

    def __enter__(self):
        def handler(signum, frame):
            raise Interrupted(signum)
        self.old = {s: signal.signal(s, handler) for s in self.SIGNALS}
        return self

    def __exit__(self, kind, value, tb):
        try:
            if self.tmux is not None:
                self.tmux.kill()
            if self.sb is not None and not self.keep:
                shutil.rmtree(self.sb["scratch"], ignore_errors=True)
        finally:
            for s, h in self.old.items():
                signal.signal(s, h)
        return False


def pause(args, point, sb):
    """Test hook: announce the scratch root and wait, so a test can signal at a known point."""
    if getattr(args, "pause_after", None) == point:
        Path(args.ready_file).write_text(json.dumps({"scratch": str(sb["scratch"]), "socket": str(sb["socket"])}))
        time.sleep(60)


def prepare(args, guard):
    claude = args.claude or shutil.which("claude")
    tmux_bin = shutil.which("tmux")
    if not claude or not tmux_bin:
        raise Refused("claude and tmux are required")
    codex = None if getattr(args, "no_codex", False) else (getattr(args, "codex", None) or shutil.which("codex"))
    sb = build_sandbox(claude, codex, guard)
    base = scrubbed_env()
    sb["pane_env"] = base
    tmux = guard.tmux = Tmux(tmux_bin, sb["socket"], base)
    pane = tmux.start(sb["session"], sb["root"], getattr(args, "wall_cap", WALL_CAP_S) + getattr(args, "deadline_grace", DEADLINE_GRACE_S))
    if os.path.realpath(pane["session_path"]) != str(sb["root"]):
        raise Refused("tmux session path is not the scratch root")
    meta = "\t".join([pane["pane_index"], pane["session_name"], str(sb["root"]), pane["window_panes"],
                      pane["session_id"], pane["session_created"]])
    env = adapter_env(base, meta, "%s,%s,0" % (pane["socket_path"], pane["pid"]), pane["pane_id"])
    sb["capture_cfg"] = write_capture_config(sb, env)
    sb["capture_extra_cfg"] = write_capture_config(sb, env, name="capture-extra.json", evidence=sb["hooks_extra"])
    display = display_settings()
    settings = write_settings(sb, display)
    confine(sb, sb["capture_cfg"], settings, env, pane)
    confine(sb, sb["capture_extra_cfg"], settings, env, pane)
    sb["display"] = display
    return sb, tmux, pane, env


def self_check(sb):
    """One synthetic UserPromptSubmit through capture -> real hook; both must land in scratch."""
    payload = {"hook_event_name": "UserPromptSubmit", "session_id": "g0-self-check",
               "prompt": "G0 self check", "transcript_path": ""}
    subprocess.run([sys.executable, str(sb["bin"] / "hook_capture.py"), str(sb["capture_cfg"])],
                   input=json.dumps(payload), text=True, capture_output=True, env=sb["pane_env"], timeout=30)
    recorded = list(sb["hooks"].glob("*.json"))
    wrote = [p for p in (sb["root"] / ".dev").rglob("*") if p.is_file()]
    for p in recorded:
        p.unlink()
    if not recorded:
        raise Refused("self check: the capture recorded nothing")
    if not wrote:
        raise Refused("self check: the real hook wrote nothing into the scratch root")
    return {"capture_records": len(recorded), "scratch_hook_files": len(wrote)}


def cmd_dry_run(args):
    with Guard() as guard:
        sb, tmux, pane, env = prepare(args, guard)
        pause(args, "prepare", sb)
        check = self_check(sb)
        print(json.dumps({"dry_run": True, "scratch": str(sb["scratch"]), "socket": str(sb["socket"]),
                          "launch": shlex.join(launch_argv(sb)), "allow": ALLOW,
                          "hook_events": list(PROJECT_EVENTS + EXTRA_EVENTS),
                          "display_keys": sorted(sb["display"]), "self_check": check,
                          "scenarios": ["s1", "s2", "s3", "s4", "s5", "s6", "m8", "exit", "codex"],
                          "wall_cap_s": WALL_CAP_S, "cost_bound": COST_BOUND}, indent=2))
    return EXIT_DONE


def collect_raw(sb, recs, sampler, driver, abort):
    blocks = read_transcript(sampler.transcript) if sampler.transcript else None
    return {"token": sb["token"], "records": recs, "screens": sampler.screens, "sizes": sampler.sizes,
            "transcript_blocks": blocks, "scenarios": driver.log, "abort": abort and abort[1],
            "abort_code": abort and abort[0],
            "completed": driver.completed and abort is None, "agent_exited_early": driver.agent_exited,
            "extra_settings_loaded": any(sb["hooks_extra"].glob("*.json")),
            "async": [json.loads(p.read_text()) for p in sorted(sb["async"].glob("async-*.json"))],
            "static": static_m13()}


def run_session(args, sb, tmux, pane):
    """The Claude session. Returns (records, sampler, driver, abort), abort = None or (code, reason);
    raises LaunchFailed. The wall-clock cap is never time-scaled: it is a failure bound, not pacing."""
    scale = args.time_scale
    records = Records(sb["hooks"])
    sampler = Sampler(tmux, pane["pane_id"], scale)
    driver = Driver(tmux, pane["pane_id"], records, sampler, scale, time.monotonic() + args.wall_cap)
    driver.raw_dir = sb["raw"]
    abort = None
    sampler.start()
    try:
        start_agent(driver, tmux, sb)
        pause(args, "launch", sb)
        # Preflight: the first turn must be accepted and reach its Stop within FIRST_TURN_S, else stop
        # at once (inconclusive, phase launch).
        try:
            try:
                driver.prompt("first", "G0-%s-S0. Reply with exactly: READY" % sb["token"], seconds=FIRST_TURN_S)
            except Deadline:
                raise ScriptAborted("wall-cap", "wall-clock cap reached during the first turn")
        except ScriptAborted as exc:
            screen = tmux("capture-pane", "-p", "-t", pane["pane_id"], check=False)
            (sb["raw"] / "startup-screen.txt").write_text(screen)
            raise LaunchFailed("preflight: %s" % exc, exc.code)
        try:
            only = set(args.scenarios.split(",")) if args.scenarios else None
            scenarios(driver, sb["token"], only)
        except Deadline:
            abort = ("wall-cap", "wall-clock cap reached")
        except ScriptAborted as exc:
            abort = (exc.code, str(exc))
    finally:
        sampler.stop_event.set()
        sampler.join(timeout=5)
        tmux.kill()
    return records.all(), sampler, driver, abort


def inconclusive_code(raw):
    """The machine-readable reason of a session-phase INCONCLUSIVE: the abort's code, else what was missing."""
    prompts = [e for e in raw.get("scenarios", []) if e.get("prompt")]
    if raw.get("abort_code"):
        return raw["abort_code"]
    if raw.get("agent_exited_early"):
        return "agent-exited"
    if any(not e.get("accepted") for e in prompts):
        return "prompt-not-accepted"
    if any(not e.get("stopped") for e in prompts):
        return "prompt-not-stopped"
    return "script-incomplete" if not raw.get("completed") else "measurement-not-taken"


def inconclusive(sb, guard, phase, reason, code, human=False):
    """Nothing goes to --out; the scratch root (raw records, any diagnostic evidence) is kept and printed."""
    guard.keep = True
    print(json.dumps({"status": "INCONCLUSIVE", "exit": EXIT_INCONCLUSIVE, "phase": phase, "reason": reason,
                      "reason_code": code, "human_required": human, "evidence_written": False, "raw_kept": str(sb["raw"]),
                      "next": "probe inconclusive - rerun"}))
    return EXIT_INCONCLUSIVE


def cmd_run(args):
    started = time.time()
    with Guard(keep=args.keep) as guard:
        sb, tmux, pane, env = prepare(args, guard)
        pause(args, "prepare", sb)
        self_check(sb)
        try:
            recs, sampler, driver, abort = run_session(args, sb, tmux, pane)
        except LaunchFailed as exc:
            return inconclusive(sb, guard, "launch", str(exc), exc.code, human=True)
        raw = collect_raw(sb, recs, sampler, driver, abort)
        raw["replay"] = replay_worker(sb, recs, repeats=args.replay_repeats)
        codex = run_codex(sb, sb["codex"]) if not args.no_codex else {"ran": False, "reason": "--no-codex"}
        if codex.get("rollout"):
            codex["rollout_kinds"] = codex_rollout_order(codex["rollout"])
        raw["codex"] = codex
        raw["versions"] = {"claude": version(sb["claude"]), "codex": codex.get("version"),
                           "tmux": version(shutil.which("tmux"))}
        (sb["raw"] / "raw.json").write_text(json.dumps(raw, default=str))   # saved before any analysis
        try:
            measured = analyze(raw)
            decided = decisions(measured)
            meta = {"ran_at": iso(started), "wall_clock_s": round(time.time() - started, 1),
                    "versions": raw["versions"],
                    "residue": list(RESIDUE[:4]) + ([RESIDUE[4]] if codex.get("ran") else [])}
            summary = public_summary(raw, measured, decided, meta)
        except Exception as exc:        # a 30-minute run is never lost to an analyser bug (p1r4 item 5)
            return inconclusive(sb, guard, "analysis", "analysis failed: %s; rerun `analyze --raw %s`"
                                % (type(exc).__name__, sb["raw"]), "analysis-failed")
        if summary["inconclusive_reasons"]:
            write_evidence(sb["scratch"] / "evidence", summary)     # diagnostic only, never --out
            return inconclusive(sb, guard, "session", "; ".join(summary["inconclusive_reasons"]),
                                inconclusive_code(raw))
        for p in write_evidence(args.out, summary):
            print(p)
        if args.keep:
            print("raw kept:", sb["raw"])
        return EXIT_STOP_RULE if decided["STOP_BEFORE_G1"] else EXIT_DONE


def cmd_analyze(args):
    def stop(reason, code):
        print(json.dumps({"status": "INCONCLUSIVE", "exit": EXIT_INCONCLUSIVE, "phase": "analysis",
                          "reason": reason, "reason_code": code, "evidence_written": False, "next": "probe inconclusive - rerun"}))
        return EXIT_INCONCLUSIVE
    try:
        raw = json.loads((Path(args.raw) / "raw.json").read_text())
        measured = analyze(raw)
        decided = decisions(measured)
        summary = public_summary(raw, measured, decided, {"ran_at": iso(), "wall_clock_s": None,
                                                         "versions": raw.get("versions") or {},
                                                         "residue": list(RESIDUE)})
    except Exception as exc:           # one line, never a traceback (p1r6 item 3)
        return stop("analysis failed: %s: %s" % (type(exc).__name__, str(exc).splitlines()[0][:200] if str(exc) else ""),
                    "analysis-failed")
    if summary["inconclusive_reasons"]:     # same gate as run: nothing reaches --out
        return stop("; ".join(summary["inconclusive_reasons"]), inconclusive_code(raw))
    for p in write_evidence(args.out, summary):
        print(p)
    return EXIT_STOP_RULE if decided["STOP_BEFORE_G1"] else EXIT_DONE


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    dry = sub.add_parser("dry-run", help="build and check the sandbox; launch no agent")
    dry.add_argument("--claude")
    run = sub.add_parser("run", help="run the real probe (coding stage, under its infra lock)")
    run.add_argument("--claude")
    run.add_argument("--codex")
    run.add_argument("--no-codex", action="store_true")
    run.add_argument("--out", default=str(DEFAULT_OUT))
    run.add_argument("--keep", action="store_true", help="keep the scratch root (raw records, startup screen)")
    for p in (dry, run):     # test hooks, hidden from --help
        p.add_argument("--pause-after", choices=("prepare", "launch"), help=argparse.SUPPRESS)
        p.add_argument("--ready-file", help=argparse.SUPPRESS)
        p.add_argument("--wall-cap", type=float, default=WALL_CAP_S, help=argparse.SUPPRESS)
        p.add_argument("--deadline-grace", type=float, default=DEADLINE_GRACE_S, help=argparse.SUPPRESS)
    run.add_argument("--time-scale", type=float, default=1.0, help=argparse.SUPPRESS)
    run.add_argument("--scenarios", help=argparse.SUPPRESS)
    run.add_argument("--replay-repeats", type=int, default=10, help=argparse.SUPPRESS)
    ana = sub.add_parser("analyze", help="re-analyse a raw directory kept with --keep")
    ana.add_argument("--raw", required=True)
    ana.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    try:
        return {"dry-run": cmd_dry_run, "run": cmd_run, "analyze": cmd_analyze}[args.command](args)
    except Refused as exc:
        print("G0 probe refused: %s" % exc, file=sys.stderr)
        return EXIT_REFUSED
    except Interrupted as exc:
        print("G0 probe interrupted by signal %s; cleaned up" % exc.args[0], file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
