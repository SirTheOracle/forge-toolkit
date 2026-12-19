"""Filesystem evidence for worker usage coverage and pipeline handoff."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import yaml


WORKERS = ("codex-a", "codex-b")
KINDS = ("dispatch", "terminal", "continuation")
DELIVERY = re.compile(r"delivery-[0-9a-f]{32}")
UNIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
PACKAGE = Path(__file__).resolve().parent.parent


class Invalid(ValueError):
    pass


def mapping(path):
    raw = path.read_text(encoding="utf-8")
    if path.name == "forge-log.yml":
        # Older bridge rows glued the first sequence item onto "files:".
        raw = re.sub(r"(?m)^    files:- +", "    files:\n      - ", raw)
    doc = yaml.safe_load(raw)
    if not isinstance(doc, dict):
        raise Invalid(f"expected mapping: {path}")
    return doc


def logs(root):
    for log in sorted((root / ".dev/proposals").glob("*/forge-log.yml")):
        yield log, mapping(log).get("entries", ()) or ()


def row_identity(root, delivery):
    if not DELIVERY.fullmatch(delivery):
        raise Invalid("invalid delivery id")
    matches = [(log.parent.name, row) for log, rows in logs(root)
               for row in rows if row.get("delivery_id") == delivery]
    if len(matches) != 1:
        raise Invalid("delivery row missing or ambiguous")
    slug, row = matches[0]
    if not UNIT.fullmatch(slug) or not UNIT.fullmatch(str(row.get("stage", ""))):
        raise Invalid("invalid slug or stage")
    return slug, row


def policy():
    return mapping(PACKAGE / "config/forge-routing.json")


def pipeline_stage(stage):
    return any(stage in (pipeline["stages"] if isinstance(pipeline, dict) else pipeline)
               for pipeline in policy()["pipelines"].values())


def find_send(root, session, incarnation, worker, slug):
    matches = [(log.parent.name, row) for log, rows in logs(root) for row in rows
               if (not slug or log.parent.name == slug) and row.get("to") == worker
               and row.get("session") == session and str(row.get("incarnation")) == incarnation
               and not row.get("response") and DELIVERY.fullmatch(str(row.get("delivery_id", "")))
               and pipeline_stage(row.get("stage"))]
    if len(matches) != 1:
        return
    selected_slug, row = matches[0]
    callback = root / ".dev/forge-tmp/callbacks" / f"{selected_slug}-{row['stage']}.{session}.{incarnation}.callback"
    blocked = False
    if callback.is_file():
        headers = mapping(callback)
        blocked = headers.get("status") == "BLOCKED" and headers.get("delivery_id") == row["delivery_id"]
    print(row["delivery_id"], selected_slug, "blocked" if blocked else "pending")


def pending(root, slug, stage, worker, session, incarnation, *, terminal=False):
    path = root / ".dev/proposals" / slug / "forge-log.yml"
    if not UNIT.fullmatch(slug) or not path.is_file():
        return 1
    rows = [row for row in mapping(path).get("entries", ()) or ()
            if row.get("stage") == stage and row.get("to") == worker
            and row.get("session") == session and str(row.get("incarnation")) == incarnation]
    if terminal:
        return 0 if rows and rows[-1].get("response") == "HANDED_OFF" else 1
    identifiers = [row["delivery_id"] for row in rows if not row.get("response")
                   and DELIVERY.fullmatch(str(row.get("delivery_id", "")))]
    if len(identifiers) != 1:
        return 1
    print(identifiers[0])
    return 0


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
        json.dump(value, tmp, sort_keys=True)
        name = Path(tmp.name)
    try:
        name.replace(path)
    finally:
        name.unlink(missing_ok=True)


@contextmanager
def progress_lock(root, delivery):
    if not DELIVERY.fullmatch(delivery):
        raise Invalid("invalid delivery id")
    folder = root / ".dev/forge-handoff" / delivery
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "progress.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield folder / "progress.json"


def progress(path):
    return mapping(path) if path.is_file() else {"units": [], "completed": [], "active": None}


def evidence(root, raw):
    relative = Path(raw)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise Invalid("invalid evidence path")
    path = root / relative
    if root not in path.resolve().parents or path.is_symlink() or not path.is_file():
        raise Invalid(f"invalid evidence: {relative}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return {"path": relative.as_posix(), "sha256": digest.hexdigest()}


def request_path(root, delivery):
    if not DELIVERY.fullmatch(delivery):
        raise Invalid("invalid delivery id")
    return root / ".dev/forge-tmp" / f"handoff-request.{delivery}.json"


def update_progress(root, command, delivery, args):
    _, row = row_identity(root, delivery)
    if row.get("response") or not pipeline_stage(row["stage"]):
        raise Invalid("delivery is not an open pipeline row")
    with progress_lock(root, delivery) as path:
        current = progress(path)
        latch = request_path(root, delivery)
        low = mapping(latch) if latch.is_file() else None
        index = len(current["completed"])
        next_unit = current["units"][index] if index < len(current["units"]) else None
        if command == "units":
            if (not args or len(set(args)) != len(args)
                    or any(not UNIT.fullmatch(unit) for unit in args)):
                raise Invalid("provide distinct unit names")
            if current["units"] and args != current["units"]:
                raise Invalid("unit roster is frozen")
            if low and args != current["units"]:
                raise Invalid("HANDOFF_REQUIRED")
            current["units"] = args
        elif command == "start":
            if args != [next_unit] or low or current["active"]:
                raise Invalid("unit may not start")
            current["active"] = next_unit
        elif command == "checkpoint":
            unit, filename = args
            if unit != next_unit or unit != current["active"]:
                raise Invalid("checkpoint must finish the active unit")
            current["completed"].append({"unit": unit, **evidence(root, filename)})
            current["active"] = None
        atomic(path, current)
        if low and low["requires_transfer"]:
            print("HANDOFF_REQUIRED")


def latch_low(root, delivery, generation, forced):
    with progress_lock(root, delivery) as path:
        latch = request_path(root, delivery)
        if latch.is_file():
            return
        current = progress(path)
        started = int(current["active"] is not None)
        remaining = max(0, len(current["units"]) - len(current["completed"]) - started)
        atomic(latch, {"delivery": delivery, "generation": generation,
                       "requires_transfer": forced or not current["units"] or remaining > 0,
                       "active_at_trigger": current["active"], "units_after_active": remaining})


def done_allowed(root, delivery):
    latch = request_path(root, delivery)
    if not latch.is_file():
        return True
    with progress_lock(root, delivery) as path:
        current = progress(path)
        return (not mapping(latch)["requires_transfer"] and bool(current["units"])
                and len(current["units"]) == len(current["completed"])
                and all(evidence(root, entry["path"])["sha256"] == entry["sha256"]
                        for entry in current["completed"]))


def packet_path(root, slug, delivery):
    return root / ".dev/proposals" / slug / "handoff" / f"{delivery}.yml"


def validate_packet(root, delivery, ledger_hash, allow_reconstructed=False):
    slug, row = row_identity(root, delivery)
    packet = packet_path(root, slug, delivery)
    data = evidence(root, str(packet.relative_to(root)))
    if packet.stat().st_size > 64 * 1024:
        raise Invalid("handoff packet exceeds 64 KiB")
    packet_doc = mapping(packet)
    if (packet_doc.get("schema"), packet_doc.get("delivery"), packet_doc.get("stage"),
        packet_doc.get("from_worker")) != ("forge-handoff/1", delivery, row["stage"], row["to"]):
        raise Invalid("handoff identity mismatch")
    constraints = packet_doc.get("constraints")
    expected_ledger = f".dev/proposals/{slug}/constraints.yml"
    if (constraints != {"ledger": expected_ledger, "ledger_hash": ledger_hash}
            or not re.fullmatch(r"[0-9a-f]{16}", ledger_hash)):
        raise Invalid("stale or missing constraints")
    notes = packet_doc.get("notes", "")
    if not isinstance(notes, str) or len(notes.splitlines()) > 40:
        raise Invalid("notes exceed 40 lines")
    findings, next_unit = packet_doc.get("open_findings"), packet_doc.get("next_unit")
    if not ((isinstance(findings, list) and isinstance(next_unit, str) and next_unit)
            or (allow_reconstructed and findings == next_unit == {"reconstructed": True})):
        raise Invalid("remaining work missing")
    for item in packet_doc.get("evidence", []):
        if evidence(root, item["path"])["sha256"] != item["sha256"]:
            raise Invalid(f"handoff evidence changed: {item['path']}")
    for unit in packet_doc.get("completed_units", []):
        commit = unit.get("commit")
        tree = unit.get("tree")
        if tree:
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tree):
                raise Invalid("invalid tree id")
            ref = f"{commit}^{{tree}}" if commit else f"{tree}^{{tree}}"
            result = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "--verify", ref],
                capture_output=True, text=True, check=False,
            )
            if result.returncode or result.stdout.strip() != tree:
                raise Invalid("handoff tree mismatch")
        if commit:
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
                raise Invalid("invalid commit id")
            result = subprocess.run(
                ["git", "-C", str(root), "for-each-ref", "--contains", commit, "--count=1"],
                capture_output=True, text=True, check=False,
            )
            if result.returncode or not result.stdout.strip():
                head = subprocess.run(
                    ["git", "-C", str(root), "merge-base", "--is-ancestor", commit, "HEAD"],
                    capture_output=True, check=False,
                )
                if head.returncode:
                    raise Invalid(f"unreachable handoff commit: {commit}")
    return path_and_digest(root, data)


def path_and_digest(root, entry):
    return root / entry["path"], entry["sha256"]


def reconstruct(root, delivery, ledger_hash):
    slug, row = row_identity(root, delivery)
    with progress_lock(root, delivery) as path:
        completed = progress(path)["completed"]
    packet = packet_path(root, slug, delivery)
    packet.parent.mkdir(parents=True, exist_ok=True)
    try:
        with packet.open("x", encoding="utf-8") as handle:
            yaml.safe_dump({
                "schema": "forge-handoff/1", "delivery": delivery,
                "stage": row["stage"], "from_worker": row["to"],
                "constraints": {"ledger": f".dev/proposals/{slug}/constraints.yml",
                                "ledger_hash": ledger_hash},
                "completed_units": [{"unit": item["unit"]} for item in completed],
                "evidence": [{"path": item["path"], "sha256": item["sha256"]} for item in completed],
                "open_findings": {"reconstructed": True}, "next_unit": {"reconstructed": True},
                "notes": "",
            }, handle)
    except FileExistsError as exc:
        raise Invalid("existing packet requires review") from exc


def journal_path(root, delivery):
    return root / ".dev/forge-handoff" / delivery / "journal.json"


def journal(root, delivery, step, values):
    path = journal_path(root, delivery)
    doc = mapping(path) if path.is_file() else {"source": delivery, "steps": {}}
    prior = doc["steps"].get(step)
    if values:
        if prior is not None and values != prior:
            raise Invalid(f"handoff journal changed at {step}")
        doc["steps"][step] = values
        atomic(path, doc)
    elif prior:
        print(*prior, sep="\t")
    else:
        raise SystemExit(1)


def successor(root, source, slug, stage, worker, session, incarnation, hygiene_path):
    """Confirm a previous send, or refuse a partially published successor."""
    entries = mapping(root / ".dev/proposals" / slug / "forge-log.yml").get("entries", ())
    matches = []
    for row in entries:
        if (row.get("stage") != stage or row.get("to") != worker or row.get("session") != session
                or str(row.get("incarnation")) != incarnation):
            continue
        route = row.get("route") or {}
        decision = str(route.get("decision_id") or "")
        if not UNIT.fullmatch(decision):
            continue
        route_path = root / ".dev/forge-routing" / slug / (decision + ".json")
        if not route_path.is_file():
            continue
        record = mapping(route_path)
        if record.get("replay", {}).get("history", {}).get("handoff_from") == source:
            matches.append(row)
    if not matches:
        return 1
    if len(matches) != 1:
        raise Invalid("multiple successor deliveries identify the source")
    row = matches[0]
    stamp = str(row.get("timestamp"))
    stamp_file = Path(hygiene_path)
    if stamp_file.is_file():
        activity = mapping(stamp_file).get("workers", {}).get(worker, {}).get("delivery", {})
        if (str(activity.get("pending_timestamp")) == stamp
                and activity.get("state") in {"delivered", "callback-confirmed"}):
            return 0
    events = root / ".dev/forge-tmp/orchestrator-events.log"
    if events.is_file():
        with events.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.startswith("DISPATCH: "):
                    continue
                fields = dict(word.split("=", 1) for word in line.split() if "=" in word)
                if (fields.get("event_session") == session and fields.get("event_incarnation") == incarnation
                        and fields.get("stage") == stage and fields.get("worker") == worker
                        and fields.get("pipeline") == slug and fields.get("pending_timestamp") == stamp):
                    return 0
    raise Invalid("successor pending row exists without delivery confirmation")


def usage_coverage(root, ledger, session, since):
    occurred = {}
    for _, entries in logs(root):
        for entry in entries:
            delivery = entry.get("delivery_id")
            stamp = str(entry.get("timestamp") or "")
            if (delivery and entry.get("session") == session and entry.get("to") in WORKERS
                    and stamp >= since and entry.get("kind") != "handoff-packet"):
                occurred[f"{delivery}/dispatch"] = (entry["to"], "dispatch")
    logfile = root / ".dev/forge-tmp/orchestrator-events.log"
    if logfile.exists():
        with logfile.open(encoding="utf-8") as events:
            for line in events:
                event, _, rest = line.partition(": ")
                if event not in {"USAGE_BOUNDARY", "CALLBACK"}:
                    continue
                fields = dict(word.split("=", 1) for word in rest.split() if "=" in word)
                if fields.get("event_session") != session or fields.get("event_at", "") < since:
                    continue
                worker, delivery = fields.get("worker"), fields.get("delivery_id")
                if worker not in WORKERS or not delivery or fields.get("stage") == "handoff-packet":
                    continue
                if event == "CALLBACK" and fields.get("status") in {"DONE", "ERROR", "BLOCKED"}:
                    occurred[f"{delivery}/terminal"] = (worker, "terminal")
                elif event == "USAGE_BOUNDARY" and fields.get("kind") == "continuation":
                    generation = fields.get("generation")
                    occurred[f"{delivery}/continuation/{generation}"] = (worker, "continuation")
    readings = mapping(ledger).get("boundaries", {}) if ledger.is_file() else {}
    result = {worker: {kind: {"total": 0, "high": 0, "uncovered": {}} for kind in KINDS}
              for worker in WORKERS}
    for key, (worker, kind) in occurred.items():
        count = result[worker][kind]
        count["total"] += 1
        reading = readings.get(key)
        if reading is not None and reading.get("confidence") == "high":
            count["high"] += 1
        else:
            reason = (reading.get("reason") or "unknown") if reading is not None else "missing"
            counts = count["uncovered"]
            counts[reason] = counts.get(reason, 0) + 1
    for kinds in result.values():
        for count in kinds.values():
            count["fraction"] = count["high"] / count["total"] if count["total"] else None
    return result


def main():
    action, root_arg, *rest = sys.argv[1:]
    root = Path(root_arg).resolve()
    if action == "coverage":
        ledger, session, since = rest
        print(json.dumps(usage_coverage(root, Path(ledger), session, since), sort_keys=True))
    elif action == "usage-has":
        return 0 if root.is_file() and rest[0] in mapping(root).get("boundaries", {}) else 1
    elif action == "find-send":
        find_send(root, *rest)
    elif action in {"pending", "late"}:
        return pending(root, *rest, terminal=(action == "late"))
    elif action == "instage":
        policy_map = policy()["unit_boundaries"]
        unit = policy_map.get(rest[0], policy_map.get("_default", "whole stage"))
        return 0 if pipeline_stage(rest[0]) and unit not in {"whole-stage", "whole stage"} else 1
    elif action == "is-pipeline":
        return 0 if pipeline_stage(rest[0]) else 1
    elif action == "row":
        slug, row = row_identity(root, rest[0])
        print(slug, row["stage"], row["to"], row["session"], row["incarnation"],
              row["timestamp"], row.get("parent_delivery") or "-", row.get("response") or "-", sep="\t")
    elif action in {"units", "start", "checkpoint"}:
        update_progress(root, action, rest[0], rest[1:])
    elif action == "latch":
        delivery, generation, kind = rest
        latch_low(root, delivery, generation, kind == "continuation")
    elif action == "done":
        return 0 if done_allowed(root, rest[0]) else 1
    elif action == "safe-packet":
        delivery, mode = rest
        if not request_path(root, delivery).is_file():
            return 1
        if mode == "handoff-packet":
            return 0
        with progress_lock(root, delivery) as path:
            return 0 if progress(path)["active"] is None else 1
    elif action == "validate":
        print(*validate_packet(root, rest[0], rest[1], len(rest) > 2), sep="\t")
    elif action == "reconstruct":
        reconstruct(root, *rest)
    elif action == "journal":
        journal(root, rest[0], rest[1], rest[2:])
    elif action == "successor":
        return successor(root, *rest)
    else:
        raise Invalid("unknown handoff helper action")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as exc:
        print(f"handoff: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

