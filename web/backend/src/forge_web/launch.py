"""Start a Command Center session in a project (command-center-project-sessions plan §3.4).

`POST /api/spawn` names a PROJECT, never a path. Everything below runs inside the operation
lock (`lock_key = "project:" + <repository id>`), every child through `runner.execute`, which
builds `child_env` and gives the child stdin /dev/null. Nothing is journaled.

    1. re-read the project               gone / directory missing / not git  -> REFUSED
    2. fresh tmux inventory              not ok -> REFUSED; typed name live -> already_running
    3. placement                         choose_placement() — the single OQ1 switch
    4. probe                             forge worktree ensure ... --dry-run
    5. re-check live names               second inventory (the probe is the slow step)
    6. resolve the name                  typed: resume / adopt / fresh; generated: never a leftover
    7. provision / reattach              forge worktree ensure ... --print-path
    8. start                             forge spawn --root <worktree> --name <C>
    9. classify                          spawned | partial | refused_reuse | not started
   10. report                            typed components + one summary sentence (C9, C11)

STEP 9's REFUSAL OF `ENSURE @` IS WHAT MAKES TWO RACING SERVERS SAFE. A second `forge spawn` at
an occupied root prints `ENSURE @<name> ... no-op` and exits 0; that is reported as
`refused_reuse` ("nothing new was started"), never as a success. Do not relax it.

This module never imports models' new fields: `launch()` returns a LaunchResult whose
components are a plain dict, and only `run()` (called by ActionRunner) turns it into a receipt.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import repo_identity
from .actions import OUTPUT_CAPTURE_MAX
from .discovery import LiveSession, list_sessions

#: OQ1 (plan §8). "worktree": every Command Center launch gets its own worktree (reading (a),
#: the default). "root_when_free": a launch may take the project root when no live session
#: is there. READ IN EXACTLY ONE PLACE: choose_placement().
PLACEMENT = "worktree"
PLACEMENTS = ("worktree", "root_when_free")

#: C9 ("uncommitted changes start the worktree anyway. Report it."). A constant, not a switch.
ALLOW_DIRTY_BASE = True

#: Requested and generated names. No "." — tmux rewrites "." and ":" in session names.
NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$")
GENERATED_MAX = 50
PROBES_MAX = 5
SLUG_MAX = 60

HEAD_DRY_RUN = "[forge worktree --dry-run]"
HEAD_SHOW_REF = "[git show-ref]"
HEAD_ENSURE = "[forge worktree ensure]"
HEAD_SPAWN = "[forge spawn]"

PARTIAL_MARKERS = ("on_spawn FAILED", "panes after populate", "stamp missing", "PANES-NOT-READY")
NOT_CARRIED = "were not carried into the worktree"
#: headless-start-update-prompts step 12: bin/forge cmd_spawn prints this to stderr when a pane
#: did not reach its input prompt, on the legacy AND the qualified route (step 10a).
_PANES_NOT_READY = re.compile(r"^PANES-NOT-READY @\S+((?: \d+:[A-Za-z0-9_-]+:[a-z]+)+)\s*$", re.M)
#: Shown on the running receipt while forge spawn waits up to its settle timeout (review M7).
CHECKING_PANES = "Starting the session, then checking panes… (each pane must reach its input prompt)"


@dataclass(frozen=True)
class LaunchSpec:
    """What a spawn request carries into the operation. `store` is the ProjectStore; the
    project is RE-READ under the lock (step 1), never trusted from the request."""

    project_id: str
    requested_name: str | None
    store: Any = field(compare=False, repr=False, default=None)
    #: The repository id the operation lock was taken for (`"project:" + repo_id`). None = no pin.
    repo_id: str | None = None


@dataclass(frozen=True)
class PlanInfo:
    worktree: str
    branch: str
    path_stem: str
    branch_stem: str
    tracked_dirty: bool
    untracked: int
    ahead: int


@dataclass
class LaunchResult:
    state: str                                  # "refused" | "exited"
    summary: str
    rc: int | None = None
    stdout: str = ""
    stderr: str = ""
    truncated_output: bool = False
    components: dict[str, Any] = field(default_factory=dict)
    #: Copied to receipt.uncertainty by run() (only the qualified-route arm sets it).
    uncertainty: str = ""


# ── policy ───────────────────────────────────────────────────────────────────


def choose_placement(project_toplevel: str | None, live_roots: Iterable[str]) -> str:
    """The single OQ1 switch. Returns "worktree" or "root".

    "worktree" (reading a): always a worktree. "root_when_free" (reading b): the project root
    when no live session's root realpath-equals it, otherwise a worktree.
    """
    mode = PLACEMENT
    if mode == "worktree":
        return "worktree"
    if mode == "root_when_free":
        if not project_toplevel:
            return "worktree"
        top = os.path.realpath(project_toplevel)
        occupied = any(os.path.realpath(root) == top for root in live_roots)
        return "worktree" if occupied else "root"
    raise ValueError("unknown PLACEMENT %r (expected one of %s)" % (mode, ", ".join(PLACEMENTS)))


def slug(project_name: str) -> str:
    """Project name -> generated-name stem: runs outside [A-Za-z0-9_-] become "-", leading and
    trailing "-" are trimmed, an empty result is "session"."""
    value = re.sub(r"[^A-Za-z0-9_-]+", "-", project_name or "").strip("-")[:SLUG_MAX].strip("-")
    return value or "session"


def generated_names(project_name: str) -> list[str]:
    stem = slug(project_name)
    return ["%s-%d" % (stem, n) for n in range(1, GENERATED_MAX + 1)]


# ── file-read probes (no subprocess) ─────────────────────────────────────────


def _read_small(path: str) -> str:
    with open(path, "rb") as handle:
        data = handle.read(repo_identity.READ_MAX + 1)
    if len(data) > repo_identity.READ_MAX:
        raise OSError("%s is too large" % path)
    return data.decode("utf-8", "replace").strip()


def registered(common: str, worktree: str) -> bool:
    """True when some <common>/worktrees/*/gitdir names <worktree>/.git (compared by the
    realpath of its parent directory) — i.e. git has this path registered as a worktree."""
    want = os.path.realpath(worktree)
    base = os.path.join(common, "worktrees")
    try:
        names = os.listdir(base)
    except OSError:
        return False
    for name in names:
        try:
            pointer = _read_small(os.path.join(base, name, "gitdir"))
        except OSError:
            continue
        if not pointer:
            continue
        if not os.path.isabs(pointer):
            pointer = os.path.join(base, name, pointer)
        if os.path.realpath(os.path.dirname(pointer)) == want:
            return True
    return False


def branch_exists_files(common: str, branch: str) -> bool:
    """Loose or packed ref. INCOMPLETE under reftable — generated names refuse there."""
    if os.path.isfile(os.path.join(common, "refs", "heads", *branch.split("/"))):
        return True
    try:
        with open(os.path.join(common, "packed-refs"), "r", encoding="utf-8", errors="replace") as handle:
            want = "refs/heads/" + branch
            for line in handle:
                parts = line.split()
                if len(parts) == 2 and parts[1] == want:
                    return True
    except OSError:
        pass
    return False


def uses_reftable(common: str) -> bool:
    return os.path.isdir(os.path.join(common, "reftable"))


# ── output parsing ───────────────────────────────────────────────────────────

_PLAN_WORKTREE = re.compile(r"^PLAN worktree=(.+)$", re.M)
_PLAN_BRANCH = re.compile(r"^PLAN branch=(.+)$", re.M)
_PLAN_DIVERGENCE = re.compile(r"^PLAN divergence tracked_dirty=(yes|no) untracked=(\d+) ahead=(\d+)\s*$", re.M)


def has_plan_lines(stdout: str) -> bool:
    return "PLAN " in stdout


def parse_plan(stdout: str, probe: str) -> PlanInfo | None:
    """Parse `forge worktree ensure --dry-run` (bin/forge prints `PLAN worktree=`, `PLAN
    branch=` and `PLAN divergence ...`). Both the path and the branch must END WITH the probe
    name — the tool builds both as <stem><session>. Anything else is None (fail closed)."""
    wt, br, dv = _PLAN_WORKTREE.search(stdout), _PLAN_BRANCH.search(stdout), _PLAN_DIVERGENCE.search(stdout)
    if not (wt and br and dv):
        return None
    worktree, branch = wt.group(1).strip(), br.group(1).strip()
    if not (worktree.endswith(probe) and branch.endswith(probe)):
        return None
    path_stem, branch_stem = worktree[:-len(probe)], branch[:-len(probe)]
    if not os.path.isabs(worktree) or not path_stem or path_stem.endswith("/"):
        return None
    return PlanInfo(worktree=worktree, branch=branch, path_stem=path_stem, branch_stem=branch_stem,
                    tracked_dirty=dv.group(1) == "yes", untracked=int(dv.group(2)), ahead=int(dv.group(3)))


def classify_spawn(stdout: str, stderr: str, name: str) -> str:
    """spawned | partial | refused_reuse | not_started."""
    blob = "%s\n%s" % (stdout, stderr)
    if any(marker in blob for marker in PARTIAL_MARKERS):
        return "partial"
    if ("SPAWNED @%s" % name) in stdout:
        return "spawned"
    if "ENSURE @" in stdout:
        return "refused_reuse"
    return "not_started"


def panes_not_ready_summary(stdout: str, stderr: str, name: str) -> str | None:
    """The step 12 summary when forge spawn printed PANES-NOT-READY, else None."""
    match = _PANES_NOT_READY.search("%s\n%s" % (stdout, stderr))
    if not match:
        return None
    panes = [token.split(":") for token in match.group(1).split()]
    listed = ", ".join("%s (%s)" % (worker, state) for _idx, worker, state in panes)
    return ("Started %s, but %d pane(s) are not at their input prompt: %s. Their screens are on the "
            "board. Do not start it again." % (name, len(panes), listed))


def host_json_result(stdout: str) -> bool:
    """True when the last non-empty stdout line is a JSON object: what `forge spawn` prints on
    the QUALIFIED orchestrator route (bin/forge hands the launch to forge-orchestrator-host,
    which prints its JSON result instead of `SPAWNED @`)."""
    last = next((line.strip() for line in reversed(stdout.splitlines()) if line.strip()), "")
    if not last.startswith("{"):
        return False
    try:
        return isinstance(json.loads(last), dict)
    except ValueError:
        return False


def divergence_sentence(tracked_dirty: bool, untracked: int, ahead: int) -> str:
    parts: list[str] = []
    if tracked_dirty:
        parts.append("Uncommitted changes")
    if untracked > 0:
        parts.append("%d untracked file(s)" % untracked)
    if ahead > 0:
        parts.append("%d commit(s) ahead" % ahead)
    if not parts:
        return ""
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return "%s in the project directory %s." % (joined, NOT_CARRIED)


class _Output:
    """Every child's output, in execution order, each section headed by one line. Kept to the
    LAST OUTPUT_CAPTURE_MAX bytes: the failing child is the last one."""

    def __init__(self) -> None:
        self.out: list[str] = []
        self.err: list[str] = []

    def add(self, header: str, stdout: str, stderr: str) -> None:
        self.out.append("%s\n%s" % (header, stdout))
        self.err.append("%s\n%s" % (header, stderr))

    @staticmethod
    def _tail(parts: list[str]) -> tuple[str, bool]:
        raw = "".join(parts).encode("utf-8")
        if len(raw) <= OUTPUT_CAPTURE_MAX:
            return raw.decode("utf-8"), False
        return raw[-OUTPUT_CAPTURE_MAX:].decode("utf-8", "ignore"), True

    def fill(self, result: LaunchResult) -> LaunchResult:
        result.stdout, t_out = self._tail(self.out)
        result.stderr, t_err = self._tail(self.err)
        result.truncated_output = t_out or t_err
        return result


def _inventory(cfg) -> tuple[list[LiveSession], str, str]:
    """The fresh tmux probe. A module function so tests can record its position in the
    child sequence."""
    return list_sessions(cfg)


# ── the sequence ─────────────────────────────────────────────────────────────


async def launch(runner, spec: LaunchSpec) -> LaunchResult:
    """Steps 1-10. `runner` provides `.cfg`, `.commands` (CommandTable) and
    `async execute(argv, cwd) -> (rc, stdout, stderr, completed)`."""
    output = _Output()
    comps: dict[str, Any] = {}

    def refused(detail: str, **extra: Any) -> LaunchResult:
        comps.update(extra)
        return output.fill(LaunchResult(state="refused", summary=detail, components=dict(comps)))

    def exited(summary: str, rc: int | None) -> LaunchResult:
        return output.fill(LaunchResult(state="exited", summary=summary, rc=rc, components=dict(comps)))

    # 1. re-read the project
    store = spec.store
    record = await asyncio.to_thread(store.get, spec.project_id) if store is not None else None
    if record is None:
        return refused("No session was started: the project no longer exists (unknown_project).")
    directory = record.directory
    if not os.path.isdir(directory):
        return refused("No session was started: the project directory %s is missing." % directory)
    ident = repo_identity.resolve(directory, fresh=True)
    if ident.repo_id is None:
        return refused("No session was started: %s is no longer in a Git repository." % directory)
    common = ident.repo_id
    if spec.repo_id is not None and common != spec.repo_id:
        return refused("No session was started: project %s was moved to a different Git repository "
                       "after this start was queued. Refresh and start it again." % record.name)

    # 2. fresh tmux inventory
    sessions, state, detail = await asyncio.to_thread(_inventory, runner.cfg)
    if state != "ok":
        return refused("No session was started: tmux could not be queried (%s), so a session name "
                       "cannot be proven free." % (detail or state))
    requested = spec.requested_name
    if requested is not None and not NAME_RE.match(requested):
        return refused("No session was started: %r is not a valid session name." % requested)
    if requested is not None:
        live = next((s for s in sessions if s.name == requested), None)
        if live is not None:
            return refused("Session %s is already running; nothing was started." % requested,
                           spawn_result="already_running", launch_session=requested,
                           launch_root=live.root)

    # 3. placement — the single OQ1 switch
    if choose_placement(ident.toplevel, [s.root for s in sessions]) != "worktree":
        return refused("No session was started: launching in the project root is not enabled in "
                       "this build (OQ1).")

    # 4. probe
    if requested is None and uses_reftable(common):
        return refused("No session was started: this repository uses reftable; type a session "
                       "name to start one.")
    candidates = [requested] if requested is not None else generated_names(record.name)
    info: PlanInfo | None = None
    for probe in candidates[:PROBES_MAX]:
        argv = runner.commands.worktree_plan(directory, probe, allow_dirty_base=ALLOW_DIRTY_BASE)
        rc, out, err, _done = await runner.execute(argv, directory)
        output.add(HEAD_DRY_RUN, out, err)
        if rc == 0:
            info = parse_plan(out, probe)
            if info is None:
                return exited("No session was started: unexpected plan output from forge worktree.", rc)
            break
        if rc == 4 and not has_plan_lines(out):
            if requested is not None:
                return refused("No session was started: a folder already exists at the worktree "
                               "path for %s and is not a worktree of this repository; choose "
                               "another name." % requested)
            continue
        return exited("No session was started (forge worktree --dry-run exited %d)." % rc, rc)
    if info is None:
        return refused("No session was started: the first %d generated names are all taken by "
                       "folders that are not worktrees; type a session name." % PROBES_MAX)
    comps.update(source_tracked_dirty=info.tracked_dirty, source_untracked=info.untracked,
                 source_ahead=info.ahead)

    # 5. re-check live names
    sessions, state, detail = await asyncio.to_thread(_inventory, runner.cfg)
    if state != "ok":
        return refused("No session was started: tmux could not be queried (%s), so a session name "
                       "cannot be proven free." % (detail or state))
    live_names = {s.name for s in sessions}
    live_by_root = {os.path.realpath(s.root): s.name for s in sessions}

    # 6. resolve the name
    resumed = adopted = False
    if requested is not None:
        name = requested
        if name in live_names:
            live = next(s for s in sessions if s.name == name)
            return refused("Session %s is already running; nothing was started." % name,
                           spawn_result="already_running", launch_session=name, launch_root=live.root)
        wt, br = info.path_stem + name, info.branch_stem + name
        if registered(common, wt):
            occupant = live_by_root.get(os.path.realpath(wt))
            if occupant is not None:
                return refused("No session was started: worktree %s is in use by session %s." % (wt, occupant))
            if not os.path.isdir(wt):
                return refused("No session was started: the worktree record for %s exists but its "
                               "folder is gone; run `git worktree prune` in the project, or choose "
                               "another name." % name)
            resumed = True
        else:
            argv = runner.commands.branch_exists(directory, br)
            try:
                rc, out, err, _done = await runner.execute(argv, directory)
            except OSError as exc:
                output.add(HEAD_SHOW_REF, "", str(exc))
                return refused("No session was started: could not determine whether branch %s "
                               "exists." % br)
            output.add(HEAD_SHOW_REF, out, err)
            if rc == 0:
                adopted = True
            elif rc != 1:
                return refused("No session was started: could not determine whether branch %s "
                               "exists (git show-ref exited %d)." % (br, rc))
    else:
        name = ""
        for candidate in candidates:
            wt, br = info.path_stem + candidate, info.branch_stem + candidate
            if (candidate in live_names or os.path.lexists(wt) or registered(common, wt)
                    or branch_exists_files(common, br)):
                continue
            name = candidate
            break
        if not name:
            return refused("No session was started: no free name among %s-1..%d; type a session "
                           "name." % (slug(record.name), GENERATED_MAX))
        wt, br = info.path_stem + name, info.branch_stem + name
    comps.update(worktree_resumed=resumed, branch_adopted=adopted)

    # 7. provision / reattach
    argv = runner.commands.worktree_ensure(directory, name, allow_dirty_base=ALLOW_DIRTY_BASE)
    rc, out, err, _done = await runner.execute(argv, directory)
    output.add(HEAD_ENSURE, out, err)
    printed = next((line.strip() for line in reversed(out.splitlines()) if line.strip()), "")
    real_wt = os.path.realpath(wt)
    if (rc != 0 or not printed or os.path.realpath(printed) != real_wt or not os.path.isdir(real_wt)
            or real_wt in live_by_root):
        return exited("No session was started: the worktree could not be prepared.", rc)

    # 8. start
    rc, out, err, _done = await runner.execute(runner.commands.spawn(real_wt, name), real_wt)
    output.add(HEAD_SPAWN, out, err)

    # 9. classify, 10. report
    outcome = classify_spawn(out, err, name)
    report = divergence_sentence(info.tracked_dirty, info.untracked, info.ahead)
    if outcome == "spawned":
        comps.update(spawn_result="spawned", launch_session=name, launch_root=real_wt)
        if resumed:
            summary = "Resumed existing worktree %s for session %s." % (real_wt, name)
        elif adopted:
            summary = "Started %s in a new worktree on existing branch %s." % (name, br)
        else:
            summary = "Started %s in a new worktree at %s." % (name, real_wt)
        return exited((summary + " " + report).strip(), rc)
    if outcome == "partial":
        comps.update(spawn_result="partial", launch_session=name, launch_root=real_wt)
        summary = panes_not_ready_summary(out, err, name) or (
            "Session %s is alive but its panes did not finish starting. Do not start it "
            "again; open it." % name)
        return exited((summary + " " + report).strip(), rc)
    if outcome == "refused_reuse":
        comps.update(spawn_result="refused_reuse")
        summary = "A session was already there; nothing new was started."
        return exited((summary + " " + report).strip(), rc)
    if rc == 0 and host_json_result(out):
        # Qualified route (a resumed worktree that carries its own orchestrator binding). NOT
        # classified as a success — the ENSURE refusal above stays the only reuse guard — but
        # never reported as "No session was started" either, which could be false here.
        result = exited("Session %s could not be confirmed: forge spawn exited 0 through the "
                        "qualified orchestrator route without printing SPAWNED @%s. Check the "
                        "session list for %s before starting it again." % (name, name, real_wt), rc)
        result.uncertainty = ("forge spawn answered with the orchestrator host's JSON, not SPAWNED; "
                              "whether session %s is running is unknown. Do not start it again "
                              "before checking the session list." % name)
        return result
    summary = "No session was started. The worktree %s exists and is unused." % real_wt
    if not resumed:
        summary += " The next generated name will skip it; type %s to resume it." % name
    return exited((summary + " " + report).strip(), rc)


async def run(runner, plan, receipt) -> None:
    """ActionRunner's early branch: run the sequence and write the receipt."""
    import datetime

    from .models import OperationState, OutcomeComponents

    receipt.summary = CHECKING_PANES
    result = await launch(runner, plan.launch)
    receipt.rc = result.rc
    receipt.stdout = result.stdout
    receipt.stderr = result.stderr
    receipt.truncated_output = result.truncated_output
    receipt.summary = result.summary
    if result.uncertainty:
        receipt.uncertainty = result.uncertainty
    receipt.components = OutcomeComponents(**result.components)
    receipt.state = OperationState.REFUSED if result.state == "refused" else OperationState.EXITED
    receipt.finished_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
