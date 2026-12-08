"""Test-only stand-in for the `claude` binary in test_live_activity_probe.py. Never a probe input.

Started by live_activity_probe.py exactly as the real agent is (typed into the probe pane's
shell), it reads the hooks from the scratch project's settings files and, for every line typed
into it, plays one turn: UserPromptSubmit, a text record, PreToolUse and PostToolUse for one
Bash call, a final text record, Stop. "/exit" ends it. It talks to no model and no network.
Test modes (first argument): --fake-reject-settings ignores the --settings document, as an agent
that rejects it would; --fake-silent starts but never fires a hook, as a launch stuck on a dialog;
--fake-die-after-first plays the first turn and then fires nothing more, as a session that hit a
usage limit or an API error; --fake-exit-during N plays N-1 turns, records the Nth prompt and exits
before that turn's Stop, as an agent process that died part-way (mid-turn, so its death never races
the probe typing the next prompt); --fake-no-stop records each prompt but never ends a turn; --fake-no-stop-from N
plays turns normally until turn N, from which on it records each prompt but never ends the turn;
--fake-m8e-running answers the M8 Escape prompt with a running `./probe-sleep 60` PreToolUse and no
Stop, as a turn the probe then interrupts with Escape.
Startup dialogs (p1r8), drawn in raw keyboard mode before the agent is ready, every key received logged
one name per line to .fake-dialog-keys in its cwd: --fake-trust-default-no shows Claude Code's
project-trust dialog as captured from the real probe, "❯ No, exit" selected and "Yes, I trust this
folder" below it (Enter on No exits, as Claude Code does); --fake-trust-default-yes the same with Yes
selected; --fake-trust-unrecognised a trust dialog whose rows use wording the probe does not recognise;
--fake-trust-outside the default-No dialog also naming a folder outside the scratch root;
--fake-startup-dialog a different selection dialog (a login menu) that the probe must never answer.
--fake-trust-no-clear and --fake-trust-outside-no-clear (p1r9) draw the default-No dialog, the second
with a folder outside the scratch root inside the dialog, without clearing the screen, as Claude Code
draws on the main screen: the shell's echo of the launch line (the agent binary's path, outside scratch)
stays visible above the dialog. Every mode ends startup with an input-prompt row (">") as its ready
screen, except --fake-no-ready, whose ready screen has none.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid


def hooks(paths):
    table = {}
    for path in paths:
        try:
            data = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            continue
        for event, groups in (data.get("hooks") or {}).items():
            for group in groups:
                for hook in group.get("hooks", []):
                    table.setdefault(event, []).append(hook["command"])
    return table


TRUST_HEADER = [
    "Quick safety check: Is this a project you created or one you trust? (Like your own code, a",
    "well-known open source project, or work from your team). If not, take a moment to review",
    "what's in this folder first.",
    "",
    "Claude Code'll be able to read, edit, and execute files here.",
    "",
    "\u26a0 This folder pre-approves 6 tool permissions in .claude/settings.json:",
    "  Bash(printf:*), Bash(./probe-sleep:*), Bash(false), Agent, and Read(./probe-input.txt)",
    "These will apply without asking. Only proceed if you trust this configuration.",
    "\u26a0 This folder configures hooks that can run commands without asking, declared in",
    ".claude/settings.json",
    "",
    "Trusting this folder loads .claude/settings.json (runs commands).",
]
KEYS = {"\x1b[A": "Up", "\x1bOA": "Up", "\x1b[B": "Down", "\x1bOB": "Down", "\r": "Enter", "\n": "Enter"}


def dialog(header, labels, selected, clear=True):
    """Draw a selection dialog, read keys in raw mode, log them; return the chosen label (None on EOF).
    clear=False draws below whatever the screen shows (saved cursor; redraw clears only below it)."""
    import termios
    import tty
    log = Path.cwd() / ".fake-dialog-keys"
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    if not clear:
        sys.stdout.write("\r\n\x1b7")      # save the cursor below the launch echo
    try:
        while True:
            rows = ["%s %s" % ("\u276f" if i == selected else " ", label) for i, label in enumerate(labels)]
            sys.stdout.write(("\x1b[2J\x1b[H" if clear else "\x1b8\x1b[J") + "\r\n".join(header + [""] + rows + ["", "Enter to confirm \u00b7 Esc to cancel"])
                             + "\r\n")
            sys.stdout.flush()
            data = os.read(fd, 64).decode(errors="replace")
            if not data:
                return None
            for key in re.findall(r"\x1b[\[O][A-D]|\x1b|\r|\n|.", data, re.S):
                name = KEYS.get(key, "other")
                with log.open("a") as stream:
                    stream.write(name + "\n")
                if name == "Up":
                    selected = max(0, selected - 1)
                elif name == "Down":
                    selected = min(len(labels) - 1, selected + 1)
                elif name == "Enter":
                    return labels[selected]
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def startup(args):
    """Play a startup dialog if a mode asks for one; False if the agent must exit instead of starting."""
    trusted = ["No, exit", "Yes, I trust this folder"]
    outside = ["", "  /usr/share/forge-g0-elsewhere"]
    clear = True
    if "--fake-trust-no-clear" in args:
        chosen, clear = dialog(TRUST_HEADER, trusted, 0, clear=False), False
    elif "--fake-trust-outside-no-clear" in args:
        chosen, clear = dialog(TRUST_HEADER + outside, trusted, 0, clear=False), False
    elif "--fake-trust-default-no" in args:
        chosen = dialog(TRUST_HEADER, trusted, 0)
    elif "--fake-trust-default-yes" in args:
        chosen = dialog(TRUST_HEADER, trusted, 1)
    elif "--fake-trust-outside" in args:
        chosen = dialog(TRUST_HEADER + outside, trusted, 0)
    elif "--fake-trust-unrecognised" in args:
        chosen = dialog(TRUST_HEADER, ["Yes, trust this folder", "No"], 0)   # wording the probe does not know
    elif "--fake-startup-dialog" in args:
        chosen = dialog(["Select login method:"], ["1. Claude account with subscription",
                                                   "2. Anthropic Console account"], 0)
    else:
        return True
    sys.stdout.write("\x1b[2J\x1b[H" if clear else "\x1b8\x1b[J")
    if chosen != "Yes, I trust this folder":
        print("Claude Code didn't start because this folder isn't trusted.", flush=True)
        return False
    return True


def main():
    args = sys.argv[1:]
    if "--version" in args:
        print("0.0.0 (fake agent)")
        return 0
    if not startup(args):
        return 1
    session = args[args.index("--session-id") + 1] if "--session-id" in args else str(uuid.uuid4())
    extra = [args[args.index("--settings") + 1]] if "--settings" in args else []
    if "--fake-reject-settings" in args:
        extra = []
    silent = "--fake-silent" in args
    die_after_first = "--fake-die-after-first" in args
    no_stop_from = (1 if "--fake-no-stop" in args else
                    int(args[args.index("--fake-no-stop-from") + 1]) if "--fake-no-stop-from" in args else None)
    exit_during = int(args[args.index("--fake-exit-during") + 1]) if "--fake-exit-during" in args else None
    turns = 0
    table = hooks([Path.cwd() / ".claude/settings.json", *extra])
    transcript = Path.cwd() / ".fake-transcript.jsonl"
    transcript.touch()

    def fire(event, **fields):
        payload = dict(fields, hook_event_name=event, session_id=session,
                       transcript_path=str(transcript), cwd=str(Path.cwd()))
        for command in table.get(event, []):
            subprocess.run(["/bin/sh", "-c", command], input=json.dumps(payload), text=True,
                           capture_output=True, timeout=30)

    def say(text):
        with transcript.open("a") as stream:
            stream.write(json.dumps({"type": "assistant", "sessionId": session, "uuid": str(uuid.uuid4()),
                                     "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
                                     + ".%03dZ" % (int(time.time() * 1000) % 1000),
                                     "message": {"content": [{"type": "text", "text": text}]}}) + "\n")
        print(text, flush=True)

    print("fake agent ready" if "--fake-no-ready" in args else "fake agent ready\n> ", flush=True)
    for line in sys.stdin:
        prompt = line.strip()
        if prompt == "/exit":
            return
        if not prompt or silent or (die_after_first and turns >= 1):
            continue
        turns += 1
        fire("UserPromptSubmit", prompt=prompt)
        if exit_during is not None and turns >= exit_during:
            return
        if no_stop_from is not None and turns >= no_stop_from:
            continue
        if "--fake-m8e-running" in args and "-M8E." in prompt:
            fire("PreToolUse", tool_name="Bash", tool_use_id="toolu_m8e", tool_input={"command": "./probe-sleep 60"})
            continue
        say("Working on: " + prompt[:40])
        tool_id = "toolu_" + uuid.uuid4().hex[:12]
        fire("PreToolUse", tool_name="Bash", tool_use_id=tool_id, tool_input={"command": "printf fake"})
        fire("PostToolUse", tool_name="Bash", tool_use_id=tool_id, tool_input={"command": "printf fake"},
             tool_response={"stdout": "fake"})
        say("Done.")
        fire("Stop", last_assistant_message="Done.")


if __name__ == "__main__":
    sys.exit(main())
