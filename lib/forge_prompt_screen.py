"""Classify and redact the visible part of a tmux capture without doing I/O."""

import hashlib
import re
from typing import NamedTuple


# Keep this data list in textual parity with forge-bridge's V3 normalization.
strip_rules = [
    (r'\x1B\[[0-9;]*[A-Za-z]', ''),
    (r'\x1B\][0-9;]*\x07', ''),
    (r'^•\s+Working\s+\([^)]*\)(\s+·\s+.*)?$', '• Working (...)'),
    (r'^─\s+Worked\s+for\s+\d+m?\s*\d*s\s*─*$', '─ Worked for X ──'),
    (r'…\s*$', ''),
    (r'[⠀-⣿]+\s*$', ''),
    (r'\s+$', ''),
]
# Escaped colors/OSC are unnecessary in captures. Strip them defensively, including
# OSC strings terminated with ST. Preserve the spaces in the composer for matching.
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')
BOX = str.maketrans('', '', ''.join(chr(code) for code in range(0x2500, 0x2580)))
WITHHELD = '(prompt text withheld: redaction rules unavailable)'
PRIORITY = ('prompt', 'unnumbered', 'busy', 'idle', 'unknown')
# The keyboard-hint footer that closes a CLI's idle composer chrome (Codex 0.177:
# "← for agents · ? for shortcuts"). Matched on the buffer's last row only. A freshly
# launched pane appends "⚠ 1 warning · f2 to view" until its first /clear; only that
# literal hint may follow, so arbitrary trailing text still fails the match.
FOOTER = re.compile(
    r'(?:^|·\s*)\?\s+for shortcuts(?:\s+⚠\s*\d+\s+warnings?\s+·\s+f2 to view)?\s*$')


class Verdict(NamedTuple):
    state: str
    excerpt: str = ''
    prompt_sig: str = ''
    kind: str = ''


class Menu(NamedTuple):
    first: int
    last: int
    header: int | None
    kind: str


def _visible(capture_text, height):
    lines = [ANSI.sub('', line) for line in capture_text.splitlines()[-(height or 25):]]
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def _v3(line):
    for pattern, replacement in strip_rules:
        line = re.sub(pattern, replacement, line, flags=re.M)
    return line


def _logical_lines(lines, width):
    logical = []
    join_next = False
    for line in lines:
        clean = _v3(line).translate(BOX).strip()
        if not clean:
            join_next = False
            continue
        if join_next:
            logical[-1] += clean
        else:
            logical.append(clean)
        join_next = bool(width and len(clean) >= max(1, width - 4))
    return logical


def _normal_key(text):
    return re.sub(r'[\s›❯>]+', '', text)


def _digest(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:12]


def _tail(items, count):
    return [idx for idx, line in enumerate(items) if line.strip()][-count:]


def _continued(line):
    return bool(re.match(r'^[ │]+\S', line))


def _is_border(line):
    """True for a row drawn entirely in box-drawing characters: the
    horizontal rule a real composer's border/footer chrome always is, and
    an echoed line's own wrapped continuation text never is.
    """
    stripped = line.strip()
    return bool(stripped) and not stripped.translate(BOX).strip()


def _footer_block(lines, idx):
    """True when everything below the composer row at idx is its own footer chrome:
    at most one blank row, then 1-4 contiguous non-blank rows (the model/context status
    line, possibly wrapped) whose last row is the "? for shortcuts" hint at the bottom
    of the buffer. An echoed prior turn is followed by a blank-separated response and
    whatever sits below it, so a second blank gap or a non-footer last row rejects it.
    """
    rest = lines[idx + 1:]
    if rest and not rest[0].strip():
        rest = rest[1:]
    return (0 < len(rest) <= 4 and all(line.strip() for line in rest)
            and bool(FOOTER.search(rest[-1])))


def _menu_run(matches, lines, first, stops):
    """Walk a consecutive option run, allowing at most three wrapped rows per gap."""
    options = [first]
    for idx in range(first + 1, len(lines)):
        if idx in stops:
            break
        match = matches[idx]
        if match:
            if int(match['n']) != int(matches[options[-1]]['n']) + 1:
                break
            options.append(idx)
        elif idx - options[-1] > 3 or not _continued(lines[idx]):
            break
    return options


def _menus(lines, table, stops):
    options = table['option_line']
    matches = [options.match(line) for line in lines]
    menus = []
    for first in range(len(lines) - 1, -1, -1):
        match = matches[first]
        if not match or match['n'] != '1':
            continue
        run = _menu_run(matches, lines, first, stops)
        if len(run) >= 2 and sum(bool(matches[i]['cur']) for i in run) == 1:
            menus.append(Menu(first, run[-1], None, 'menu'))

    # Use the runtime approval signal even when the top of a dialog has scrolled away.
    approval = table.get('approval_prompt')
    text = '\n'.join(lines)
    for match in approval.finditer(text) if approval else ():
        start = text.count('\n', 0, match.start())
        first = text.count('\n', 0, match.end())
        if first < len(matches) and matches[first]:
            run = _menu_run(matches, lines, first, stops)
            last = run[-1]
        else:
            last = first
        # Upgrade a whole structural run when the selected Claude option is below its
        # first option, or when a Codex header precedes the run.
        whole = next((menu for menu in menus if menu.first <= first <= menu.last), None)
        if whole:
            menus.remove(whole)
            first, last = whole.first, whole.last
        menus.append(Menu(first, last, start if start < first else None, 'approval'))
    return menus


def _excerpt(lines, width, redact):
    if redact is None:
        return WITHHELD
    logical = [redact(line) for line in _logical_lines(lines, width)]
    text = ' · '.join(logical)
    if len(text) <= 240:
        return text
    if len(logical[-1]) >= 240:
        return logical[-1][:239] + '…'
    return '…' + text[-239:]


def _prompt(lines, menu, width, redact):
    end = menu.last
    for idx in range(menu.last + 1, min(menu.last + 4, len(lines))):
        previous = _v3(lines[idx - 1]).translate(BOX).strip()
        if not width or len(previous) < max(1, width - 4) or not _continued(lines[idx]):
            break
        end = idx
    prefix = _tail(lines[:menu.first], 6)
    if menu.header is not None and menu.header not in prefix:
        prefix.insert(0, menu.header)
    region = [lines[idx] for idx in prefix] + lines[menu.first:end + 1]
    # Hash directly adjacent visible content across wraps. Only the digest leaves
    # this function. The excerpt passes through the shared redactor separately.
    before = _normal_key(''.join(_logical_lines(lines[:menu.first], width)))[-160:]
    options = _normal_key(''.join(_logical_lines(lines[menu.first:end + 1], width)))
    sig = _digest(f'{options}\n{before}')
    return Verdict('prompt', _excerpt(region, width, redact), sig, menu.kind)


def _other(lines, state, width, redact):
    text = _excerpt([lines[idx] for idx in _tail(lines, 6)], width, redact)
    identity = WITHHELD if redact is None else ''.join(
        redact(line) for line in _logical_lines(lines, width))
    return Verdict(state, text, _digest(_normal_key(identity)), state)


def _family(lines, width, table, redact):
    option_line = table.get('option_line')
    if not option_line or not {'cur', 'n'} <= option_line.groupindex.keys():
        return _other(lines, 'unknown', width, redact)
    work = table.get('active_work_marker')
    composer = table.get('composer')
    working = {idx for idx, line in enumerate(lines) if work and work.search(line)}
    composing = {idx for idx, line in enumerate(lines) if composer and composer.search(line)}
    stops = working | composing
    menus = _menus(lines, table, stops)
    # A positive composer or work marker below an old menu shows the menu is gone.
    # A composer above a live overlay says nothing about whether the overlay blocks.
    candidates = [menu for menu in menus if not any(idx > menu.last for idx in stops)]
    if candidates:
        return _prompt(lines, max(candidates, key=lambda menu: menu.last), width, redact)
    tail8 = _tail(lines, 8)
    for idx in reversed(tail8):
        if not any(stop > idx for stop in stops) and any(
            expression.search(lines[idx]) for expression in table.get('unnumbered', ())
        ):
            return _other(lines, 'unnumbered', width, redact)
    if working.intersection(_tail(lines, 12)):
        return Verdict('busy')
    # A composer match only means the pane is idle when it sits at the true bottom
    # of the buffer (nothing after it, or immediately followed by its own border/
    # footer chrome — every real capture draws that chrome as a row of
    # box-drawing characters with zero gap below the composer). An echoed
    # prior-turn line uses the same cursor glyph but, when it wraps, its own
    # continuation row is ordinary prose glued below it with the same zero
    # gap — non-blank just like real chrome, but never built from box-drawing
    # characters — so a border check, not a blankness check, must gate this.
    # Codex 0.177 draws no border: one blank row, a plain-text status line, then the
    # "? for shortcuts" footer as the last row. That exact shape is chrome too.
    bottom = len(lines) - 1
    if any(idx == bottom or _is_border(lines[idx + 1]) or _footer_block(lines, idx)
           for idx in composing.intersection(tail8)):
        return Verdict('idle')
    return _other(lines, 'unknown', width, redact)


def detect(capture_text, height, width, family, tables, redact):
    """Return one verdict for a CLI family, or evaluate both when no family is stamped."""
    lines = _visible(capture_text, height)
    families = (family,) if family else ('claude', 'codex')
    verdicts = [_family(lines, width, tables.get(name, {}), redact) for name in families]
    return min(verdicts, key=lambda verdict: PRIORITY.index(verdict.state))
