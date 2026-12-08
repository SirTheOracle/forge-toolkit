"""Read-only folder browser for choosing a project directory (plan §3.5, ledger C8).

DIRECTORY NAMES ONLY. Never a file name, never file contents, sizes or timestamps; no
subprocess. The listing is navigation: `POST /api/projects` re-validates the chosen path on its
own and trusts nothing the browser returned.

The response `path` is always realpath(request path), so `..`, `.` and symlink components
never survive into what the client shows or submits. Any directory the server's own user can
read may be listed: the server is loopback-only and runs as the operator, and projects live
outside $HOME too (external volumes). The route adds a Host guard against DNS rebinding
(project_api.py).
"""

from __future__ import annotations

import os
from typing import Any, Iterable

from . import repo_identity
from .projects import ProjectRecord, effective_repo_id

LIST_MAX = 500
PATH_MAX = 4096


class DirectoryError(Exception):
    """`status` is the HTTP status, `code` the stable Problem code."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


def _validate(path: str) -> str:
    if (not isinstance(path, str) or not path or "\x00" in path
            or len(path.encode("utf-8")) > PATH_MAX or not os.path.isabs(path)):
        raise DirectoryError(422, "invalid_directory",
                             "the path must be absolute, NUL-free and at most %d bytes; relative "
                             "paths and ~ are not expanded" % PATH_MAX)
    return path


def list_directory(path: str | None, *, hidden: bool, records: list[ProjectRecord],
                   shortcuts: Iterable[tuple[str, str, str | None]], home: str) -> dict[str, Any]:
    """The DirectoryListing wire shape as a plain dict.

    `shortcuts` is [(name, directory, repo_id)] from the collector's cache; entries whose
    repository already has a project are dropped here, at request time.
    """
    raw = os.path.realpath(home) if path is None else _validate(path)
    real = os.path.realpath(raw)
    if not os.path.exists(real):
        raise DirectoryError(404, "directory_not_found", "%s does not exist" % raw)
    if not os.path.isdir(real):
        raise DirectoryError(422, "not_a_directory", "%s is not a directory" % raw)
    try:
        with os.scandir(real) as iterator:
            found = list(iterator)
    except OSError as exc:
        raise DirectoryError(403, "directory_unreadable",
                             "%s cannot be listed: %s" % (real, exc.strerror or exc)) from exc

    entries: list[dict[str, Any]] = []
    skipped = 0
    for entry in found:
        name = entry.name
        if name.startswith(".") and not hidden:
            continue
        try:
            is_link = entry.is_symlink()
            is_dir = entry.is_dir(follow_symlinks=True)
        except OSError:
            skipped += 1
            continue
        if is_link and not os.path.exists(entry.path):
            skipped += 1                                  # broken symlink
            continue
        if not is_dir:
            continue                                      # files are never listed
        child = os.path.join(real, name)
        entries.append({"name": name, "path": child,
                        "is_git": os.path.lexists(os.path.join(child, ".git")),
                        "is_symlink": is_link})
    entries.sort(key=lambda item: (item["name"].casefold(), item["name"]))
    truncated = len(entries) > LIST_MAX

    ident = repo_identity.resolve(real)
    covering = None
    project_repos: set[str] = set()
    for record in records:
        rid = effective_repo_id(record)
        project_repos.add(rid)
        if covering is None and ident.repo_id is not None and rid == ident.repo_id:
            covering = {"id": record.id, "name": record.name}

    home_real = os.path.realpath(home)
    out_shortcuts = [{"name": "Home", "directory": home_real}]
    seen = {home_real}
    for name, directory, repo_id in shortcuts:
        if directory in seen or (repo_id is not None and repo_id in project_repos):
            continue
        seen.add(directory)
        out_shortcuts.append({"name": name, "directory": directory})

    return {
        "path": real,
        "parent": None if real == "/" else os.path.dirname(real),
        "in_git": ident.repo_id is not None,
        "repo_toplevel": ident.toplevel,
        "project": covering,
        "entries": entries[:LIST_MAX],
        "truncated": truncated,
        "skipped": skipped,
        "shortcuts": out_shortcuts,
    }


def shortcut_roots(roots: Iterable[str]) -> list[tuple[str, str, str | None]]:
    """discovery.spawn_roots(inventory) mapped to each repository's MAIN checkout (else its
    toplevel), de-duplicated; non-git roots are dropped (they can never be projects)."""
    out: list[tuple[str, str, str | None]] = []
    seen: set[str] = set()
    for root in roots:
        ident = repo_identity.resolve(root)
        if ident.repo_id is None or ident.toplevel is None:
            continue
        directory = ident.main_worktree if ident.main_worktree and os.path.isdir(ident.main_worktree) else ident.toplevel
        if directory in seen:
            continue
        seen.add(directory)
        out.append((os.path.basename(directory.rstrip("/")) or directory, directory, ident.repo_id))
    return out
