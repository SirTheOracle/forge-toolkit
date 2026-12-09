#!/usr/bin/env python3
"""Recorded, exactly-once lifecycle operations for Forge ask records."""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import glob
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

ASK_RE = re.compile(r"^ask-[0-9A-Za-z-]+$")
TURN_RE = re.compile(r"^t\d{8}T\d{12}Z-[0-9a-f]{8}$")
DISPATCH_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def close_record(*, kind: str, via: str, actor: dict[str, Any], reason: str,
                 ask_session: str | None = None, note: str | None = None,
                 owner_message: dict[str, Any] | None = None,
                 stage_evidence: dict[str, Any] | None = None,
                 request_id: str | None = None,
                 evidence_note: str | None = None, at: str | None = None) -> dict[str, Any]:
    return {
        "schema": "cc-ask-close/1", "kind": kind, "via": via, "at": at or _now(),
        "actor": actor, "ask_session": ask_session, "reason": " ".join(reason.split()),
        "note": note, "owner_message": owner_message, "stage_evidence": stage_evidence,
        "request_id": request_id, "evidence_note": evidence_note,
    }


@dataclass(frozen=True)
class Result:
    status: str
    record: dict[str, Any] | None = None
    detail: str = ""


def _paths(root: str | Path, ask_id: str) -> tuple[Path, Path, Path]:
    att = Path(root) / ".dev" / "attention"
    return att / f"{ask_id}.json", att / "archive" / f"{ask_id}.json", att


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError("record is not an object")
    return value


def _finish_sidecar(archive: Path) -> dict[str, Any] | None:
    if not archive.exists():
        return None
    record = _load(archive)
    if isinstance(record.get("closed"), dict):
        return record
    valid: list[tuple[Path, dict[str, Any]]] = []
    for sidecar in sorted(archive.parent.glob(f".{archive.stem}.closing.*.json")):
        try:
            staged = _load(sidecar)
            if isinstance(staged.get("closed"), dict):
                valid.append((sidecar, staged))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    if len(valid) == 1:
        os.replace(valid[0][0], archive)
        return valid[0][1]
    return record


def _winner_record(archive: Path) -> dict[str, Any]:
    """Read winner attribution without committing its sidecar.

    A concurrent loser must not replace the winner's staged record: the winner still owns the
    commit. A later show/reconcile/gc pass may finish a sidecar left by an actual crash.
    """
    try:
        record = _load(archive)
    except (OSError, ValueError, json.JSONDecodeError):
        record = {}
    if isinstance(record.get("closed"), dict):
        return record
    valid: list[dict[str, Any]] = []
    for sidecar in sorted(archive.parent.glob(f".{archive.stem}.closing.*.json")):
        try:
            staged = _load(sidecar)
            if isinstance(staged.get("closed"), dict):
                valid.append(staged)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    if len(valid) == 1:
        return valid[0]
    return record


def close(root: str | Path, ask_id: str, *, kind: str, via: str,
          actor: dict[str, Any], reason: str, note: str | None = None,
          owner_message: dict[str, Any] | None = None,
          stage_evidence: dict[str, Any] | None = None,
          request_id: str | None = None,
          evidence_note: str | None = None,
          guard: Callable[[dict[str, Any]], bool | tuple[bool, str]] | None = None) -> Result:
    if not ASK_RE.fullmatch(ask_id):
        return Result("REFUSED", detail="invalid ask id")
    src, archive, _ = _paths(root, ask_id)
    if not src.exists():
        if archive.exists():
            rec = _winner_record(archive)
            winner = (rec.get("closed") or {}).get("via") or "unrecorded"
            return Result("ALREADY_CLOSED", rec, str(winner))
        return Result("UNKNOWN", detail="unknown ask id")
    try:
        rec = _load(src)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        if via != "gc_expired":
            return Result("REFUSED", detail=f"unreadable ask: {exc}")
        raw = src.read_bytes()
        rec = {"schema": "cc-attention/1", "event": "ask", "ask_id": ask_id,
               "unreadable": True, "source_sha256": hashlib.sha256(raw).hexdigest(),
               "source_bytes_base64": base64.b64encode(raw).decode("ascii")}
        reason = "unreadable open ask older than the retention limit"
    if guard is not None:
        verdict = guard(rec)
        ok, why = verdict if isinstance(verdict, tuple) else (bool(verdict), "guard refused")
        if not ok:
            return Result("REFUSED", rec, why)
    archive.parent.mkdir(parents=True, exist_ok=True)
    if archive.exists():
        if not src.exists():
            winner = _winner_record(archive)
            return Result("ALREADY_CLOSED", winner,
                          str((winner.get("closed") or {}).get("via") or "unrecorded"))
        return Result("REFUSED", rec, "archive collision")
    enriched = dict(rec)
    enriched["closed"] = close_record(
        kind=kind, via=via, actor=actor, ask_session=rec.get("session"), reason=reason,
        note=note, owner_message=owner_message, stage_evidence=stage_evidence,
        request_id=request_id, evidence_note=evidence_note,
    )
    staged = archive.parent / f".{ask_id}.closing.{os.getpid()}.json"
    fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    claimed = False
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(enriched, stream, indent=2)
            stream.write("\n")
        try:
            os.replace(src, archive)
            claimed = True
        except FileNotFoundError:
            staged.unlink(missing_ok=True)
            winner = _winner_record(archive)
            return Result("ALREADY_CLOSED", winner,
                          str((winner.get("closed") or {}).get("via") or "unrecorded"))
        try:
            os.replace(staged, archive)
        except FileNotFoundError:
            winner = _winner_record(archive)
            winner_closed = winner.get("closed") or {}
            our_closed = enriched["closed"]
            if (winner_closed.get("via"), winner_closed.get("at")) == \
                    (our_closed.get("via"), our_closed.get("at")):
                return Result("CLOSED", winner, via)
            raise
        return Result("CLOSED", enriched, via)
    except Exception:
        if not claimed:
            staged.unlink(missing_ok=True)
        raise


def _entries(log_path: Path) -> list[dict[str, Any]] | None:
    try:
        import yaml
        loaded = yaml.safe_load(log_path.read_text()) or {}
    except Exception:
        return None
    rows = loaded.get("entries")
    return rows if isinstance(rows, list) else None


def stage_run_of(ask: dict[str, Any], entries: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]] | None:
    binding_present = "stage_binding" in ask
    binding = ask.get("stage_binding") if binding_present else None
    if binding_present:
        if not isinstance(binding, dict) or binding.get("binding") == "unbound":
            return None
        if binding.get("binding") == "ambiguous":
            wanted = [str(v) for v in binding.get("candidates") or [] if v]
            if not wanted:
                return None
            found = [e for e in entries if isinstance(e, dict) and str(e.get("timestamp") or "") in wanted]
            if len(found) != len(set(wanted)) or any(e.get("response") is None for e in found):
                return None
            return "ambiguous", sorted(found, key=lambda e: str(e.get("timestamp") or ""))
        timestamp = binding.get("pending_timestamp")
        found = [e for e in entries if isinstance(e, dict)
                 and e.get("timestamp") == timestamp and e.get("stage") == ask.get("stage")]
        if binding.get("session") is not None:
            found = [e for e in found if e.get("session") == binding.get("session")]
        if binding.get("to") is not None:
            found = [e for e in found if e.get("to") == binding.get("to")]
        return ("recorded", found[:1]) if found and found[0].get("response") is not None else None
    slug, stage = ask.get("slug"), ask.get("stage")
    emitted = str(ask.get("emitted_at") or "")
    session = ask.get("session")
    candidates = [e for e in entries if isinstance(e, dict) and e.get("stage") == stage
                  and str(e.get("timestamp") or "") <= emitted]
    if session:
        candidates = [e for e in candidates if e.get("session") == session]
    candidates.sort(key=lambda e: str(e.get("timestamp") or ""), reverse=True)
    if not candidates or candidates[0].get("response") is None:
        return None
    return "derived", candidates[:1]


def _stage_evidence(ask: dict[str, Any], how: str, rows: list[dict[str, Any]], trigger: str) -> dict[str, Any]:
    base = {"slug": ask.get("slug"), "stage": ask.get("stage"), "trigger": trigger}
    if how == "ambiguous":
        ordered = sorted(rows, key=lambda e: str(e.get("timestamp") or ""))
        return {**base, "pending_timestamp": None,
                "candidate_timestamps": [e.get("timestamp") for e in ordered],
                "response_prefixes": {str(e.get("timestamp")): str(e.get("response") or "")[:160]
                                      for e in ordered}, "binding": "ambiguous"}
    row = rows[0]
    return {**base, "pending_timestamp": row.get("timestamp"),
            "response_prefix": str(row.get("response") or "")[:160], "binding": how}


def reconcile(root: str | Path, slug: str | None = None, *, trigger: str,
              actor: dict[str, Any] | None = None) -> list[Result]:
    root = Path(root)
    for archived in (root / ".dev" / "attention" / "archive").glob("ask-*.json"):
        try:
            _finish_sidecar(archived)
        except Exception:
            pass
    asks: list[tuple[Path, dict[str, Any]]] = []
    for path in (root / ".dev" / "attention").glob("ask-*.json"):
        try:
            rec = _load(path)
        except Exception:
            continue
        if rec.get("mode") == "stage" and (slug is None or rec.get("slug") == slug):
            asks.append((path, rec))
    if not asks:
        return []
    cache: dict[str, list[dict[str, Any]] | None] = {}
    out = []
    for path, rec in asks:
        ask_slug = str(rec.get("slug") or "")
        if ask_slug not in cache:
            cache[ask_slug] = _entries(root / ".dev" / "proposals" / ask_slug / "forge-log.yml")
        rows = cache[ask_slug]
        run = stage_run_of(rec, rows or []) if rows is not None else None
        if run is None:
            continue
        how, selected = run
        out.append(close(root, path.stem, kind="stage_finished", via="stage_reconcile",
                         actor=actor or {"who": "system", "tool": "forge-bridge"},
                         reason="bound stage run finished",
                         stage_evidence=_stage_evidence(rec, how, selected, trigger)))
    return out


def list_open(root: str | Path, session: str | None = None) -> list[dict[str, Any]]:
    out = []
    for path in sorted((Path(root) / ".dev" / "attention").glob("ask-*.json")):
        try:
            rec = _load(path)
        except Exception:
            continue
        if session is None or rec.get("session") == session:
            out.append(rec)
    return out


def show(root: str | Path, ask_id: str) -> dict[str, Any] | None:
    if not ASK_RE.fullmatch(ask_id):
        return None
    src, archive, att = _paths(root, ask_id)
    if src.exists():
        sidecars = sorted(str(p) for p in (att / "archive").glob(f".{ask_id}.closing.*.json"))
        return {"state": "open", "record": _load(src), "sidecars": sidecars}
    if archive.exists():
        rec = _finish_sidecar(archive) or {}
        return {"state": "closed", "closed": rec.get("closed") or "unrecorded (legacy or manual)",
                "record": rec}
    for manifest in (att / "archive").glob("*/MANIFEST.json"):
        try:
            data = _load(manifest)
        except Exception:
            continue
        for row in data.get("records") or []:
            if isinstance(row, dict) and Path(str(row.get("original") or "")).name == f"{ask_id}.json":
                return {"state": "recovered", "manifest": str(manifest), "record": row}
    sidecars = sorted((att / "archive").glob(f".{ask_id}.closing.*.json"))
    if sidecars:
        return {"state": "closing", "sidecars": [str(p) for p in sidecars],
                "record": _load(sidecars[-1])}
    return None


def keep_set(attention: str | Path) -> set[str]:
    att = Path(attention)
    keep: set[str] = set()
    for archive in (att / "archive").glob("ask-*.json"):
        keep.add(os.path.realpath(archive))
        try:
            rec = _finish_sidecar(archive) or {}
        except Exception:
            continue
        msg = (rec.get("closed") or {}).get("owner_message") or {}
        cid = msg.get("capture_id")
        if isinstance(cid, str) and TURN_RE.fullmatch(cid):
            turn = att / "turns" / f"turn.{cid}.json"
            payload = att / "payloads" / f"turn.{cid}.owner.txt"
            try:
                tr = _load(turn)
                if tr.get("schema") == "cc-orchestrator-turn/1" and tr.get("capture_id") == cid:
                    keep.update((os.path.realpath(turn), os.path.realpath(payload)))
            except Exception:
                pass
        did = msg.get("dispatch_id")
        if isinstance(did, str) and DISPATCH_RE.fullmatch(did):
            keep.update(os.path.realpath(att / name) for name in
                        (f"dispatch-{did}.json", f"payloads/{did}.txt", f"payloads/display.{did}.txt"))
    for sidecar in (att / "archive").glob(".ask-*.closing.*.json"):
        final = att / "archive" / (sidecar.name[1:].split(".closing.", 1)[0] + ".json")
        try:
            if not isinstance((_load(final).get("closed")), dict):
                keep.add(os.path.realpath(sidecar))
        except Exception:
            keep.add(os.path.realpath(sidecar))
    return keep


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    rp = sub.add_parser("reconcile")
    rp.add_argument("--root", required=True); rp.add_argument("--slug")
    rp.add_argument("--trigger", required=True)
    sp = sub.add_parser("show")
    sp.add_argument("--root", required=True); sp.add_argument("ask_id")
    args = parser.parse_args(argv)
    if args.command == "reconcile":
        tool = "forge" if args.trigger == "reconcile" else "forge-bridge"
        reconcile(args.root, args.slug, trigger=args.trigger,
                  actor={"who": "system", "tool": tool})
        return 0
    value = show(args.root, args.ask_id)
    if value is None:
        return 4
    print(json.dumps(value, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
