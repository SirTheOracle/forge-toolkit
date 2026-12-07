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
"""
import json
import os
from pathlib import Path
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


def main():
    args = sys.argv[1:]
    if "--version" in args:
        print("0.0.0 (fake agent)")
        return 0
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

    print("fake agent ready", flush=True)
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
