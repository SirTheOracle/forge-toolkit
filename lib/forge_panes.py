#!/usr/bin/env python3
"""forge_panes — is every pane of a forge session at its input prompt?

headless-start-update-prompts Phase 2 (final-plan.md steps 8, 9, 11). `forge panes-ready`
(bin/forge cmd_panes_ready) is the only caller of `ready`; bin/forge-start and
`forge pane-relaunch` reach it through that verb.

Per pane, process facts come from tmux and ps; screen facts come ONLY from
`forge-bridge pane-state`, which prints exactly what `_worker_health` returns
(idle|busy|prompting|unknown). There is no second screen classifier here.

States: idle, busy, prompting, starting, unrecognised, exited, dead.
  dead          the pane is missing
  exited        the pane's foreground is a shell and no `forge codex-launch` wrapper runs under it
  starting      the foreground is a shell (or the forge wrapper) with a live `forge codex-launch`
                descendant — the launch preflight (codex-doctor) is still running
  unrecognised  a CLI is alive and the classifier said `unknown`
ONLY `idle` is ever printed or counted as ready.

Test seams: FORGE_TMUX_BIN, FORGE_BRIDGE_BIN, FORGE_PANES_PS_FIXTURE (a file of
`pid ppid command` lines used instead of ps), FORGE_PANES_READY_INTERVAL_S (poll interval).
"""
import argparse
import ast
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[1]
SEATS = ((0, "claude"), (1, "claude-opus"), (2, "claude-sonnet"), (3, "codex-a"), (4, "codex-b"))
WORKERS = tuple(seat for idx, seat in SEATS if idx)
SHELLS = {"bash", "zsh", "sh", "fish", "dash", "ksh", "tcsh", "csh", "login"}
NOT_UP = {"unrecognised", "exited", "dead"}
# A Claude pane shorter than this does not draw the status line the readiness classifier keys on.
MIN_PROMPT_ROWS = 12
EXCERPT_LINES = 12
EXCERPT_LINE_MAX = 200
EXCERPT_MAX = 2000
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
RECORD_STATE = "panes-not-ready"
# Step 9 / review B1: there is no single-pane restart on the qualified route. Verified at
# 6fa2532: bin/forge-orchestrator-host main() offers start, spawn, populate, admit, route,
# guard, recover, legacy-ensure, hook, observe, rollout; `recover` only disposes an
# interrupted preparation (recover_launch requires state "preparing"). `forge pane-relaunch`
# refuses qualified-route sessions (ruling 6 was not widened). So the remedy says so plainly.
QUALIFIED_REMEDY = ("No single-pane relaunch exists for a qualified-route session: forge pane-relaunch "
                    "refuses this route and forge-orchestrator-host has no per-pane restart. Stop "
                    "session {session} and start it again to relaunch its panes.")


def tmux_bin():
    return os.environ.get("FORGE_TMUX_BIN") or "tmux"


def bridge_bin():
    return os.environ.get("FORGE_BRIDGE_BIN") or os.path.expanduser("~/bin/forge-bridge")


def run(argv, timeout=10, env=None):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
    except (OSError, subprocess.SubprocessError):
        return None


def install_mode(override=None):
    if override:
        return override
    try:
        record = json.loads((Path.home() / ".config/forge/install.json").read_text())
        if record.get("schema") == "forge-install/1" and record.get("mode") == "claude-only":
            return "claude-only"
    except (OSError, ValueError, AttributeError):
        pass
    return "claude+codex"


def roster(session, *, tmux=None, timeout=10, env=None):
    """Read only the target session. Missing it is distinct from a failed read."""
    target = session if re.fullmatch(r"\$[0-9]+", session) else "=" + session
    cp = run([tmux or tmux_bin(), "show-environment", "-t", target, "FORGE_WORKERS"],
             timeout=timeout, env=env)
    if cp is not None:
        value = cp.stdout.rstrip("\n")
        if cp.returncode == 0 and value == "-FORGE_WORKERS":
            return WORKERS
        if (cp.returncode == 1 and not value
                and cp.stderr.strip() == "unknown variable: FORGE_WORKERS"):
            return WORKERS
        if cp.returncode == 0 and value.startswith("FORGE_WORKERS="):
            value = value[len("FORGE_WORKERS="):]
            workers = tuple(value.split(","))
            if all(w in WORKERS for w in workers) and len(set(workers)) == len(workers):
                return workers
            raise ValueError("ROSTER_INVALID %s %r" % (session, value))
    raise ValueError("ROSTER_INVALID %s unreadable" % session)


def current_session(root=None):
    pane = os.environ.get("TMUX_PANE")
    if pane:
        cp = run([tmux_bin(), "display-message", "-p", "-t", pane, "#{session_name}"])
        if cp is None or cp.returncode or not cp.stdout.strip():
            raise ValueError("ROSTER_INVALID current-pane unreadable")
        return cp.stdout.strip()
    if not root:
        return None
    cp = run([tmux_bin(), "-u", "list-sessions", "-F", "#{session_name}\t#{session_path}"])
    if cp is None or cp.returncode:
        return None
    sessions = []
    for line in cp.stdout.splitlines():
        fields = line.split("\t", 1)
        if len(fields) == 2 and os.path.realpath(fields[1]) == os.path.realpath(root):
            sessions.append(fields[0])
    if len(sessions) > 1:
        raise ValueError("ROSTER_INVALID %s ambiguous session" % root)
    return sessions[0] if sessions else None


def list_panes(session):
    """pane_index -> {pid, command, worker, provider, absent, height}; None when tmux cannot list it.

    Qualified to the forge window explicitly (window 0, the same constant bin/forge-bridge's
    WINDOW uses): `tmux list-panes -t <session>` with no window lists only the session's
    currently *active* window, so a second tmux window (e.g. an operator's own `Ctrl-b c`)
    would make every forge pane outside it read as missing -> classify() -> "dead"."""
    # -u: tmux >= 3.6 rewrites tabs to "_" under a non-UTF-8 locale (test_tmux_locale.py).
    cp = run([tmux_bin(), "-u", "list-panes", "-t", "%s:0" % session, "-F",
              "#{pane_index}\t#{pane_pid}\t#{pane_current_command}\t#{@forge-worker}\t#{@forge-provider}\t#{@forge-absent}"
              "\t#{pane_height}"])
    if cp is None or cp.returncode != 0:
        return None
    panes = {}
    for line in cp.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 5 or not parts[0].isdigit():
            continue
        height = parts[6] if len(parts) > 6 else ""
        panes[int(parts[0])] = {"pid": parts[1], "command": parts[2], "worker": parts[3], "provider": parts[4],
                                "absent": len(parts) > 5 and parts[5] == "1",
                                "height": int(height) if height.isdigit() else None}
    return panes


def process_table():
    """pid -> (ppid, command) from one ps call; None when ps cannot be read."""
    fixture = os.environ.get("FORGE_PANES_PS_FIXTURE")
    if fixture:
        try:
            text = Path(fixture).read_text()
        except OSError:
            return None
    else:
        cp = run(["/bin/ps", "-axww", "-o", "pid=,ppid=,command="])
        if cp is None or cp.returncode != 0:
            return None
        text = cp.stdout
    table = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            table[parts[0]] = (parts[1], parts[2] if len(parts) > 2 else "")
    return table


def has_launch_wrapper(table, pane_pid):
    """True when a `forge codex-launch` process runs anywhere under the pane process (review M4)."""
    children = {}
    for pid, (ppid, _command) in table.items():
        children.setdefault(ppid, []).append(pid)
    stack, seen = list(children.get(str(pane_pid), [])), set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        if "codex-launch" in table[pid][1]:
            return True
        stack.extend(children.get(pid, []))
    return False


def kind_for(idx, pane):
    """idle-prompts.yml key for a pane: the orchestrator pane reads with its provider's family."""
    if idx == 0:
        return "codex-a" if (pane or {}).get("provider") == "codex" else "claude-opus"
    return dict(SEATS)[idx]


def pane_state(session, idx, kind):
    cp = run([bridge_bin(), "pane-state", "--session", session, "--pane", str(idx), "--kind", kind], timeout=20)
    out = cp.stdout.strip() if cp is not None and cp.returncode == 0 else ""
    return out if out in ("idle", "busy", "prompting") else "unknown"


def classify(session, panes, table, indices=None, *, skip_absent=False):
    """One poll. Process facts first: a shell foreground is never read through the screen, so a
    CLI that exited and left its last footer on screen can never read as idle."""
    states = []
    for idx, seat in SEATS:
        if indices is not None and idx not in indices:
            continue
        pane = panes.get(idx) if panes is not None else None
        if pane is None:
            states.append({"idx": idx, "worker": seat, "state": "dead"})
            continue
        if skip_absent and idx in (3, 4) and pane.get("absent"):
            continue
        worker = pane.get("worker") or seat
        command = os.path.basename((pane.get("command") or "").lstrip("-"))
        if command in SHELLS or command == "forge":
            if table is None:
                state = "unrecognised"
            elif has_launch_wrapper(table, pane.get("pid")):
                state = "starting"
            else:
                state = "exited"
        else:
            health = pane_state(session, idx, kind_for(idx, pane))
            state = "unrecognised" if health == "unknown" else health
        states.append({"idx": idx, "worker": worker, "state": state})
    return states


def _redactor():
    """SECRETS/KV read from bin/forge-cc-hook, the lockstep master — never a fourth copy
    (tests/forge-bridge T-ANS-NO-FOURTH-REDACT counts the copies in bin/). None => no excerpt."""
    try:
        tree = ast.parse((TOOLKIT / "bin/forge-cc-hook").read_text())
        found = {}
        for node in tree.body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ("SECRETS", "KV")):
                found[node.targets[0].id] = re.compile(ast.literal_eval(node.value.args[0]))
        secrets, kv = found["SECRETS"], found["KV"]
    except Exception:
        return None

    def redact(text):
        text = secrets.sub("«redacted»", text or "")
        return kv.sub(r"\1\2«redacted»", text)
    return redact


def redactor():
    """Return the shared screen-text redactor, or None when unavailable."""
    return _redactor()


def excerpt(session, idx, redact):
    """Last <=12 non-blank visible lines, ANSI-stripped, redacted, capped."""
    if redact is None:
        return ""
    cp = run([tmux_bin(), "capture-pane", "-p", "-t", "%s:0.%d" % (session, idx)])
    if cp is None or cp.returncode != 0:
        return ""
    lines = [ANSI.sub("", line).rstrip() for line in cp.stdout.splitlines()]
    lines = [line[:EXCERPT_LINE_MAX] for line in lines if line.strip()][-EXCERPT_LINES:]
    text = redact("\n".join(lines))
    return text[-EXCERPT_MAX:]


def record_path(root, session):
    return Path(root) / ".dev" / "attention" / ("spawn-%s-%s.json" % (session, RECORD_STATE))


def relaunch_command(session, idx, route):
    return None if route == "qualified" else "forge pane-relaunch --session %s --pane %d" % (session, idx)


def write_record(root, session, route, bad):
    path = record_path(root, session)
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {"schema": "cc-spawn/1", "event": "spawn-state", "session": session, "root": str(root),
           "state": RECORD_STATE,
           "detail": "; ".join("%d %s %s" % (p["idx"], p["worker"], p["state"]) for p in bad),
           "emitted_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "route": route, "panes": bad}
    if route == "qualified":
        rec["remedy"] = QUALIFIED_REMEDY.format(session=session)
    tmp = path.with_name(path.name + ".tmp.%d" % os.getpid())
    tmp.write_text(json.dumps(rec, indent=2))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return path


def remove_record(root, session):
    try:
        record_path(root, session).unlink()
    except FileNotFoundError:
        pass


def detect_route(panes):
    """A qualified populate stamps @forge-provider on pane 0 (forge-orchestrator-host
    populate_launch); a legacy forge-start never does."""
    return "qualified" if (panes or {}).get(0, {}).get("provider") else "legacy"


def existing_bad(root, session, exclude):
    """Entries of the current not-ready record for panes NOT in `exclude` (merge on --pane)."""
    try:
        rec = json.loads(record_path(root, session).read_text())
    except (OSError, ValueError):
        return []
    return [p for p in (rec.get("panes") or []) if isinstance(p, dict) and p.get("idx") not in exclude]


def cmd_ready(args):
    if args.clear_only and not record_path(args.root, args.session).exists():
        return 0          # ENSURE (step 11) only ever removes a record; none exists, nothing to read
    # --pane (repeatable): read only these seats — `forge pane-relaunch` re-checks the one pane it
    # relaunched, so a busy sibling neither delays it nor raises a false record.
    indices = set(args.pane) if args.pane else None
    timeout = max(0.0, float(args.timeout))
    interval = float(os.environ.get("FORGE_PANES_READY_INTERVAL_S", "2") or 2)
    deadline = time.monotonic() + timeout
    while True:
        panes = list_panes(args.session)
        states = classify(args.session, panes, process_table(), indices, skip_absent=True)
        ready = all(p["state"] == "idle" for p in states)
        if ready or args.clear_only or time.monotonic() >= deadline:
            break
        time.sleep(max(0.05, min(interval, deadline - time.monotonic())))
    route = args.route or detect_route(panes)
    if args.clear_only:
        # ENSURE (step 11): never writes, so a session mid-pipeline cannot raise a false record;
        # removes a resolved one only when no pane is unrecognised, exited or dead.
        if not any(p["state"] in NOT_UP for p in states):
            remove_record(args.root, args.session)
        return 0
    bad = []
    redact = _redactor() if not ready else None
    for p in states:
        if p["state"] == "idle":
            continue
        bad.append(dict(p, excerpt=excerpt(args.session, p["idx"], redact),
                        relaunch=relaunch_command(args.session, p["idx"], route)))
    record = None
    if args.record:
        # With --pane, MERGE: other panes' entries in the existing record are kept; these panes'
        # entries are replaced. The record is removed only when nothing is left in it.
        merged = (existing_bad(args.root, args.session, indices) if indices is not None else []) + bad
        if merged:
            record = str(write_record(args.root, args.session, route, sorted(merged, key=lambda p: p["idx"])))
        else:
            remove_record(args.root, args.session)
    if args.json:
        print(json.dumps({"schema": "forge-panes-ready/1", "session": args.session, "root": str(args.root),
                          "route": route, "ready": ready, "panes": states, "not_ready": bad,
                          "record": record}, sort_keys=True))
    elif ready:
        print("PANES-READY @%s %s" % (args.session, " ".join("%d:%s:idle" % (p["idx"], p["worker"]) for p in states)))
    else:
        print("PANES-NOT-READY @%s %s" % (args.session, " ".join("%d:%s:%s" % (p["idx"], p["worker"], p["state"])
                                                                 for p in bad)))
        for p in bad:
            lines = [line for line in p["excerpt"].splitlines() if line.strip()]
            height = ((panes or {}).get(p["idx"]) or {}).get("height")
            short = ""
            if p["state"] == "unrecognised" and height is not None and height < MIN_PROMPT_ROWS:
                short = " \u2014 pane is only %d rows tall, too short to show its prompt" % height
            print("  pane %d %s (%s): %s%s" % (p["idx"], p["worker"], p["state"],
                                              lines[-1].strip() if lines else "(no screen text)", short))
            if p["relaunch"]:
                print("    relaunch: %s" % p["relaunch"])
        if route == "qualified":
            print("  remedy: %s" % QUALIFIED_REMEDY.format(session=args.session))
    return 0 if ready else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forge panes-ready")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("roster", "absent"):
        command = sub.add_parser(name)
        command.add_argument("session")
    current = sub.add_parser("current-roster")
    current.add_argument("--root")
    mode = sub.add_parser("install-mode")
    mode.add_argument("override", nargs="?", choices=("claude-only", "claude+codex"))
    sub.add_parser("settings-arg")
    ready = sub.add_parser("ready")
    ready.add_argument("--session", required=True)
    ready.add_argument("--root", required=True)
    ready.add_argument("--timeout", default="0")
    ready.add_argument("--route", choices=("legacy", "qualified"))
    ready.add_argument("--record", action="store_true")
    ready.add_argument("--json", action="store_true")
    ready.add_argument("--clear-only", action="store_true")
    ready.add_argument("--pane", type=int, action="append", choices=range(5))
    args = parser.parse_args(argv)
    if args.cmd == "install-mode":
        print(install_mode(args.override))
        return 0
    if args.cmd == "settings-arg":
        settings = Path.home() / ".config/forge/claude-pane-settings.json"
        if settings.is_file():
            print(" --settings " + shlex.quote(str(settings)))
        return 0
    if args.cmd in ("roster", "absent", "current-roster"):
        try:
            session = current_session(args.root) if args.cmd == "current-roster" else args.session
            workers = roster(session) if session else WORKERS
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 3
        if args.cmd == "absent":
            for worker in WORKERS:
                if worker not in workers:
                    print(worker)
        else:
            print(",".join(workers))
        return 0
    try:
        float(args.timeout)
    except ValueError:
        parser.error("--timeout must be a number of seconds")
    return cmd_ready(args)


if __name__ == "__main__":
    sys.exit(main())
