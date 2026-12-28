"""Initiative records for the Command Center progress bar (cc-initiative-progress-bar S1-S4).

One small written plan per initiative, `.dev/initiatives/<slug>.yml`, and one explicit per-session
selection, `.dev/initiatives/selection.<session>.yml`. This module is the ONLY writer. It stores
what no log row represents (ad hoc tasks, commit groups, explicit skips, a confirmation, captured
verdicts, PR state); stage completion is derived from the slug's log by the Command Center backend
(web/backend/src/forge_web/initiative.py), never here. The validation rules below are implemented
identically there, and tests/fixtures/initiative/ is the corpus both suites must classify alike.

Everything lives under `.dev/initiatives/`, outside `.dev/proposals/`, so the backend's D4 activity
scan of `.dev/proposals/<slug>/` is unchanged.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

TREE = Path(__file__).resolve().parent.parent
SCHEMA = "forge-initiative/2"
SELECTION_SCHEMA = "forge-initiative-selection/1"
MAX_BYTES = 65536
LOG_CAP = 4 * 1024 * 1024          # S17/S6: the slug log is read with this cap, never unbounded
MANIFEST_CAP = 65536               # S17: the fix manifest is read with this cap
LOCK_WAIT_S = 1.0
TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")          # = readers.valid_slug
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
STAGE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MARKER_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
RUN_RE = re.compile(r"^r-[0-9A-Za-z-]{1,60}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PR_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]+)/?$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
MESSAGE_RE = re.compile(r"^FORGE_DONE:\s*\S+\s*(?:—|--|-|:)?\s*(.*)$", re.S)   # = the backend's
#: cc-progress-bar-settles D4/D5, identical in web/backend/src/forge_web/initiative.py and pinned by
#: tests/fixtures/initiative/responses.json (both suites and capture assert it).
DONE_RE = re.compile(r"^(?:FORGE_DONE|(?:AGENT_DONE|DONE)(?=$|:|\s*\())")
NOTE_RE = re.compile(r"^(?:continuation|group|commit group)\s+\d+\s+committed\b", re.I)
RECOVERED_RE = re.compile(r"^DONE\s*(?:\([^)]*\))?\s*:?\s*(.*)$", re.S)
NOTE_STEPS = frozenset({"coding", "fix"})
ANCHOR_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
#: S1 (R3): the entry fields a run's log anchor fingerprints. `response` is excluded because
#: log-response, callbacks and supersede rewrite it in place.
ANCHOR_FIELDS = ("timestamp", "stage", "from", "to", "session", "incarnation", "delivery_id")
TOP_KEYS = {"schema", "id", "title", "kind", "end_result", "status", "closed_reason", "created_at",
            "updated_at", "run", "steps", "attempts", "prs"}
STEP_KEYS = {"id", "title", "stages", "rework", "done_markers", "verdict_source", "verdict_pass",
             "verdict_stages", "confirmed_at", "confirmed_index", "confirmed_fingerprint", "done_at", "skipped_at",
             "skip_reason", "task_noun",
             "tasks_declared_by", "tasks", "kind"}
SELECTION_KEYS = {"schema", "session", "incarnation", "slug", "run_id", "selected_at"}
#: S15: operational rows that never need a plan.
EXEMPT = ("commit-review", "pr-review", "sync-main", "finalize")


class Invalid(ValueError):
    """A record or selection that fails the shared S1 rule set."""


class LockBusy(RuntimeError):
    """The slug's writer lock stayed held for the whole bounded wait."""


def now_ts() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(value) -> _dt.datetime:
    if not isinstance(value, str) or not TS_RE.match(value):
        raise Invalid("timestamp %r is not a YYYY-MM-DDTHH:MM:SSZ string" % (value,))
    try:
        return _dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)
    except ValueError as exc:
        raise Invalid("timestamp %r is not a real time" % value) from exc


def valid_slug(slug) -> bool:
    return isinstance(slug, str) and bool(SLUG_RE.match(slug)) and slug not in (".", "..")


def valid_session(name) -> bool:
    return isinstance(name, str) and bool(SESSION_RE.match(name)) and ".bak" not in name \
        and name != "__nosession__"


# ── templates (S1) ─────────────────────────────────────────────────────────────

TEMPLATES = {
    "build": [
        {"id": "proposal", "title": "Proposal", "stages": ["proposal", "proposal-lite"]},
        {"id": "review", "title": "Review", "stages": ["review"]},
        {"id": "incorporate", "title": "Incorporate", "stages": ["incorporate"]},
        {"id": "implementation", "title": "Implementation plan", "stages": ["implementation"],
         "rework": ["impl-revise"]},
        {"id": "impl-review", "title": "Implementation review", "stages": ["impl-review"]},
        {"id": "coding", "title": "Coding", "stages": ["coding"], "rework": ["coding-author"], "task_noun": "commit group"},
        {"id": "qa", "title": "QA", "stages": ["qa"], "rework": ["qa-fix-author", "qa-fix", "qa-retry"]},
        {"id": "verify", "title": "Verify", "stages": ["verify"], "done_markers": ["CLEAR"]},
        {"id": "pr", "title": "Pull request", "kind": "pr"},
    ],
    "fix": [
        {"id": "reproduce", "title": "Reproduce", "stages": ["fix-reproduce"]},
        {"id": "investigate", "title": "Investigate", "stages": ["fix-investigate", "fix-investigate-solo"]},
        {"id": "plan", "title": "Fix plan", "stages": ["fix-plan", "fix-plan-solo"]},
        {"id": "plan-review", "title": "Plan review", "stages": ["fix-plan-review"], "rework": ["fix-plan-revise"]},
        {"id": "fix", "title": "Fix", "stages": ["fix-code"], "rework": ["fix-code-author"], "task_noun": "commit group"},
        {"id": "fix-qa", "title": "Fix QA", "verdict_source": "fix-manifest",
         "verdict_stages": ["fix-qa", "fix-qa-retry"], "verdict_pass": ["PASS"]},
        {"id": "pr", "title": "Pull request", "kind": "pr"},
    ],
}
#: cc-progress-bar-settles Step 4: the quick route never dispatches fix-qa; scaffold un-skips it if it runs.
QUICK_SKIPS = ("investigate", "plan", "plan-review", "fix-qa")


def group(step) -> list:
    return list(step.get("stages") or []) + list(step.get("rework") or []) + list(step.get("verdict_stages") or [])


def template_for_stage(stage):
    """(kind, index) of the template step whose group claims `stage`, else (None, None)."""
    if stage == "coding-fix":
        return "build", next(i for i, step in enumerate(TEMPLATES["build"]) if step["id"] == "qa")
    for kind, steps in TEMPLATES.items():
        for index, step in enumerate(steps):
            if stage in group(step):
                return kind, index
    return None, None


def template_steps(kind):
    return [json.loads(json.dumps(step)) for step in TEMPLATES[kind]]


def registered_stages(tree: Path = TREE) -> set:
    doc = json.loads((tree / "config/orchestrator-assets.json").read_text())
    return set(doc["stages"])


# ── validation (S1; mirrored by the backend) ──────────────────────────────────


def _text(value, field, low, high, errors):
    if not isinstance(value, str) or not (low <= len(value) <= high):
        errors.append("%s must be a string of %d..%d characters" % (field, low, high))


def _ts_field(value, field, errors, nullable=False):
    if value is None and nullable:
        return
    try:
        parse_ts(value)
    except Invalid as exc:
        errors.append("%s: %s" % (field, exc))


def _is_index(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _names(value, field, pattern, errors, nonempty=True):
    if not isinstance(value, list) or (nonempty and not value) \
            or not all(isinstance(v, str) and pattern.match(v) for v in value):
        errors.append("%s must be a list of names" % field)
        return []
    return value


def validate_record(doc, slug) -> list:
    """Every S1 rule. Returns the list of violations; empty means valid."""
    errors: list = []
    if not valid_slug(slug):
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
    _ts_field(doc.get("created_at"), "created_at", errors)
    _ts_field(doc.get("updated_at"), "updated_at", errors)
    run = doc.get("run")
    floor = 0
    if not isinstance(run, dict) or set(run) - {"id", "started_at", "log_floor", "log_anchor", "owners"}:
        errors.append("run must be a mapping of id, started_at, log_floor, log_anchor, owners")
    else:
        if not isinstance(run.get("id"), str) or not RUN_RE.match(run["id"]):
            errors.append("run.id is not a run id")
        _ts_field(run.get("started_at"), "run.started_at", errors)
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
                _ts_field(owner.get("since"), "run.owners[%d].since" % n, errors)
    steps = doc.get("steps")
    if not isinstance(steps, list) or not (2 <= len(steps) <= 24):
        errors.append("steps must hold 2..24 entries")
        steps = []
    seen_ids, seen_stages, pr_at = set(), {}, []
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
        names = []
        for key in ("stages", "rework", "verdict_stages"):
            if key in step:
                names += _names(step[key], where + "." + key, STAGE_RE, errors)
        for name in names:
            if name in seen_stages:
                errors.append("stage %s is claimed by more than one step" % name)
            seen_stages[name] = n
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
            _ts_field(step["done_at"], where + ".done_at", errors)
            if is_stage_step:
                errors.append(where + ".done_at is only for stage-less steps")
        if "confirmed_at" in step and step["confirmed_at"] is not None:
            _ts_field(step["confirmed_at"], where + ".confirmed_at", errors)
            if not is_stage_step or "done_markers" in step:
                errors.append(where + ".confirmed_at is only for stage steps without done_markers")
            index = step.get("confirmed_index")
            if not _is_index(index) or index < floor:
                errors.append(where + ".confirmed_index must be an integer >= run.log_floor with confirmed_at")
            # (R3, round 5 B1) the confirmation names its exact row: the anchor fingerprint of the
            # entry at confirmed_index when it was confirmed. A replaced row no longer matches.
            fp = step.get("confirmed_fingerprint")
            if not isinstance(fp, str) or not ANCHOR_RE.match(fp):
                errors.append(where + ".confirmed_fingerprint must be sha256:<64 hex> with confirmed_at")
        elif step.get("confirmed_index") is not None or step.get("confirmed_fingerprint") is not None:
            errors.append(where + ".confirmed_index/confirmed_fingerprint without confirmed_at")
        if step.get("skipped_at") is not None:
            _ts_field(step["skipped_at"], where + ".skipped_at", errors)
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
            task_ids = set()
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
                _ts_field(task.get("done_at"), tw + ".done_at", errors, nullable=True)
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
            _ts_field(att.get("row_timestamp"), aw + ".row_timestamp", errors)
            _ts_field(att.get("captured_at"), aw + ".captured_at", errors)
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
        pairs = set()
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
            _ts_field(pr.get("recorded_at"), pw + ".recorded_at", errors)
            if (repo, number) in pairs:
                errors.append("PR %s#%s is recorded twice" % (repo, number))
            pairs.add((repo, number))
    return errors


def validate_selection(doc, session) -> list:
    if not isinstance(doc, dict):
        return ["the selection is not a mapping"]
    errors = []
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
    if not valid_slug(doc.get("slug")):
        errors.append("slug is not valid")
    if not isinstance(doc.get("run_id"), str) or not RUN_RE.match(doc["run_id"]):
        errors.append("run_id is not a run id")
    _ts_field(doc.get("selected_at"), "selected_at", errors)
    return errors


# ── paths and bounded reads ────────────────────────────────────────────────────


def base_dir(root) -> Path:
    return Path(root) / ".dev" / "initiatives"


def record_path(root, slug) -> Path:
    if not valid_slug(slug):
        raise Invalid("slug %r is not valid" % (slug,))
    return base_dir(root) / (slug + ".yml")


def selection_path(root, session) -> Path:
    if not valid_session(session):
        raise Invalid("session %r is not a session name" % (session,))
    return base_dir(root) / ("selection.%s.yml" % session)


def lock_path(root, slug) -> Path:
    return base_dir(root) / ".lock" / (slug + ".lock")


def contained(root, path) -> bool:
    anchor = os.path.realpath(base_dir(root))
    real = os.path.realpath(path)
    return real.startswith(anchor + os.sep)


def safe_load(root, path):
    """(document, None) or (None, reason). `absent` is its own reason so callers can tell
    "nothing there" from "something wrong there"."""
    import yaml
    path = Path(path)
    if not contained(root, path):
        return None, "outside .dev/initiatives"
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, "absent"
    except OSError as exc:
        return None, "unreadable: %s" % exc
    if stat.S_ISLNK(st.st_mode):
        return None, "a symlink; refusing to read"
    if not stat.S_ISREG(st.st_mode):
        return None, "not a regular file; refusing to read"
    if st.st_size > MAX_BYTES:
        return None, "%d bytes exceeds the %d byte cap" % (st.st_size, MAX_BYTES)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            blob = handle.read(MAX_BYTES + 1)
    except OSError as exc:
        return None, "unreadable: %s" % exc
    if len(blob) > MAX_BYTES:
        return None, "exceeds the %d byte cap" % MAX_BYTES
    try:
        return yaml.safe_load(blob.decode("utf-8")), None
    except Exception as exc:                         # noqa: BLE001 - any parse failure is invalid
        return None, "YAML parse failed: %s" % str(exc)[:160]


def load_record(root, slug):
    """(record, None) | (None, reason)."""
    doc, reason = safe_load(root, record_path(root, slug))
    if reason:
        return None, reason
    errors = validate_record(doc, slug)
    return (None, "invalid record: " + "; ".join(errors[:4])) if errors else (doc, None)


def load_selection(root, session):
    doc, reason = safe_load(root, selection_path(root, session))
    if reason:
        return None, reason
    errors = validate_selection(doc, session)
    return (None, "invalid selection: " + "; ".join(errors[:4])) if errors else (doc, None)


def classify(root, path) -> str:
    """Corpus helper: `valid` or `invalid: <reason>` for one record or selection file."""
    path = Path(path)
    name = path.name
    doc, reason = safe_load(root, path)
    if reason:
        return "invalid: " + reason
    if name.startswith("selection."):
        errors = validate_selection(doc, name[len("selection."):-len(".yml")])
    else:
        errors = validate_record(doc, name[:-len(".yml")])
    return "invalid: " + "; ".join(errors[:4]) if errors else "valid"


# ── the two shared predicates (S1) ─────────────────────────────────────────────


def pr_step_done(prs) -> bool:
    """True iff some recorded PR is merged and none is open. The ONLY "PR end state reached" test."""
    states = [p.get("state") for p in (prs or []) if isinstance(p, dict)]
    return "merged" in states and "open" not in states


def plan_current(record, session, incarnation) -> bool:
    """S1 (R3): the record is valid, active, its PR step is not done and (session, incarnation)
    owns its run. The plan check (S15) requirements 2-5; the boundary is requirement 6."""
    return (isinstance(record, dict) and not validate_record(record, record.get("id"))
            and record["status"] == "active" and not pr_step_done(record.get("prs"))
            and (str(session), str(incarnation)) in _owner_pairs(record))


def shown_pr(prs):
    """S1 (R3): the one PR every PR-facing output is derived from — the first non-empty state
    class in the order open, merged, closed; within it the greatest (recorded_at, position)."""
    listed = [(n, p) for n, p in enumerate(prs or []) if isinstance(p, dict)]
    for state in ("open", "merged", "closed"):
        group_ = [(str(p.get("recorded_at") or ""), n, p) for n, p in listed if p.get("state") == state]
        if group_:
            return max(group_, key=lambda item: (item[0], item[1]))[2]
    return None


def selection_live(root, session, incarnation):
    """(live, reason, selection). Live iff the selection is valid, belongs to this incarnation, its
    record exists and is valid with the same run, the record is active, and its PR step is not done."""
    sel, reason = load_selection(root, session)
    if sel is None:
        return False, "selection " + reason, None
    if sel["incarnation"] != str(incarnation):
        return False, "selection belongs to an earlier session incarnation", sel
    record, reason = load_record(root, sel["slug"])
    if record is None:
        return False, "selected record %s: %s" % (sel["slug"], reason), sel
    if record["run"]["id"] != sel["run_id"]:
        return False, "selected record %s has a newer run" % sel["slug"], sel
    if record["status"] != "active":
        return False, "selected record %s is closed" % sel["slug"], sel
    if pr_step_done(record.get("prs")):
        return False, "selected record %s has its PR merged" % sel["slug"], sel
    return True, "live", sel


# ── lock and atomic writes (S2) ────────────────────────────────────────────────


@contextlib.contextmanager
def locked(root, slug, wait=LOCK_WAIT_S):
    path = lock_path(root, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    raise
                if time.monotonic() >= deadline:
                    raise LockBusy("initiative lock for %s is busy" % slug)
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def _dump(doc) -> str:
    import yaml
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=1000)


def _capped_text(doc) -> str:
    """S1/S2 (F6): a document over the 64 KiB read cap is refused BEFORE the last valid file is
    replaced, so the writer never publishes what neither side could read back."""
    text = _dump(doc)
    size = len(text.encode("utf-8"))
    if size > MAX_BYTES:
        raise Invalid("the result would be %d bytes, over the %d byte cap; nothing written" % (size, MAX_BYTES))
    return text


def atomic_write(path, doc) -> None:
    path = Path(path)
    text = _capped_text(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".%s.tmp.%d" % (path.name, os.getpid()))
    tmp.write_text(text)
    os.replace(tmp, path)


def atomic_create(path, doc) -> bool:
    """Write `path` only if it does not exist (temp file + link, which fails on EEXIST)."""
    path = Path(path)
    text = _capped_text(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".%s.new.%d" % (path.name, os.getpid()))
    tmp.write_text(text)
    try:
        os.link(tmp, path)
        return True
    except FileExistsError:
        return False
    finally:
        tmp.unlink()


def write_record(root, slug, doc) -> None:
    doc["updated_at"] = now_ts()
    errors = validate_record(doc, slug)
    if errors:
        raise Invalid("; ".join(errors[:4]))
    atomic_write(record_path(root, slug), doc)


def write_selection(root, session, incarnation, slug, run_id) -> None:
    doc = {"schema": SELECTION_SCHEMA, "session": session, "incarnation": str(incarnation),
           "slug": slug, "run_id": run_id, "selected_at": now_ts()}
    errors = validate_selection(doc, session)
    if errors:
        raise Invalid("; ".join(errors[:4]))
    atomic_write(selection_path(root, session), doc)


def new_run(ts, session, incarnation, entries, floor=None):
    """A fresh run. `floor` defaults to the log's current entry count (start, start --new-run);
    scaffold passes the index of the row it just appended (S1, S4)."""
    floor = len(entries) if floor is None else floor
    return {"id": "r-%s-%s" % (ts.replace("-", "").replace(":", ""), os.urandom(2).hex()),
            "started_at": ts, "log_floor": floor,
            "log_anchor": fingerprint(entries[floor - 1]) if floor > 0 else None,
            "owners": [{"session": session, "incarnation": str(incarnation), "since": ts}]}


def active_records(root):
    base = base_dir(root)
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out = []
    for name in names:
        if not name.endswith(".yml") or name.startswith("selection.") or name.startswith("."):
            continue
        slug = name[:-4]
        record, _ = load_record(root, slug) if valid_slug(slug) else (None, None)
        if record is not None and record["status"] == "active":
            out.append(slug)
    return out


def sibling_parent(root, slug):
    """An active record P such that `slug` starts with `P-` (the follow-up hint), else None."""
    for parent in sorted(active_records(root), key=len, reverse=True):
        if parent != slug and slug.startswith(parent + "-"):
            return parent
    return None


# ── log reading for the writer (owners and open rows only; no derivation) ──────


def _capped_read(path, cap):
    """(bytes, None) | (None, reason) | (None, "absent"): a regular, non-symlink file read with a cap."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, "absent"
    except OSError as exc:
        return None, "unreadable: %s" % exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None, "not a regular file"
    if st.st_size > cap:
        return None, "%d bytes exceeds the %d byte cap" % (st.st_size, cap)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            blob = handle.read(cap + 1)
    except OSError as exc:
        return None, "unreadable: %s" % exc
    if len(blob) > cap:
        return None, "exceeds the %d byte cap" % cap
    return blob, None


def log_path(root, slug) -> Path:
    return Path(root) / ".dev" / "proposals" / slug / "forge-log.yml"


def read_log(root, slug):
    """(entries, None) | (None, reason). Absent log = valid empty evidence. The SAME strict rule set
    as the backend's read_progress_log (round 5 B3): a regular, non-symlink file contained in the
    project's .dev/proposals/, at most LOG_CAP (4 MiB) bytes, strict UTF-8, a mapping whose
    `entries` is a list of rows (validate_log_entries). The writer uses it only for positions,
    owners, exact rows and open rows; completion is derived by the shared S6 rules (step_held)."""
    import yaml
    if not valid_slug(slug):
        return None, "slug log: invalid slug"
    path = log_path(root, slug)
    anchor = os.path.realpath(Path(root) / ".dev" / "proposals")
    if not os.path.realpath(path).startswith(anchor + os.sep):
        return None, "slug log is outside .dev/proposals"
    blob, reason = _capped_read(path, LOG_CAP)
    if reason == "absent":
        return [], None
    if reason:
        return None, "slug log " + reason
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError:
        return None, "slug log is not valid UTF-8"
    try:
        doc = yaml.safe_load(text)
    except Exception as exc:                           # noqa: BLE001
        return None, "slug log does not parse (%s)" % str(exc)[:120]
    entries = log_entries(doc, slug)
    if entries is None:
        return None, "slug log entries is not a list"
    bad = validate_log_entries(entries)
    if bad:
        return None, "slug log " + bad
    return entries, None


def log_entries(doc, slug):
    """S6 (F5) shape rule, shared with the backend: `entries` must be a list. The one exception is
    the bridge's own header-only log for THIS slug (`pipeline: <slug>` + an empty `entries:`,
    ensure_pipeline_log), which is the canonical empty log. A missing `entries` key, a header for
    another slug, or any other value, is not a log."""
    if not isinstance(doc, dict) or "entries" not in doc:
        return None
    if isinstance(doc["entries"], list):
        return doc["entries"]
    if doc["entries"] is None and set(doc) == {"pipeline", "entries"} and doc["pipeline"] == slug:
        return []
    return None


def validate_log_entries(entries):
    """None, or the first reason the entries are not usable evidence (shared with the backend):
    every entry a mapping with a quoted YYYY-MM-DDTHH:MM:SSZ timestamp and a non-empty string stage."""
    for n, entry in enumerate(entries):
        if not isinstance(entry, dict):
            return "entry %d is not a mapping" % n
        ts = entry.get("timestamp")
        if not isinstance(ts, str) or not TS_RE.match(ts):
            return "entry %d has no valid YYYY-MM-DDTHH:MM:SSZ timestamp" % n
        try:
            parse_ts(ts)
        except Invalid:
            return "entry %d has no valid YYYY-MM-DDTHH:MM:SSZ timestamp" % n
        if not isinstance(entry.get("stage"), str) or not entry["stage"]:
            return "entry %d has no string stage" % n
    return None


def log_rows(root, slug):
    """Mapping rows of the slug's log, or [] when absent/unreadable (writer-side only)."""
    entries, _ = read_log(root, slug)
    return [r for r in entries or [] if isinstance(r, dict)]


def fingerprint(entry) -> str:
    """S1 (R3) log anchor: sha256 over the canonical JSON of the entry's anchor fields; every
    present value is compared as its string form, a missing one as null."""
    entry = entry if isinstance(entry, dict) else {}
    fields = {k: (None if entry.get(k) is None else str(entry.get(k))) for k in ANCHOR_FIELDS}
    blob = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def boundary_holds(record, entries) -> bool:
    """S1 (R3): the log still has the run's floor and the entry below it fingerprints to the anchor."""
    floor = record["run"]["log_floor"]
    if entries is None or len(entries) < floor:
        return False
    return floor == 0 or fingerprint(entries[floor - 1]) == record["run"]["log_anchor"]


def _owner_pairs(record):
    return {(o["session"], o["incarnation"]) for o in record["run"]["owners"]}


def _row_pair(row):
    return (str(row.get("session") or ""), str(row.get("incarnation") or ""))


def run_rows(record, entries):
    """[(log index, row)] of the run (S6 definition): index >= log_floor while the boundary holds,
    an owner pair, not superseded. Timestamps never decide membership. [] when the boundary is lost."""
    if not boundary_holds(record, entries):
        return []
    pairs = _owner_pairs(record)
    return [(n, r) for n, r in enumerate(entries) if n >= record["run"]["log_floor"] and isinstance(r, dict)
            and _row_pair(r) in pairs and not str(r.get("response") or "").startswith("FORGE_SUPERSEDED")]


def closed_attempts(record, entries, step):
    """[(log index, row)] of the step's closed run attempts, oldest first."""
    claimed = set(group(step))
    return [(n, r) for n, r in run_rows(record, entries)
            if r.get("stage") in claimed and r.get("response") is not None]


def _message(response):
    match = MESSAGE_RE.match(response or "")
    return match.group(1).strip() if match else ""


def classify_response(response):
    """cc-progress-bar-settles D4: "done", "note" or "other"; None for an open row. Identical to the
    backend's classify_response. (Not `classify`: that name is the corpus file helper above.)"""
    if response is None:
        return None
    text = response if isinstance(response, str) else str(response)
    if DONE_RE.match(text):
        return "done"
    if NOTE_RE.match(text):
        return "note"
    return "other"


def is_note(step, response):
    """D5: an allowlisted commit-progress line is a bookkeeping note only on the coding/fix step."""
    return step.get("id") in NOTE_STEPS and classify_response(response) == "note"


def done_message(response):
    """D4: the marker message of a done response (= the backend's done_message)."""
    text = "" if response is None else (response if isinstance(response, str) else str(response))
    if classify_response(text) != "done":
        return ""
    if text.startswith("FORGE_DONE"):
        return _message(text)
    if text.startswith("DONE"):
        match = RECOVERED_RE.match(text)
        return match.group(1).strip() if match else ""
    return ""


def _response_text(row):
    response = row.get("response")
    return None if response is None else (response if isinstance(response, str) else str(response))


def _terminal(step, closed):
    """D5 over [(log index, row)] closed attempts, oldest first: (the terminal attempt or None, the
    attempts that are not an eligible note)."""
    explicit = [(n, r) for n, r in closed if not is_note(step, r.get("response"))]
    return ((explicit or closed)[-1] if closed else None), explicit


def terminal_attempt(record, entries, step):
    """(log index, row) of the step's terminal attempt under D5, or None when it has no closed attempt."""
    return _terminal(step, closed_attempts(record, entries, step))[0]


def _marker(message, markers):
    return any(re.match(r"^%s(?![A-Za-z0-9_-])" % re.escape(m), message) for m in markers)


def captured_for(record, entries, n, stage):
    """Captured verdicts bound to this EXACT attempt row (round 5 B1): (run_id, log_index, stage)
    AND the row's anchor fingerprint now. A row replaced after its capture no longer matches."""
    fp = fingerprint(entries[n])
    return [a for a in record.get("attempts") or []
            if (a.get("run_id"), a.get("log_index"), a.get("stage")) == (record["run"]["id"], n, stage)
            and a.get("row_fingerprint") == fp]


def step_held(record, entries, step):
    """(held, terminal log index or None): the S6 (R3) completion rule for ONE step, identical to the
    backend's _evaluate (web/backend/src/forge_web/initiative.py) — the terminal attempt is the newest
    closed run row of the step's group that is not an allowlisted coding/fix note (D5); done is the
    shared classifier (D4); a confirmation counts when it names a closed row of the group by index AND
    fingerprint and no newer closed non-note row exists (D7); markers, rework (a later step attempted,
    or the PR merged) and captured verdicts as there. `step skip` refuses exactly what the bar would
    show as done (round 5 B2)."""
    names = group(step)
    if step.get("skipped_at") or step.get("kind") == "pr" or not names:
        return bool(step.get("done_at")) and not names and not step.get("skipped_at"), None
    rows = run_rows(record, entries)
    steps = record["steps"]
    at = next(i for i, s in enumerate(steps) if s["id"] == step["id"])
    later = any(r.get("stage") in group(s) for s in steps[at + 1:] for _, r in rows)
    settled_by_merge = pr_step_done(record.get("prs"))
    closed = [(n, r) for n, r in rows if r.get("stage") in names and r.get("response") is not None]
    if not closed:
        return False, None
    (n, row), explicit = _terminal(step, closed)
    response = _response_text(row)
    done = classify_response(response) == "done"
    stage = row.get("stage")
    c = step.get("confirmed_index")
    confirmed_ok = step.get("confirmed_at") is not None and _is_index(c) \
        and any(m == c and fingerprint(entries[m]) == step.get("confirmed_fingerprint") for m, _ in closed) \
        and not any(m > c for m, _ in explicit)
    if step.get("verdict_source"):
        captured = captured_for(record, entries, n, stage)
        if captured:
            held = done and captured[-1].get("verdict") in (step.get("verdict_pass") or [])
        else:
            held = done and confirmed_ok
    elif step.get("done_markers"):
        held = stage in (step.get("stages") or []) and done and _marker(done_message(response), step["done_markers"])
    elif stage in {"coding-author", "qa-fix-author", "fix-code-author"}:
        held = False
    elif step.get("rework") and step["id"] not in {"coding", "fix"}:
        held = (done and (later or settled_by_merge)) or confirmed_ok
    else:
        held = (stage in (step.get("stages") or []) and done) or confirmed_ok
    return held, n


# ── commands ───────────────────────────────────────────────────────────────────


class Out:
    def __init__(self):
        self.lines, self.err = [], []

    def info(self, text):
        self.lines.append(text)

    def warn(self, text):
        self.err.append(text)


def _parse_pairs(values, flag, out, with_stage=False):
    parsed = []
    for raw in values or []:
        if "=" not in raw:
            raise Invalid("%s %r must be id=title%s" % (flag, raw, ":stage" if with_stage else ""))
        sid, rest = raw.split("=", 1)
        stage = None
        if with_stage:
            if ":" not in rest:
                raise Invalid("%s %r must be id=title:stage" % (flag, raw))
            rest, stage = rest.rsplit(":", 1)
        if not ID_RE.match(sid) or not (1 <= len(rest) <= 120) or (with_stage and not STAGE_RE.match(stage)):
            raise Invalid("%s %r has an invalid id, title or stage" % (flag, raw))
        parsed.append((sid, rest, stage))
    return parsed


def _selection_after_start(a, out, slug, run_id):
    live, _reason, sel = selection_live(a.root, a.session, a.incarnation)
    current = sel["slug"] if sel else None
    if a.select or not live:
        write_selection(a.root, a.session, a.incarnation, slug, run_id)
        out.info("SELECTED %s (session %s)" % (slug, a.session))
    else:
        out.info("INFO: selection stays on %s (pass --select, or initiative resume --slug %s, to switch)"
                 % (current, slug))


def cmd_start(a, out) -> int:
    if not valid_slug(a.slug):
        raise Invalid("--slug %r is not valid" % (a.slug,))
    if a.slug == "adhoc":
        raise Invalid("the shared slug 'adhoc' cannot carry an initiative; give the work its own slug")
    if a.kind not in TEMPLATES and a.kind != "adhoc":
        raise Invalid("--kind must be build, fix or adhoc")
    if not a.title or len(a.title) > 120:
        raise Invalid("--title is required (1..120 characters)")
    if not valid_session(a.session) or not str(a.incarnation).isdigit():
        raise Invalid("initiative start needs a live session identity (session and incarnation)")
    tasks = _parse_pairs(a.task, "--task", out)
    extra = _parse_pairs(a.step, "--step", out, with_stage=True)
    if a.kind == "adhoc":
        if not (a.end_result or "").strip():
            raise Invalid("--kind adhoc requires --end-result")
        if not tasks and not extra:
            raise Invalid("--kind adhoc requires at least one --task or --step")
    if (a.reproduce or a.tier) and a.kind != "fix":
        raise Invalid("--reproduce and --tier apply to --kind fix only")
    if a.tier not in (None, "quick"):
        raise Invalid("--tier may only be quick")
    ts = now_ts()
    if a.kind == "adhoc":
        steps = []
    else:
        steps = template_steps(a.kind)[:-1]
        for step in steps:
            if a.kind == "fix" and step["id"] == "reproduce" and not a.reproduce:
                step.update(skipped_at=ts, skip_reason="not requested")
            if a.tier == "quick" and step["id"] in QUICK_SKIPS:
                step.update(skipped_at=ts, skip_reason="quick tier")
    for sid, title, _ in tasks:
        steps.append({"id": sid, "title": title})
    for sid, title, stage in extra:
        steps.append({"id": sid, "title": title, "stages": [stage]})
    steps.append({"id": "pr", "title": "Pull request", "kind": "pr"})
    record = {"schema": SCHEMA, "id": a.slug, "title": a.title, "kind": a.kind,
              "end_result": a.end_result or "", "status": "active", "closed_reason": None,
              "created_at": ts, "updated_at": ts, "run": None,
              "steps": steps, "attempts": [], "prs": []}
    parent = sibling_parent(a.root, a.slug)
    with locked(a.root, a.slug):
        # S3 (R3): the run's floor is the slug log's entry count NOW, under the record lock; a row
        # appended concurrently lands below it (not evidence) or at/after it (evidence), by position.
        entries, why = read_log(a.root, a.slug)
        if entries is None:
            raise Invalid("cannot set the run boundary: %s" % why)
        record["run"] = new_run(ts, a.session, a.incarnation, entries)
        errors = validate_record(record, a.slug)
        if errors:
            raise Invalid("; ".join(errors[:4]))
        path = record_path(a.root, a.slug)
        if a.new_run:
            old, reason = load_record(a.root, a.slug)
            if old is None:
                raise Invalid("--new-run needs an existing valid record (%s)" % reason)
            _capped_text(record)                     # refuse before the archive moves anything
            archive = base_dir(a.root) / "archive" / ("%s.%s.yml" % (a.slug, old["run"]["id"]))
            archive.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, archive)
            atomic_write(path, record)
            out.info("ARCHIVED %s" % archive)
        elif not atomic_create(path, record):
            raise Invalid("a record for %s already exists. Resume it:\n  ~/bin/forge-bridge initiative resume "
                          "--slug %s\nor start a fresh run on the same slug:\n  ~/bin/forge-bridge initiative "
                          "start --new-run --slug %s --kind %s --title \"...\"" % (a.slug, a.slug, a.slug, a.kind))
    out.info("INITIATIVE STARTED slug=%s kind=%s run=%s steps=%d log_floor=%d"
             % (a.slug, a.kind, record["run"]["id"], len(steps), record["run"]["log_floor"]))
    if parent:
        out.warn("WARN: follow-up on %s? add a step to %s: ~/bin/forge-bridge initiative step add --slug %s "
                 "--id %s --title \"...\"" % (parent, parent, parent, a.slug[len(parent) + 1:][:40] or "follow-up"))
    sel, _ = load_selection(a.root, a.session)
    if a.new_run and sel is not None and sel["slug"] == a.slug and sel["incarnation"] == str(a.incarnation):
        write_selection(a.root, a.session, a.incarnation, a.slug, record["run"]["id"])
        out.info("SELECTED %s (new run)" % a.slug)
    else:
        _selection_after_start(a, out, a.slug, record["run"]["id"])
    return 0


def _mutate(a, fn):
    with locked(a.root, a.slug):
        record, reason = load_record(a.root, a.slug)
        if record is None:
            raise Invalid("no valid record for %s (%s)" % (a.slug, reason))
        result = fn(record)
        write_record(a.root, a.slug, record)
        return record, result


def cmd_resume(a, out) -> int:
    if not valid_session(a.session) or not str(a.incarnation).isdigit():
        raise Invalid("initiative resume needs a live session identity")

    def apply(record):
        if record["status"] == "closed":
            if not a.reopen:
                raise Invalid("%s is closed (%s); pass --reopen to resume it" % (a.slug, record["closed_reason"]))
            record["status"], record["closed_reason"] = "active", None
        owners = record["run"]["owners"]
        if (a.session, str(a.incarnation)) not in _owner_pairs(record):
            if len(owners) >= 16:
                owners.pop(0)
            owners.append({"session": a.session, "incarnation": str(a.incarnation), "since": now_ts()})
    record, _ = _mutate(a, apply)
    write_selection(a.root, a.session, a.incarnation, a.slug, record["run"]["id"])
    out.info("RESUMED %s run=%s; SELECTED for session %s" % (a.slug, record["run"]["id"], a.session))
    return 0


def _step(record, sid):
    for index, step in enumerate(record["steps"]):
        if step["id"] == sid:
            return index, step
    raise Invalid("no step %s in %s" % (sid, record["id"]))


def cmd_step(a, out) -> int:
    def apply(record):
        if a.action == "add":
            if not a.id or not ID_RE.match(a.id) or not a.title:
                raise Invalid("step add needs --id and --title")
            step = {"id": a.id, "title": a.title}
            if a.stages:
                step["stages"] = [s for s in a.stages.split(",") if s]
            if a.rework:
                step["rework"] = [s for s in a.rework.split(",") if s]
            at = len(record["steps"]) - 1
            if a.before:
                at, _ = _step(record, a.before)
            record["steps"].insert(at, step)
            return "ADDED step %s to %s" % (a.id, a.slug)
        index, step = _step(record, a.id_)
        if step.get("kind") == "pr":
            raise Invalid("the PR step is completed only by a recorded merge (initiative pr)")
        if a.action == "done":
            if step.get("skipped_at"):
                raise Invalid("step %s is skipped; unskip it first" % step["id"])
            if "done_markers" in step:
                raise Invalid("step %s is done only by a %s attempt; it cannot be confirmed by hand"
                              % (step["id"], "/".join(step["done_markers"])))
            if group(step):
                # S3 (R3): confirmation binds to the step's current terminal attempt by log index.
                entries, why = read_log(a.root, a.slug)
                if entries is None or not boundary_holds(record, entries):
                    raise Invalid("step %s cannot be confirmed: %s" % (
                        step["id"], why or "run boundary lost — initiative start --new-run --slug %s" % a.slug))
                closed = closed_attempts(record, entries, step)
                if not closed:
                    raise Invalid("step %s has no closed attempt in this run to confirm" % step["id"])
                step["confirmed_at"], step["confirmed_index"] = now_ts(), closed[-1][0]
                step["confirmed_fingerprint"] = fingerprint(entries[closed[-1][0]])
                return "CONFIRMED step %s at %s (log index %d)" % (step["id"], step["confirmed_at"],
                                                                  step["confirmed_index"])
            if not step.get("done_at"):
                step["done_at"] = now_ts()
            return "DONE step %s at %s" % (step["id"], step["done_at"])
        if a.action == "skip":
            # A stage step's confirmation counts only while it names the terminal row (B2: step_held).
            if step.get("done_at") or (step.get("confirmed_at") and not group(step)):
                raise Invalid("step %s is already done" % step["id"])
            if group(step):
                # S3 (F4, round 5 B2): a step the S6 rules show DONE for its current terminal attempt
                # (plain FORGE_DONE, Verify CLEAR, a passing captured verdict, a bound confirmation, a
                # rework step whose later step started) cannot be skipped; an incomplete one can.
                entries, why = read_log(a.root, a.slug)
                if entries is None:
                    raise Invalid("step %s cannot be skipped: %s" % (step["id"], why))
                held, done_at = step_held(record, entries, step)
                if held:
                    raise Invalid("step %s is done (its attempt at log index %d); a completed step "
                                  "cannot be skipped" % (step["id"], done_at))
                # cc-progress-bar-settles D6: on a settled record (closed, or its PR step done) a step
                # that has any run row (open or closed) stays the named gap the bar shows (C4).
                if (record["status"] == "closed" or pr_step_done(record.get("prs"))) \
                        and any(r.get("stage") in group(step) for _, r in run_rows(record, entries)):
                    raise Invalid("step %s ran in this run; a settled run keeps it as a named gap "
                                  "(no completion recorded)" % step["id"])
            if not a.reason or len(a.reason) > 200:
                raise Invalid("step skip needs --reason (1..200 characters)")
            step["skipped_at"], step["skip_reason"] = now_ts(), a.reason
            return "SKIPPED step %s" % step["id"]
        if a.action == "unskip":
            step.pop("skipped_at", None)
            step.pop("skip_reason", None)
            return "UNSKIPPED step %s" % step["id"]
        if a.action == "remove":
            if group(step) or step.get("done_at"):
                raise Invalid("only a stage-less step that is not done can be removed")
            record["steps"].pop(index)
            return "REMOVED step %s" % step["id"]
        raise Invalid("unknown step action %s" % a.action)
    _, message = _mutate(a, apply)
    out.info(message)
    return 0


def _task_caller_ok(a, record, step):
    """S3 dedicated check: the host, or a worker pane with an OPEN row on this slug addressed to it,
    owned by the run, whose stage the step claims."""
    if a.caller == "host":
        return True
    claimed = set(group(step))
    entries, _ = read_log(a.root, a.slug)
    for _n, row in run_rows(record, entries):
        if row.get("response") is None and str(row.get("to") or "") == a.caller and row.get("stage") in claimed:
            return True
    return False


def cmd_task(a, out) -> int:
    """Never blocks a worker: every refusal is one WARN and exit 0."""
    try:
        with locked(a.root, a.slug):
            record, reason = load_record(a.root, a.slug)
            if record is None:
                out.warn("WARN: initiative task %s: no valid record for %s (%s); not recorded" % (a.action, a.slug, reason))
                return 0
            try:
                _, step = _step(record, a.step_id)
            except Invalid:
                out.warn("WARN: initiative task %s: %s has no step %s; not recorded" % (a.action, a.slug, a.step_id))
                return 0
            if step.get("kind") == "pr":
                out.warn("WARN: the PR step has no tasks; not recorded")
                return 0
            if not _task_caller_ok(a, record, step):
                out.warn("WARN: initiative task %s: caller %s has no open row on %s for step %s; not recorded"
                         % (a.action, a.caller, a.slug, a.step_id))
                return 0
            if a.action == "set":
                try:
                    pairs = _parse_pairs(a.task, "--task", out)
                except Invalid as exc:
                    out.warn("WARN: %s; not recorded" % exc)
                    return 0
                if not pairs or len(pairs) > 24 or len({p[0] for p in pairs}) != len(pairs):
                    out.warn("WARN: task set needs 1..24 distinct --task id=title; not recorded")
                    return 0
                old = step.get("tasks") or []
                if [(t["id"], t["title"]) for t in old] == [(p[0], p[1]) for p in pairs]:
                    out.info("UNCHANGED: %s/%s already declares these %d task(s)" % (a.slug, a.step_id, len(old)))
                    return 0
                ticked = {t["id"]: t.get("done_at") for t in old if t.get("done_at")}
                if ticked and not a.replace:
                    out.warn("WARN: %s/%s has ticked tasks (%s); a different set is refused without --replace"
                             % (a.slug, a.step_id, ",".join(sorted(ticked))))
                    return 0
                step["tasks"] = [{"id": sid, "title": title, "done_at": ticked.get(sid)} for sid, title, _ in pairs]
                if a.noun:
                    step["task_noun"] = a.noun
                step["tasks_declared_by"] = a.caller if a.caller != "host" else "orchestrator"
                message = "DECLARED %d task(s) on %s/%s" % (len(pairs), a.slug, a.step_id)
            else:
                task = next((t for t in step.get("tasks") or [] if t["id"] == a.task_id), None)
                if task is None:
                    out.warn("WARN: %s/%s has no task %s; not recorded" % (a.slug, a.step_id, a.task_id))
                    return 0
                if not task.get("done_at"):
                    task["done_at"] = now_ts()
                message = "TICKED %s/%s/%s at %s" % (a.slug, a.step_id, a.task_id, task["done_at"])
            try:
                write_record(a.root, a.slug, record)
            except Invalid as exc:
                out.warn("WARN: %s; not recorded" % exc)
                return 0
            out.info(message)
            return 0
    except LockBusy:
        out.warn("WARN: initiative lock for %s is busy; task %s not recorded (safe to continue)" % (a.slug, a.action))
        return 0


def parse_pr(url, repo, number):
    if url:
        match = PR_URL_RE.match(url)
        if not match:
            raise Invalid("--url must be https://github.com/<owner>/<name>/pull/<number>")
        parsed = (match.group(1), int(match.group(2)))
        if (repo and repo != parsed[0]) or (number and int(number) != parsed[1]):
            raise Invalid("--url names %s#%d, which disagrees with --repo/--number" % parsed)
        return parsed
    if not repo or not REPO_RE.match(repo) or not str(number or "").isdigit() or int(number) <= 0:
        raise Invalid("give --url, or --repo owner/name with --number N")
    return repo, int(number)


def cmd_pr(a, out) -> int:
    repo, number = parse_pr(a.url, a.repo, a.number)
    if a.state not in ("open", "merged", "closed"):
        raise Invalid("--state must be open, merged or closed")
    if a.run_id:
        # S3 (R3) pr-refresh result: re-read under the write lock; write only when the run the
        # refresh snapshotted is still the record's run and the pair is still recorded.
        with locked(a.root, a.slug):
            record, reason = load_record(a.root, a.slug)
            entry = None
            if record is not None and record["run"]["id"] == a.run_id:
                entry = next((p for p in record.get("prs") or [] if (p["repo"], p["number"]) == (repo, number)), None)
            if entry is None:
                out.warn("WARN: run changed during refresh; result discarded (%s#%d)" % (repo, number))
                return 0
            entry.update(state=a.state, recorded_at=now_ts())
            write_record(a.root, a.slug, record)
        out.info("RECORDED PR %s#%d state=%s on %s" % (repo, number, a.state, a.slug))
        return 0

    def apply(record):
        prs = record.setdefault("prs", [])
        entry = next((p for p in prs if (p["repo"], p["number"]) == (repo, number)), None)
        if entry is None:
            entry = {"repo": repo, "number": number}
            prs.append(entry)
        entry.update(url="https://github.com/%s/pull/%d" % (repo, number), state=a.state, recorded_at=now_ts())
        return entry
    _mutate(a, apply)
    out.info("RECORDED PR %s#%d state=%s on %s" % (repo, number, a.state, a.slug))
    return 0


def cmd_pr_list(a, out) -> int:
    record, reason = load_record(a.root, a.slug)
    if record is None:
        raise Invalid("no valid record for %s (%s)" % (a.slug, reason))
    out.info("run\t%s" % record["run"]["id"])
    for pr in record.get("prs") or []:
        out.info("%s\t%d" % (pr["repo"], pr["number"]))
    return 0


def cmd_close(a, out) -> int:
    if not a.reason or len(a.reason) > 200:
        raise Invalid("close needs --reason (1..200 characters)")

    def apply(record):
        record["status"], record["closed_reason"] = "closed", a.reason
    _mutate(a, apply)
    out.info("CLOSED %s: %s" % (a.slug, a.reason))
    return 0


def cmd_show(a, out) -> int:
    record, reason = load_record(a.root, a.slug)
    if record is None:
        raise Invalid("no valid record for %s (%s)" % (a.slug, reason))
    out.info("initiative %s — %s (%s, %s)" % (record["id"], record["title"], record["kind"], record["status"]))
    if record.get("end_result"):
        out.info("end result: %s" % record["end_result"])
    out.info("run %s started %s at log index %d; owners: %s" % (record["run"]["id"], record["run"]["started_at"],
             record["run"]["log_floor"],
             ", ".join("%s/%s" % (o["session"], o["incarnation"]) for o in record["run"]["owners"])))
    entries, why = read_log(a.root, a.slug)
    usable = entries is not None and boundary_holds(record, entries)
    if not usable and any(group(s) for s in record["steps"]):
        # cc-progress-bar-settles Step 5b: ONE line says why no standing is derived. Only the reason's
        # head is printed (never a path, an exception text or log content: the repository is public).
        out.info("standing: not derived (%s)" % (re.split(r": | \(", why, maxsplit=1)[0] if why else "run boundary lost"))
    for step in record["steps"]:
        facts = []
        if group(step):
            facts.append("stages " + ",".join(group(step)))
        for key in ("done_at", "confirmed_at", "confirmed_index", "skipped_at"):
            if step.get(key) is not None:
                facts.append("%s %s" % (key, step[key]))
        if step.get("skip_reason"):
            facts.append("reason: " + step["skip_reason"])
        tasks = step.get("tasks") or []
        if tasks:
            facts.append("tasks " + ", ".join("%s%s" % (t["id"], "✓" if t.get("done_at") else "") for t in tasks))
        out.info("  - %s (%s)%s" % (step["id"], step["title"], ": " + "; ".join(facts) if facts else ""))
        if group(step) and usable:
            out.info("    standing: " + standing(record, entries, step))
    for pr in record.get("prs") or []:
        out.info("  PR %s#%d %s (recorded %s)" % (pr["repo"], pr["number"], pr["state"], pr["recorded_at"]))
    out.info("the Command Center bar uses the same rules (standing above)")
    return 0


def _first_word(response):
    """The response's first token or word (at most 24 characters), never more of its text (Step 5b)."""
    match = re.match(r"[A-Za-z0-9_]+", str(response or "").lstrip())
    return match.group(0)[:24] if match else "?"


def standing(record, entries, step):
    """cc-progress-bar-settles Step 5b: one stage step's derived standing, from step_held and
    terminal_attempt (the bar's rules). On a settled record a step that ran and is not held is the
    named gap; one never reached (D1) is shown skipped."""
    if step.get("skipped_at"):
        return "skipped"
    settled = record["status"] == "closed" or pr_step_done(record.get("prs"))
    held, n = step_held(record, entries, step)
    if held:
        return "held (log index %d)" % n
    rows = run_rows(record, entries)
    mine = [m for m, r in rows if r.get("stage") in group(step)]
    term = terminal_attempt(record, entries, step)
    gap = " — named gap" if settled else ""
    if term is not None:
        return "NOT HELD (terminal log index %d, %s)%s" % (term[0], _first_word(term[1].get("response")), gap)
    if mine:
        return "NOT HELD (open attempt at log index %d)%s" % (mine[-1], gap)
    if not settled:
        return "no attempt"
    at = next(i for i, s in enumerate(record["steps"]) if s["id"] == step["id"])
    later = any(r.get("stage") in group(s) for s in record["steps"][at + 1:] for _, r in rows)
    ticked = any(t.get("done_at") for t in step.get("tasks") or [])
    return "no attempt — named gap" if later or ticked else "no attempt — shown skipped"


def cmd_check(a, out) -> int:
    record, reason = load_record(a.root, a.slug)
    if record is None:
        out.info("INVALID record %s: %s" % (a.slug, reason))
        return 1
    out.info("record %s: valid" % a.slug)
    rc = 0
    if valid_session(a.session):
        sel, why = load_selection(a.root, a.session)
        if sel is None:
            out.info("selection for %s: %s" % (a.session, why))
            if why != "absent":
                rc = 1
        else:
            live, why, _ = selection_live(a.root, a.session, a.incarnation)
            out.info("selection for %s: %s (%s)" % (a.session, sel["slug"], why))
    entries, why = read_log(a.root, a.slug)
    if entries is None:
        out.info("INVALID log for %s: %s" % (a.slug, why))
        return 1
    if not boundary_holds(record, entries):
        out.info("run boundary lost — initiative start --new-run --slug %s" % a.slug)
        return 1
    claimed = {s for step in record["steps"] for s in group(step)}
    unclaimed = [(n, r) for n, r in run_rows(record, entries) if r.get("stage") not in claimed]
    for n, row in unclaimed:
        out.info("UNCLAIMED run row %d %s stage=%s" % (n, row.get("timestamp"), row.get("stage")))
    if not unclaimed:
        out.info("every run row is claimed by a step")
    return rc


def row_fingerprint(ts, stage, frm, to, session, incarnation, delivery_id) -> str:
    """The anchor fingerprint of the row cmd_log just appended, from the values it wrote (an empty
    field is written as a YAML null). Round 5 B1: scaffold finds its row by THIS, not by search."""
    row = {"timestamp": ts, "stage": stage, "from": frm or None, "to": to or None, "session": session or None,
           "incarnation": incarnation or None, "delivery_id": delivery_id or None}
    return fingerprint(row)


def scaffold(root, slug, stage, session, incarnation, ts, out, frm="", to="", delivery_id="") -> None:
    """S4, best-effort. Raises nothing the caller must handle except LockBusy/OSError/Invalid,
    which the CLI turns into one WARN."""
    if stage == "coding-fix":
        return
    kind, index = template_for_stage(stage)
    if kind is None or not valid_slug(slug) or slug == "adhoc":
        return
    if not valid_session(session) or not str(incarnation).isdigit():
        out.warn("WARN: initiative scaffold for %s skipped: no session incarnation on this row" % slug)
        return
    with locked(root, slug):
        path = record_path(root, slug)
        doc, reason = safe_load(root, path)
        if reason == "absent":
            # S4 (R3): the run starts AT the row just appended: its log index is the floor.
            entries, why = read_log(root, slug)
            if entries is None:
                out.warn("WARN: initiative scaffold for %s skipped: %s" % (slug, why))
                return
            # Round 5 B1: the exact row by its fingerprint (every anchor field cmd_log wrote), never
            # "the latest stage/timestamp/owner match". Two identical rows are ambiguous: no record.
            want = row_fingerprint(ts, stage, frm, to, session, str(incarnation), delivery_id)
            found = [n for n, e in enumerate(entries) if fingerprint(e) == want]
            if len(found) != 1:
                out.warn("WARN: initiative scaffold for %s skipped: its row is %s in the slug log"
                         % (slug, "not" if not found else "ambiguous (%d identical rows)" % len(found)))
                return
            row_at = found[0]
            steps = template_steps(kind)
            for earlier in steps[:index]:
                earlier.update(skipped_at=ts, skip_reason="started at %s" % stage)
            now = now_ts()
            record = {"schema": SCHEMA, "id": slug, "title": slug, "kind": kind, "end_result": "",
                      "status": "active", "closed_reason": None, "created_at": now, "updated_at": now,
                      "run": new_run(ts, session, incarnation, entries, floor=row_at), "steps": steps,
                      "attempts": [], "prs": []}
            if not atomic_create(path, record):
                return
            live, _why, sel = selection_live(root, session, incarnation)
            if not live:
                write_selection(root, session, incarnation, slug, record["run"]["id"])
                out.warn("INITIATIVE: %s planned from the %s template and selected" % (slug, kind))
            else:
                out.warn("WARN: %s planned; selection stays on %s (initiative resume --slug %s to switch)"
                         % (slug, sel["slug"], slug))
            return
        if reason:
            out.warn("WARN: initiative record for %s unreadable (%s); scaffold skipped" % (slug, reason))
            return
        errors = validate_record(doc, slug)
        if errors:
            out.warn("WARN: initiative record for %s invalid (%s); scaffold skipped" % (slug, errors[0]))
            return
        if doc["status"] != "active" or (session, str(incarnation)) not in _owner_pairs(doc):
            return
        changed = False
        claiming = next((s for s in doc["steps"] if stage in group(s)), None)
        if claiming is None and doc["kind"] == kind:
            template = template_steps(kind)[index]
            ids = [s["id"] for s in doc["steps"]]
            if template["id"] not in ids:
                order = [s["id"] for s in TEMPLATES[kind]]
                at = len(doc["steps"]) - 1
                for n, step in enumerate(doc["steps"]):
                    if step["id"] in order and order.index(step["id"]) > index:
                        at = n
                        break
                doc["steps"].insert(at, template)
                changed = True
        elif claiming is not None and claiming.get("skipped_at"):
            claiming.pop("skipped_at", None)
            claiming.pop("skip_reason", None)
            changed = True
        if changed:
            write_record(root, slug, doc)


def plan_check(root, slug, stage, session="", incarnation="", tree=TREE):
    """(ok, requirement number or 0, message lines). S15 (R3): registered, operational-exempt and
    template stages always pass; an ad hoc stage passes only on a CURRENT, APPLICABLE plan for the
    row's own (session, incarnation). Every failure prints one reason and a command that
    cmd_initiative accepts as printed (placeholders aside)."""
    # A template stage is planned by definition (S4 scaffolds its record at row birth); impl-revise
    # is the one template stage config/orchestrator-assets.json does not register.
    if stage in registered_stages(tree) or stage in EXEMPT or template_for_stage(stage)[0] is not None:
        return True, 0, []
    bridge = "~/bin/forge-bridge initiative"
    start = ('%s start --slug %%s --kind adhoc --title "..." --end-result "..." --step "<id>=<title>:%s"'
             % (bridge, stage))
    lines = []
    parent = sibling_parent(root, slug) if valid_slug(slug) else None
    if parent:
        lines.append("  Follow-up on %s? Record it as a step of %s instead:" % (parent, parent))
        lines.append("    %s step add --slug %s --id %s --title \"...\" --stages %s"
                     % (bridge, parent, (slug[len(parent) + 1:] or "follow-up")[:40], stage))

    def fail(number, reason, *commands):
        lines.append("  [requirement %d] %s" % (number, reason))
        lines.extend("    " + c for c in commands)
        return False, number, lines

    # 1. the shared legacy slug never holds a plan (cmd_start refuses it).
    if slug == "adhoc" or not valid_slug(slug):
        return fail(1, "slug '%s' is shared and cannot hold a plan; plan the work under a descriptive slug, "
                       "then re-run the same log/dispatch with --slug <descriptive-slug>:" % slug,
                    start % "<descriptive-slug>")
    # 2. a valid record.
    doc, reason = safe_load(root, record_path(root, slug))
    if reason == "absent":
        return fail(2, "%s has no plan. Write one first:" % slug, start % slug)
    errors = validate_record(doc, slug) if not reason else [reason]
    if errors:
        return fail(2, "the plan for %s is invalid (%s). See which field:" % (slug, errors[0]),
                    "%s check --slug %s" % (bridge, slug))
    record = doc
    # Round 5 B4: every fresh-run command carries a step claiming THIS stage (build and fix records
    # too), so the retried row has its claiming step and passes requirement 7.
    new_run_cmd = ('%s start --new-run --slug %s --kind %s --title "..."' % (bridge, slug, record["kind"])
                   + (' --end-result "..."' if record["kind"] == "adhoc" else "")
                   + ' --step "<id>=<title>:%s"' % stage)
    # 3. active.
    if record["status"] != "active":
        return fail(3, "the plan for %s is closed (%s). Reopen it, or start a new run for new work:"
                       % (slug, record["closed_reason"]),
                    "%s resume --slug %s --reopen" % (bridge, slug), new_run_cmd)
    # 4. PR step not done.
    if pr_step_done(record.get("prs")):
        return fail(4, "the plan for %s is finished (its PR is merged). New work is a new run:" % slug, new_run_cmd)
    # 5. this row's owner pair owns the run.
    if (str(session), str(incarnation)) not in _owner_pairs(record):
        return fail(5, "the plan for %s is owned by another session or an earlier incarnation of this one. "
                       "Take it over:" % slug, "%s resume --slug %s" % (bridge, slug))
    # 6. the run boundary holds. An UNREADABLE log (malformed, capped, not a regular file) is not a
    #    lost boundary: --new-run cannot set a boundary from it either (round 5 B4). Restore the log
    #    first; a READABLE rewritten log is the lost-anchor case and takes --new-run.
    entries, why = read_log(root, slug)
    if entries is None:
        return fail(6, "the slug log for %s is unusable evidence: %s (%s). Restore valid log evidence first "
                       "(repair it, or restore it from git or a backup; a new run cannot start from an unreadable "
                       "log), then check it and retry the same log/dispatch:" % (slug, why, log_path(root, slug)),
                    "%s check --slug %s" % (bridge, slug))
    if not boundary_holds(record, entries):
        return fail(6, "the run boundary of %s is lost (the slug log was rewritten). Start a new run:" % slug,
                    new_run_cmd)
    # 7. a non-skipped step claims the stage (a done one is a re-run, D6).
    claiming = next((st for st in record["steps"] if stage in group(st)), None)
    if claiming is None:
        return fail(7, "%s has a plan, but no step claims stage '%s'. Add one:" % (slug, stage),
                    '%s step add --slug %s --id <id> --title "..." --stages %s' % (bridge, slug, stage))
    if claiming.get("skipped_at"):
        return fail(7, "step %s of %s claims '%s' but is skipped. Unskip it:" % (claiming["id"], slug, stage),
                    "%s step unskip --slug %s --step %s" % (bridge, slug, claiming["id"]))
    return True, 0, []


def _manifest_verdict(root, slug, row_ts):
    """(verdict, sha, note) from the fix manifest, read with the 64 KiB cap (S17)."""
    import yaml
    manifest = Path(root) / ".dev" / "qa" / slug / "fix-manifest.yaml"
    blob, reason = _capped_read(manifest, MANIFEST_CAP)
    if reason == "absent":
        return None, None, "manifest absent"
    if reason:
        raise Invalid("fix manifest " + reason)
    try:
        mtime = os.lstat(manifest).st_mtime
    except OSError as exc:
        raise Invalid("fix manifest unreadable: %s" % exc)
    if mtime < parse_ts(row_ts).timestamp():
        return None, None, "manifest predates attempt"
    try:
        doc = yaml.safe_load(blob.decode("utf-8", "replace"))
    except Exception as exc:                           # noqa: BLE001
        raise Invalid("fix manifest does not parse (%s)" % str(exc)[:80])
    value = doc.get("verdict") if isinstance(doc, dict) else None
    return (value if isinstance(value, str) else None), hashlib.sha256(blob).hexdigest(), None


def identify(root, slug, stage, row_ts, session, incarnation, delivery_id="", row_index=None):
    """(log index, fingerprint) of the row a close path JUST closed (round 5 B1), read at close. With
    `row_index` (log-response knows the index it patched) that entry must carry the timestamp, stage,
    owner pair and delivery id; without it (the callback knows the exact pending timestamp and
    delivery) exactly one closed row may match. Anything else raises Invalid: no identity, no capture."""
    entries, why = read_log(root, slug)
    if entries is None:
        raise Invalid(why)

    def matches(n):
        e = entries[n]
        return e.get("timestamp") == row_ts and e.get("stage") == stage and e.get("response") is not None \
            and (not session or _row_pair(e) == (session, str(incarnation))) \
            and (not delivery_id or str(e.get("delivery_id") or "") == delivery_id)
    if row_index is not None:
        if not (0 <= row_index < len(entries)) or not matches(row_index):
            raise Invalid("log index %s is not the closed %s row at %s" % (row_index, stage, row_ts))
        found = [row_index]
    else:
        found = [n for n in range(len(entries)) if matches(n)]
        if len(found) != 1:
            raise Invalid("%s closed %s rows match %s; the closed row is not identified"
                          % (len(found) or "no", stage, row_ts))
    return found[0], fingerprint(entries[found[0]])


def capture(root, slug, row_ts, stage, out, row_index=None, row_fp="", delivery_id="") -> int:
    """S17 (R3, round 5 B1/B5) verdict capture for ONE just-closed fix-qa / fix-qa-retry row, named
    exactly by the close path: its log index and the fingerprint read at close (plus its delivery id
    when it has one). Everything is re-read UNDER the writer lock and revalidated there: the record's
    run, the boundary, that the entry at the index still has that fingerprint, is a run row of an
    owner, and closed FORGE_DONE. Idempotent per (run_id, log_index, stage). Returns 0 (captured, a
    no-op, or nothing to capture on this record); raises Invalid when a capture was due but could not
    be made — the CLI turns that into one WARN and exit 4, so the bridge reports it."""
    record, reason = load_record(root, slug)
    if record is None or not any(stage in (s.get("verdict_stages") or []) for s in record["steps"]):
        return 0                                       # no fix plan on this slug: nothing to capture
    if row_index is None or not ANCHOR_RE.match(row_fp or ""):
        raise Invalid("the closed row was not identified at close")
    with locked(root, slug):
        record, reason = load_record(root, slug)
        if record is None:
            raise Invalid("record unreadable under the lock (%s)" % reason)
        entries, why = read_log(root, slug)
        if entries is None:
            raise Invalid(why)
        if not boundary_holds(record, entries):
            raise Invalid("run boundary lost")
        if not (0 <= row_index < len(entries)) or fingerprint(entries[row_index]) != row_fp:
            raise Invalid("the row at log index %d is no longer the row closed at %s" % (row_index, row_ts))
        row = dict(run_rows(record, entries)).get(row_index)
        if row is None or row.get("timestamp") != row_ts or row.get("stage") != stage \
                or (delivery_id and str(row.get("delivery_id") or "") != delivery_id):
            raise Invalid("log index %d is not a %s run row of this run" % (row_index, stage))
        if classify_response(_response_text(row)) != "done":
            raise Invalid("log index %d did not close with a done result" % row_index)
        run_id = record["run"]["id"]
        attempts = record.setdefault("attempts", [])
        if any((a.get("run_id"), a.get("log_index"), a.get("stage")) == (run_id, row_index, stage) for a in attempts):
            return 0                                   # one capture per closed attempt row
        verdict, sha, note = _manifest_verdict(root, slug, row_ts)
        entry = {"run_id": run_id, "log_index": row_index, "row_fingerprint": row_fp, "stage": stage,
                 "row_timestamp": row_ts, "verdict": verdict, "manifest_sha256": sha, "captured_at": now_ts()}
        if note:
            entry["note"] = note
        attempts.append(entry)
        del attempts[:-50]
        write_record(root, slug, record)
    out.warn("INITIATIVE: captured %s verdict %s for %s attempt %s (log index %d)"
             % (slug, verdict, stage, row_ts, row_index))
    return 0


def nudge(root, slug, out) -> None:
    record, _ = load_record(root, slug)
    if record is None or record["kind"] != "adhoc" or record["status"] != "active":
        return
    step = next((s for s in record["steps"] if s.get("kind") != "pr" and not s.get("skipped_at")
                 and not s.get("done_at") and not s.get("confirmed_at")), None)
    if step is None:
        out.warn("INITIATIVE: every step of %s is recorded done; finish with initiative pr or initiative close" % slug)
        return
    out.warn("INITIATIVE: next step of %s is %s (%s); when verified: ~/bin/forge-bridge initiative step done "
             "--slug %s --step %s" % (slug, step["id"], step["title"], slug, step["id"]))


def response_check(root, slug, stage, row_index, row_fp, out) -> None:
    """cc-progress-bar-settles Step 5a: ONE stderr line when the exact row log-response just closed
    (log index + fingerprint from identify) belongs to a non-skipped step of an ACTIVE record and its
    response is not a done result, so the bar will not credit it. Read-only; silent otherwise."""
    record, _ = load_record(root, slug)
    if record is None or record["status"] != "active":
        return
    step = next((s for s in record["steps"] if stage in group(s) and not s.get("skipped_at")), None)
    if step is None:
        return
    entries, _ = read_log(root, slug)
    if entries is None or row_index is None or not (0 <= row_index < len(entries)) \
            or fingerprint(entries[row_index]) != row_fp:
        return
    row = dict(run_rows(record, entries)).get(row_index)
    if row is None or row.get("stage") != stage or row.get("response") is None:
        return
    response = _response_text(row)
    if classify_response(response) == "done":
        return
    line = ("INITIATIVE: %s/%s was closed without a done result; the bar will not credit it. Close recovered work "
            "as \"FORGE_DONE: %s — <result> (recovered: <why>)\"." % (slug, stage, stage))
    if step.get("done_markers"):
        line += " %s needs FORGE_DONE: %s — %s." % (step["title"], stage, step["done_markers"][0])
    elif step.get("verdict_source"):
        line += " %s needs a passing %s verdict." % (step["title"], stage)
    else:
        line += (" Or, if it completed: ~/bin/forge-bridge initiative step done --slug %s --step %s."
                 % (slug, step["id"]))
    if "FORGE_DONE" in response:
        line += " (FORGE_DONE must come first)"
    out.warn(line)


# ── CLI ────────────────────────────────────────────────────────────────────────


def build_parser():
    p = argparse.ArgumentParser(prog="forge-bridge initiative")
    p.add_argument("--root", required=True)
    p.add_argument("--session", default="")
    p.add_argument("--incarnation", default="")
    p.add_argument("--caller", default="host")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("start")
    s.add_argument("--slug", required=True)
    s.add_argument("--kind", required=True)
    s.add_argument("--title", default="")
    s.add_argument("--end-result", dest="end_result", default="")
    s.add_argument("--task", action="append", default=[])
    s.add_argument("--step", action="append", default=[])
    s.add_argument("--reproduce", action="store_true")
    s.add_argument("--tier", help="quick: pre-skip investigate, plan, plan-review and fix-qa "
                                  "(a logged row of a skipped step un-skips it)")
    s.add_argument("--select", action="store_true")
    s.add_argument("--new-run", dest="new_run", action="store_true")
    r = sub.add_parser("resume")
    r.add_argument("--slug", required=True)
    r.add_argument("--reopen", action="store_true")
    st = sub.add_parser("step")
    st.add_argument("action", choices=["add", "done", "skip", "unskip", "remove"])
    st.add_argument("--slug", required=True)
    st.add_argument("--id")
    st.add_argument("--step", dest="id_")
    st.add_argument("--title")
    st.add_argument("--stages")
    st.add_argument("--rework")
    st.add_argument("--before")
    st.add_argument("--reason")
    t = sub.add_parser("task")
    t.add_argument("action", choices=["set", "done"])
    t.add_argument("--slug", required=True)
    t.add_argument("--step", dest="step_id", required=True)
    t.add_argument("--task", action="append", default=[])
    t.add_argument("--noun")
    t.add_argument("--replace", action="store_true")
    pr = sub.add_parser("pr")
    pr.add_argument("--slug", required=True)
    pr.add_argument("--url")
    pr.add_argument("--repo")
    pr.add_argument("--number")
    pr.add_argument("--state", required=True)
    pr.add_argument("--run-id", dest="run_id", default="")
    pl = sub.add_parser("pr-list")
    pl.add_argument("--slug", required=True)
    c = sub.add_parser("close")
    c.add_argument("--slug", required=True)
    c.add_argument("--reason")
    for name in ("show", "check", "nudge"):
        x = sub.add_parser(name)
        x.add_argument("--slug", required=True)
    sc = sub.add_parser("scaffold")
    sc.add_argument("--slug", required=True)
    sc.add_argument("--stage", required=True)
    sc.add_argument("--ts", required=True)
    sc.add_argument("--from", dest="frm", default="")
    sc.add_argument("--to", default="")
    sc.add_argument("--delivery-id", dest="delivery_id", default="")
    pc = sub.add_parser("plan-check")
    pc.add_argument("--slug", required=True)
    pc.add_argument("--stage", required=True)
    cap = sub.add_parser("capture")
    cap.add_argument("--slug", required=True)
    cap.add_argument("--stage", required=True)
    cap.add_argument("--row-ts", dest="row_ts", required=True)
    cap.add_argument("--row-index", dest="row_index", type=int)
    cap.add_argument("--row-fp", dest="row_fp", default="")
    cap.add_argument("--delivery-id", dest="delivery_id", default="")
    ident = sub.add_parser("identify")
    ident.add_argument("--slug", required=True)
    ident.add_argument("--stage", required=True)
    ident.add_argument("--row-ts", dest="row_ts", required=True)
    ident.add_argument("--row-index", dest="row_index", type=int)
    ident.add_argument("--delivery-id", dest="delivery_id", default="")
    cl = sub.add_parser("classify")
    cl.add_argument("paths", nargs="+")
    rck = sub.add_parser("response-check")
    rck.add_argument("--slug", required=True)
    rck.add_argument("--stage", required=True)
    rck.add_argument("--row-index", dest="row_index", type=int, required=True)
    rck.add_argument("--row-fp", dest="row_fp", required=True)
    return p


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    out = Out()
    rc = 0
    try:
        if a.command == "task":
            a.task_id = a.task[0] if a.action == "done" and a.task else None
            rc = cmd_task(a, out)
        elif a.command == "scaffold":
            try:
                scaffold(a.root, a.slug, a.stage, a.session, a.incarnation, a.ts, out,
                         frm=a.frm, to=a.to, delivery_id=a.delivery_id)
            except (LockBusy, OSError, Invalid) as exc:
                out.warn("WARN: initiative scaffold for %s not written (%s); the next row on this slug retries"
                         % (a.slug, exc))
        elif a.command == "plan-check":
            ok, number, lines = plan_check(a.root, a.slug, a.stage, a.session, a.incarnation)
            if not ok:
                out.info("REQUIREMENT %d" % number)
            for line in lines:
                out.info(line)
            rc = 0 if ok else 3
        elif a.command == "identify":
            try:
                n, fp = identify(a.root, a.slug, a.stage, a.row_ts, a.session, a.incarnation,
                                 a.delivery_id, a.row_index)
                out.info("%d\t%s" % (n, fp))
            except (OSError, Invalid) as exc:
                out.warn("WARN: initiative identify for %s: %s" % (a.slug, exc))
                rc = 4
        elif a.command in ("capture", "nudge"):
            try:
                if a.command == "capture":
                    capture(a.root, a.slug, a.row_ts, a.stage, out, a.row_index, a.row_fp, a.delivery_id)
                else:
                    nudge(a.root, a.slug, out)
            except (LockBusy, OSError, Invalid) as exc:
                # A capture that was due but could not be made (lock busy, unreadable or capped log or
                # manifest, row replaced or unidentified) exits 4 so the bridge hook reports it (S17,
                # round 5 B5); the nudge stays advisory. The bridge prints the one WARN.
                if a.command == "capture":
                    out.info("NOT CAPTURED: %s" % exc)
                    rc = 4
                else:
                    out.warn("WARN: initiative nudge for %s skipped (%s)" % (a.slug, exc))
        elif a.command == "classify":
            for path in a.paths:
                out.info("%s\t%s" % (path, classify(a.root, path)))
        elif a.command == "response-check":
            try:
                response_check(a.root, a.slug, a.stage, a.row_index, a.row_fp, out)
            except Exception:                          # noqa: BLE001 - advisory: always exit 0, never write
                pass
        else:
            rc = {"start": cmd_start, "resume": cmd_resume, "step": cmd_step, "pr": cmd_pr,
                  "pr-list": cmd_pr_list, "close": cmd_close, "show": cmd_show, "check": cmd_check}[a.command](a, out)
    except LockBusy as exc:
        out.warn("ERROR: %s (bounded %.1f s wait); retry" % (exc, LOCK_WAIT_S))
        rc = 75
    except Invalid as exc:
        out.warn("REFUSED: %s" % exc)
        rc = 2
    for line in out.lines:
        print(line)
    for line in out.err:
        print(line, file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
