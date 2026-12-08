"""Test doubles for launch.py (not collected: no `test_` prefix).

`ToolSim` behaves like `bin/forge worktree ensure` + `forge spawn` + `git show-ref` closely enough
to drive every branch of launch.launch(): it prints the same `PLAN ...` lines, exits 4 with no
PLAN lines when the target exists unregistered, registers worktrees the way git does
(`<common>/worktrees/<id>/gitdir` -> `<worktree>/.git`) and prints `SPAWNED @<name>`.
Every child call and every tmux inventory is recorded, in order, in `sim.calls`.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from forge_web import launch as launch_module
from forge_web.discovery import LiveSession


def git(*args: str, cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True,
                          text=True).stdout


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=path)
    git("-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q", "--allow-empty", "-m", "base", cwd=path)
    (path / ".claude").mkdir()
    (path / ".claude" / "forge-project.yml").write_text("project:\n  name: x\n")
    return path


class FakeCommands:
    """G1 stand-in for CommandTable's launch argv (the real table is pinned in test_actions)."""

    def worktree_plan(self, source: str, name: str, *, allow_dirty_base: bool = True) -> list[str]:
        return ["forge", "worktree", "ensure", "--session", name, "--from", source,
                *(["--allow-dirty-base"] if allow_dirty_base else []), "--dry-run"]

    def worktree_ensure(self, source: str, name: str, *, allow_dirty_base: bool = True) -> list[str]:
        return ["forge", "worktree", "ensure", "--session", name, "--from", source,
                *(["--allow-dirty-base"] if allow_dirty_base else []), "--print-path"]

    def branch_exists(self, source: str, branch: str) -> list[str]:
        return ["git", "-C", source, "show-ref", "--verify", "--quiet", "refs/heads/" + branch]

    def spawn(self, root: str, name: str | None) -> list[str]:
        return ["forge", "spawn", "--root", root, *(["--name", name] if name else [])]


Reply = tuple[int, str, str]


@dataclass
class ToolSim:
    repo: Path
    prefix: str = ""
    branch_prefix: str = "forge/"
    divergence: tuple[str, int, int] = ("no", 0, 0)
    sessions: list[LiveSession] = field(default_factory=list)
    inventory_states: list[str] = field(default_factory=list)       # popped per inventory call
    show_ref_rc: int | None = None                                  # None -> loose-ref lookup
    spawn_reply: Callable[[str, str], Reply] | None = None
    overrides: dict[str, Callable[[list[str]], Reply]] = field(default_factory=dict)
    calls: list[list[str]] = field(default_factory=list)
    on_spawn: Callable[[str, str], None] | None = None

    @property
    def common(self) -> Path:
        return Path(os.path.realpath(self.repo / ".git"))

    def path_for(self, name: str) -> Path:
        return Path(os.path.realpath(self.repo)) / ".forge-worktrees" / ("%s%s" % (self.prefix or self.repo.name + "-", name))

    def register(self, name: str, *, via: Path | None = None, make_dir: bool = True) -> Path:
        wt = self.path_for(name)
        if make_dir:
            wt.mkdir(parents=True, exist_ok=True)
            (wt / ".git").write_text("gitdir: %s\n" % (self.common / "worktrees" / name))
        meta = self.common / "worktrees" / name
        meta.mkdir(parents=True, exist_ok=True)
        (meta / "gitdir").write_text(str((via or wt) / ".git") + "\n")
        (meta / "commondir").write_text("../..\n")
        return wt

    def live(self, name: str, root: Path | str) -> LiveSession:
        session = LiveSession(name=name, root=os.path.realpath(str(root)), session_id="$%d" % (len(self.sessions) + 1),
                              created="1700000000", has_dev=False)
        self.sessions.append(session)
        return session

    # -- the fakes -----------------------------------------------------------

    def inventory(self, _cfg) -> tuple[list[LiveSession], str, str]:
        self.calls.append(["tmux", "list-sessions"])
        state = self.inventory_states.pop(0) if self.inventory_states else "ok"
        if state != "ok":
            return [], state, "tmux list-sessions timed out"
        return list(self.sessions), "ok", ""

    def verb(self, argv: list[str]) -> str:
        if argv[0] == "git":
            return "show-ref"
        if argv[1] == "spawn":
            return "spawn"
        return "dry-run" if "--dry-run" in argv else "ensure"

    def reply(self, argv: list[str]) -> Reply:
        verb = self.verb(argv)
        if verb in self.overrides:
            return self.overrides[verb](argv)
        if verb == "show-ref":
            if self.show_ref_rc is not None:
                return self.show_ref_rc, "", ""
            branch = argv[-1].removeprefix("refs/heads/")
            return (0 if (self.common / "refs" / "heads" / branch).is_file() else 1), "", ""
        if verb == "spawn":
            root, name = argv[argv.index("--root") + 1], argv[argv.index("--name") + 1]
            if self.on_spawn:
                self.on_spawn(name, root)
            if self.spawn_reply:
                return self.spawn_reply(name, root)
            self.live(name, root)
            return 0, "SPAWNED @%s root=%s\n" % (name, root), ""
        name = argv[argv.index("--session") + 1]
        wt = self.path_for(name)
        registered = launch_module.registered(str(self.common), str(wt))
        if os.path.lexists(wt) and not registered:
            return 4, "", "forge worktree: target exists but is not a registered worktree of this repository: %s\n" % wt
        if verb == "dry-run":
            tracked, untracked, ahead = self.divergence
            return 0, ("PLAN worktree=%s\nPLAN branch=%s%s\nPLAN base_ref=main\nPLAN base_sha=abc\n"
                       "PLAN dev-exclusion=satisfied\nPLAN divergence tracked_dirty=%s untracked=%d ahead=%d\n"
                       "direnv absent\n" % (wt, self.branch_prefix, name, tracked, untracked, ahead)), ""
        if not registered:
            self.register(name)
        return 0, "%s\n" % wt, "forge worktree: excluded /.forge-worktrees/\n"


class FakeRunner:
    def __init__(self, cfg: Any, sim: ToolSim) -> None:
        self.cfg = cfg
        self.sim = sim
        self.commands = FakeCommands()

    async def execute(self, argv: list[str], cwd: str) -> tuple[int, str, str, bool]:
        self.sim.calls.append(list(argv))
        rc, out, err = self.sim.reply(list(argv))
        return rc, out, err, True


def verbs(calls: list[list[str]]) -> list[str]:
    out = []
    for argv in calls:
        if argv[:2] == ["tmux", "list-sessions"]:
            out.append("list-sessions")
        elif argv[0] == "git":
            out.append("show-ref")
        elif argv[1] == "spawn":
            out.append("spawn")
        else:
            out.append("dry-run" if "--dry-run" in argv else "ensure")
    return out


# ── a launch-capable `bin/forge` stub for tests that go through the real ActionRunner ─────────

LAUNCH_STUB = r"""#!/bin/bash
[ "${FORGE_WEB_CHILD:-}" = "1" ] || { echo "stub forge: not a pinned web child" >&2; exit 97; }
{ printf '%s' forge; for a in "$@"; do printf '\t%s' "$a"; done; printf '\n'; } >> "$FORGE_STUB_LOG"
case "${1:-}" in
  web-contract-version) echo "forge-web-contract/1"; exit 0 ;;
  worktree)
    session=""; from=""; mode=""; shift 2
    while [ $# -gt 0 ]; do case "$1" in
      --session) session="$2"; shift 2 ;; --from) from="$2"; shift 2 ;;
      --dry-run) mode=dry; shift ;; --print-path) mode=print; shift ;; *) shift ;;
    esac; done
    top="$(cd "$from" && pwd -P)"; wt="$top/.forge-worktrees/$(basename "$top")-$session"
    if [ "$mode" = dry ]; then
      printf 'PLAN worktree=%s\nPLAN branch=forge/%s\nPLAN divergence tracked_dirty=no untracked=0 ahead=0\n' "$wt" "$session"
      exit 0
    fi
    meta="$top/.git/worktrees/$session"; mkdir -p "$wt" "$meta"
    printf '%s/.git\n' "$wt" > "$meta/gitdir"; printf '../..\n' > "$meta/commondir"
    printf 'gitdir: %s\n' "$meta" > "$wt/.git"
    printf '%s\n' "$wt"; exit 0 ;;
  spawn)
    root=""; name=""; shift
    while [ $# -gt 0 ]; do case "$1" in --root) root="$2"; shift 2 ;; --name) name="$2"; shift 2 ;; *) shift ;; esac; done
    sleep "${LAUNCH_STUB_SPAWN_SLEEP:-0}"
    printf '%s\t%s\t$%s\t1700000000\n' "$name" "$root" "$((RANDOM + 100))" >> "$FAKE_TMUX_TSV"
    printf 'forge\tspawn-done\t%s\n' "$name" >> "$FORGE_STUB_LOG"
    if [ -n "${LAUNCH_STUB_SPAWN_JSON:-}" ]; then printf '{"role": "orchestrator", "session": "%s"}\n' "$name"; exit 0; fi
    echo "SPAWNED @$name root=$root"; exit 0 ;;
esac
exit 0
"""


def install_launch_stub(checkout) -> None:
    """Replace the checkout's `bin/forge` stub with one that understands `worktree ensure` and
    `spawn`. Call BEFORE create_app/cfg(): the contract fingerprint covers bin/forge."""
    path = checkout.root / "bin" / "forge"
    path.write_text(LAUNCH_STUB)
    path.chmod(0o755)


def git_project(path: Path) -> Path:
    """A real git repository that `launch_blocker` accepts (it has .claude/forge-project.yml)."""
    return make_repo(path)
