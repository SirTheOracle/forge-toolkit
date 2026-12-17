"""cc-worker-live-activity (core scope, ledger C12): the live state of each Forge session's rostered
worker seats, re-read every WORKER_PERIOD_S from two witnesses measured reliable in Step 0a.

    S  the seat's screen, classified by a per-provider data table (`classify`)
    P  one fleet-wide process table: is the agent alive, and does it hold an ordinary background
       command (a live tool-execution shell under the agent)

No hook journal, no CPU (C10), no Codex session-log reader (C11). Whenever the backend cannot
read a seat, the seat says "No live reading" rather than guess (C8, C10). The provider-specific
values come from Step 0a (step0a-report.md; Claude Code 2.1.346, codex-cli 0.177.1). `describe`
is pure apart from the SeatMemory it is handed (the pane generation and the time the backend
watched the seat change into its current state, for `since`; a state the seat was already in at
the backend's first look has no `since`). Granted limits: C7 (turns under ~4 s, a model hung behind its
own spinner, a background command briefly outliving its command), C9 (a deliberately detached
`nohup`/`disown` command is not the worker's work), C11 (Codex sub-agent work after the turn
closed shows only while it runs a command).
"""

from __future__ import annotations

import datetime
import re
import subprocess
import time
from dataclasses import dataclass
from typing import Any

from .config import Config, child_env
from .models import WorkerActivity

# ── seats (§7.2) ─────────────────────────────────────────────────────────────

#: bin/forge-start:342-346 `@forge-worker` receipts, in seat order. `.0` carries "claude" (the
#: orchestrator) and is never a seat.
SEAT_NAMES = ("claude-opus", "claude-sonnet", "codex-a", "codex-b")
SEAT_PROVIDER = {"claude-opus": "claude", "claude-sonnet": "claude",
                 "codex-a": "codex", "codex-b": "codex"}
AMBIGUOUS = "ambiguous"

# ── constants (§7.5, §7.6) ───────────────────────────────────────────────────

WORKER_PERIOD_S = 2.0
PHASE_TIMEOUT_S = 0.8
PHASE_B_END_S = 1.6           # phase B ends at slot start + 1.6 s at the latest
PUBLISH_OFFSET_S = 2.0
CAPTURE_CONCURRENCY = 32

#: Stated delays (an ordinary test, not a gate: C12). STATED_DELAY_S = 4.0 (capture miss + next
#: publish) + 1.0 poll + 0.5 fetch + 0.5 render. STALE_DELAY_S = the client's WORKERS_STALE_S 7.5
#: + its 0.5 s re-check + 0.5 render.
STATED_DELAY_S = 6.0
STALE_DELAY_S = 8.5

# ── Step 0a pins ─────────────────────────────────────────────────────────────

#: Screen classifier data, as pinned by Step 0a. Each class is ONE regex (re.M) searched
#: in the whole un-wrapped `capture-pane -p` text
#: (trailing blank lines dropped). The
#: structural rules of the report are written into the regexes themselves:
#:   Claude: the input box is the line right after the second-to-last full-width rule and starts
#:   `❯`; the classes live BELOW the last rule (status line, mode footer, agent panel); nothing
#:   below the last rule = clipped = unknown. A dialog replaces box, status and footer: its last
#:   line ends `esc to cancel`.
#:   Codex: its own footer must be in the last 3 lines; with a composer `›` on screen, at least 2
#:   non-blank non-rule lines must stand above the last one (else clipped); classes are read in
#:   the last 12 lines. Codex's `─` rules are never an anchor (live panes do not draw them).
#: A narrowed pane (2x2 seat width) classified correctly on both providers; clipping is caught
#: structurally.
_RULE = r"[^\S\n]*─{20,}[^\S\n]*"
_NONRULE = r"(?![^\S\n]*─{20,}[^\S\n]*$)[^\n]*"
#: The Claude box: second-to-last rule, `❯` line, any non-rule lines, the LAST rule (no rule after).
_CL_BOX = (r"^" + _RULE + r"\n❯(?:[^\S\n][^\n]*)?$(?:\n" + _NONRULE + r")*\n" + _RULE + r"$"
           r"(?=(?:\n" + _NONRULE + r")*\Z)")
_CL_BELOW = r"(?=(?:\n[^\n]*)*?\n"            # ... then a line below the last rule that is:
_CX_FOOT = (r"\A(?=[\s\S]*(?:\? for shortcuts|esc to interrupt|esc again to edit previous message"
            r"|Context \d+% left)[^\n]*(?:\n[^\n]*){0,2}\Z)")
_CX_NOT_CLIPPED = (r"(?:(?![\s\S]*^›(?:[^\S\n]|$))|(?=(?:[\s\S]*?^" + r"(?![^\S\n]*─{20,}[^\S\n]*$)[^\n]*\S[^\n]*\n){2}"
                   r"(?:[^\n]*\n)*?›(?:[^\S\n][^\n]*)?(?:\n(?!›(?:[^\S\n]|$))[^\n]*)*\Z))")
_CX_TAIL12 = r"(?=[^\n]*(?:\n[^\n]*){0,11}\Z)"
SCREEN: dict[str, dict[str, Any]] = {
    "claude": {
        "busy": _CL_BOX + _CL_BELOW + r"(?:[^\n]*· esc to interrupt\b|[^\S\n]*esc to interrupt\b))",
        "dialog_permission": (r"^[^\S\n]*Do you want to (?:proceed|make this edit to|create)\b[^\n]*\?[^\S\n]*$"
                              r"(?=(?:\n[^\n]*){0,15}\Z)(?=[\s\S]*^[^\S\n]*(?:❯[^\S\n]*)?1\.[^\S\n]+Yes[^\S\n]*$)"
                              r"(?=[\s\S]*esc to cancel[^\S\n]*\Z)"),
        "dialog_question": (r"^[^\S\n]*Ask · \S[^\n]*(?:\n[^\n]*){0,22}\n[^\n]*↑/↓ to navigate · enter to "
                            r"(?:select|submit)\b[^\n]*esc to cancel[^\S\n]*\Z"),
        "idle": _CL_BOX + _CL_BELOW + r"[^\n]*\S)",
        # S-bg: the footer's background-work count. `· N shell(s)` lingers one capture (C7).
        "bg": _CL_BOX + _CL_BELOW + r"[^\n]*· \d+ (?:shells?|background tasks?|local agents?|bash(?:es)?)\b)",
        # M4's witness: the background-agent panel row below the footer, gone on the first capture
        # after SubagentStop.
        "agents": _CL_BOX + _CL_BELOW + r"[^\S\n]*◯ \S[^\n]*\s(?:\d+[smh]|\d+m \d+s)\b)",
    },
    "codex": {
        "busy": _CX_FOOT + _CX_NOT_CLIPPED + r"[\s\S]*?esc to interrupt" + _CX_TAIL12,
        # Not reachable: Codex seats run `--ask-for-approval never` (M3), so no Codex dialog exists.
        "dialog_permission": None,
        "dialog_question": None,
        "idle": _CX_FOOT + _CX_NOT_CLIPPED + r"[\s\S]*?^›(?:[^\S\n]|$)" + _CX_TAIL12,
        "bg": _CX_FOOT + _CX_NOT_CLIPPED + r"[\s\S]*?\b\d+ background terminals? running\b" + _CX_TAIL12,
        "agents": None,         # Codex sub-agents draw no screen marker (M4-codex; granted limit C11)
    },
}

#: Agent process (§7.2 "Agent alive"): the DIRECT child of `pane_pid` whose `ps command=` has this
#: argv[0] basename (Claude's `comm`/pane title is its version string; the argv is `claude …`).
AGENT_PROC: dict[str, str] = {
    "claude": r"^(?:\S*/)?claude(?:\s|$)",
    "codex": r"^(?:\S*/)?codex(?:\s|$)",
}
#: Work descendants (§7.3 P, M5's shape rule): a DIRECT child of the agent whose `stat` contains
#: `s` (a session leader), is not `Z`, whose command is not parenthesised (macOS's exiting
#: process), and which matches this regex — plus its live descendants. Claude needs the
#: tool-execution shell signature because its own git helpers are session leaders too; Codex has
#: no signature (the exec command is the session leader itself).
TOOL_SHELL: dict[str, str] = {
    "claude": r"^/bin/(?:zsh|bash|sh) -c source \S*/\.claude/shell-snapshots/snapshot-(?:zsh|bash|sh)-\S+\.sh\b",
    "codex": r"^\S",
}
#: (Step 0a: every helper an agent holds — caffeinate, MCP servers, codex-code-mode-host,
#: node_repl — is not a session leader, so the shape rule needs no exclusion list.)


# ── S: the screen classifier ────────────────────────────────────────────────

SCREEN_CLASSES = ("busy", "dialog_permission", "dialog_question", "bg", "agents", "idle", "unknown")


def classify(provider: str, text: str | None, width: int | None) -> str:
    """busy | dialog_permission | dialog_question | bg | agents | idle | unknown. Anchored to the
    bottom region. A failed capture, a blank screen or no match is `unknown` — never idle."""
    spec = SCREEN.get(provider)
    if spec is None or text is None or (width is not None and width < 1):
        return "unknown"
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return "unknown"
    region = "\n".join(lines)
    for cls in ("dialog_permission", "dialog_question", "busy", "bg", "agents", "idle"):
        pattern = spec.get(cls)
        if pattern is not None and re.search(pattern, region, re.M):
            return cls
    return "unknown"


# ── I/O: list-panes, ps, capture ─────────────────────────────────────────────

PANES_FORMAT = "\t".join((
    "#{session_id}", "#{window_id}", "#{window_index}", "#{pane_index}", "#{pane_id}",
    "#{pane_pid}", "#{pane_current_command}", "#{pane_in_mode}", "#{pane_width}",
    "#{pane_height}", "#{@forge-worker}",
))


@dataclass(frozen=True)
class PaneRow:
    session_id: str
    window_id: str
    window_index: int
    pane_index: int
    pane_id: str
    pane_pid: int
    command: str
    in_mode: bool
    width: int
    height: int
    receipt: str


def parse_panes(text: str) -> list[PaneRow]:
    """Rows failing validation are dropped individually (§7.2)."""
    rows: list[PaneRow] = []
    for line in text.splitlines():
        f = line.split("\t")
        if len(f) != 11:
            continue
        sid, wid, widx, pidx, pane_id, pid, cmd, mode, width, height, receipt = f
        if not (re.fullmatch(r"\$\d+", sid) and re.fullmatch(r"@\d+", wid) and widx.isdigit()
                and pidx.isdigit() and re.fullmatch(r"%\d+", pane_id) and pid.isdigit()
                and mode in ("0", "1") and width.isdigit() and height.isdigit()):
            continue
        rows.append(PaneRow(sid, wid, int(widx), int(pidx), pane_id, int(pid), cmd, mode == "1",
                            int(width), int(height), receipt.strip()))
    return rows


def _run(argv: list[str], env: dict[str, str]) -> str | None:
    try:
        proc = subprocess.run(argv, env=env, capture_output=True, text=True,
                              timeout=PHASE_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def read_panes_wide(cfg: Config) -> list[PaneRow] | None:
    """The worker cycle's own `list-panes -a` (§7.2). None = failed or timed out this slot."""
    out = _run([str(cfg.exe.tmux), "list-panes", "-a", "-F", PANES_FORMAT], child_env(cfg))
    return None if out is None else parse_panes(out)


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    start: float          # epoch seconds (lstart, local time)
    stat: str
    command: str


def parse_ps(text: str) -> dict[int, Proc]:
    procs: dict[int, Proc] = {}
    for line in text.splitlines():
        parts = line.split(None, 9)
        if len(parts) != 10 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        try:
            start = datetime.datetime.strptime(" ".join(parts[2:7]), "%a %b %d %H:%M:%S %Y").timestamp()
        except ValueError:
            continue
        # parts[7] is `time=` (CPU): never read — no state is decided by CPU (C10).
        procs[int(parts[0])] = Proc(int(parts[0]), int(parts[1]), start, parts[8], parts[9])
    return procs


def ps_binary(cfg: Config) -> str:
    return dict(cfg.inherited_overrides).get("FORGE_WEB_PS_BIN") or "/bin/ps"


def read_procs(cfg: Config) -> dict[int, Proc] | None:
    """One fleet-wide `ps` per slot (§7.3 P). None = failed or timed out this slot."""
    env = {**child_env(cfg), "LC_ALL": "C"}
    out = _run([ps_binary(cfg), "-A", "-o", "pid=,ppid=,lstart=,time=,stat=,command="], env)
    if out is None:
        return None
    procs = parse_ps(out)
    return procs or None


def capture(cfg: Config, pane_id: str) -> str | None:
    """Visible screen of one pane. No -M: a pane in copy-mode yields its own contents (R3 E1)."""
    return _run([str(cfg.exe.tmux), "capture-pane", "-p", "-t", pane_id], child_env(cfg))


# ── seats ───────────────────────────────────────────────────────────────────


def resolve_seats(rows: list[PaneRow], orch_pane_id: str | None,
                  roster: tuple[str, ...] = SEAT_NAMES) -> dict[str, Any] | None:
    """seat label -> PaneRow | None (pane gone) | AMBIGUOUS. None = not a Forge layout (no rows,
    or no receipts and no multi-pane window): the session shows no Workers row at all."""
    if not rows:
        return None
    if any(r.receipt for r in rows):
        out: dict[str, Any] = {}
        for name in roster:
            matches = [r for r in rows if r.receipt == name]
            out[name] = AMBIGUOUS if len(matches) > 1 else (matches[0] if matches else None)
        return out
    # Pre-receipt session: the window holding the orchestrator's recorded pane, else the only
    # window; the panes after the orchestrator's, in index order.
    windows = sorted({r.window_id for r in rows})
    window = next((r.window_id for r in rows if orch_pane_id and r.pane_id == orch_pane_id), None)
    if window is None and len(windows) == 1:
        window = windows[0]
    if window is None:
        return {name: AMBIGUOUS for name in roster}
    in_window = sorted((r for r in rows if r.window_id == window), key=lambda r: r.pane_index)
    if len(in_window) < 2:
        return None
    orch = next((r for r in in_window if orch_pane_id and r.pane_id == orch_pane_id), in_window[0])
    after = [r for r in in_window if r.pane_index > orch.pane_index]
    return {name: (after[i] if i < len(after) else None)
            for i, name in enumerate(SEAT_NAMES) if name in roster}


def iso(stamp: float | None) -> str | None:
    """Millisecond UTC ISO-8601: every time this module publishes uses this one format."""
    if stamp is None:
        return None
    moment = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (moment.microsecond // 1000)


def iso_now() -> str:
    return iso(time.time()) or ""


# ── P: per-seat process analysis ─────────────────────────────────────────────


def _children(procs: dict[int, Proc]) -> dict[int, list[int]]:
    kids: dict[int, list[int]] = {}
    for proc in procs.values():
        kids.setdefault(proc.ppid, []).append(proc.pid)
    return kids


@dataclass(frozen=True)
class ProcView:
    agents: frozenset[int]
    work_start: float | None       # None = no live work descendant


def analyse(provider: str, pane: PaneRow, procs: dict[int, Proc]) -> ProcView | None:
    """None = no process rule for this provider."""
    if provider not in AGENT_PROC or provider not in TOOL_SHELL:
        return None
    agent_rx, shell_rx = re.compile(AGENT_PROC[provider]), re.compile(TOOL_SHELL[provider])
    kids = _children(procs)

    def live(pid: int) -> bool:
        proc = procs.get(pid)
        return proc is not None and "Z" not in proc.stat and not proc.command.startswith("(")

    # The agent is the pane shell's direct child (M5), never a deeper process with a similar argv.
    agents = [p for p in kids.get(pane.pane_pid, []) if live(p) and agent_rx.search(procs[p].command)]
    work_start: float | None = None
    for agent in agents:
        for pid in kids.get(agent, []):
            proc = procs[pid]
            if live(pid) and "s" in proc.stat and shell_rx.search(proc.command):
                work_start = proc.start if work_start is None else min(work_start, proc.start)
    return ProcView(agents=frozenset(agents), work_start=work_start)


# ── describe: the truth table ───────────────────────────────────────────────


@dataclass
class SeatMemory:
    generation: tuple[str, int] | None = None
    key: tuple[Any, ...] | None = None
    first_obs: str | None = None
    last_state: str | None = None
    witnessed: bool = False


@dataclass(frozen=True)
class SeatInput:
    label: str
    inventory_ok: bool
    pane: Any                      # PaneRow | None | AMBIGUOUS
    procs: dict[int, Proc] | None  # None = ps unread this slot
    screen: str                    # classify() result ("unknown" when not captured)


LINES = {
    "unreadable": "No live reading", "screen_unreadable": "No live reading",
    "pane_gone": "Pane is gone", "agent_exited": "Not running in its pane",
    "permission": "At a permission prompt", "question": "At a question",
}


def describe(seat: SeatInput, mem: SeatMemory, observed_at: str) -> WorkerActivity:
    """First match wins. Working only from a live witness read this slot (busy chrome, a
    background command under the agent, the provider's background/agent marker); stopped only
    from positive evidence (a dialog, the idle composer with the process table read); anything
    else is "No live reading"."""
    provider = SEAT_PROVIDER.get(seat.label, "unknown")
    agent = provider if provider in ("claude", "codex") else "unknown"
    pane_no = seat.pane.pane_index if isinstance(seat.pane, PaneRow) else -1

    def out(state: str, kind: str = "none", reason: str | None = None, line: str = "",
            witness: str = "none", since_hint: str | None = None, ident: Any = None) -> WorkerActivity:
        key = (state, kind, reason, ident)
        if key != mem.key:
            # A change is witnessed only from a known prior state: never on the first look
            # (fresh memory = backend start) and never out of "No live reading".
            mem.witnessed = mem.last_state not in (None, "unconfirmed")
            mem.key, mem.first_obs = key, observed_at
        mem.last_state = state
        since = None
        if state in ("working", "at_prompt", "idle"):
            since = since_hint if since_hint is not None else (mem.first_obs if mem.witnessed else None)
        return WorkerActivity(pane=pane_no, label=seat.label[:64], agent=agent, state=state,
                              kind=kind, reason=reason, line=line[:160], since=since,
                              observed_at=observed_at, witness=witness)

    # 1 / 2: the cycle's own inventory.
    if not seat.inventory_ok or seat.pane == AMBIGUOUS:
        return out("unconfirmed", reason="unreadable", line=LINES["unreadable"], witness="inventory")
    if seat.pane is None:
        mem.generation = None
        return out("not_running", reason="pane_gone", line=LINES["pane_gone"], witness="inventory")
    pane: PaneRow = seat.pane
    generation = (pane.pane_id, pane.pane_pid)
    if generation != mem.generation:
        mem.generation, mem.key = generation, None

    # 3: the process table read and no agent in the pane.
    view = analyse(provider, pane, seat.procs) if seat.procs is not None else None
    if view is not None and not view.agents:
        return out("not_running", reason="agent_exited", line=LINES["agent_exited"], witness="process")
    work = bool(view and view.work_start is not None)
    screen = seat.screen

    # 4: a dialog on screen outranks background work (C1: "at a prompt" is not working).
    if screen in ("dialog_permission", "dialog_question"):
        reason = "permission" if screen == "dialog_permission" else "question"
        line = LINES[reason] + (" · background command running" if work else "")
        return out("at_prompt", reason=reason, line=line, witness="screen", ident=screen)
    # 5: busy chrome.
    if screen == "busy":
        return out("working", "turn", witness="screen")
    # 6: a live background command under the agent, or the provider's background marker (C8).
    if work or screen == "bg":
        since = iso(view.work_start) if work and view else None
        return out("working", "background", line="Background command",
                   witness="process" if work else "screen", since_hint=since)
    # 7: Claude's sub-agent panel row (Codex draws none: C11).
    if screen == "agents":
        return out("working", "agents", line="Sub-agents", witness="screen")
    # 8: the process table was not read this slot — never idle (C8).
    if view is None:
        return out("unconfirmed", reason="unreadable", line=LINES["unreadable"])
    # 9: the idle composer, with the process table read and no background command.
    if screen == "idle":
        return out("idle", witness="screen")
    # 10: the screen cannot be read — "No live reading" for as long as that lasts (C10).
    return out("unconfirmed", reason="screen_unreadable", line=LINES["screen_unreadable"])


def forget_witness(mem: SeatMemory) -> None:
    """A slot published as "No live reading" without describe() (the cycle's list-panes failed):
    the seat may have changed state unseen, so its next state's start is not witnessed."""
    mem.key, mem.first_obs, mem.last_state, mem.witnessed = None, None, "unconfirmed", False


def unconfirmed_seat(label: str, pane: int, observed_at: str) -> WorkerActivity:
    """Row 1 for a seat of a session whose cycle `list-panes` failed this slot."""
    return WorkerActivity(pane=pane, label=label, agent=SEAT_PROVIDER.get(label, "unknown"),
                          state="unconfirmed", reason="unreadable", line=LINES["unreadable"],
                          observed_at=observed_at, witness="inventory")
