"""Clickable links in orchestrator message text (cc-clickable-links, final-plan D2-D4).

The frontend finds CANDIDATES in message text. This module decides which path candidates name
something real, and validates what a click may open. Two routes in app.py use it:

* POST /api/sessions/{key}/links/check — READ-ONLY: `os.stat` on each candidate, never a
  subprocess, never mutations-gated.
* POST /api/sessions/{key}/actions/open-link — a mutation behind the usual guards; the only
  child it can ever run is `/usr/bin/open`, with an argv ARRAY built by actions.CommandTable.

Both routes also refuse a request whose Host is not loopback (project_api.host_allowed), in a
middleware that runs BEFORE the reconcile middleware: they report filesystem facts and launch a
program, so they get the folder browser's DNS-rebinding guard.

A relative candidate is joined to the SESSION'S OWN ROOT, which the server looks up in its own
inventory; the client never supplies a base directory (C3). A path click only ever shows the
target in Finder — `open -R` for a file, `open` for a folder — so nothing here can hand a file to
an editor or to its default application (C2). A PACKAGE-LIKE directory (`Tool.app`, `Notes.rtfd`;
see looks_like_package) is reported and handled as a file, because `open` on it would launch the
app or open the document in its editor; it is only ever revealed.

This module imports nothing that can start a process (a test pins that).
"""

from __future__ import annotations

import os
import re
import stat
from typing import Literal

#: Per-request bounds for the check route (D4). app.py's check route enforces them (refusing in
#: the Problem shape), the frontend chunks at the same size (links.ts CANDIDATES_PER_REQUEST), and
#: models.py imports them for its 4x model-level backstops.
CANDIDATES_MAX = 64
CANDIDATE_MAX_CHARS = 1024
#: The open route's target cap. A URL may be longer than any path candidate.
TARGET_MAX_CHARS = 2048

#: Absolute, so the child PATH can never substitute another `open`.
OPEN_BIN = "/usr/bin/open"

PathKind = Literal["file", "directory"]

_LINE_SUFFIX = re.compile(r":\d+(?::\d+)?$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class LinkRefused(ValueError):
    """A target that may not be opened. `str(exc)` is the plain-English reason shown inline."""


def strip_line_suffix(candidate: str) -> str:
    """`app.py:12` and `app.py:12:4` both name `app.py`; the suffix is display only (D2)."""
    return _LINE_SUFFIX.sub("", candidate)


def resolve_path(candidate: str, root: str) -> tuple[str, PathKind] | None:
    """Resolve one path candidate for the session rooted at `root` (D3).

    absolute -> as written; `~/...` -> this server user's home; relative (contains `/`) ->
    joined to `root`. Returns (normalised path, kind) only for an existing regular file or
    directory; everything else — missing, a socket/FIFO/device, a URL, an option-looking or
    control-character string, an over-long one — is None, which the UI renders as plain text.
    """
    if (not candidate or len(candidate) > CANDIDATE_MAX_CHARS or _CONTROL.search(candidate)
            or candidate.startswith("-") or "://" in candidate):
        return None
    text = strip_line_suffix(candidate)
    if text.startswith("~/"):
        home = os.path.expanduser("~")
        if not os.path.isabs(home) or not text[2:].strip("/"):      # "~/" alone is not a path
            return None
        path = os.path.join(home, text[2:])
    elif text.startswith("/"):
        if not text.strip("/"):
            return None
        path = text
    elif "/" in text and not text.startswith("~"):
        if not os.path.isabs(root):
            return None
        path = os.path.join(root, text)
    else:
        return None
    path = os.path.normpath(path)
    try:
        mode = os.stat(path).st_mode
    except (OSError, ValueError):
        return None
    if stat.S_ISDIR(mode):
        return path, ("file" if looks_like_package(path) else "directory")
    if stat.S_ISREG(mode):
        return path, "file"
    return None


def looks_like_package(path: str) -> bool:
    """A directory macOS may treat as ONE document or app. `open` on it launches the app or opens
    the document in its editor (C2), so it is revealed instead. Two signals, os.path only:

    * its REAL name (symlinks resolved, so `tool -> Tool.app` is caught) has a non-numeric
      extension: `Tool.app`, `Foo.APP`, `Notes.rtfd`, `Doc.pages`, `X.bundle`. A numeric one
      (`v1.2`, `python3.14`, `release-2.0`) is an ordinary versioned folder, and a leading-dot
      name (`.dev`) is an ordinary hidden folder;
    * it holds `Contents/Info.plist` (an app or bundle without an extension).

    A false positive is a Finder reveal instead of a Finder window — never an editor. Known
    limit: a package marked only by its bundle bit (no extension, no Info.plist) is opened."""
    real = os.path.realpath(path)
    stem, ext = os.path.splitext(os.path.basename(real.rstrip("/")))
    if stem and len(ext) > 1 and not ext[1:].isdigit():
        return True
    return os.path.isfile(os.path.join(real, "Contents", "Info.plist"))


def check(candidates: list[str], root: str) -> dict[str, PathKind | None]:
    """The check route's answer: candidate -> "file" | "directory" | None."""
    results: dict[str, PathKind | None] = {}
    for candidate in candidates:
        found = resolve_path(candidate, root)
        results[candidate] = found[1] if found else None
    return results


def require_path(candidate: str, root: str) -> tuple[str, PathKind]:
    """Click-time re-resolution (D3): the request carries the candidate STRING, never a resolved
    path, so a stale confirmation cannot open something that has since gone."""
    if candidate.startswith("-"):
        raise LinkRefused("A path that starts with \"-\" cannot be opened.")
    if len(candidate) > CANDIDATE_MAX_CHARS:
        raise LinkRefused("That path is too long to open.")
    found = resolve_path(candidate, root)
    if found is None:
        raise LinkRefused("No file or folder named %s exists for this session." % candidate[:200])
    return found


def validate_url(text: str) -> str:
    """Scheme allowlist (D4): exactly `http://` or `https://`, a host, no whitespace or control
    characters, nothing option-looking. Everything else — file:, javascript:, custom app
    schemes — is refused."""
    if len(text) > TARGET_MAX_CHARS:
        raise LinkRefused("That link is too long to open.")
    if text.startswith("-"):
        raise LinkRefused("A link that starts with \"-\" cannot be opened.")
    if _CONTROL.search(text) or any(ch.isspace() for ch in text):
        raise LinkRefused("That link contains spaces or control characters.")
    if not (text.startswith("http://") or text.startswith("https://")):
        raise LinkRefused("Only http and https links can be opened.")
    rest = text.split("://", 1)[1]
    if not rest or rest[0] in "/?#":
        raise LinkRefused("That link has no host.")
    return text
