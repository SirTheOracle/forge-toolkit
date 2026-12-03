"""Probe-only adapter shim for plan Step 0 (command-center-orchestrator-view).

hook_capture.py forwards every native hook event to `config["adapter"]`; pointing that at this
shim records the adapter PROCESS INTERVAL (start/end ns, pid) so hook overlap is measurable, then
runs the pinned bin/forge-cc-hook with the same argv, stdin and environment. Never installed as a
production hook. It records no prompt or assistant text.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


def main():
    start = time.time_ns()
    raw = sys.stdin.buffer.read()
    hook = os.environ["TURN_PROBE_HOOK"]
    evidence = Path(os.environ["TURN_PROBE_EVIDENCE"])
    done = subprocess.run([sys.executable, hook, *sys.argv[1:]], input=raw,
                          capture_output=True, timeout=10)
    end = time.time_ns()
    record = {"schema": "forge-turn-probe-adapter/1", "pid": os.getpid(),
              "start_ns": start, "end_ns": end, "argv": sys.argv[1:],
              "returncode": done.returncode, "stdout_bytes": len(done.stdout),
              "stderr_tail": done.stderr.decode("utf-8", "replace")[-2000:]}
    with (evidence / ("adapter-%d-%s.json" % (start, uuid.uuid4().hex))).open("x") as stream:
        json.dump(record, stream, sort_keys=True)
    sys.stdout.buffer.write(done.stdout)
    sys.exit(done.returncode)


if __name__ == "__main__":
    main()
