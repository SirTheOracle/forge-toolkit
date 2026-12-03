"""Summarize a Step-0 pane-0 turn probe into a PUBLIC-SAFE evidence file.

usage: turn_probe_report.py --evidence DIR --root ROOT --provider claude|codex
                            --version "<provider --version output>" --out OUT.json
                            --hook PATH/TO/bin/forge-cc-hook

Keeps ORDER and PRESENCE facts only: event names, ns times, pids, hashed native ids, dispatch ids,
synthetic PROBE/ACK tokens, harness tag names and the turn records the pinned hook produced. It
never copies prompt or assistant text and relativizes every path (forge-toolkit is public).
"""
import argparse
import glob
import hashlib
import json
import os
import re

TOKEN = re.compile(r"PROBE-S\d+-[0-9a-f]{6}")
ACK = re.compile(r"ACK-S\d+-[0-9a-f]{6}")
DID = re.compile(r"\[dispatch_id:([A-Za-z0-9._\-]+)\]")
TAG = re.compile(r"^\s*<([a-z][a-z-]*)")
# Probe-gated knobs, read from the hook SOURCE by regex (importing the hook would execute it).
# T-TURN-PROBE refuses to replay evidence recorded under different knob values.
KNOBS = ("CLAUDE_PAIR_AFTER_OVERLAP", "NATIVE_PAIRING_AGENTS", "TURN_CAPTURE_AGENTS",
         "NATIVE_SAME_TURN_MERGE", "HARNESS_MIDTURN_SAME_TURN", "HARNESS_TURNS")


def knobs(hook_path):
    src = open(hook_path).read()
    return {k: re.search(r"^%s = (.+?)\s*(?:#|$)" % k, src, re.M).group(1).strip() for k in KNOBS}


def h8(value):
    return hashlib.sha256(value.encode()).hexdigest()[:8] if isinstance(value, str) and value else None


def main():
    ap = argparse.ArgumentParser()
    for flag in ("--evidence", "--root", "--provider", "--version", "--out", "--hook"):
        ap.add_argument(flag, required=True)
    a = ap.parse_args()
    events, adapters = [], []
    for path in sorted(glob.glob(os.path.join(a.evidence, "*.json"))):
        rec = json.load(open(path))
        if rec.get("schema") == "forge-turn-probe-adapter/1":
            adapters.append({k: rec[k] for k in ("pid", "start_ns", "end_ns", "argv", "returncode")})
            continue
        if rec.get("schema") != "forge-p1-native-hook/1":
            continue
        p = rec.get("payload") or {}
        prompt = p.get("prompt") if isinstance(p.get("prompt"), str) else ""
        reply = p.get("last_assistant_message") if isinstance(p.get("last_assistant_message"), str) else ""
        tag = TAG.match(prompt)
        events.append({"time_ns": rec.get("time_ns"), "pid": rec.get("pid"),
                       "event": p.get("hook_event_name"),
                       "session_id_h8": h8(p.get("session_id")), "turn_id_h8": h8(p.get("turn_id")),
                       "has_turn_id": isinstance(p.get("turn_id"), str) and bool(p.get("turn_id")),
                       "prompt_tokens": TOKEN.findall(prompt), "prompt_tag": tag.group(1) if tag else None,
                       "dispatch_ids": DID.findall(prompt), "reply_bytes": len(reply.encode()),
                       "ack_tokens": ACK.findall(reply),
                       "has_transcript_path": bool(p.get("transcript_path")),
                       "adapter_rc": (rec.get("adapter_result") or {}).get("returncode")})
    events.sort(key=lambda e: e["time_ns"] or 0)
    adapters.sort(key=lambda r: r["start_ns"])
    overlaps = [[x["pid"], y["pid"]] for i, x in enumerate(adapters) for y in adapters[i + 1:]
                if y["start_ns"] < x["end_ns"]]
    turns = []
    for path in sorted(glob.glob(os.path.join(a.root, ".dev", "attention", "turns", "turn.*.json"))):
        t = json.load(open(path))
        turns.append({k: t.get(k) for k in ("capture_id", "origin", "state", "association",
                                            "dispatch_ids", "looks_like_question", "stop_count",
                                            "incomplete_reason", "overlap", "merged_prompts")}
                     | {"turn_id_h8": h8(t.get("turn_id"))})
    out = {"schema": "forge-pane0-turn-probe/1", "provider": a.provider, "provider_version": a.version,
           "events": events, "adapter_intervals": adapters, "hook_overlap_pairs": overlaps,
           "turn_records": turns, "hook_knobs": knobs(a.hook)}
    with open(a.out, "w") as stream:
        json.dump(out, stream, indent=2, sort_keys=True)
        stream.write("\n")


if __name__ == "__main__":
    main()
