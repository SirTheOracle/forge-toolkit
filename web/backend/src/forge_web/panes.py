"""Context usage per pane, read from each agent's own status line.

Claude Code prints `ctx: 91k (9%)` (share USED); Codex prints `Context 42% left` (share
REMAINING). Both are normalised here to one number: percent of the context window used.

Read-only: `tmux list-panes` and `tmux capture-pane` on the visible screen. A pane whose status
line cannot be read reports `used_pct=None`; it is never guessed.
"""
from __future__ import annotations

import datetime
import hashlib
import importlib.util
import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .config import Config, child_env
from .models import PaneContext


@dataclass(frozen=True)
class Pane0Screen:
    pane_id: str
    digest: str
    captured_at: str

PANE_TIMEOUT_S = 2.0
#: The forge layout's seats, by pane index in window 0 (bin/forge-bridge pane_name).
PANE_LABELS = {0: "orchestrator", 1: "claude-opus", 2: "claude-sonnet", 3: "codex-a", 4: "codex-b"}
MAX_PANES = 8

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
_CLAUDE = re.compile(r"ctx:\s*(\d+(?:\.\d+)?k?)\s*\((\d{1,3})%\)")
_CODEX = re.compile(r"\bContext\s+(\d{1,3})%\s+left\b")


def parse_context(screen: str) -> tuple[int | None, str | None]:
    """(percent used, token count as printed) from one pane's visible screen."""
    lines = [line for line in _ANSI.sub("", screen).splitlines() if line.strip()][-12:]
    for line in reversed(lines):
        claude = _CLAUDE.search(line)
        if claude and 0 <= int(claude.group(2)) <= 100:
            return int(claude.group(2)), claude.group(1)
        codex = _CODEX.search(line)
        if codex and 0 <= int(codex.group(1)) <= 100:
            return 100 - int(codex.group(1)), None
    return None, None


def _tmux(cfg: Config, *args: str) -> str | None:
    try:
        proc = subprocess.run([str(cfg.exe.tmux), *args], env=child_env(cfg),
                              capture_output=True, text=True, timeout=PANE_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return proc.stdout if proc.returncode == 0 else None


@lru_cache(maxsize=8)
def _roster_reader(checkout: Path):
    """Load the same roster parser Forge uses from the launcher-pinned checkout."""
    spec = importlib.util.spec_from_file_location("forge_panes", checkout / "lib" / "forge_panes.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.roster


def read_roster(cfg: Config, session_id: str, timeout: float = PANE_TIMEOUT_S) -> tuple[str, ...] | None:
    try:
        return _roster_reader(cfg.checkout)(session_id, tmux=str(cfg.exe.tmux),
                                            timeout=timeout, env=child_env(cfg))
    except (OSError, ValueError):
        return None


def read_panes(cfg: Config, session_id: str) -> tuple[list[PaneContext], Pane0Screen | None]:
    """Return contexts for rostered seats and a separate pane-0 observation."""
    roster = read_roster(cfg, session_id)
    listing = _tmux(cfg, "list-panes", "-t", "%s:0" % session_id, "-F", "#{pane_index}\t#{pane_id}")
    if listing is None:
        return [], None
    out: list[PaneContext] = []
    pane0: Pane0Screen | None = None
    for row in listing.splitlines()[:MAX_PANES]:
        index, _, pane_id = row.partition("\t")
        if not index.isdigit() or not pane_id.startswith("%"):
            continue
        seat = int(index)
        if seat in PANE_LABELS and seat != 0 and (roster is None or PANE_LABELS[seat] not in roster):
            continue
        screen = _tmux(cfg, "capture-pane", "-p", "-t", pane_id)
        used, tokens = parse_context(screen) if screen else (None, None)
        out.append(PaneContext(pane=seat, label=PANE_LABELS.get(seat, "pane %s" % index),
                               used_pct=used, tokens=tokens))
        if index == "0" and screen is not None:
            plain = _ANSI.sub("", screen)
            pane0 = Pane0Screen(
                pane_id=pane_id,
                digest=hashlib.sha256(plain.encode("utf-8", "replace")).hexdigest(),
                captured_at=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
    return out, pane0


def read_pane_context(cfg: Config, session_id: str) -> list[PaneContext]:
    """Backward-compatible context API; output is unchanged by pane-0 observation."""
    return read_panes(cfg, session_id)[0]


#: review finding 1c: how much of an option's (already 60-char-clipped) label must be visible
#: on screen to count as a match. Short enough to survive terminal wrapping cutting the label
#: off mid-word; long enough that two options never share a prefix this long.
OPTION_PREFIX_LEN = 24
_OPTION_LINE = re.compile(r"^[^\d]{0,8}([1-8])[.)\]:]?\s+(.*)$")


def capture_pane0(cfg: Config, target: str) -> str | None:
    """The pane's visible screen, ANSI-stripped, straight from tmux — no shell, server-resolved
    target, same primitive `read_panes` already uses. None on ANY failure (timeout, missing
    pane, non-zero exit): callers must fail CLOSED, never guess the screen's contents."""
    screen = _tmux(cfg, "capture-pane", "-p", "-t", target)
    return _ANSI.sub("", screen) if screen is not None else None


def option_visible(screen: str | None, option_index: int, label: str) -> bool:
    """True only if `screen` has a line that starts with the option's number (1-8, as the
    pane's selector renders it) followed by the START of `label` (whitespace-collapsed,
    `OPTION_PREFIX_LEN` chars) — review finding 1c's fail-closed screen check. An empty/absent
    capture, or an empty label, is never a match."""
    if not screen or not (1 <= option_index <= 8):
        return False
    prefix = re.sub(r"\s+", " ", label).strip()[:OPTION_PREFIX_LEN]
    if not prefix:
        return False
    for line in screen.splitlines():
        m = _OPTION_LINE.match(line)
        if m is None or int(m.group(1)) != option_index:
            continue
        rest = re.sub(r"\s+", " ", m.group(2)).strip()
        if rest[:len(prefix)] == prefix:
            return True
    return False
