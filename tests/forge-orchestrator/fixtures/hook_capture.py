"""Record native P1 hook input and forward supported events to the copied adapter.

Probe mode (orchestrator-live-activity G0) is opt-in: a config with a "probe" object adds
receipt time, transcript stat, adapter wall time and, on PreToolUse, the timed work model to
each record. Forwarding is identical in both modes: only EVENTS reach the adapter, so a
SubagentStop or PreToolUse is recorded and never forwarded.
"""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


EVENTS = {"UserPromptSubmit", "Stop", "PermissionRequest", "Notification", "PostToolUse"}


def transcript_stat(payload):
    path = payload.get("transcript_path")
    if not isinstance(path, str) or not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "dev": st.st_dev, "ino": st.st_ino}


def work_model(probe, payload):
    # Times the plan's G1+G2 per-event work in-process: the future hook does this work
    # inside its own process, so a subprocess here would add a cost the design does not have.
    path = probe.get("work_model")
    if not path:
        return None
    try:
        spec = importlib.util.spec_from_file_location("live_activity_work_model", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        started = time.monotonic_ns()
        outcome = module.run(payload, probe["work_state"])
        return {"ns": time.monotonic_ns() - started, "result": outcome}
    except Exception as exc:  # evidence, never a hook failure
        return {"ns": None, "error": type(exc).__name__ + ": " + str(exc)[:200]}


def main():
    received_ns = time.time_ns()
    config_path = Path(sys.argv[1]).resolve(strict=True)
    config = json.loads(config_path.read_text())
    raw = sys.stdin.buffer.read()
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("native hook payload must be an object")
    event = payload.get("hook_event_name")
    probe = config.get("probe") if isinstance(config.get("probe"), dict) else None
    argv = None
    result = None
    if event in EVENTS:
        argv = [config["python"], config["adapter"]]
        if config["provider"] == "codex":
            argv.append("--codex")
        argv.append(event.lower())
        started_ns = time.monotonic_ns()
        completed = subprocess.run(argv, input=raw, capture_output=True,
                                   cwd=config["root"], env=config["environment"], timeout=12)
        result = {"returncode": completed.returncode,
                  "stdout": completed.stdout.decode("utf-8", "replace"),
                  "stderr": completed.stderr.decode("utf-8", "replace")}
        if probe is not None:
            result["duration_ns"] = time.monotonic_ns() - started_ns
    directory = Path(config["evidence"])
    record = {"schema": "forge-p1-native-hook/1", "provider": config["provider"],
              "pid": os.getpid(), "parent_pid": os.getppid(), "time_ns": time.time_ns(),
              "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
              "payload": payload, "adapter_argv": argv, "adapter_result": result}
    if probe is not None:
        record["probe"] = {"received_ns": received_ns, "transcript_stat": transcript_stat(payload),
                           "work_model": work_model(probe, payload) if event == "PreToolUse" else None}
    with (directory / (str(time.time_ns()) + "-" + uuid.uuid4().hex + ".json")).open("x") as stream:
        json.dump(record, stream, indent=2, sort_keys=True)
        stream.write("\n")
    # The observer never approves, denies, rewrites or adds model context.


if __name__ == "__main__":
    main()
