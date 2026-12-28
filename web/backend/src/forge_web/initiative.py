"""Initiative progress for the Command Center bar (cc-initiative-progress-bar S6).

READ-ONLY. The bridge (lib/forge_initiative.py) writes `.dev/initiatives/<slug>.yml` and the
per-session selection; this module reads them plus the selected slug's log and DERIVES stage
completion at read time. It is the only copy of the derivation. No writes, subprocesses or network.

The record/selection validation is the same rule set as the writer's; the shared corpus in
tests/fixtures/initiative/ is classified by both suites, so the two cannot drift silently.

Nothing is drawn that the data cannot back (C6): any unreadable or unowned input returns None and
the reason goes on the most specific of three source rows.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass, field
from typing import Any

from . import readers
from .models import InitiativePR, InitiativeProgress, InitiativeStep

SCHEMA = "forge-initiative/2"
SELECTION_SCHEMA = "forge-initiative-selection/1"
MAX_BYTES = 65536
TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
STAGE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MARKER_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
RUN_RE = re.compile(r"^r-[0-9A-Za-z-]{1,60}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
ANCHOR_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
#: S1 (R3): fields of the entry below a run's floor that its anchor fingerprints (= the writer's).
ANCHOR_FIELDS = ("timestamp", "stage", "from", "to", "session", "incarnation", "delivery_id")
MESSAGE_RE = re.compile(r"^FORGE_DONE:\s*\S+\s*(?:—|--|-|:)?\s*(.*)$", re.S)
#: cc-progress-bar-settles D4: the ONE response classifier, identical in lib/forge_initiative.py and
#: pinned by tests/fixtures/initiative/responses.json. FORGE_DONE keeps today's prefix rule; DONE and
#: AGENT_DONE count only as "DONE", "DONE:" or "DONE (…)" (the orchestrator's recovery closes).
DONE_RE = re.compile(r"^(?:FORGE_DONE|(?:AGENT_DONE|DONE)(?=$|:|\s*\())")
#: D5: an allowlisted commit-progress line; a bookkeeping note only on the NOTE_STEPS steps.
NOTE_RE = re.compile(r"^(?:continuation|group|commit group)\s+\d+\s+committed\b", re.I)
RECOVERED_RE = re.compile(r"^DONE\s*(?:\([^)]*\))?\s*:?\s*(.*)$", re.S)
NOTE_STEPS = frozenset({"coding", "fix"})
#: (round 5 B3) the slug log is read with the writer's cap, explicitly: LOG_CAP in lib/forge_initiative.py.
LOG_CAP = 4 * 1024 * 1024
TOP_KEYS = {"schema", "id", "title", "kind", "end_result", "status", "closed_reason", "created_at",
            "updated_at", "run", "steps", "attempts", "prs"}
STEP_KEYS = {"id", "title", "stages", "rework", "done_markers", "verdict_source", "verdict_pass",
             "verdict_stages", "confirmed_at", "confirmed_index", "confirmed_fingerprint", "done_at", "skipped_at",
             "skip_reason", "task_noun", "tasks_declared_by", "tasks", "kind"}
SELECTION_KEYS = {"schema", "session", "incarnation", "slug", "run_id", "selected_at"}
ATTENTION = {"parked", "blocked", "issues", "pr_closed"}


# ── validation: the writer's rule set, restated (S1) ───────────────────────────


def parse_ts(value: Any) -> _dt.datetime | None:
    if not isinstance(value, str) or not TS_RE.match(value):
        return None
    try:
        return _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        return None


def valid_session(name: Any) -> bool:
    return isinstance(name, str) and bool(SESSION_RE.match(name)) and ".bak" not in name \
        and name != "__nosession__"


def _text(value, name, low, high, errors):
    if not isinstance(value, str) or not (low <= len(value) <= high):
        errors.append("%s must be a string of %d..%d characters" % (name, low, high))


def _ts(value, name, errors, nullable=False):
    if value is None and nullable:
        return
    if parse_ts(value) is None:
        errors.append("%s is not a YYYY-MM-DDTHH:MM:SSZ string" % name)


def _is_index(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _names(value, name, pattern, errors):
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and pattern.match(v) for v in value):
        errors.append("%s must be a list of names" % name)
        return []
    return value


def group(step: dict) -> list[str]:
    return list(step.get("stages") or []) + list(step.get("rework") or []) + list(step.get("verdict_stages") or [])


def validate_record(doc: Any, slug: str) -> list[str]:
    errors: list[str] = []
    if not readers.valid_slug(slug):
        return ["slug %r is not valid" % (slug,)]
    if not isinstance(doc, dict):
        return ["the record is not a mapping"]
    extra = set(doc) - TOP_KEYS
    if extra:
        errors.append("unknown keys: %s" % ", ".join(sorted(map(str, extra))))
    if doc.get("schema") != SCHEMA:
        errors.append("schema must be %s" % SCHEMA)
    if doc.get("id") != slug:
        errors.append("id must equal the slug %s" % slug)
    _text(doc.get("title"), "title", 1, 120, errors)
    kind = doc.get("kind")
    if kind not in ("build", "fix", "adhoc"):
        errors.append("kind must be build, fix or adhoc")
    end_result = doc.get("end_result", "")
    if end_result is None:
        end_result = ""
    if not isinstance(end_result, str) or len(end_result) > 300:
        errors.append("end_result must be a string of at most 300 characters")
    if kind == "adhoc" and not (isinstance(end_result, str) and end_result.strip()):
        errors.append("an adhoc record requires end_result")
    status = doc.get("status")
    if status not in ("active", "closed"):
        errors.append("status must be active or closed")
    if status == "closed":
        _text(doc.get("closed_reason"), "closed_reason", 1, 200, errors)
    elif doc.get("closed_reason") is not None:
        errors.append("closed_reason is set on an active record")
    _ts(doc.get("created_at"), "created_at", errors)
    _ts(doc.get("updated_at"), "updated_at", errors)
    run = doc.get("run")
    floor = 0
    if not isinstance(run, dict) or set(run) - {"id", "started_at", "log_floor", "log_anchor", "owners"}:
        errors.append("run must be a mapping of id, started_at, log_floor, log_anchor, owners")
    else:
        if not isinstance(run.get("id"), str) or not RUN_RE.match(run["id"]):
            errors.append("run.id is not a run id")
        _ts(run.get("started_at"), "run.started_at", errors)
        floor = run.get("log_floor")
        if not _is_index(floor):
            errors.append("run.log_floor must be an integer >= 0")
            floor = 0
        anchor = run.get("log_anchor")
        if floor == 0 and anchor is not None:
            errors.append("run.log_anchor must be null when run.log_floor is 0")
        elif floor > 0 and not (isinstance(anchor, str) and ANCHOR_RE.match(anchor)):
            errors.append("run.log_anchor must be sha256:<64 hex> when run.log_floor is above 0")
        owners = run.get("owners")
        if not isinstance(owners, list) or not (1 <= len(owners) <= 16):
            errors.append("run.owners must hold 1..16 entries")
        else:
            for n, owner in enumerate(owners):
                if not isinstance(owner, dict) or set(owner) - {"session", "incarnation", "since"}:
                    errors.append("run.owners[%d] must be a mapping of session, incarnation, since" % n)
                    continue
                if not valid_session(owner.get("session")):
                    errors.append("run.owners[%d].session is not a session name" % n)
                inc = owner.get("incarnation")
                if not isinstance(inc, str) or not inc.isdigit():
                    errors.append("run.owners[%d].incarnation must be a digit string" % n)
                _ts(owner.get("since"), "run.owners[%d].since" % n, errors)
    steps = doc.get("steps")
    if not isinstance(steps, list) or not (2 <= len(steps) <= 24):
        errors.append("steps must hold 2..24 entries")
        steps = []
    seen_ids: set[str] = set()
    seen_stages: set[str] = set()
    pr_at: list[int] = []
    for n, step in enumerate(steps):
        where = "steps[%d]" % n
        if not isinstance(step, dict):
            errors.append(where + " is not a mapping")
            continue
        extra = set(step) - STEP_KEYS
        if extra:
            errors.append(where + " has unknown keys: " + ", ".join(sorted(map(str, extra))))
        sid = step.get("id")
        if not isinstance(sid, str) or not ID_RE.match(sid):
            errors.append(where + ".id is not a step id")
        elif sid in seen_ids:
            errors.append("duplicate step id " + sid)
        else:
            seen_ids.add(sid)
        _text(step.get("title"), where + ".title", 1, 120, errors)
        names: list[str] = []
        for key in ("stages", "rework", "verdict_stages"):
            if key in step:
                names += _names(step[key], where + "." + key, STAGE_RE, errors)
        for name in names:
            if name in seen_stages:
                errors.append("stage %s is claimed by more than one step" % name)
            seen_stages.add(name)
        is_stage_step = bool(names)
        if step.get("kind") is not None:
            if step["kind"] != "pr":
                errors.append(where + ".kind may only be pr")
            else:
                pr_at.append(n)
                for key in ("stages", "rework", "verdict_stages", "tasks", "done_at", "skipped_at",
                            "skip_reason", "done_markers", "verdict_source", "verdict_pass",
                            "confirmed_at", "confirmed_index", "confirmed_fingerprint", "task_noun",
                            "tasks_declared_by"):
                    if key in step:
                        errors.append(where + " (the PR step) may not carry " + key)
        if "done_markers" in step:
            _names(step["done_markers"], where + ".done_markers", MARKER_RE, errors)
            if not is_stage_step:
                errors.append(where + ".done_markers needs a stage step")
        if "verdict_source" in step or "verdict_pass" in step:
            if step.get("verdict_source") != "fix-manifest":
                errors.append(where + ".verdict_source must be fix-manifest")
            if not isinstance(step.get("verdict_pass"), list) or not step["verdict_pass"] \
                    or not all(isinstance(v, str) and v for v in step["verdict_pass"]):
                errors.append(where + ".verdict_pass must be a non-empty list of strings")
            if not step.get("verdict_stages"):
                errors.append(where + ".verdict_source needs verdict_stages")
        if "done_at" in step and step["done_at"] is not None:
            _ts(step["done_at"], where + ".done_at", errors)
            if is_stage_step:
                errors.append(where + ".done_at is only for stage-less steps")
        if "confirmed_at" in step and step["confirmed_at"] is not None:
            _ts(step["confirmed_at"], where + ".confirmed_at", errors)
            if not is_stage_step or "done_markers" in step:
                errors.append(where + ".confirmed_at is only for stage steps without done_markers")
            index = step.get("confirmed_index")
            if not _is_index(index) or index < floor:
                errors.append(where + ".confirmed_index must be an integer >= run.log_floor with confirmed_at")
            fp = step.get("confirmed_fingerprint")
            if not isinstance(fp, str) or not ANCHOR_RE.match(fp):
                errors.append(where + ".confirmed_fingerprint must be sha256:<64 hex> with confirmed_at")
        elif step.get("confirmed_index") is not None or step.get("confirmed_fingerprint") is not None:
            errors.append(where + ".confirmed_index/confirmed_fingerprint without confirmed_at")
        if step.get("skipped_at") is not None:
            _ts(step["skipped_at"], where + ".skipped_at", errors)
            _text(step.get("skip_reason"), where + ".skip_reason", 1, 200, errors)
            if step.get("done_at") is not None:
                errors.append(where + " is both skipped and done")
        elif step.get("skip_reason") is not None:
            errors.append(where + ".skip_reason without skipped_at")
        if "task_noun" in step:
            _text(step["task_noun"], where + ".task_noun", 1, 40, errors)
        if "tasks_declared_by" in step and step["tasks_declared_by"] is not None:
            _text(step["tasks_declared_by"], where + ".tasks_declared_by", 1, 40, errors)
        if "tasks" in step:
            tasks = step["tasks"]
            if not isinstance(tasks, list) or len(tasks) > 24:
                errors.append(where + ".tasks must hold at most 24 entries")
                tasks = []
            task_ids: set[str] = set()
            for m, task in enumerate(tasks):
                tw = "%s.tasks[%d]" % (where, m)
                if not isinstance(task, dict) or set(task) - {"id", "title", "done_at"}:
                    errors.append(tw + " must be a mapping of id, title, done_at")
                    continue
                tid = task.get("id")
                if not isinstance(tid, str) or not ID_RE.match(tid):
                    errors.append(tw + ".id is not a task id")
                elif tid in task_ids:
                    errors.append("duplicate task id %s in %s" % (tid, where))
                else:
                    task_ids.add(tid)
                _text(task.get("title"), tw + ".title", 1, 120, errors)
                _ts(task.get("done_at"), tw + ".done_at", errors, nullable=True)
    if steps:
        if len(pr_at) != 1 or pr_at[0] != len(steps) - 1:
            errors.append("exactly one kind: pr step is required, and it must be last")
        if kind == "adhoc" and len(steps) - len(pr_at) < 1:
            errors.append("an adhoc record needs at least one non-PR step")
    attempts = doc.get("attempts", [])
    if attempts is None:
        attempts = []
    if not isinstance(attempts, list) or len(attempts) > 50:
        errors.append("attempts must hold at most 50 entries")
    else:
        for n, att in enumerate(attempts):
            aw = "attempts[%d]" % n
            if not isinstance(att, dict) or set(att) - {"run_id", "log_index", "row_fingerprint", "stage",
                                                         "row_timestamp", "verdict", "manifest_sha256",
                                                         "captured_at", "note"}:
                errors.append(aw + " has an unexpected shape")
                continue
            if not isinstance(att.get("row_fingerprint"), str) or not ANCHOR_RE.match(att["row_fingerprint"]):
                errors.append(aw + ".row_fingerprint must be sha256:<64 hex> (the exact row captured)")
            if not isinstance(att.get("run_id"), str) or not RUN_RE.match(att["run_id"]):
                errors.append(aw + ".run_id is not a run id")
            if not _is_index(att.get("log_index")):
                errors.append(aw + ".log_index must be an integer >= 0")
            if not isinstance(att.get("stage"), str) or not STAGE_RE.match(att["stage"]):
                errors.append(aw + ".stage is not a stage")
            _ts(att.get("row_timestamp"), aw + ".row_timestamp", errors)
            _ts(att.get("captured_at"), aw + ".captured_at", errors)
            if att.get("verdict") is not None and not isinstance(att["verdict"], str):
                errors.append(aw + ".verdict must be a string or null")
            sha = att.get("manifest_sha256")
            if sha is not None and (not isinstance(sha, str) or not SHA_RE.match(sha)):
                errors.append(aw + ".manifest_sha256 must be 64 hex characters or null")
            if att.get("note") is not None:
                _text(att["note"], aw + ".note", 1, 200, errors)
    prs = doc.get("prs", [])
    if prs is None:
        prs = []
    if not isinstance(prs, list) or len(prs) > 20:
        errors.append("prs must hold at most 20 entries")
    else:
        pairs: set[tuple[Any, Any]] = set()
        for n, pr in enumerate(prs):
            pw = "prs[%d]" % n
            if not isinstance(pr, dict) or set(pr) - {"repo", "number", "url", "state", "recorded_at"}:
                errors.append(pw + " has an unexpected shape")
                continue
            repo, number = pr.get("repo"), pr.get("number")
            if not isinstance(repo, str) or not REPO_RE.match(repo):
                errors.append(pw + ".repo must be owner/name")
            if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
                errors.append(pw + ".number must be a positive integer")
            if pr.get("url") is not None and pr["url"] != "https://github.com/%s/pull/%s" % (repo, number):
                errors.append(pw + ".url must be https://github.com/<repo>/pull/<number> for the same pair")
            if pr.get("state") not in ("open", "merged", "closed"):
                errors.append(pw + ".state must be open, merged or closed")
            _ts(pr.get("recorded_at"), pw + ".recorded_at", errors)
            if (repo, number) in pairs:
                errors.append("PR %s#%s is recorded twice" % (repo, number))
            pairs.add((repo, number))
    return errors


def validate_selection(doc: Any, session: str) -> list[str]:
    if not isinstance(doc, dict):
        return ["the selection is not a mapping"]
    errors: list[str] = []
    extra = set(doc) - SELECTION_KEYS
    if extra:
        errors.append("unknown keys: " + ", ".join(sorted(map(str, extra))))
    if doc.get("schema") != SELECTION_SCHEMA:
        errors.append("schema must be " + SELECTION_SCHEMA)
    if doc.get("session") != session:
        errors.append("session must equal the file's session %s" % session)
    inc = doc.get("incarnation")
    if not isinstance(inc, str) or not inc.isdigit():
        errors.append("incarnation must be a digit string")
    if not readers.valid_slug(str(doc.get("slug") or "")):
        errors.append("slug is not valid")
    if not isinstance(doc.get("run_id"), str) or not RUN_RE.match(doc["run_id"]):
        errors.append("run_id is not a run id")
    _ts(doc.get("selected_at"), "selected_at", errors)
    return errors


def pr_step_done(prs: Any) -> bool:
    """True iff some recorded PR is merged and none is open (shared with lib/forge_initiative.py)."""
    states = [p.get("state") for p in (prs or []) if isinstance(p, dict)]
    return "merged" in states and "open" not in states


def plan_current(record: Any, session: Any, incarnation: Any) -> bool:
    """S1 (R3), shared with the writer: valid, active, PR step not done, (session, incarnation) owns the run."""
    return (isinstance(record, dict) and not validate_record(record, str(record.get("id") or ""))
            and record["status"] == "active" and not pr_step_done(record.get("prs"))
            and (str(session), str(incarnation)) in {(o["session"], o["incarnation"]) for o in record["run"]["owners"]})


def shown_pr(prs: Any) -> dict | None:
    """S1 (R3), shared with the writer: the first non-empty state class in the order open, merged,
    closed; within it the greatest (recorded_at, position). Every PR-facing output derives from it."""
    listed = [(n, p) for n, p in enumerate(prs or []) if isinstance(p, dict)]
    for state in ("open", "merged", "closed"):
        group_ = [(str(p.get("recorded_at") or ""), n, p) for n, p in listed if p.get("state") == state]
        if group_:
            return max(group_, key=lambda item: (item[0], item[1]))[2]
    return None


def fingerprint(entry: Any) -> str:
    """S1 (R3) log anchor, identical to lib/forge_initiative.py: sha256 over canonical JSON of the
    anchor fields, each present value as its string form, a missing one as null."""
    entry = entry if isinstance(entry, dict) else {}
    fields = {k: (None if entry.get(k) is None else str(entry.get(k))) for k in ANCHOR_FIELDS}
    blob = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def boundary_holds(record: dict, entries: list[dict] | None) -> bool:
    floor = record["run"]["log_floor"]
    if entries is None or len(entries) < floor:
        return False
    return floor == 0 or fingerprint(entries[floor - 1]) == record["run"]["log_anchor"]


def log_entries(doc: Any, slug: str) -> list | None:
    """S6 (F5) shape rule, identical to the writer's: `entries` must be a list; the bridge's own
    header-only log for THIS slug (`pipeline: <slug>` + empty `entries:`) is the canonical empty log."""
    if not isinstance(doc, dict) or "entries" not in doc:
        return None
    if isinstance(doc["entries"], list):
        return doc["entries"]
    if doc["entries"] is None and set(doc) == {"pipeline", "entries"} and doc["pipeline"] == slug:
        return []
    return None


def validate_log_entries(entries: list) -> str | None:
    """Identical to the writer's validate_log_entries (round 5 B3): every entry a mapping with a
    YYYY-MM-DDTHH:MM:SSZ string timestamp and a non-empty string stage; else the first reason."""
    for n, entry in enumerate(entries):
        if not isinstance(entry, dict):
            return "entry %d is not a mapping" % n
        if parse_ts(entry.get("timestamp")) is None:
            return "entry %d has no valid YYYY-MM-DDTHH:MM:SSZ timestamp" % n
        if not isinstance(entry.get("stage"), str) or not entry["stage"]:
            return "entry %d has no string stage" % n
    return None


# ── bounded reads ──────────────────────────────────────────────────────────────


def _initiatives(root: str) -> str:
    return os.path.join(root, ".dev", "initiatives")


def _contained(root: str, path: str) -> bool:
    anchor = os.path.realpath(_initiatives(root))
    return os.path.realpath(path).startswith(anchor + os.sep)


def _read_initiative_file(root: str, path: str) -> readers.ReadResult:
    if not _contained(root, path) or not readers.safe_source(path):
        return readers.ReadResult(path, "malformed", "outside .dev/initiatives; refusing to read")
    try:
        if stat.S_ISLNK(os.lstat(path).st_mode):
            return readers.ReadResult(path, "malformed", "a symlink; refusing to read")
    except FileNotFoundError:
        pass
    except OSError as exc:
        return readers.ReadResult(path, "malformed", "unreadable: %s" % exc)
    return readers.read_yaml(path, cap=MAX_BYTES)


def selection_file(root: str, session_name: str) -> str | None:
    if not valid_session(session_name):
        return None
    return os.path.join(_initiatives(root), "selection.%s.yml" % session_name)


def read_selection(root: str, session_name: str) -> tuple[readers.ReadResult, dict | None]:
    path = selection_file(root, session_name)
    if path is None:
        return readers.ReadResult("", "malformed", "session name cannot name a selection file"), None
    result = _read_initiative_file(root, path)
    if result.state != "ok":
        if result.state == "absent":
            result.detail = "no selection: this session has not started or resumed an initiative"
        return result, None
    errors = validate_selection(result.data, session_name)
    if errors:
        result.state, result.detail = "malformed", "invalid selection: " + "; ".join(errors[:3])
        return result, None
    return result, result.data


def read_initiative(root: str, slug: str) -> tuple[readers.ReadResult, dict | None]:
    if not readers.valid_slug(slug):
        return readers.ReadResult("", "malformed", "invalid slug"), None
    result = _read_initiative_file(root, _record_file(root, slug))
    if result.state != "ok":
        if result.state == "absent":
            result.detail = "the selected initiative %s has no record" % slug
        return result, None
    errors = validate_record(result.data, slug)
    if errors:
        result.state, result.detail = "malformed", "invalid record: " + "; ".join(errors[:3])
        return result, None
    result.source_at = result.data.get("updated_at") or result.source_at
    return result, result.data


def read_progress_log(root: str, slug: str) -> tuple[readers.ReadResult, list[dict] | None]:
    """Its own strict reader (read_log_entries is untouched; it also feeds mutation preflight).
    Absent is valid empty evidence. No regex fallback: one bad entry makes the log invalid. The
    writer's rule set exactly (round 5 B3): a regular, non-symlink file contained in .dev/proposals,
    LOG_CAP (4 MiB, not readers.STRUCTURED_MAX), strict UTF-8, log_entries, validate_log_entries."""
    path = _log_file(root, slug)
    if not readers.valid_slug(slug):
        return readers.ReadResult(path, "malformed", "invalid slug"), None
    anchor = os.path.realpath(os.path.join(root, ".dev", "proposals"))
    if not os.path.realpath(path).startswith(anchor + os.sep):
        return readers.ReadResult(path, "malformed", "outside .dev/proposals; refusing to read"), None
    try:
        if stat.S_ISLNK(os.lstat(path).st_mode):
            return readers.ReadResult(path, "malformed", "a symlink; refusing to read"), None
    except FileNotFoundError:
        pass
    except OSError as exc:
        return readers.ReadResult(path, "malformed", "unreadable: %s" % exc), None
    result = readers.read_text(path, cap=LOG_CAP, _strict=True)
    if result.state == "absent":
        result.state, result.detail = "ok", "no log yet: valid empty evidence"
        return result, []
    if result.state != "ok":
        return result, None
    try:
        import yaml
        doc = yaml.safe_load(result.text or "")
    except Exception as exc:                        # noqa: BLE001 - degrade, never throw
        result.state, result.detail = "malformed", "YAML parse failed: %s" % str(exc)[:160]
        return result, None
    entries = log_entries(doc, slug)
    if entries is None:
        result.state, result.detail = "malformed", "entries is not a list"
        return result, None
    bad = validate_log_entries(entries)
    if bad:
        result.state, result.detail = "malformed", bad
        return result, None
    return result, entries


# ── derivation (S6 rules 1-10) ─────────────────────────────────────────────────


@dataclass
class _Row:
    index: int                 # (R3) log position: every newer/later/terminal comparison uses it
    ts: _dt.datetime
    raw_ts: str
    stage: str
    response: str | None
    parked: bool
    parked_reason: str | None = None
    fp: str = ""               # (round 5 B1) the row's anchor fingerprint: confirmations and captures name it

    @property
    def closed(self) -> bool:
        return self.response is not None

    @property
    def done(self) -> bool:
        return classify_response(self.response) == "done"


def _message(response: str) -> str:
    match = MESSAGE_RE.match(response or "")
    return match.group(1).strip() if match else ""


def classify_response(response: Any) -> str | None:
    """cc-progress-bar-settles D4: "done", "note" or "other"; None for an open row. Identical to
    lib/forge_initiative.py classify_response (tests/fixtures/initiative/responses.json pins both)."""
    if response is None:
        return None
    text = response if isinstance(response, str) else str(response)
    if DONE_RE.match(text):
        return "done"
    if NOTE_RE.match(text):
        return "note"
    return "other"


def is_note(step: dict, response: Any) -> bool:
    """D5: an allowlisted commit-progress line is a bookkeeping note only on the coding/fix step."""
    return step.get("id") in NOTE_STEPS and classify_response(response) == "note"


def done_message(response: Any) -> str:
    """D4: the marker message of a done response, `FORGE_DONE: <stage> — <msg>` or `DONE (<why>): <msg>`.
    AGENT_DONE, and every response that is not done, carries none."""
    text = "" if response is None else (response if isinstance(response, str) else str(response))
    if classify_response(text) != "done":
        return ""
    if text.startswith("FORGE_DONE"):
        return _message(text)
    if text.startswith("DONE"):
        match = RECOVERED_RE.match(text)
        return match.group(1).strip() if match else ""
    return ""


def _marker(message: str, markers: list[str]) -> bool:
    return any(re.match(r"^%s(?![A-Za-z0-9_-])" % re.escape(m), message) for m in markers)


def _plural(noun: str) -> str:
    return noun if noun.endswith("s") else noun + "s"


@dataclass
class _Eval:
    state: str
    held: bool = False
    rerunning: bool = False
    terminal: _Row | None = None
    open_newer: bool = False
    verdict_note: str | None = None


def run_rows(record: dict, entries: list[dict]) -> list[_Row]:
    """S6 (R3) run rows: log index >= run.log_floor while the boundary holds, an owner pair, not
    superseded. Timestamps never decide membership. Ordered by log index."""
    if not boundary_holds(record, entries):
        return []
    floor = record["run"]["log_floor"]
    owners = {(o["session"], o["incarnation"]) for o in record["run"]["owners"]}
    rows = []
    for index, entry in enumerate(entries):
        ts = parse_ts(entry.get("timestamp"))
        if index < floor or ts is None:
            continue
        if (str(entry.get("session") or ""), str(entry.get("incarnation") or "")) not in owners:
            continue
        response = entry.get("response")
        text = None if response is None else (response if isinstance(response, str) else str(response))
        if (text or "").startswith("FORGE_SUPERSEDED"):
            continue
        rows.append(_Row(index, ts, entry["timestamp"], entry["stage"], text, bool(entry.get("parked_at")),
                         str(entry.get("parked_reason") or "") or None, fingerprint(entry)))
    return rows


def _captured(attempts: list[dict], run_id: str, row: _Row) -> list[dict]:
    """Captured verdicts bound to this EXACT attempt row: (run_id, log_index, stage) and (round 5 B1)
    the row's fingerprint now, so a row replaced after its capture is not credited."""
    return [a for a in attempts if (a.get("run_id"), a.get("log_index"), a.get("stage")) == (run_id, row.index, row.stage)
            and a.get("row_fingerprint") == row.fp]


def _evaluate(step: dict, later_attempted: bool, rows: list[_Row], attempts: list[dict], run_id: str = "",
              settled_by_merge: bool = False, ignore_open: bool = False) -> _Eval:
    if step.get("skipped_at"):
        return _Eval("skipped")
    if step.get("kind") == "pr":
        return _Eval("todo")
    names = group(step)
    if not names:
        return _Eval("done" if step.get("done_at") else "todo", held=bool(step.get("done_at")))
    mine = [r for r in rows if r.stage in names]
    if not mine:
        return _Eval("unrecorded" if later_attempted else "todo")
    closed = [r for r in mine if r.closed]
    # cc-progress-bar-settles D5: the terminal attempt is the newest closed row that is not an
    # allowlisted note (coding/fix only); with only notes, the newest note. A note credits nothing.
    explicit = [r for r in closed if not is_note(step, r.response)]
    terminal = (explicit or closed)[-1] if closed else None
    # D3: on a CLOSED record an open row never makes the step current or re-running; it still counts
    # in `mine`, as an attempt (reach).
    open_newer = not ignore_open and any(not r.closed and (terminal is None or r.index > terminal.index) for r in mine)
    held, note = False, None
    if terminal is not None:
        # D7: the confirmation names a closed row of the group by index AND fingerprint, and no newer
        # closed non-note row overrides it ("confirmation == terminal" is the case where none is newer).
        c = step.get("confirmed_index")
        confirmed_ok = step.get("confirmed_at") is not None and _is_index(c) \
            and any(r.index == c and r.fp == step.get("confirmed_fingerprint") for r in closed) \
            and not any(r.index > c for r in explicit)
        if step.get("verdict_source"):
            captured = _captured(attempts, run_id, terminal)
            if captured:
                held = terminal.done and captured[-1].get("verdict") in (step.get("verdict_pass") or [])
            else:
                held = terminal.done and confirmed_ok
                if terminal.done:
                    note = "verdict not captured for the latest %s attempt" % terminal.stage
        elif step.get("done_markers"):
            held = terminal.stage in (step.get("stages") or []) and terminal.done \
                and _marker(done_message(terminal.response), step["done_markers"])
        elif terminal.stage in {"coding-author", "qa-fix-author", "fix-code-author"}:
            held = False
        elif step.get("rework") and step["id"] not in {"coding", "fix"}:
            # Plan-conflict resolution (impl-B §Plan conflicts 1): the terminal attempt may be any
            # member of the group (qa-retry, impl-revise), as the real-log test requires.
            # cc-progress-bar-settles D3 (Step 2.2): the MERGE stands in for the later step; a close does not.
            held = (terminal.done and (later_attempted or settled_by_merge)) or confirmed_ok
        else:
            held = (terminal.stage in (step.get("stages") or []) and terminal.done) or confirmed_ok
    if open_newer:
        return _Eval("done" if held else "current", held=held, rerunning=held, terminal=terminal,
                     open_newer=True, verdict_note=note)
    if held:
        return _Eval("done", held=True, terminal=terminal, verdict_note=note)
    return _Eval("unrecorded" if later_attempted else "current", terminal=terminal, verdict_note=note)


def _pr_model(pr: dict) -> InitiativePR:
    return InitiativePR(repo=pr["repo"], number=pr["number"], url=pr.get("url"), state=pr["state"],
                        recorded_at=pr["recorded_at"])


def _pr_label(pr: dict, prs: list[dict]) -> str:
    """'#n', or 'owner/name#n' when the recorded PRs span more than one repository (R3)."""
    multi = len({p["repo"] for p in prs}) > 1
    return ("%s#%d" % (pr["repo"], pr["number"])) if multi else ("#%d" % pr["number"])


def _pr_words(pr: dict, prs: list[dict]) -> str:
    """The shown PR in its own state, plus how many other PRs are recorded (R3 rule 7)."""
    words = "PR %s %s" % (_pr_label(pr, prs), pr["state"])
    if pr["state"] == "open":
        words += " · recorded %s" % pr["recorded_at"][:10]
    others = len(prs) - 1
    if others > 0:
        words += " · +%d other PR%s" % (others, "" if others == 1 else "s")
    return words


def project(record: dict, entries: list[dict], session: Any, facts: Any = None) -> InitiativeProgress | None:
    """Pure. `session` needs `.name` and `.created`. None when this incarnation does not own the run."""
    owners = {(o["session"], o["incarnation"]) for o in record["run"]["owners"]}
    if (session.name, str(session.created)) not in owners:
        return None
    if not boundary_holds(record, entries):
        return None                                            # (R3) run boundary lost: nothing shown
    rows = run_rows(record, entries)
    run_id = record["run"]["id"]
    steps = record["steps"]
    attempts = record.get("attempts") or []
    prs = record.get("prs") or []
    pr_index = len(steps) - 1
    pr_done = pr_step_done(prs)
    # cc-progress-bar-settles D2: a run is SETTLED once its record is closed or its PR step is done.
    closed = record["status"] == "closed"
    settled = closed or pr_done
    open_rows = [r for r in rows if not r.closed]
    # D3: on a settled run only CLAIMED open rows select (a closed record's open rows are orphans);
    # every row, open ones included, still counts as an attempt for reach (D1).
    claimed_open = [] if closed else [r for r in open_rows if any(r.stage in group(s) for s in steps)]
    live_open = claimed_open if settled else open_rows
    attempted = [any(r.stage in group(s) for r in rows) for s in steps]
    evals: list[_Eval] = []
    for index, step in enumerate(steps):
        later = any(attempted[index + 1:])
        evals.append(_evaluate(step, later, rows, attempts, run_id, settled_by_merge=pr_done, ignore_open=closed))
    shown = shown_pr(prs)
    shown_state = shown["state"] if shown else None
    # (R3) the PR step's state is the shown PR's: current while open, done while merged (= pr_step_done).
    evals[pr_index] = _Eval("done" if pr_done else ("current" if shown_state == "open" else "todo"), held=pr_done)
    current: int | None = None
    if settled:
        # D3: a claimed open row resumes the run; otherwise the merged PR step, or nothing (closed).
        # There is no earliest-pending fallback on a settled run.
        if claimed_open:
            newest = claimed_open[-1]
            current = next((i for i, s in enumerate(steps) if newest.stage in group(s)), None)
        elif pr_done:
            current = pr_index
    else:
        # Rule 8: current step = the step claiming the newest open run row; else the first counted step
        # not done (passing over history gaps); when every counted step is done, the PR step.
        if open_rows:
            newest = open_rows[-1]
            current = next((i for i, s in enumerate(steps) if newest.stage in group(s)), None)
        if current is None:
            pending = [i for i, e in enumerate(evals) if e.state not in ("done", "skipped")]
            current = next((i for i in pending if evals[i].state != "unrecorded"), pending[0] if pending else pr_index)
    for i, e in enumerate(evals):
        if e.state == "current" and i != current and i != pr_index:
            e.state = "todo"
    if current is not None and evals[current].state in ("todo",):
        evals[current].state = "current"
    derived_skip: dict[int, str] = {}
    if settled:
        # D1 (Step 2.3): nothing on a settled run stays in progress. A stage step never reached (no run
        # row of its own, open or closed, nothing later attempted, no ticked task) is shown skipped with
        # a derived reason; anything else not done is a named gap. The record is never written.
        if closed and evals[pr_index].state == "current":
            evals[pr_index].state = "todo"                       # an open PR on a closed record
        reason = "not run in this initiative before %s" % ("the PR merged" if pr_done else "close")
        for i, step in enumerate(steps[:pr_index]):
            e = evals[i]
            if i == current or e.state in ("done", "skipped"):
                continue
            ticked = any(t.get("done_at") for t in step.get("tasks") or [])
            if e.state == "todo" and group(step) and not attempted[i] and not ticked:
                e.state, derived_skip[i] = "skipped", reason
            else:
                e.state = "unrecorded"
    done = sum(1 for e in evals if e.state == "done")
    total = sum(1 for e in evals if e.state != "skipped")
    skipped = len(steps) - total
    step_models = []
    for i, (step, e) in enumerate(zip(steps, evals)):
        tasks = step.get("tasks") or []
        step_models.append(InitiativeStep(
            id=step["id"], title=step["title"], state=e.state,
            skip_reason=step.get("skip_reason") or derived_skip.get(i),
            units_done=sum(1 for t in tasks if t.get("done_at")), units_total=len(tasks),
            task_noun=step.get("task_noun") if tasks else None))
    ci = current if current is not None else pr_index            # D3 (Step 2.5): the PR step stands in
    cur_step, cur_eval = steps[ci], evals[ci]
    title = cur_step["title"]
    # D3 (Step 2.8): a settled run ignores session parked facts and unclaimed (parked) open rows.
    parked_facts = [] if settled else [
        p for p in (getattr(facts, "parked", None) or []) if getattr(p, "slug", None) == record["id"]]
    parked_rows = [r for r in live_open if r.parked]
    parked = bool(parked_rows or parked_facts)
    parked_reason = next((r.parked_reason for r in parked_rows if r.parked_reason), None) \
        or next((p.parked_reason for p in parked_facts if getattr(p, "parked_reason", None)), None)
    non_pr_done = all(e.state in ("done", "skipped") for e in evals[:pr_index])
    t = cur_eval.terminal
    if parked:
        condition, words = "parked", "Parked: %s" % (parked_reason or "no reason recorded")
    elif cur_eval.rerunning:
        condition, words = "rerunning", "%s · re-running" % title
    elif live_open and cur_eval.state != "done":
        condition, words = "running", title
    elif t is not None and ci != pr_index and (t.response or "").startswith(("FORGE_BLOCKED", "FORGE_ERROR")):
        condition, words = "blocked", "%s · blocked" % title
    elif t is not None and ci != pr_index and cur_eval.state != "done" and t.done and (
            (cur_step.get("done_markers") and t.stage in (cur_step.get("stages") or []))
            or (cur_step.get("verdict_source") and _captured(attempts, run_id, t))):
        condition, words = "issues", "%s · issues remain" % title
    elif t is not None and ci != pr_index and cur_eval.state != "done" and t.done:
        condition, words = "returned", "%s · awaiting decision" % title
    elif not rows and not any(s.get("done_at") or s.get("confirmed_at") for s in steps) \
            and not any(t2.get("done_at") for s in steps for t2 in (s.get("tasks") or [])) and not prs:
        condition, words = "planned", "Planned · nothing started"
    elif non_pr_done and not prs and not live_open:
        condition, words = "ready_for_pr", "Ready for PR"
    elif shown_state == "open":
        condition, words = "pr_open", _pr_words(shown, prs)
    elif shown_state == "merged":                                  # ≡ pr_step_done
        condition, words = "pr_merged", _pr_words(shown, prs)
    elif shown_state == "closed":                                  # ≡ every recorded PR closed
        condition, words = "pr_closed", _pr_words(shown, prs)
    else:
        condition, words = "waiting", title
    tasks = cur_step.get("tasks") or []
    if tasks and condition not in ("parked", "pr_open", "pr_merged", "pr_closed", "ready_for_pr", "planned"):
        words += " · %d of %d %s done" % (sum(1 for x in tasks if x.get("done_at")), len(tasks),
                                         _plural(cur_step.get("task_noun") or "task"))
    if closed:
        condition = "closed"
        if pr_done:
            words = _pr_words(shown, prs)
        else:
            # (R3 rule 10) the shown PR in its OWN state: a recorded nonterminal PR is never called closed.
            words = "Closed: %s" % record["closed_reason"]
            words += (" · " + _pr_words(shown, prs)) if shown else " · no PR"
    text = words[:300]
    gaps = [steps[i]["title"] for i in range(pr_index) if settled and evals[i].state == "unrecorded"]
    if gaps:
        # C4 (Step 2.6): a settled run names its gaps; the suffix is never cut off by a long title or reason.
        suffix = (" · no completion recorded: " + ", ".join(gaps))[:200]
        text = words[:300 - len(suffix)] + suffix
    return InitiativeProgress(
        slug=record["id"], title=record["title"], kind=record["kind"], end_result=record.get("end_result") or "",
        steps=step_models, done=done, total=total, skipped=skipped,
        current_step=steps[current]["id"] if current is not None else None,
        condition=condition, text=text, attention=(condition in ATTENTION),
        closed=closed, closed_reason=record.get("closed_reason"),
        shown_pr=_pr_model(shown) if shown else None, prs=[_pr_model(p) for p in prs],
        source_at=record.get("updated_at"))


def verdict_notes(record: dict, entries: list[dict]) -> list[str]:
    rows = run_rows(record, entries)
    notes = []
    for step in record["steps"]:
        if not step.get("verdict_source") or step.get("skipped_at"):
            continue
        e = _evaluate(step, False, rows, record.get("attempts") or [], record["run"]["id"])
        if e.verdict_note:
            notes.append(e.verdict_note)
    return notes


# ── the collector's one call (S7) ──────────────────────────────────────────────


@dataclass
class InitiativeRead:
    selection: readers.ReadResult
    record: readers.ReadResult
    log: readers.ReadResult
    slug: str | None = None
    progress: InitiativeProgress | None = None
    notes: list[str] = field(default_factory=list)


def _not_read(reason: str, path: str = "") -> readers.ReadResult:
    return readers.ReadResult(path, "unavailable", "not read: " + reason)


def _record_file(root: str, slug: str) -> str:
    return os.path.join(_initiatives(root), slug + ".yml")


def _log_file(root: str, slug: str) -> str:
    return os.path.join(root, ".dev", "proposals", slug, "forge-log.yml")


def collect(root: str, session: Any, facts: Any = None) -> InitiativeRead:
    """Selection → record → log → project. Each failure lands on the most specific row; nothing
    falls back to another slug."""
    sel_result, selection = read_selection(root, session.name)
    if selection is None:
        return InitiativeRead(sel_result, _not_read("no valid selection"), _not_read("no valid selection"))
    if selection["incarnation"] != str(session.created):
        sel_result.state = "stale"
        sel_result.detail = ("selection belongs to an earlier session incarnation (%s, now %s); "
                             "run initiative resume --slug %s" % (selection["incarnation"], session.created,
                                                                  selection["slug"]))
        return InitiativeRead(sel_result, _not_read("stale selection", _record_file(root, selection["slug"])),
                              _not_read("stale selection", _log_file(root, selection["slug"])), slug=selection["slug"])
    slug = selection["slug"]
    rec_result, record = read_initiative(root, slug)
    if record is None:
        return InitiativeRead(sel_result, rec_result, _not_read("no valid record", _log_file(root, slug)), slug=slug)
    if record["run"]["id"] != selection["run_id"]:
        rec_result.state = "stale"
        rec_result.detail = "the record's run %s is not the selected run %s" % (record["run"]["id"], selection["run_id"])
        return InitiativeRead(sel_result, rec_result, _not_read("run mismatch", _log_file(root, slug)), slug=slug)
    owners = {(o["session"], o["incarnation"]) for o in record["run"]["owners"]}
    if (session.name, str(session.created)) not in owners:
        rec_result.state = "stale"
        rec_result.detail = "this session incarnation is not an owner of the run; run initiative resume --slug %s" % slug
        return InitiativeRead(sel_result, rec_result, _not_read("not an owner", _log_file(root, slug)), slug=slug)
    log_result, entries = read_progress_log(root, slug)
    if entries is None:
        return InitiativeRead(sel_result, rec_result, log_result, slug=slug)
    if not boundary_holds(record, entries):
        log_result.state = "stale"
        log_result.detail = "run boundary lost — initiative start --new-run --slug %s" % slug
        return InitiativeRead(sel_result, rec_result, log_result, slug=slug)
    progress = project(record, entries, session, facts)
    notes = verdict_notes(record, entries)
    if notes:
        rec_result.detail = "; ".join(dict.fromkeys(notes))
    return InitiativeRead(sel_result, rec_result, log_result, slug=slug, progress=progress, notes=notes)
