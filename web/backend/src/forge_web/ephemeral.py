"""Which live sessions are throwaway test fixtures (cc-hide-test-sessions plan).

A session is EPHEMERAL when the realpath of its root lies inside a system temp location
(`tempfile.gettempdir()`, /tmp, /private/tmp, /var/folders, /private/var/folders). The test
suites (e.g. tests/forge-bridge/run.sh) start real tmux sessions rooted there. Classification
is on the ROOT, never on the session name: names are not a contract.

Display only: nothing here kills, renames or alters a session.
"""

from __future__ import annotations

import functools
import os
import tempfile
from typing import Iterable

_FIXED = ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")


@functools.lru_cache(maxsize=1)
def system_temp_prefixes() -> tuple[str, ...]:
    """Realpaths of the system temp locations, deduplicated, in a stable order."""
    out: list[str] = []
    for path in (tempfile.gettempdir(), *_FIXED):
        for candidate in (os.path.abspath(path), os.path.realpath(path)):
            candidate = candidate.rstrip("/") or "/"
            if candidate not in out:
                out.append(candidate)
    return tuple(out)


def temp_prefixes() -> tuple[str, ...]:
    """The prefixes `is_ephemeral_root` uses by default (the hermetic test suite, whose own
    fixtures live in the temp dir, replaces this one function)."""
    return system_temp_prefixes()


def is_ephemeral_root(root: str, prefixes: Iterable[str] | None = None) -> bool:
    """True when `root` (resolved) is a temp location or lies inside one."""
    if not root:
        return False
    real = os.path.realpath(root)
    for prefix in (temp_prefixes() if prefixes is None else prefixes):
        prefix = prefix.rstrip("/")
        if not prefix:
            continue
        if real == prefix or real.startswith(prefix + "/"):
            return True
    return False
