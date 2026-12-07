"""Probe-only PreToolUse hook for G0 measurement M3 (is a hook's "async": true honoured?).

Registered by live_activity_probe.py, for Bash only, from a separate --settings file. For a
command containing ASYNC-CAL it records its own start time in the directory given as argv[1]
(the probe's scratch root) and then sleeps 1 s. The probe compares that start time with the
start time ./probe-sleep prints: a gap under 0.5 s means the tool did not wait for the hook.
Every other command returns at once. It prints nothing and never blocks or rewrites a tool.
"""
import json
from pathlib import Path
import sys
import time


def main():
    start = time.time_ns()
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return
    tool_input = payload.get("tool_input") if isinstance(payload, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if isinstance(command, str) and "ASYNC-CAL" in command:
        (Path(sys.argv[1]) / ("async-%d.json" % start)).write_text(json.dumps({"hook_start_ns": start}))
        time.sleep(1.0)


if __name__ == "__main__":
    main()
