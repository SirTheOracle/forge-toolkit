#!/usr/bin/env python3
"""forge_pane_probe — process facts for a pane's CLI, never its screen.

headless-start-update-prompts Phase 3 (final-plan.md steps 15, 16, 20). One pane's tree is
walked from the pane pid; the ONE process whose executable basename is exactly the CLI name
(`codex`, or `claude`) is selected — helpers such as `codex-code-mode-host` never match, and
the pane process itself counts (a packaged host respawns the pane as codex). Its mapped
executable is read with `lsof -a -p <pid> -d txt -Fn` (first `n` row).

  stale      the mapped executable no longer exists (the installed version was replaced)
  ok         it exists
  none       no such CLI process in the pane's tree
  unknown    any probe error; callers never block and never report on it
`managed` (worker Codex panes only) is the broker's ordered needle scan over the live argv;
`False` is information only (`unmanaged`).

Callers: bin/forge-bridge (health, dispatch guard), bin/forge-watch (CODEX-PANE-STALE),
bin/forge (cli-drift, pane-relaunch's in-flight check).

Test seam FORGE_PANE_EXE_FIXTURE: a JSON file
  {"procs": [{"pid": 1, "ppid": 0, "comm": "/bin/zsh", "args": "...", "exe": "/path"}, ...],
   "panes": {"3": 1}, "error": false}
`panes` maps a pane key (the pane index) to the pid that stands in for the live pane pid;
`"error": true` (or an unreadable file) makes every probe fail, i.e. `unknown`.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[1]
# The broker's ordered needle scan (bin/forge-broker inspect_live_codex `required`), minus the
# physical root, which is prepended per call. Parity is pinned by tests/forge-bridge/test_pane_probe.py.
NEEDLES = ("--strict-config", "--sandbox", "workspace-write", "--ask-for-approval", "never",
           "sandbox_workspace_write.network_access=false", "sandbox_workspace_write.writable_roots=[]")
ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
VERSION = re.compile(r"(\d+\.\d+\.\d+)")


class ProbeError(Exception):
    pass


def _fixture():
    path = os.environ.get("FORGE_PANE_EXE_FIXTURE")
    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise ProbeError("fixture unreadable: %s" % exc)
    if not isinstance(data, dict) or data.get("error"):
        raise ProbeError("fixture error")
    return data


def _run(argv, timeout=5):
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=ENV)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProbeError(str(exc))
    if cp.returncode != 0:
        raise ProbeError("%s exited %d" % (os.path.basename(argv[0]), cp.returncode))
    return cp.stdout


def fixture_pane_pid(key, pid):
    fx = _fixture()
    if fx is not None and key is not None:
        mapped = (fx.get("panes") or {}).get(str(key))
        if mapped is not None:
            return str(mapped)
    return str(pid)


def process_table():
    """pid -> (ppid, comm). One ps call. Raises ProbeError."""
    fx = _fixture()
    if fx is not None:
        return {str(p["pid"]): (str(p.get("ppid", "")), str(p.get("comm", ""))) for p in fx.get("procs", [])}
    table = {}
    for line in _run(["/bin/ps", "-axww", "-o", "pid=,ppid=,comm="]).splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            table[parts[0]] = (parts[1], parts[2])
    return table


def cli_process(table, pane_pid, cli="codex"):
    """The one process in the pane's tree whose executable basename is exactly `cli`.
    Breadth-first from the pane process itself; the shallowest match wins; a tie is an error."""
    children = {}
    for pid, (ppid, _comm) in table.items():
        children.setdefault(ppid, []).append(pid)
    level, seen, depth = [str(pane_pid)], set(), 0
    while level and depth < 64:
        hits = sorted(p for p in level if p in table and os.path.basename(table[p][1]) == cli)
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise ProbeError("ambiguous %s processes: %s" % (cli, ",".join(hits)))
        nxt = []
        for pid in level:
            if pid not in seen:
                seen.add(pid)
                nxt.extend(children.get(pid, []))
        level, depth = nxt, depth + 1
    return None


def absent_state(pid, table):
    """Inspect the absent seat's entire live tree, including the root process."""
    if pid not in table:
        return "unknown"
    children = {}
    for child, (parent, _) in table.items():
        children.setdefault(parent, []).append(child)
    stack, seen = [pid], set()
    while stack:
        child = stack.pop()
        if child in seen:
            continue
        seen.add(child)
        command = os.path.basename(table[child][1]).lstrip("-")
        if command in {"claude", "claude-code", "codex", "node", "nodejs"}:
            return command
        stack.extend(children.get(child, ()))
    command = os.path.basename(table[pid][1]).lstrip("-")
    if command in {"bash", "zsh", "sh", "fish", "dash", "ksh", "tcsh", "csh", "login", "forge"}:
        return "absent"
    return "other"


def mapped_executable(pid):
    fx = _fixture()
    if fx is not None:
        for p in fx.get("procs", []):
            if str(p.get("pid")) == str(pid):
                if not p.get("exe"):
                    raise ProbeError("no mapped executable")
                return str(p["exe"])
        raise ProbeError("pid %s not in fixture" % pid)
    lsof = shutil.which("lsof", path="/usr/sbin:/usr/bin:/sbin:/bin")
    if not lsof:
        raise ProbeError("lsof unavailable")
    for line in _run([lsof, "-a", "-p", str(pid), "-d", "txt", "-Fn"]).splitlines():
        if line.startswith("n") and len(line) > 1:
            return line[1:]
    raise ProbeError("lsof returned no txt row")


def argv_of(pid):
    fx = _fixture()
    if fx is not None:
        for p in fx.get("procs", []):
            if str(p.get("pid")) == str(pid):
                return str(p.get("args") or "")
        raise ProbeError("pid %s not in fixture" % pid)
    return _run(["/bin/ps", "-ww", "-p", str(pid), "-o", "command="]).strip()


def managed(argv, root=None):
    """The broker's ordered needle scan: every needle, in order, anywhere after the previous one."""
    pos = 0
    for needle in ([str(root)] if root else []) + list(NEEDLES):
        found = argv.find(needle, pos)
        if found < 0:
            return False
        pos = found + len(needle)
    return True


def probe(pane_pid, cli="codex", root=None, check_managed=False, table=None):
    """Never raises. {'state': ok|stale|none|unknown, 'pid', 'exe', 'managed'}."""
    try:
        if table is None:
            table = process_table()
        pid = cli_process(table, pane_pid, cli)
        if pid is None:
            return {"state": "none"}
        exe = mapped_executable(pid)
        out = {"state": "ok" if os.path.exists(exe) else "stale", "pid": pid, "exe": exe, "managed": None}
        if check_managed:
            try:
                out["managed"] = managed(argv_of(pid), root)
            except ProbeError:
                out["managed"] = None
        return out
    except Exception as exc:          # any probe error => unknown; never blocks, never reports
        return {"state": "unknown", "error": str(exc)}


def verdict(result):
    """One word for bash callers: `stale <path>` | unmanaged | ok | none | unknown."""
    state = result.get("state")
    if state == "stale":
        return "stale %s" % result.get("exe")
    if state == "ok" and result.get("managed") is False:
        return "unmanaged"
    return state if state in ("ok", "none") else "unknown"


# ── cli-drift (step 20) ───────────────────────────────────────────────────────

def _tmux_bin():
    return os.environ.get("FORGE_TMUX_BIN") or "tmux"


def _installed(cli, cache={}):
    if cli in cache:
        return cache[cli]
    binary = os.environ.get("FORGE_DRIFT_CODEX_BIN" if cli == "codex" else "FORGE_DRIFT_CLAUDE_BIN")
    if not binary and cli == "codex":
        try:
            binary = json.loads((TOOLKIT / "config/codex-forge-runtime.json").read_text())["codex"]["binary"]
        except (OSError, ValueError, KeyError, TypeError):
            binary = None
    if not binary:
        binary = shutil.which(cli) or os.path.expanduser("~/.local/bin/" + cli)
    version = None
    try:
        cp = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=10)
        match = VERSION.search(cp.stdout) if cp.returncode == 0 else None
        version = match.group(1) if match else None
    except (OSError, subprocess.SubprocessError):
        version = None
    cache[cli] = version
    return version


def running_version(exe):
    if not exe:
        return None
    hits = VERSION.findall(exe)
    return hits[-1] if hits else None


def forge_panes(all_sessions, session):
    argv = [_tmux_bin(), "-u", "list-panes"] + (["-a"] if all_sessions else ["-s", "-t", session]) + [
        "-F", "#{session_name}\t#{pane_index}\t#{pane_pid}\t#{@forge-worker}\t#{@forge-provider}"]
    try:
        cp = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    if cp.returncode != 0:
        return []
    rows = []
    for line in cp.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 5 and parts[3]:          # forge panes carry an @forge-worker stamp
            rows.append({"session": parts[0], "pane": parts[1], "pid": parts[2],
                         "worker": parts[3], "provider": parts[4]})
    return rows


def drift_rows(all_sessions, session):
    try:
        table = process_table()
    except ProbeError:
        table = None
    rows = []
    for pane in forge_panes(all_sessions, session):
        cli = "codex" if pane["worker"].startswith("codex-") or pane["provider"] == "codex" else "claude"
        worker_codex = pane["worker"].startswith("codex-")
        if table is None:
            result = {"state": "unknown"}
        else:
            result = probe(fixture_pane_pid(pane["pane"], pane["pid"]), cli=cli, check_managed=worker_codex, table=table)
        running, installed = running_version(result.get("exe")), _installed(cli)
        if result["state"] == "stale":
            status = "stale"
        elif result["state"] in ("none", "unknown"):
            status = result["state"]
        elif result.get("managed") is False:
            status = "unmanaged"
        elif running and installed and running != installed:
            status = "drift"
        else:
            status = "ok"
        rows.append(dict(pane, cli=cli, running=running, installed=installed, status=status,
                         path=result.get("exe")))
    return rows


def cmd_drift(args):
    session = args.session or os.environ.get("TMUX_SESSION") or ""
    if not args.all and not session:
        try:
            session = subprocess.run([_tmux_bin(), "display-message", "-p", "#S"], capture_output=True,
                                     text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            session = ""
        if not session:
            print("forge cli-drift: no current session; pass --all or run inside a forge session", file=sys.stderr)
            return 2
    rows = drift_rows(args.all, session)
    if args.json:
        print(json.dumps({"schema": "forge-cli-drift/1", "rows": rows}, sort_keys=True))
        return 0
    print("SESSION\tPANE\tWORKER\tCLI\tRUNNING\tINSTALLED\tSTATUS")
    for r in rows:
        print("\t".join([r["session"], r["pane"], r["worker"], r["cli"], r["running"] or "?",
                         r["installed"] or "?", r["status"] + (" path=%s" % r["path"] if r["status"] == "stale" else "")]))
    return 0


# ── pane-relaunch in-flight check (step 16) ──────────────────────────────────

# Mirror of bin/forge-bridge has_pending_log_for's ALIAS_TO_CANONICAL; parity pinned by
# tests/forge-bridge/test_pane_probe.py. Historical rows say `to: codex`, `to: claude`, ...
# (a different name: alias-self-test audits the bridge's own inline maps, not this copy).
PENDING_ALIASES = {
    'inline': 'claude-opus', 'general': 'claude-opus', 'claude-general': 'claude-opus',
    'claude-opus': 'claude-opus', 'opus': 'claude-opus',
    'claude': 'claude', 'orchestrator': 'claude', 'claude-orchestrator': 'claude',
    'codex': 'codex-a', 'codex-a': 'codex-a',
    'codex-b': 'codex-b',
    'claude-sonnet': 'claude-sonnet', 'sonnet': 'claude-sonnet',
}


def _open_pending(root, session, worker):
    """Open rows in .dev/forge-log.yml — the SAME log the dispatch gate's has_pending_log_for
    reads (bin/forge-bridge SUMMARY_LOG) — addressed to this worker after alias normalisation.
    A row with no (or the legacy 'unknown') session still counts. Missing log => none;
    unreadable => fail closed. Per-pipeline logs are NOT read: legacy ones carry malformed
    `files:-` YAML and would refuse every relaunch at that root."""
    log = Path(root) / ".dev" / "forge-log.yml"
    if not log.exists():
        return []
    import yaml
    try:
        entries = (yaml.safe_load(log.read_text()) or {}).get("entries") or []
    except Exception:
        raise ProbeError("unreadable pending log %s" % log)
    found = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("response") is not None:
            continue
        to = str(entry.get("to") or "")
        if PENDING_ALIASES.get(to, to) != worker:
            continue
        owner = str(entry.get("session") or "")
        if owner in ("", "unknown") or owner == session:
            found.append("%s/%s" % (entry.get("pipeline") or "?", entry.get("stage")))
    return found


def _open_delivery(root, session, pane):
    broker = os.environ.get("FORGE_BROKER_BIN") or str(TOOLKIT / "bin/forge-broker")
    try:
        cp = subprocess.run([broker, "paths", "--root", str(root)], capture_output=True, text=True, timeout=15)
        protected = Path(json.loads(cp.stdout)["protected"]) if cp.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        protected = None
    if protected is None:
        raise ProbeError("could not read the broker's protected state")
    active = protected / "active" / ("%s.p%s.json" % (session, pane))
    if not active.exists():
        return None
    try:
        delivery_id = str(json.loads(active.read_text()).get("delivery_id"))
        state = json.loads((protected / "deliveries" / (delivery_id + ".json")).read_text()).get("state")
    except (OSError, ValueError, AttributeError):
        raise ProbeError("unreadable active delivery %s" % active)
    return delivery_id if state == "open" else None


def cmd_in_flight(args):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import forge_panes
    pane = int(args.pane)
    worker = dict(forge_panes.SEATS)[pane]
    reasons = []
    states = forge_panes.classify(args.session, forge_panes.list_panes(args.session),
                                  forge_panes.process_table(), indices={pane})
    if states and states[0]["state"] == "busy":
        reasons.append("pane %d (%s) is busy" % (pane, worker))
    elif states and states[0]["state"] == "prompting":
        reasons.append("pane %d (%s) is at an approval prompt (prompting): its turn is still in flight" % (pane, worker))
    try:
        pending = _open_pending(args.root, args.session, worker)
        if pending:
            reasons.append("%s has an open pending stage: %s" % (worker, ", ".join(pending)))
        delivery = _open_delivery(args.root, args.session, pane)
        if delivery:
            reasons.append("pane %d has an open broker delivery %s" % (pane, delivery))
    except ProbeError as exc:
        reasons.append("could not confirm the pane has no work in flight (%s)" % exc)
    for reason in reasons:
        print(reason)
    return 3 if reasons else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="forge_pane_probe")
    sub = parser.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("pane")
    one.add_argument("--pid", required=True)
    one.add_argument("--key")
    one.add_argument("--root")
    one.add_argument("--cli", default="codex", choices=("codex", "claude"))
    one.add_argument("--managed", action="store_true")
    one.add_argument("--verdict", action="store_true")
    absent = sub.add_parser("absent")
    absent.add_argument("--pid", required=True)
    absent.add_argument("--key")
    drift = sub.add_parser("drift")
    drift.add_argument("--all", action="store_true")
    drift.add_argument("--session")
    drift.add_argument("--json", action="store_true")
    flight = sub.add_parser("in-flight")
    flight.add_argument("--session", required=True)
    flight.add_argument("--root", required=True)
    flight.add_argument("--pane", required=True, choices=("0", "1", "2", "3", "4"))
    args = parser.parse_args(argv)
    if args.cmd == "pane":
        try:
            pid = fixture_pane_pid(args.key, args.pid)
        except ProbeError:
            pid = args.pid
        result = probe(pid, cli=args.cli, root=args.root, check_managed=args.managed)
        print(verdict(result) if args.verdict else json.dumps(result, sort_keys=True))
        return 0
    if args.cmd == "absent":
        try:
            print(absent_state(fixture_pane_pid(args.key, args.pid), process_table()))
        except ProbeError:
            print("unknown")
        return 0
    if args.cmd == "drift":
        return cmd_drift(args)
    return cmd_in_flight(args)


if __name__ == "__main__":
    sys.exit(main())
