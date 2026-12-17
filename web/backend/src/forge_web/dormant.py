"""Session worktrees of a project that no live tmux session is using (cc-start-session-picker).

ADVISORY LISTING; LAUNCH IS THE AUTHORITY. This module only tells the New session dialog which
of a project's worktrees it can offer to resume. Resuming one is the unchanged
`POST /api/spawn {project_id, name}`, and launch.py re-derives and re-checks everything itself
(`forge worktree ensure`, fresh tmux inventories), so a wrong answer here can make the list
incomplete or stale, never start a session somewhere unexpected.

FILE READS ONLY, NEVER A SUBPROCESS (app.py's read-handler invariant). Worktrees are enumerated
the way launch.registered() does: every `<common>/worktrees/<id>/gitdir` names `<worktree>/.git`.

    population   every registered linked worktree W of the project's repository whose folder
                 exists and that no live tmux root equals or lies inside (a display predicate,
                 deliberately stricter than launch's exact-root occupancy guard)
    dormant      W == <parent>/<prefix>-<name> (bin/forge cmd_worktree's layout, resolved exactly
                 as bin/forge does), <name> is a name POST /api/spawn accepts, and no live tmux
                 session anywhere is named <name>
    not_resumable  listed with a reason (name_in_use | outside_layout | unsupported_name)

`resolve_layout` mirrors bin/forge `cmd_worktree` (parent / prefix / main working tree) and
`_worktree_cfg` (the forge-project.yml field rules). A contract test in
tests/test_launch_real_worktree.py pins it against the real `forge worktree ensure`.

Last activity is a FILE-TIME PROXY: the newest mtime of the worktree's admin `logs/HEAD`, `index`,
`HEAD` and the worktree's own `.dev`. It is a recognition hint, not a work log.
"""

from __future__ import annotations

import datetime
import os
import re
from dataclasses import dataclass
from typing import Iterable, Mapping

from . import readers
from .models import SESSION_NAME_RE, DormantSession

READ_MAX = 4096
NAME_RE = re.compile(SESSION_NAME_RE)

#: Every `detail` the endpoint can return. Fixed sentences: never a path, an exception or YAML.
BLOCKER_DETAIL = {
    "directory missing": "Its folder is missing.",
    "no longer a Git repository": "It is no longer a Git repository.",
    "no .claude/forge-project.yml": "It has no .claude/forge-project.yml.",
}
#: An unlaunchable blocker kind this module does not know yet (the plan's fixed set, extended).
BLOCKER_FALLBACK = "It can't be started right now."
TMUX_UNAVAILABLE_DETAIL = "tmux could not be read, so it is not known which sessions are running."
LAYOUT_DETAIL = {
    "config_unreadable": "Its .claude/forge-project.yml could not be read.",
    "config_invalid": "Its forge.worktree settings are not valid.",
    "no_main_worktree": "Its main checkout could not be found.",
    "worktrees_unreadable": "Its worktree list could not be read.",
    "unexpected": "Something went wrong reading its worktrees.",
}

REASONS = ("name_in_use", "outside_layout", "unsupported_name")


@dataclass(frozen=True)
class Layout:
    parent: str        # physical spelling, as bin/forge prints it
    prefix: str
    main_root: str


@dataclass(frozen=True)
class LayoutError:
    code: str          # a LAYOUT_DETAIL key

    @property
    def detail(self) -> str:
        return LAYOUT_DETAIL[self.code]


@dataclass(frozen=True)
class ScanError:
    code: str          # a LAYOUT_DETAIL key

    @property
    def detail(self) -> str:
        return LAYOUT_DETAIL[self.code]


def public_blocker(blocker: str) -> str:
    """projects.launch_blocker() text -> a fixed sentence with no path."""
    for prefix, sentence in BLOCKER_DETAIL.items():
        if blocker.startswith(prefix):
            return sentence
    return BLOCKER_FALLBACK


def _read_small(path: str) -> str:
    with open(path, "rb") as handle:
        data = handle.read(READ_MAX + 1)
    if len(data) > READ_MAX:
        raise OSError("%s is too large" % path)
    return data.decode("utf-8", "replace").strip()


# ── layout (mirror of bin/forge cmd_worktree + _worktree_cfg) ─────────────────


def _main_root(ident) -> str | None:
    """git's main working tree as `git worktree list --porcelain` reports it: the common dir with
    a trailing `/.git` stripped, else the common dir itself (a separate-git-dir source)."""
    common = ident.repo_id
    if not common:
        return None
    main = ident.main_worktree if ident.main_worktree else common
    if not os.path.isdir(main):
        return None
    return os.path.realpath(main)


def _config(toplevel: str) -> dict | LayoutError:
    """The `forge.worktree` mapping, with _worktree_cfg's document rules."""
    result = readers.read_yaml(os.path.join(toplevel, ".claude", "forge-project.yml"))
    if result.state != "ok":
        return LayoutError("config_unreadable")
    data = result.data
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return LayoutError("config_unreadable")
    forge = data.get("forge", {})
    if forge is None:
        forge = {}
    if not isinstance(forge, dict):
        return LayoutError("config_invalid")
    worktree = forge.get("worktree", {})
    if worktree is None:
        worktree = {}
    if not isinstance(worktree, dict):
        return LayoutError("config_invalid")
    return worktree


def _field(worktree: dict, name: str) -> str | LayoutError:
    """_worktree_cfg's scalar rules for `parent` / `prefix`: absent or null -> "", a non-string
    is an error, an explicitly empty parent is an error, an unsafe explicit prefix is an error."""
    value = worktree.get(name, "")
    if value is None:
        return ""
    if not isinstance(value, str):
        return LayoutError("config_invalid")
    if name == "parent" and "parent" in worktree and not value:
        return LayoutError("config_invalid")
    if name == "prefix" and "prefix" in worktree and (
            not value or value in (".", "..") or "/" in value or "\\" in value or "\0" in value):
        return LayoutError("config_invalid")
    # bin/forge validates the RAW value, prints expanduser(value), and reads it back through
    # bash's $(...), which drops NUL bytes and trailing newlines; the empty -> default fallbacks
    # in resolve_layout run after this, as bin/forge's `[ -n ... ] ||` lines do.
    return os.path.expanduser(value).replace("\0", "").rstrip("\n")


def _physical(parent: str, cwd: str) -> str:
    """bin/forge's parent normalisation: abspath(expanduser(p)) against the launch cwd, realpath
    of the nearest existing ancestor, then the not-yet-created suffix appended."""
    path = os.path.expanduser(parent)
    if not os.path.isabs(path):
        path = os.path.join(os.path.realpath(cwd), path)
    path = os.path.normpath(path)
    suffix: list[str] = []
    while not os.path.lexists(path):
        head, leaf = os.path.split(path)
        if not leaf:
            break
        suffix.append(leaf)
        path = head
    path = os.path.realpath(path)
    for leaf in reversed(suffix):
        path = os.path.join(path, leaf)
    return path


def resolve_layout(directory: str, ident, env: Mapping[str, str] | None = None) -> Layout | LayoutError:
    """<parent> and <prefix> exactly as `forge worktree ensure --from <directory>` resolves them.

    `directory` is the project's saved directory (launch's cwd and --from); `ident` its fresh
    repo_identity. FORGE_WORKTREE_PARENT, when set and non-empty, short-circuits the configured
    parent entirely (bin/forge's `${FORGE_WORKTREE_PARENT:-$(_worktree_cfg ... parent)}`), so an
    invalid configured parent is never read under it. The prefix is always read and validated.
    """
    env = os.environ if env is None else env
    main_root = _main_root(ident)
    if main_root is None or not ident.toplevel:
        return LayoutError("no_main_worktree")
    worktree = _config(ident.toplevel)
    if isinstance(worktree, LayoutError):
        return worktree
    override = env.get("FORGE_WORKTREE_PARENT") or ""
    if override:
        parent = override
    else:
        parent = _field(worktree, "parent")
        if isinstance(parent, LayoutError):
            return parent
    if not parent:
        parent = os.path.join(main_root, ".forge-worktrees")
    prefix = _field(worktree, "prefix")
    if isinstance(prefix, LayoutError):
        return prefix
    if not prefix:
        prefix = os.path.basename(main_root)
    if prefix in (".", "..") or "/" in prefix or "\\" in prefix:
        return LayoutError("config_invalid")
    return Layout(parent=_physical(parent, directory), prefix=prefix, main_root=main_root)


# ── per-worktree facts ───────────────────────────────────────────────────────


_HEX = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


def branch_of(admin_dir: str) -> str | None:
    """`feat/x`, `detached at a41c9e2`, or None when HEAD is unreadable or unrecognised."""
    try:
        head = _read_small(os.path.join(admin_dir, "HEAD"))
    except OSError:
        return None
    if head.startswith("ref:"):
        ref = head[len("ref:"):].strip()
        if ref == "refs/heads/.invalid":                     # reftable keeps a placeholder HEAD
            return None
        if ref.startswith("refs/heads/"):
            return ref[len("refs/heads/"):] or None
        if ref.startswith("refs/"):
            return ref[len("refs/"):] or None
        return ref or None
    if _HEX.match(head):
        return "detached at %s" % head[:7]
    return None


def _activity_ts(admin_dir: str, worktree: str) -> float | None:
    newest: float | None = None
    for path in (os.path.join(admin_dir, "logs", "HEAD"), os.path.join(admin_dir, "index"),
                 os.path.join(admin_dir, "HEAD"), os.path.join(worktree, ".dev")):
        try:
            stamp = os.stat(path).st_mtime
        except OSError:
            continue
        newest = stamp if newest is None else max(newest, stamp)
    return newest


def iso_utc(stamp: float) -> str:
    return datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def last_activity(admin_dir: str, worktree: str) -> str | None:
    """ISO-8601 UTC (`...Z`) of the newest of four file times; None when none is readable.
    A file-time proxy, not a record of the session's work."""
    stamp = _activity_ts(admin_dir, worktree)
    return None if stamp is None else iso_utc(stamp)


# ── the scan ─────────────────────────────────────────────────────────────────


def _occupied(worktree: str, live_roots: Iterable[str]) -> bool:
    """DISPLAY PREDICATE: a live root equal to, or inside, the worktree hides it. Launch's own
    occupancy guard compares exact realpaths only (launch.py step 6); this is stricter on purpose."""
    inside = worktree.rstrip("/") + "/"
    return any(root == worktree or root.startswith(inside) for root in live_roots)


def scan(common: str, layout: Layout, live: Iterable[tuple[str, str]]) -> list[DormantSession] | ScanError:
    """Every not-running session worktree of the repository at `common`, classified and sorted
    (dormant first; then newest activity first, unknown last; then name). `live` is the confirmed
    inventory's (name, realpath root) pairs. Complete: no cap."""
    base = os.path.join(common, "worktrees")
    try:
        entries = os.listdir(base)
    except FileNotFoundError:
        return []
    except OSError:
        return ScanError("worktrees_unreadable")
    live = list(live)
    live_names = {name for name, _root in live}
    live_roots = [root for _name, root in live]
    stem = layout.prefix + "-"
    rows: list[tuple[DormantSession, float | None]] = []
    for entry in entries:
        admin = os.path.join(base, entry)
        try:
            pointer = _read_small(os.path.join(admin, "gitdir"))
        except OSError:
            continue                                   # vanished or unreadable mid-scan
        if not pointer:
            continue
        if not os.path.isabs(pointer):
            pointer = os.path.join(admin, pointer)
        worktree = os.path.realpath(os.path.dirname(pointer))
        if not os.path.isdir(worktree):
            continue                                   # record whose folder is gone
        if _occupied(worktree, live_roots):
            continue                                   # running: the Sessions rail shows it
        leaf = os.path.basename(worktree)
        fits = os.path.dirname(worktree) == layout.parent and leaf.startswith(stem) and len(leaf) > len(stem)
        reason: str | None
        if not fits:
            name, reason = leaf, "outside_layout"
        else:
            name = leaf[len(stem):]
            if not NAME_RE.match(name):
                reason = "unsupported_name"
            elif name in live_names:
                reason = "name_in_use"
            else:
                reason = None
        stamp = _activity_ts(admin, worktree)
        rows.append((DormantSession(
            name=name, branch=branch_of(admin), last_activity=None if stamp is None else iso_utc(stamp),
            status="dormant" if reason is None else "not_resumable", reason=reason,
        ), stamp))
    rows.sort(key=lambda row: (row[0].status != "dormant", row[1] is None, -(row[1] or 0.0), row[0].name))
    return [row for row, _stamp in rows]
