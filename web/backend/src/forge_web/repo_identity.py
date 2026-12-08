"""Repository identity from file reads only (command-center-project-sessions plan §3.2).

A project and a live session belong together when they resolve to the same git COMMON
directory — the identity `bin/forge` already uses for its registry (`git rev-parse
--git-common-dir`, realpath'd). This module derives it WITHOUT a subprocess, because it runs
for every live session on every two-second tick:

    walk up from realpath(path) to the first ancestor D containing .git
      .git is a directory        -> gitdir = D/.git                          linked = False
      .git is a file "gitdir: X" -> gitdir = X (relative X resolved against D) linked = True
      none                       -> not a git repository
    common        = <gitdir>/commondir resolved against gitdir if that file exists, else gitdir
    repo_id       = realpath(common)
    toplevel      = D
    main_worktree = dirname(common) if basename(common) == ".git" else None

Reads are capped at 4 KiB; any OSError means "not a git repository". Results are memoised per
input path for ten seconds; validation paths (project creation, launch) pass `fresh=True`.
The symptom of a wrong answer is a session listed under "No project", never a wrong action:
every launch is re-checked by `forge worktree ensure` itself.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

READ_MAX = 4096
MEMO_S = 10.0
MEMO_MAX = 4096


@dataclass(frozen=True)
class RepoIdentity:
    repo_id: str | None
    toplevel: str | None
    main_worktree: str | None
    linked: bool


NOT_GIT = RepoIdentity(repo_id=None, toplevel=None, main_worktree=None, linked=False)

_memo: dict[str, tuple[float, RepoIdentity]] = {}


def clear_cache() -> None:
    _memo.clear()


def _read_small(path: str) -> str:
    with open(path, "rb") as handle:
        data = handle.read(READ_MAX + 1)
    if len(data) > READ_MAX:
        raise OSError("%s exceeds %d bytes" % (path, READ_MAX))
    return data.decode("utf-8", "replace").strip()


def _resolve_uncached(path: str) -> RepoIdentity:
    try:
        current = os.path.realpath(path)
        while True:
            dotgit = os.path.join(current, ".git")
            if os.path.lexists(dotgit):
                break
            parent = os.path.dirname(current)
            if parent == current:
                return NOT_GIT
            current = parent
        if os.path.isdir(dotgit):
            gitdir, linked = dotgit, False
        elif os.path.isfile(dotgit):
            text = _read_small(dotgit)
            if not text.startswith("gitdir:"):
                return NOT_GIT
            target = text[len("gitdir:"):].strip()
            if not target:
                return NOT_GIT
            gitdir = target if os.path.isabs(target) else os.path.join(current, target)
            linked = True
        else:
            return NOT_GIT
        commondir_file = os.path.join(gitdir, "commondir")
        if os.path.isfile(commondir_file):
            pointer = _read_small(commondir_file)
            common = pointer if os.path.isabs(pointer) else os.path.join(gitdir, pointer)
        else:
            common = gitdir
        common = os.path.realpath(common)
        if not os.path.isdir(common):
            return NOT_GIT
        main = os.path.dirname(common) if os.path.basename(common) == ".git" else None
        return RepoIdentity(repo_id=common, toplevel=current, main_worktree=main, linked=linked)
    except (OSError, ValueError):
        return NOT_GIT


def resolve(path: str, *, fresh: bool = False, now: float | None = None) -> RepoIdentity:
    """The repository `path` is in. Never raises; never runs a subprocess."""
    if not isinstance(path, str) or not path or "\x00" in path:
        return NOT_GIT
    stamp = time.monotonic() if now is None else now
    if not fresh:
        cached = _memo.get(path)
        if cached is not None and stamp - cached[0] < MEMO_S:
            return cached[1]
    result = _resolve_uncached(path)
    if len(_memo) >= MEMO_MAX:
        _memo.clear()
    _memo[path] = (stamp, result)
    return result
