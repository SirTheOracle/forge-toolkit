"""cc-initiative-progress-bar S5-S7: corpus agreement, the derivation rules, selection and C6.

Records are built with the WRITER's own templates (lib/forge_initiative.py), so every case here is a
shape the bridge can actually produce. The real logs are reduced copies kept under
tests/fixtures/initiative/real/ (the originals live in the git-ignored .dev/).
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from forge_web import initiative as ini
from forge_web.discovery import LiveSession

REPO = Path(__file__).resolve().parents[3]
CORPUS = REPO / "tests/fixtures/initiative"
_spec = importlib.util.spec_from_file_location("forge_initiative_writer", REPO / "lib/forge_initiative.py")
writer = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = writer
_spec.loader.exec_module(writer)

INC = "1795283534"
# (R3) Run membership is by log position, never by time: a hand-built record's run starts at log
# index `floor` (default 0). Timestamps here are display only.
T0 = "2030-01-01T02:00:00Z"


def ts(minute: int) -> str:
    return "2030-01-01T%02d:%02d:00Z" % (3 + minute // 60, minute % 60)


@pytest.fixture
def root(tmp_path) -> Path:
    real = Path(os.path.realpath(tmp_path)) / "project"
    (real / ".dev/initiatives").mkdir(parents=True)
    (real / ".dev/proposals").mkdir(parents=True)
    return real


def sess(root, name="forgetoolkit", created=INC):
    return LiveSession(name, str(root), "$5", str(created), True)


def record(slug, kind="build", *, started=T0, owners=((("forgetoolkit", INC)),), skip_before=None, floor=0,
           below=None, **over):
    steps = writer.template_steps(kind) if kind != "adhoc" else [
        {"id": "t1", "title": "Task one"}, {"id": "t2", "title": "Task two"}, {"id": "t3", "title": "Task three"},
        {"id": "pr", "title": "Pull request", "kind": "pr"}]
    if skip_before:
        for step in steps:
            if skip_before in writer.group(step):
                break
            step.update(skipped_at=started, skip_reason="started at %s" % skip_before)
    doc = {"schema": ini.SCHEMA, "id": slug, "title": "Fixture " + slug, "kind": kind,
           "end_result": "ship it" if kind == "adhoc" else "", "status": "active", "closed_reason": None,
           "created_at": started, "updated_at": started,
           "run": {"id": "r-20261212T020000Z-0001", "started_at": started, "log_floor": floor,
                   "log_anchor": writer.fingerprint(below) if floor else None,
                   "owners": [{"session": s, "incarnation": i, "since": started} for s, i in owners]},
           "steps": steps, "attempts": [], "prs": []}
    doc.update(over)
    assert ini.validate_record(doc, slug) == [], ini.validate_record(doc, slug)
    return doc


def row(stage, minute, response=None, *, session="forgetoolkit", inc=INC, to="claude-opus", parked=False):
    entry = {"timestamp": ts(minute), "stage": stage, "from": "claude", "to": to, "session": session,
             "incarnation": inc, "response": response}
    if parked:
        entry["parked_at"] = ts(minute + 1)
    return entry


def done(stage, minute, message="see report"):
    return row(stage, minute, "FORGE_DONE: %s — %s" % (stage, message))


RUN = "r-20261212T020000Z-0001"


def captured(stage, index, verdict, minute=50):
    """A bridge-captured verdict bound to (run, log index) (R3)."""
    return {"run_id": RUN, "log_index": index, "stage": stage, "row_timestamp": ts(index), "verdict": verdict,
            "manifest_sha256": None, "captured_at": ts(minute)}


def bind(rec, entries):
    """The writer stores the fingerprint of the EXACT row it captured or confirmed (round 5 B1); a
    hand-built fixture gets it the same way, from the row at its index when the fixture is projected.
    A fingerprint already present is kept, so a replaced row is exercised by giving it explicitly."""
    for att in rec.get("attempts") or []:
        if "row_fingerprint" not in att and 0 <= att["log_index"] < len(entries):
            att["row_fingerprint"] = ini.fingerprint(entries[att["log_index"]])
    for st in rec["steps"]:
        index = st.get("confirmed_index")
        if index is not None and "confirmed_fingerprint" not in st and 0 <= index < len(entries):
            st["confirmed_fingerprint"] = ini.fingerprint(entries[index])
    return rec


def project(rec, entries, *args, **kwargs):
    return ini.project(bind(rec, entries), entries, *args, **kwargs)


def step(progress, sid):
    return next(s for s in progress.steps if s.id == sid)


def filled(progress):
    """What the bar fills: whole done segments among the COUNTED (non-skipped) segments."""
    counted = [s for s in progress.steps if s.state != "skipped"]
    return sum(1 for s in counted if s.state == "done"), len(counted)


def real(slug):
    return yaml.safe_load((CORPUS / "real" / (slug + ".yml")).read_text())["entries"]


# ── S5 corpus: both suites classify every file identically ────────────────────


EXPECTED = json.loads((CORPUS / "expected.json").read_text())


@pytest.mark.parametrize("rel", sorted(k for k in EXPECTED["files"] if not k.startswith("logs/")))
def test_corpus_records_and_selections_classify_as_the_writer_does(root, rel):
    want = EXPECTED["files"][rel]
    name = Path(rel).name
    target = root / ".dev/initiatives" / name
    shutil.copy(CORPUS / rel, target)
    if name.startswith("selection."):
        result, doc = ini.read_selection(str(root), name[len("selection."):-4])
    else:
        result, doc = ini.read_initiative(str(root), name[:-4])
    assert (doc is not None) == want["valid"], (rel, result.state, result.detail)
    if not want["valid"]:
        assert want["reason"] in result.detail, (rel, result.detail)
    assert writer.classify(root, target).startswith("valid" if want["valid"] else "invalid")


@pytest.mark.parametrize("rel", sorted(k for k in EXPECTED["files"] if k.startswith("logs/")))
def test_corpus_logs_classify_strictly(root, rel):
    want = EXPECTED["files"][rel]
    target = root / ".dev/proposals/fixture/forge-log.yml"
    target.parent.mkdir(parents=True)
    shutil.copy(CORPUS / rel, target)
    result, entries = ini.read_progress_log(str(root), "fixture")
    assert (entries is not None) == want["valid"], (rel, result.detail)
    if not want["valid"]:
        assert want["reason"] in result.detail, (rel, result.detail)


def test_corpus_special_nodes_are_refused_by_both_sides(root, tmp_path):
    base = root / ".dev/initiatives"
    good = (CORPUS / "valid/adhoc-base.yml").read_text()
    (base / "oversize.yml").write_text(good.replace("adhoc-base", "oversize") + "#" * 65536 + "\n")
    os.mkfifo(base / "fifo.yml")
    (tmp_path / "elsewhere.yml").write_text(good.replace("adhoc-base", "linked"))
    (base / "linked.yml").symlink_to(tmp_path / "elsewhere.yml")
    (root / ".dev/outside.yml").write_text(good.replace("adhoc-base", "outside"))
    for slug in ("oversize", "fifo", "linked"):
        result, doc = ini.read_initiative(str(root), slug)
        assert doc is None and result.state in ("oversized", "malformed"), (slug, result.state, result.detail)
        assert writer.classify(root, base / (slug + ".yml")).startswith("invalid")
    assert ini._read_initiative_file(str(root), str(root / ".dev/outside.yml")).state == "malformed"
    assert writer.classify(root, root / ".dev/outside.yml") == "invalid: outside .dev/initiatives"


@pytest.mark.parametrize("case", EXPECTED["pr_step_done"], ids=lambda c: c["name"])
def test_pr_step_done_agrees_with_the_writer(case):
    assert ini.pr_step_done(case["prs"]) is case["done"]
    assert writer.pr_step_done(case["prs"]) is case["done"]


@pytest.mark.parametrize("case", EXPECTED["shown_pr"], ids=lambda c: c["name"])
def test_shown_pr_agrees_with_the_writer(case):
    for side in (ini, writer):
        got = side.shown_pr(case["prs"])
        assert (None if got is None else [got["repo"], got["number"]]) == case["shown"], side.__name__


@pytest.mark.parametrize("case", EXPECTED["plan_current"], ids=lambda c: c["name"])
def test_plan_current_agrees_with_the_writer(case):
    doc = yaml.safe_load((CORPUS / case["file"]).read_text())
    assert ini.plan_current(doc, case["session"], case["incarnation"]) is case["current"]
    assert writer.plan_current(doc, case["session"], case["incarnation"]) is case["current"]


def test_the_anchor_fingerprint_is_the_writers():
    entry = {"timestamp": "2030-01-01T00:00:00Z", "stage": "qa", "from": "claude", "to": "codex-a",
             "session": "s", "incarnation": 17, "delivery_id": None, "response": "FORGE_DONE: qa — x"}
    assert ini.fingerprint(entry) == writer.fingerprint(entry)
    assert ini.fingerprint(dict(entry, response=None)) == ini.fingerprint(entry)     # response excluded
    assert ini.fingerprint(dict(entry, incarnation="17")) == ini.fingerprint(entry)  # string form compared


# ── real logs ─────────────────────────────────────────────────────────────────


def test_real_headless_log_is_eight_of_nine_and_ready_for_pr(root):
    entries = real("headless-start-update-prompts")
    rec = record("headless-start-update-prompts", started=entries[0]["timestamp"])
    p = project(rec, entries, sess(root))
    assert (p.done, p.total, p.skipped, p.condition, p.text) == (8, 9, 0, "ready_for_pr", "Ready for PR")
    assert [s.state for s in p.steps] == ["done"] * 8 + ["current"]
    assert p.current_step == "pr" and filled(p) == (p.done, p.total)
    # impl-revise, the superseded coding rows and sync-main change nothing.
    plain = [e for e in entries if e["stage"] not in ("impl-revise", "sync-main")
             and not str(e["response"]).startswith("FORGE_SUPERSEDED")]
    q = project(rec, plain, sess(root))
    assert (q.done, q.total, q.condition) == (p.done, p.total, p.condition)


def test_real_inbox_log_scaffolded_at_qa_skips_and_from_first_row_is_unrecorded(root):
    entries = real("command-center-project-inbox")
    scaffolded = record("command-center-project-inbox", started=entries[0]["timestamp"], skip_before="qa")
    p = project(scaffolded, entries, sess(root))
    assert [s.state for s in p.steps[:6]] == ["skipped"] * 6
    assert {s.skip_reason for s in p.steps[:6]} == {"started at qa"}
    assert (p.done, p.total, p.skipped) == (0, 3, 6) and p.condition == "returned"
    earlier = record("command-center-project-inbox", started="2026-12-01T00:00:00Z")
    q = project(earlier, entries, sess(root))
    assert [s.state for s in q.steps[:6]] == ["unrecorded"] * 6
    assert (q.done, q.total, q.skipped) == (0, 9, 0) and q.current_step == "qa"
    assert filled(q) == (0, 9)


# ── denominator, fill and ARIA share one pair of numbers ─────────────────────


def test_quick_fix_counts_three_and_names_four_skipped(root):
    rec = record("qf", "fix", skip_before="fix-code")
    p = project(rec, [done("fix-code", 1)], sess(root))
    assert (p.done, p.total, p.skipped) == (1, 3, 4) and filled(p) == (1, 3)
    rec["attempts"] = [captured("fix-qa", 1, "PASS")]
    p = project(rec, [done("fix-code", 1), done("fix-qa", 2)], sess(root))
    assert (p.done, p.total) == (2, 3) and p.condition == "ready_for_pr"
    rec["prs"] = [{"repo": "o/r", "number": 4, "url": "https://github.com/o/r/pull/4", "state": "merged",
                   "recorded_at": ts(4)}]
    p = project(rec, [done("fix-code", 1), done("fix-qa", 2)], sess(root))
    assert (p.done, p.total) == (3, 3) and filled(p) == (3, 3) and p.text == "PR #4 merged"


def test_a_failed_attempt_followed_by_a_later_step_is_counted_never_skipped(root):
    rec = record("fl")
    p = project(rec, [row("review", 1, "FORGE_ERROR: review — crashed"), done("incorporate", 2)], sess(root))
    assert step(p, "review").state == "unrecorded" and p.skipped == 0 and p.total == 9
    assert filled(p) == (p.done, p.total)


def test_an_open_pr_makes_the_pr_step_current_without_changing_done(root):
    rec = record("op", "fix", skip_before="fix-code")
    rec["attempts"] = [captured("fix-qa", 1, "PASS")]
    logs = [done("fix-code", 1), done("fix-qa", 2)]
    before = project(rec, logs, sess(root))
    rec["prs"] = [{"repo": "o/r", "number": 9, "url": "https://github.com/o/r/pull/9", "state": "open",
                   "recorded_at": "2026-12-12T09:00:00Z"}]
    p = project(rec, logs, sess(root))
    assert step(p, "pr").state == "current" and (p.done, p.total) == (before.done, before.total)
    assert (p.condition, p.text) == ("pr_open", "PR #9 open · recorded 2026-12-12")


def test_ticked_tasks_never_move_done_total_or_fill(root):
    rec = record("tk")
    coding = next(s for s in rec["steps"] if s["id"] == "coding")
    coding["tasks"] = [{"id": "g%d" % n, "title": "Group %d" % n, "done_at": None} for n in (1, 2, 3)]
    logs = [done(s, n) for n, s in enumerate(("proposal", "review", "incorporate", "implementation", "impl-review"), 1)]
    logs.append(row("coding", 10, to="claude-sonnet"))
    none_ticked = project(copy.deepcopy(rec), logs, sess(root))
    coding["tasks"][0]["done_at"] = coding["tasks"][1]["done_at"] = ts(11)
    two_ticked = project(rec, logs, sess(root))
    assert (none_ticked.done, none_ticked.total) == (two_ticked.done, two_ticked.total) == (5, 9)
    assert filled(two_ticked) == filled(none_ticked)
    c = step(two_ticked, "coding")
    assert (c.state, c.units_done, c.units_total, c.task_noun) == ("current", 2, 3, "commit group")
    assert two_ticked.text == "Coding · 2 of 3 commit groups done"


def test_a_done_step_keeps_its_recorded_ticks_and_no_more(root):
    rec = record("td")
    coding = next(s for s in rec["steps"] if s["id"] == "coding")
    coding["tasks"] = [{"id": "g1", "title": "a", "done_at": ts(1)}, {"id": "g2", "title": "b", "done_at": ts(1)},
                       {"id": "g3", "title": "c", "done_at": None}]
    p = project(rec, [done("coding", 5)], sess(root))
    c = step(p, "coding")
    assert (c.state, c.units_done, c.units_total) == ("done", 2, 3)


# ── stage rules ───────────────────────────────────────────────────────────────


def test_qa_done_waits_for_a_later_stage(root):
    rec = record("qa1", skip_before="qa")
    p = project(rec, [done("qa", 1)], sess(root))
    assert step(p, "qa").state == "current" and p.condition == "returned" and p.text == "QA · awaiting decision"
    p = project(rec, [done("qa", 1), row("verify", 2)], sess(root))
    assert step(p, "qa").state == "done" and p.condition == "running" and p.current_step == "verify"


@pytest.mark.parametrize("message,ok", [
    ("CLEAR", True), ("CLEAR (logged by orchestrator)", True), ("ISSUES_REMAIN", False),
    ("CLEARLY NOT READY", False), ("looks fine", False)])
def test_verify_needs_a_token_bounded_clear(root, message, ok):
    rec = record("vf", skip_before="verify")
    p = project(rec, [done("verify", 1, message)], sess(root))
    assert (step(p, "verify").state == "done") is ok
    if not ok:
        assert p.condition == "issues" and p.attention and p.text == "Verify · issues remain"
    else:
        assert p.condition == "ready_for_pr"


def test_a_later_failed_verify_undoes_clear_and_confirmation_cannot_override(root):
    rec = record("vr", skip_before="verify")
    logs = [done("verify", 1, "CLEAR"), done("verify", 5, "ISSUES_REMAIN")]
    p = project(rec, logs, sess(root))
    assert step(p, "verify").state != "done" and p.condition != "ready_for_pr"
    verify = next(s for s in rec["steps"] if s["id"] == "verify")
    verify["confirmed_at"] = ts(9)
    assert any("confirmed_at" in e for e in ini.validate_record(rec, "vr"))    # a hand edit is an invalid record
    p = project(rec, logs, sess(root))                                       # and the rule ignores it anyway
    assert step(p, "verify").state != "done"


def test_an_open_verify_after_clear_is_done_and_rerunning_never_ready(root):
    rec = record("vo", skip_before="verify")
    p = project(rec, [done("verify", 1, "CLEAR"), row("verify", 4)], sess(root))
    assert step(p, "verify").state == "done" and p.condition == "rerunning"
    assert p.text == "Verify · re-running" and p.condition != "ready_for_pr"


def _fix(root, attempts=(), confirmed=None):
    """`attempts` are (stage, log index, verdict); `confirmed` is the log index confirmed."""
    rec = record("fq", "fix", skip_before="fix-code")
    rec["attempts"] = [captured(s, n, v) for s, n, v in attempts]
    if confirmed is not None:
        next(s for s in rec["steps"] if s["id"] == "fix-qa").update(confirmed_at=ts(40), confirmed_index=confirmed)
    return rec


def test_fix_qa_verdicts_are_bound_to_the_terminal_attempt(root):
    logs = [done("fix-code", 1), done("fix-qa", 2)]                     # log indexes 0, 1
    assert step(project(_fix(root, [("fix-qa", 1, "PASS")]), logs, sess(root)), "fix-qa").state == "done"
    both = project(_fix(root, [("fix-qa", 1, "BOTH")]), logs, sess(root))
    assert step(both, "fix-qa").state == "current" and both.condition == "issues"
    second = logs + [done("fix-qa", 6)]
    older = project(_fix(root, [("fix-qa", 1, "PASS")]), second, sess(root))
    assert step(older, "fix-qa").state == "current" and older.condition == "returned"
    retry = logs + [done("fix-qa-retry", 7)]
    assert step(project(_fix(root, [("fix-qa-retry", 2, "PASS")]), retry, sess(root)), "fix-qa").state == "done"
    running = project(_fix(root, [("fix-qa", 1, "PASS")]), logs + [row("fix-qa-retry", 8)], sess(root))
    assert step(running, "fix-qa").state == "done" and running.condition == "rerunning"
    # A retry still open before its callback: the older PASS on disk is not the retry's.
    assert running.done == 2 and step(running, "fix-qa").state == "done"


def test_fix_qa_confirmation_counts_only_without_a_capture(root):
    logs = [done("fix-code", 1), done("fix-qa", 2)]
    assert step(project(_fix(root, confirmed=1), logs, sess(root)), "fix-qa").state == "done"
    both = _fix(root, [("fix-qa", 1, "BOTH")], confirmed=1)
    assert step(project(both, logs, sess(root)), "fix-qa").state != "done"
    # (R3) a confirmation of an earlier attempt does not confirm the terminal one.
    assert step(project(_fix(root, confirmed=1), logs + [done("fix-qa", 9)], sess(root)), "fix-qa").state != "done"


def test_a_capture_or_confirmation_from_another_run_is_not_honoured(root):
    # (R3) captured verdicts bind to (run_id, log_index): a PASS left by an archived run is not this run's.
    logs = [done("fix-code", 1), done("fix-qa", 2)]
    rec = _fix(root, [("fix-qa", 1, "PASS")])
    rec["attempts"][0]["run_id"] = "r-20200101T000000Z-dead"
    assert step(project(rec, logs, sess(root)), "fix-qa").state != "done"


# ── run boundary by log position (R3, U2) ─────────────────────────────────────


def test_same_second_reuse_is_excluded_by_position_not_time(root):
    old = done("proposal", 0)
    old["timestamp"] = T0                                              # SAME second as the new run's start
    rec = record("ss", floor=1, below=old)                             # the new run starts after it
    p = project(rec, [old], sess(root))
    assert (p.done, p.total) == (0, 9)
    early = done("proposal", 0)
    early["timestamp"] = "2001-01-01T00:00:00Z"                        # an EARLIER timestamp, at the floor
    p = project(rec, [old, early], sess(root))
    assert step(p, "proposal").state == "done" and p.done == 1


def test_a_lost_boundary_shows_nothing_and_says_why(root):
    first = done("proposal", 0)
    rec = record("bl", floor=1, below=first)
    assert project(rec, [first], sess(root)) is not None
    assert project(rec, [], sess(root)) is None                   # log shorter than the floor
    assert project(rec, [dict(first, stage="review")], sess(root)) is None    # rewritten entry
    assert project(rec, [dict(first, response="FORGE_DONE: proposal — edited")], sess(root)) is not None
    writer.atomic_write(root / ".dev/initiatives/bl.yml", rec)
    writer.write_selection(root, "forgetoolkit", INC, "bl", rec["run"]["id"])
    _log(root, "bl", [dict(first, stage="review")])
    got = ini.collect(str(root), sess(root))
    assert got.progress is None and got.log.state == "stale"
    assert got.log.detail == "run boundary lost — initiative start --new-run --slug bl"


def test_terminal_attempt_and_open_newer_use_log_index_within_one_second(root):
    rec = record("ix", skip_before="verify")
    clear, issues = done("verify", 1, "CLEAR"), done("verify", 1, "ISSUES_REMAIN")   # same timestamp
    assert step(project(rec, [issues, clear], sess(root)), "verify").state == "done"
    assert step(project(rec, [clear, issues], sess(root)), "verify").state != "done"
    reopened = row("verify", 1)
    p = project(rec, [clear, reopened], sess(root))
    assert step(p, "verify").state == "done" and p.condition == "rerunning"


def test_a_missing_verdict_is_stated_on_the_record_row(root):
    rec = _fix(root)
    writer.atomic_write(root / ".dev/initiatives/fq.yml", rec)
    writer.write_selection(root, "forgetoolkit", INC, "fq", rec["run"]["id"])
    log = root / ".dev/proposals/fq/forge-log.yml"
    log.parent.mkdir(parents=True)
    log.write_text(yaml.safe_dump({"entries": [done("fix-code", 1), done("fix-qa", 2)]}))
    got = ini.collect(str(root), sess(root))
    assert got.progress is not None and "verdict not captured for the latest fix-qa attempt" in got.record.detail


# ── ad hoc and PR ─────────────────────────────────────────────────────────────


def test_local_adhoc_with_no_log_is_valid_and_counts_four(root):
    rec = record("ah", "adhoc")
    writer.atomic_write(root / ".dev/initiatives/ah.yml", rec)
    writer.write_selection(root, "forgetoolkit", INC, "ah", rec["run"]["id"])
    got = ini.collect(str(root), sess(root))
    assert got.progress.condition == "planned" and got.progress.text == "Planned · nothing started"
    rec["steps"][0]["done_at"] = ts(1)
    writer.atomic_write(root / ".dev/initiatives/ah.yml", rec)
    p = ini.collect(str(root), sess(root)).progress
    assert (p.done, p.total, p.condition, p.text) == (1, 4, "waiting", "Task two") and filled(p) == (1, 4)
    log = root / ".dev/proposals/ah/forge-log.yml"
    log.parent.mkdir(parents=True)
    log.write_text("entries:\n  - 1\n")
    got = ini.collect(str(root), sess(root))
    assert got.progress is None and "entry 0 is not a mapping" in got.log.detail


def _pr(number, state, minute, repo="o/r"):
    return {"repo": repo, "number": number, "url": "https://github.com/%s/pull/%d" % (repo, number),
            "state": state, "recorded_at": ts(minute)}


def test_pr_states_shown_pr_and_terminal_words(root):
    rec = record("pp", "adhoc")
    for s in rec["steps"][:-1]:
        s["done_at"] = ts(1)
    p = project(rec, [], sess(root))
    assert p.current_step == "pr" and p.condition == "ready_for_pr" and (p.done, p.total) == (3, 4)
    cases = [([_pr(1, "open", 2)], "pr_open", 3), ([_pr(1, "merged", 2)], "pr_merged", 4),
             ([_pr(1, "closed", 2)], "pr_closed", 3), ([_pr(1, "merged", 2), _pr(2, "open", 3)], "pr_open", 3)]
    for prs, condition, done_n in cases:
        rec["prs"] = prs
        p = project(rec, [], sess(root))
        assert (p.condition, p.done) == (condition, done_n), prs
    rec.update(status="closed", closed_reason="superseded")
    rec["prs"] = [_pr(2, "merged", 3)]
    assert project(rec, [], sess(root)).text == "PR #2 merged"
    rec["prs"] = [_pr(3, "closed", 3)]
    p = project(rec, [], sess(root))
    assert (p.condition, p.text, p.closed) == ("closed", "Closed: superseded · PR #3 closed", True)
    assert (p.done, p.total) == (3, 4)                                 # fill unchanged on close
    rec["prs"] = [_pr(4, "open", 4)]                                    # an open PR is never called closed
    assert project(rec, [], sess(root)).text == "Closed: superseded · PR #4 open · recorded 2030-01-01"
    rec["prs"] = []
    assert project(rec, [], sess(root)).text == "Closed: superseded · no PR"


@pytest.mark.parametrize("order", ["as-listed", "reversed"])
def test_one_shown_pr_tells_one_story_in_both_recording_orders(root, order):
    # (R3, U3) chip, words (number, state, date), condition, PR-step state and done/total all name
    # the one shown PR, whatever order the PRs were recorded in.
    rec = record("po", "adhoc")
    for s in rec["steps"][:-1]:
        s["done_at"] = ts(1)
    def check(prs, number, state, condition, text, pr_step, done_n, repo="o/r"):
        rec["prs"] = prs if order == "as-listed" else list(reversed(prs))
        p = project(rec, [], sess(root))
        assert (p.shown_pr.repo, p.shown_pr.number, p.shown_pr.state) == (repo, number, state)
        assert p.shown_pr.url == "https://github.com/%s/pull/%d" % (repo, number)
        assert (p.condition, p.text) == (condition, text)
        assert (step(p, "pr").state, p.done, p.total) == (pr_step, done_n, 4)
    # open #1 (older) + merged #2 (newer): the open one gates progress and is what is shown
    check([_pr(1, "open", 2), _pr(2, "merged", 30)], 1, "open", "pr_open",
          "PR #1 open · recorded 2030-01-01 · +1 other PR", "current", 3)
    check([_pr(1, "open", 2), _pr(2, "open", 30)], 2, "open", "pr_open",
          "PR #2 open · recorded 2030-01-01 · +1 other PR", "current", 3)
    check([_pr(2, "merged", 3), _pr(1, "closed", 30)], 2, "merged", "pr_merged", "PR #2 merged · +1 other PR", "done", 4)
    # every PR closed: rule 7 leaves the PR step not done; rule 8 then makes it the current step
    # (nothing else is left), exactly as with no PR ("Ready for PR").
    check([_pr(1, "closed", 2), _pr(2, "closed", 30)], 2, "closed", "pr_closed", "PR #2 closed · +1 other PR", "current", 3)
    check([_pr(5, "open", 2, "a/x"), _pr(5, "merged", 30, "b/y")], 5, "open", "pr_open",
          "PR a/x#5 open · recorded 2030-01-01 · +1 other PR", "current", 3, repo="a/x")
    assert ini.validate_record(rec, "po") == []                       # same number, two repos: distinct


def test_parked_words_carry_the_parked_rows_reason(root):
    rec = record("pk", "adhoc")
    rec["steps"][0]["stages"] = ["adhoc"]
    parked = dict(row("adhoc", 1, parked=True), parked_reason="waiting on the owner")
    p = project(rec, [parked], sess(root))
    assert (p.condition, p.text, p.attention) == ("parked", "Parked: waiting on the owner", True)
    parked.pop("parked_reason")
    assert project(rec, [parked], sess(root)).text == "Parked: no reason recorded"


# ── selection (B1) and C6 ─────────────────────────────────────────────────────


def _cli(root, *args, session="forgetoolkit", inc=INC):
    return writer.main(["--root", str(root), "--session", session, "--incarnation", str(inc), *args])


def _selected(root, session="forgetoolkit"):
    return yaml.safe_load((root / (".dev/initiatives/selection.%s.yml" % session)).read_text())["slug"]


def _log(root, slug, rows):
    path = root / ".dev/proposals" / slug / "forge-log.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"entries": rows}))


def test_selection_never_moves_implicitly_and_never_falls_back(root):
    assert _cli(root, "start", "--slug", "a", "--kind", "build", "--title", "A") == 0
    assert _selected(root) == "a"
    assert _cli(root, "start", "--slug", "b", "--kind", "adhoc", "--title", "B", "--end-result", "r",
                "--step", "s1=Side:adhoc") == 0
    _log(root, "b", [row("adhoc", 1)])
    assert _selected(root) == "a" and ini.collect(str(root), sess(root)).progress.slug == "a"
    _log(root, "c", [row("proposal", 2)])                              # cmd_log appends, then scaffolds
    writer.scaffold(root, "c", "proposal", "forgetoolkit", INC, ts(2), writer.Out(), frm="claude", to="claude-opus")
    assert _selected(root) == "a"
    assert _cli(root, "close", "--slug", "a", "--reason", "done elsewhere") == 0
    _log(root, "d", [row("proposal", 3)])
    writer.scaffold(root, "d", "proposal", "forgetoolkit", INC, ts(3), writer.Out(), frm="claude", to="claude-opus")
    assert _selected(root) == "d"
    _log(root, "b", [row("adhoc", 4, parked=True)])
    assert ini.collect(str(root), sess(root)).progress.slug == "d"     # B parked: never shown
    later = sess(root, created="1795999999")                           # restart, no resume
    got = ini.collect(str(root), later)
    assert got.progress is None and "earlier session incarnation" in got.selection.detail
    assert _cli(root, "resume", "--slug", "d", inc="1795999999") == 0
    assert ini.collect(str(root), later).progress.slug == "d"
    (root / ".dev/initiatives/d.yml").write_text("schema: [broken\n")
    got = ini.collect(str(root), later)
    assert got.progress is None and got.record.state == "malformed" and got.selection.state == "ok"


def test_a_stale_completion_on_the_old_initiative_does_not_move_the_new_bar(root):
    assert _cli(root, "start", "--slug", "a", "--kind", "adhoc", "--title", "A", "--end-result", "r",
                "--task", "t1=One") == 0
    assert _cli(root, "start", "--slug", "b", "--kind", "adhoc", "--title", "B", "--end-result", "r",
                "--task", "t1=One", "--select") == 0
    before = ini.collect(str(root), sess(root)).progress
    assert _cli(root, "step", "done", "--slug", "a", "--step", "t1") == 0
    after = ini.collect(str(root), sess(root)).progress
    assert after.slug == "b" and (after.done, after.total) == (before.done, before.total)


def test_new_run_excludes_old_rows_even_in_the_same_second(root):
    # (R3, U2) through the real CLI: a row logged, then `start --new-run` in the same second.
    assert _cli(root, "start", "--slug", "nr", "--kind", "build", "--title", "N") == 0
    rec = yaml.safe_load((root / ".dev/initiatives/nr.yml").read_text())
    old = done("proposal", 0)
    old["timestamp"] = rec["run"]["started_at"]                       # same owner, same second
    _log(root, "nr", [old])
    assert ini.collect(str(root), sess(root)).progress.done == 1       # evidence for the first run
    assert _cli(root, "start", "--new-run", "--slug", "nr", "--kind", "build", "--title", "N") == 0
    assert list((root / ".dev/initiatives/archive").glob("nr.*.yml"))
    new = yaml.safe_load((root / ".dev/initiatives/nr.yml").read_text())
    assert new["run"]["log_floor"] == 1 and new["run"]["started_at"][:15] == old["timestamp"][:15]
    p = ini.collect(str(root), sess(root)).progress
    assert (p.done, p.total) == (0, 9)
    _log(root, "nr", [old, dict(done("proposal", 0), timestamp=old["timestamp"])])    # a new-run row, same second
    assert ini.collect(str(root), sess(root)).progress.done == 1


def test_a_scaffolded_run_starts_at_its_own_row(root):
    old = done("proposal", 0)
    _log(root, "sc", [old, row("qa", 1)])
    writer.scaffold(root, "sc", "qa", "forgetoolkit", INC, ts(1), writer.Out(), frm="claude", to="claude-opus")
    rec = yaml.safe_load((root / ".dev/initiatives/sc.yml").read_text())
    assert (rec["run"]["log_floor"], rec["run"]["log_anchor"]) == (1, writer.fingerprint(old))
    p = ini.collect(str(root), sess(root)).progress
    assert p.current_step == "qa" and p.done == 0


def test_two_sessions_in_one_root_keep_their_own_selection_and_evidence(root):
    assert _cli(root, "start", "--slug", "x", "--kind", "build", "--title", "X") == 0
    assert _cli(root, "start", "--slug", "y", "--kind", "build", "--title", "Y", session="other", inc="1700") == 0
    _log(root, "x", [done("proposal", 1), row("review", 2, "FORGE_DONE: review — sibling", session="other", inc="1700")])
    mine = ini.collect(str(root), sess(root)).progress
    theirs = ini.collect(str(root), sess(root, "other", "1700")).progress
    assert (mine.slug, theirs.slug) == ("x", "y")
    assert step(mine, "review").state != "done"                        # a non-owner's row is not evidence
    assert mine.done == 1


def test_every_none_cause_names_the_right_source_row(root):
    s = sess(root)
    got = ini.collect(str(root), s)
    assert got.progress is None and got.selection.state == "absent" and "no selection" in got.selection.detail
    (root / ".dev/initiatives/selection.forgetoolkit.yml").write_text("schema: nope\n")
    got = ini.collect(str(root), s)
    assert got.progress is None and got.selection.state == "malformed" and got.record.state == "unavailable"
    assert _cli(root, "start", "--slug", "z", "--kind", "build", "--title", "Z") == 0
    rec_path = root / ".dev/initiatives/z.yml"
    good = rec_path.read_text()
    rec_path.unlink()
    got = ini.collect(str(root), s)
    assert got.progress is None and got.record.state == "absent" and "has no record" in got.record.detail
    rec_path.write_text(good.replace("run:\n  id: ", "run:\n  id: r-other-"))
    got = ini.collect(str(root), s)
    assert got.progress is None and got.record.state == "stale" and "not the selected run" in got.record.detail
    rec_path.write_text(good.replace("session: forgetoolkit", "session: someone"))
    got = ini.collect(str(root), s)
    assert got.progress is None and "not an owner" in got.record.detail
    rec_path.write_text(good)
    _log(root, "z", [{"timestamp": "yesterday", "stage": "proposal"}])
    got = ini.collect(str(root), s)
    assert got.progress is None and got.log.state == "malformed" and got.selection.state == "ok"
    _log(root, "z", [])
    assert ini.collect(str(root), s).progress is not None
    # (F5) a PRESENT log without an entries list is not empty evidence: nothing is shown.
    for text in ("arbitrary: value\n", "entries: null\n", "entries: {stage: x}\n"):
        (root / ".dev/proposals/z/forge-log.yml").write_text(text)
        got = ini.collect(str(root), s)
        assert got.progress is None and got.log.state == "malformed" and "entries is not a list" in got.log.detail
    (root / ".dev/proposals/z/forge-log.yml").write_text("pipeline: z\nentries:\n")     # the bridge's header-only log
    assert ini.collect(str(root), s).progress is not None


# ── unchanged paths (§9.2 D4 / StageFacts) ────────────────────────────────────


def test_d4_and_stage_facts_are_unchanged_by_initiative_files(root):
    import time
    from forge_web import projection
    from forge_web.handles import HandleTable
    now = time.time()
    base = root / ".dev/proposals/alpha"
    base.mkdir()
    (base / "forge-log.yml").write_text("entries: []\n")
    old = base / "artifact.md"
    old.write_text("x")
    os.utime(old, (now - 3600, now - 3600))
    s = sess(root)
    entry = {"timestamp": "2026-11-01T00:00:00Z", "stage": "coding", "to": "codex-a", "session": s.name,
             "incarnation": s.created, "response": None}
    def facts():
        return projection.stage_facts(session=s, session_key="s-" + "1" * 32, handles=HandleTable(),
                                      logs={"alpha": ([entry], True)}, context={}, board_rows=[],
                                      status_excerpt=None, now=now).model_dump()
    budget = lambda: [projection.D4_PROJECTION_BUDGET_S]
    before = (projection._d4_activity(str(root), "alpha", now, budget()), facts())
    assert _cli(root, "start", "--slug", "alpha", "--kind", "build", "--title", "A") == 0
    with writer.locked(root, "alpha"):
        during = (projection._d4_activity(str(root), "alpha", now, budget()), facts())
    after = (projection._d4_activity(str(root), "alpha", now, budget()), facts())
    assert before[0] == during[0] == after[0] == "quiet"
    assert before[1] == during[1] == after[1]
    assert not any((root / ".dev/proposals/alpha").glob("*initiative*"))


# ── round 5 B1: the exact row; B3: one strict log rule for both readers ─────────


def test_a_replaced_row_is_never_credited_with_an_earlier_verdict_or_confirmation(root):
    rec = record("rp", "fix", skip_before="fix-code")
    rows = [done("fix-code", 1), dict(done("fix-qa", 2), delivery_id="delivery-a")]
    rec["attempts"] = [dict(captured("fix-qa", 1, "PASS"), row_fingerprint=ini.fingerprint(rows[1]))]
    assert project(rec, rows, sess(root)).done == 2                                   # the captured row stands
    same_second = dict(rows[1], delivery_id="delivery-b", response="FORGE_DONE: fix-qa — other")
    assert project(rec, [rows[0], same_second], sess(root)).done == 1                  # replaced: not credited
    build = record("cf", "build")
    log = [done("proposal", 0), row("review", 1, "FORGE_BLOCKED: review — b")]
    review = build["steps"][1]
    review.update(confirmed_at=ts(5), confirmed_index=1, confirmed_fingerprint=ini.fingerprint(log[1]))
    assert step(project(build, log, sess(root)), "review").state == "done"
    log[1] = dict(log[1], to="codex-a")                                                # replaced at the same index
    assert step(project(build, log, sess(root)), "review").state != "done"


def _parity_cases(root, slug):
    spec = importlib.util.spec_from_file_location("bridge_initiative_tests", REPO / "tests/forge-bridge/test_initiative.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.log_parity_cases(root, slug)


def test_generated_log_cases_classify_as_the_writer_does(root):
    """The size (1-4 MiB, over 4 MiB), encoding and node cases the bridge suite also runs: the backend
    reader uses the writer's 4 MiB cap explicitly, strict UTF-8, and refuses a symlink."""
    path = root / ".dev/proposals/fixture/forge-log.yml"
    path.parent.mkdir(parents=True)
    for name, write, valid in _parity_cases(root, "fixture"):
        if path.exists() or path.is_symlink():
            path.unlink()
        write(path)
        result, entries = ini.read_progress_log(str(root), "fixture")
        writer_entries, _ = writer.read_log(root, "fixture")
        assert (entries is not None) == valid == (writer_entries is not None), (name, result.state, result.detail)


def test_a_valid_selection_with_an_unreadable_log_shows_nothing_and_names_the_log(root):
    assert _cli(root, "start", "--slug", "ul", "--kind", "build", "--title", "U") == 0
    _log(root, "ul", [row("proposal", 1)])
    assert ini.collect(str(root), sess(root)).progress is not None
    (root / ".dev/proposals/ul/forge-log.yml").write_text("entries:\n  - {timestamp: \"2030-01-01T03:01:00Z\", stage: proposal}\n  - not a row\n")
    got = ini.collect(str(root), sess(root))
    assert got.progress is None and got.selection.state == "ok" and got.record.state == "ok"
    assert got.log.state == "malformed" and "entry 1 is not a mapping" in got.log.detail


# ── cc-progress-bar-settles: settled runs, the shared classifier, confirmations (B1-B19, W5) ──────
# Synthetic fixtures only (the repository is public).

BUILD_STAGES = ("proposal", "review", "incorporate", "implementation", "impl-review", "coding", "qa")
RESPONSES = json.loads((CORPUS / "responses.json").read_text())


def _through(last_stage, start=1):
    """FORGE_DONE rows for the build stages up to and including `last_stage`, log indexes 0.."""
    stages = BUILD_STAGES[:BUILD_STAGES.index(last_stage) + 1]
    return [done(s, n) for n, s in enumerate(stages, start)]


def _added(rec, *steps):
    for sid, title, stage in steps:
        rec["steps"].insert(len(rec["steps"]) - 1, {"id": sid, "title": title, "stages": [stage]})
    assert ini.validate_record(rec, rec["id"]) == [], ini.validate_record(rec, rec["id"])
    return rec


def _sequences():
    spec = importlib.util.spec_from_file_location("bridge_initiative_seq", REPO / "tests/forge-bridge/test_initiative.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.sequence_case


def _reader_held(rec, entries, st):
    rows = ini.run_rows(rec, entries)
    at = rec["steps"].index(st)
    later = any(r.stage in ini.group(s) for s in rec["steps"][at + 1:] for r in rows)
    return ini._evaluate(st, later, rows, rec.get("attempts") or [], rec["run"]["id"],
                         settled_by_merge=ini.pr_step_done(rec.get("prs")), ignore_open=rec["status"] == "closed").held


def test_b1_settled_quick_fix_with_no_fix_qa_row_is_full(root):
    rec = record("cq", "fix", skip_before="fix-code", status="closed", closed_reason="merged", prs=[_pr(148, "merged", 30)])
    p = project(rec, [done("fix-code", 1)], sess(root))
    assert (p.done, p.total, p.skipped) == (2, 2, 5) and filled(p) == (2, 2)
    fq = step(p, "fix-qa")
    assert (fq.state, fq.skip_reason) == ("skipped", "not run in this initiative before the PR merged")
    assert (p.current_step, p.text, p.condition, p.attention) == ("pr", "PR #148 merged", "closed", False)
    assert not any(s.state == "current" for s in p.steps)
    assert "skipped_at" not in next(s for s in rec["steps"] if s["id"] == "fix-qa")          # never written


def test_b2_settled_build_skips_never_reached_added_steps_and_names_the_superseded_gap(root):
    rec = _added(record("ob", status="closed", closed_reason="merged", prs=[_pr(142, "merged", 40)]),
                 ("g0-impl", "Group 0 implementation", "g0-impl"), ("g0-probe", "Group 0 probe", "g0-probe"),
                 ("g0-probe-adhoc", "Group 0 probe ad hoc", "g0-probe-adhoc"))
    logs = _through("implementation") + [row("impl-review", 5, "FORGE_SUPERSEDED: impl-review — re-dispatched"),
                                         done("coding", 6), done("qa", 7), done("verify", 8, "CLEAR"), done("g0-impl", 9)]
    p = project(rec, logs, sess(root))
    assert [step(p, s).state for s in ("g0-probe", "g0-probe-adhoc")] == ["skipped", "skipped"]
    assert {step(p, s).skip_reason for s in ("g0-probe", "g0-probe-adhoc")} == {"not run in this initiative before the PR merged"}
    assert step(p, "impl-review").state == "unrecorded"
    assert (p.done, p.total, p.skipped) == (9, 10, 2) and filled(p) == (9, 10)
    assert p.text == "PR #142 merged · no completion recorded: Implementation review"
    assert p.current_step == "pr" and not any(s.state == "current" for s in p.steps)


def test_b3_merged_run_with_an_unpassed_verify_is_one_short_and_names_it(root):
    rec = record("pv", prs=[_pr(1058, "merged", 40)])
    p = project(rec, _through("qa") + [done("verify", 9, "ISSUES_REMAIN")], sess(root))
    assert step(p, "verify").state == "unrecorded"
    assert (p.current_step, p.condition, p.attention) == ("pr", "pr_merged", False)
    assert p.text == "PR #1058 merged · no completion recorded: Verify"
    assert (p.done, p.total) == (8, 9) and filled(p) == (8, 9)


def test_b4_a_merge_credits_the_last_rework_step_and_skips_the_never_reached(root):
    rec = record("pq", prs=[_pr(7, "merged", 40)])
    p = project(rec, _through("coding") + [done("qa", 8, "issues.md")], sess(root))
    assert step(p, "qa").state == "done"
    v = step(p, "verify")
    assert (v.state, v.skip_reason) == ("skipped", "not run in this initiative before the PR merged")
    assert (p.done, p.total, p.skipped, p.text) == (8, 8, 1, "PR #7 merged")


def test_b5_a_closed_unmerged_run_is_never_full_and_has_nothing_in_progress(root):
    rec = record("cl", status="closed", closed_reason="abandoned")
    p = project(rec, [done("proposal", 1), done("review", 2)], sess(root))
    assert p.current_step is None and step(p, "pr").state == "todo"
    skipped = [s for s in p.steps if s.state == "skipped"]
    assert [s.id for s in skipped] == ["incorporate", "implementation", "impl-review", "coding", "qa", "verify"]
    assert {s.skip_reason for s in skipped} == {"not run in this initiative before close"}
    assert (p.done, p.total) == (2, 3) and p.done < p.total
    assert (p.condition, p.text) == ("closed", "Closed: abandoned · no PR")
    assert not any(s.state == "current" for s in p.steps)


def test_b6_a_closed_run_with_an_open_pr_has_no_current_step(root):
    rec = record("co", "adhoc", status="closed", closed_reason="superseded", prs=[_pr(4, "open", 4)])
    for s in rec["steps"][:-1]:
        s["done_at"] = ts(1)
    p = project(rec, [], sess(root))
    assert step(p, "pr").state == "todo" and p.current_step is None
    assert p.text == "Closed: superseded · PR #4 open · recorded 2030-01-01"
    assert (p.done, p.total) == (3, 4)


def test_b6b_a_merged_plus_open_pr_is_not_settled(root):
    rec = record("mo", prs=[_pr(1, "merged", 2), _pr(2, "open", 3)])
    logs = [done("proposal", 1), row("review", 2)]
    p = project(rec, logs, sess(root))
    plain = project(record("mo"), logs, sess(root))
    assert step(p, "review").state == "current" and p.current_step == "review" and p.condition == "running"
    assert [(s.id, s.state, s.skip_reason) for s in p.steps[:-1]] == [(s.id, s.state, s.skip_reason) for s in plain.steps[:-1]]
    assert step(p, "pr").state == "current"


def test_b7_a_closed_run_with_an_open_final_qa_names_it_never_skips_it(root):
    rec = record("ot", status="closed", closed_reason="stopped")
    p = project(rec, _through("coding") + [row("qa", 8)], sess(root))
    assert step(p, "qa").state == "unrecorded" and step(p, "verify").state == "skipped"
    assert p.current_step is None and p.condition == "closed" and not any(s.state == "current" for s in p.steps)
    assert (p.done, p.total) == (6, 8)
    assert p.text == "Closed: stopped · no PR · no completion recorded: QA"


def test_b8_a_merged_run_resumes_only_on_a_claimed_open_row(root):
    rec = record("mr", prs=[_pr(9, "merged", 40)])
    base = _through("qa") + [done("verify", 9, "ISSUES_REMAIN")]
    p = project(rec, base + [row("verify", 10)], sess(root))
    assert (p.current_step, step(p, "verify").state, p.condition) == ("verify", "current", "running")
    assert p.text == "Verify"
    q = project(rec, base + [row("pr-review", 10)], sess(root))                   # unclaimed: still settled
    assert (q.current_step, q.condition, step(q, "verify").state) == ("pr", "pr_merged", "unrecorded")


def test_b9_the_note_rule_and_the_done_family_through_the_projection(root):
    rec = record("pr9")
    notes = _through("impl-review") + [done("coding", 16, "8 of 8 groups"), row("coding", 17, "continuation 5 committed (groups 6-8)")]
    p = project(rec, notes, sess(root))
    assert step(p, "coding").state == "done"
    assert (p.done, p.total, p.current_step, p.text) == (6, 9, "qa", "QA")             # forgetoolkit: 6 of 9
    base = project(record("pr9"), notes[:-1], sess(root))
    assert (base.done, base.current_step) == (p.done, p.current_step)               # the note displaces nothing
    rec = record("pr9b", skip_before="coding")
    for response, ok in (("DONE (orchestrator-recorded; callback expired)", True), ("AGENT_DONE: landed", True),
                         ("DONE", True), ("coding complete: all groups landed", False), ("DONE_WITH_ERRORS", False),
                         ("DONE callback refused: DELIVERY_EXPIRED", False), ("DONE! recorded", False),
                         ("DONEé", False), ("DONE — x", False)):
        assert (step(project(rec, [row("coding", 1, response)], sess(root)), "coding").state == "done") is ok, response
    qa = record("pr9c", skip_before="qa")
    for second in ("continuation 1 committed", "QA stopped early: environment down"):
        p = project(qa, [done("qa", 1, "issues.md"), row("qa", 2, second), row("verify", 3)], sess(root))
        assert step(p, "qa").state == "unrecorded", second                          # notes only on coding/fix
    vf = record("pr9d", skip_before="verify")
    for response, ok in (("DONE (orchestrator-recorded; reaped): CLEAR", True), ("AGENT_DONE: CLEAR", False),
                         ("DONE (orchestrator-recorded): ISSUES_REMAIN", False),
                         ("FORGE_DONE: verify — CLEAR (recovered: DELIVERY_EXPIRED)", True)):
        assert (step(project(vf, [row("verify", 1, response)], sess(root)), "verify").state == "done") is ok, response


def test_b10_a_settled_adhoc_run_names_unticked_and_ticked_steps_as_gaps(root):
    rec = record("sa", "adhoc", prs=[_pr(3, "merged", 9)])
    rec["steps"][0]["done_at"] = ts(1)
    rec["steps"].insert(3, {"id": "s4", "title": "Stage four", "stages": ["adhoc"],
                            "tasks": [{"id": "k1", "title": "K", "done_at": ts(2)}]})
    assert ini.validate_record(rec, "sa") == []
    p = project(rec, [], sess(root))
    assert [step(p, s).state for s in ("t1", "t2", "t3", "s4")] == ["done", "unrecorded", "unrecorded", "unrecorded"]
    assert p.skipped == 0 and (p.done, p.total) == (2, 5)
    assert p.text == "PR #3 merged · no completion recorded: Task two, Task three, Stage four"


@pytest.mark.parametrize("case", RESPONSES["responses"], ids=lambda c: c["response"][:40] or "<empty>")
def test_b12_the_response_corpus_classifies_alike_in_both_copies(case):
    for side in (ini, writer):
        assert side.classify_response(case["response"]) == case["class"], side.__name__
        assert side.done_message(case["response"]) == case["message"], side.__name__
        assert side.classify_response(None) is None


@pytest.mark.parametrize("case", RESPONSES["sequences"], ids=lambda c: c["name"])
def test_b12_w5_every_sequence_holds_alike_in_the_reader_and_the_writer(case):
    rec, entries, st = _sequences()(case)
    assert _reader_held(rec, entries, st) is case["held"]
    assert writer.step_held(rec, entries, st)[0] is case["held"]


def _w5_table(name):
    """W5 (plan §6.1): the projection tables of B2, B3, B4, B7, B9, B13 and B14, whole records."""
    if name == "b2":
        rec = _added(record("w5b2", status="closed", closed_reason="merged", prs=[_pr(142, "merged", 40)]),
                     ("g0-impl", "Group 0 implementation", "g0-impl"), ("g0-probe", "Group 0 probe", "g0-probe"))
        return rec, _through("implementation") + [row("impl-review", 5, "FORGE_SUPERSEDED: impl-review — x"),
                                                  done("coding", 6), done("qa", 7), done("verify", 8, "CLEAR"),
                                                  done("g0-impl", 9)]
    if name == "b3":
        return record("w5b3", prs=[_pr(1058, "merged", 40)]), _through("qa") + [done("verify", 9, "ISSUES_REMAIN")]
    if name == "b4":
        return record("w5b4", prs=[_pr(7, "merged", 40)]), _through("coding") + [done("qa", 8, "issues.md")]
    if name == "b7":
        return record("w5b7", status="closed", closed_reason="stopped"), _through("coding") + [row("qa", 8)]
    if name == "b9":
        return record("w5b9"), _through("impl-review") + [done("coding", 16), row("coding", 17, "continuation 5 committed")]
    if name == "b13":
        return record("w5b13", status="closed", closed_reason="abandoned"), _through("coding") + [done("qa", 8, "issues.md")]
    rec = record("w5b14", skip_before="coding")
    logs = [row("coding", 1, "FORGE_ERROR: coding — group 2 failed"), row("coding", 2, "continuation 2 committed")]
    next(s for s in rec["steps"] if s["id"] == "coding").update(confirmed_at=ts(5), confirmed_index=1)
    if name == "b14-newer":
        logs.append(row("coding", 3, "FORGE_ERROR: coding — group 3 failed"))
    return rec, logs


@pytest.mark.parametrize("name", ["b2", "b3", "b4", "b7", "b9", "b13", "b14", "b14-newer"])
def test_w5_every_stage_step_holds_alike_in_both_copies(name):
    rec, logs = _w5_table(name)
    bind(rec, logs)
    for st in rec["steps"]:
        if writer.group(st) and st.get("kind") != "pr":
            assert writer.step_held(rec, logs, st)[0] == _reader_held(rec, logs, st), st["id"]


def test_b13_an_abandoned_close_gives_rework_no_credit(root):
    rec = record("ab", status="closed", closed_reason="abandoned")
    p = project(rec, _through("coding") + [done("qa", 8, "issues.md")], sess(root))
    assert step(p, "qa").state == "unrecorded" and step(p, "verify").state == "skipped"
    assert p.text == "Closed: abandoned · no PR · no completion recorded: QA"
    assert (p.done, p.total) == (6, 8)


def test_b14_a_legacy_confirmation_on_a_note_survives_and_a_newer_failure_overrides_it(root):
    rec = record("lg", skip_before="coding")
    logs = [row("coding", 1, "FORGE_ERROR: coding — group 2 failed"), row("coding", 2, "continuation 2 committed")]
    coding = next(s for s in rec["steps"] if s["id"] == "coding")
    coding.update(confirmed_at=ts(5), confirmed_index=1, confirmed_fingerprint=ini.fingerprint(logs[1]))
    writer.atomic_write(root / ".dev/initiatives/lg.yml", rec)
    writer.write_selection(root, "forgetoolkit", INC, "lg", rec["run"]["id"])
    _log(root, "lg", logs)
    before = (root / ".dev/initiatives/lg.yml").read_bytes()
    assert step(ini.collect(str(root), sess(root)).progress, "coding").state == "done"
    assert (root / ".dev/initiatives/lg.yml").read_bytes() == before                  # the record is not rewritten
    _log(root, "lg", logs + [row("coding", 3, "FORGE_ERROR: coding — group 3 failed")])
    assert step(ini.collect(str(root), sess(root)).progress, "coding").state != "done"
    assert (root / ".dev/initiatives/lg.yml").read_bytes() == before                  # still not rewritten


def test_b14b_a_bool_or_non_int_confirmed_index_never_confirms(root):
    # True == 1 in Python: the reader's _is_index rejects bool, so True cannot confirm row 1.
    rec, logs, st = _sequences()({"step": "incorporate", "confirm_at": 1,
                                  "rows": [["incorporate", "FORGE_BLOCKED: incorporate — a"],
                                           ["incorporate", "FORGE_BLOCKED: incorporate — b"]]})
    assert _reader_held(rec, logs, st) is True                                         # control: the int confirms
    for bad in (True, None, "1", 1.0):
        st["confirmed_index"] = bad
        assert _reader_held(rec, logs, st) is False, bad
        assert writer.step_held(rec, logs, st)[0] is False, bad


def test_b15_settled_precedence_ignores_unclaimed_rows_and_parked_facts(root):
    from types import SimpleNamespace
    rec = record("px", prs=[_pr(5, "merged", 40)])
    base = _through("qa") + [done("verify", 9, "ISSUES_REMAIN")]
    p = project(rec, base + [row("verify", 10), row("pr-review", 11)], sess(root))
    assert (p.current_step, step(p, "verify").state, p.condition) == ("verify", "current", "running")
    stale = SimpleNamespace(parked=[SimpleNamespace(slug="px", parked_reason="stale park")])
    q = project(rec, base, sess(root), stale)
    assert (q.condition, q.attention, q.current_step) == ("pr_merged", False, "pr")
    r = project(rec, base + [row("pr-review", 10, parked=True)], sess(root))
    assert (r.condition, r.current_step) == ("pr_merged", "pr")
    control = project(record("px"), base, sess(root), stale)                          # unsettled: parks as today
    assert (control.condition, control.text) == ("parked", "Parked: stale park")


def test_b16_a_closed_run_with_an_orphan_open_row_on_the_first_pending_step(root):
    rec = record("orp", status="closed", closed_reason="stopped")
    p = project(rec, [done("proposal", 1), row("review", 2)], sess(root))
    assert p.current_step is None and p.condition == "closed"
    assert step(p, "review").state == "unrecorded"
    assert p.text == "Closed: stopped · no PR · no completion recorded: Review"


@pytest.mark.parametrize("prs,words", [([], "· no PR"), ([("closed", 6)], "· PR #6 closed")])
def test_b17_the_gap_words_are_never_cut_off(root, prs, words):
    long_title = "T" * 120                                   # the validator's cap (a 280-character title is invalid)
    rec = record("lt", "adhoc", status="closed", closed_reason="r" * 200, prs=[_pr(n, s, 9) for s, n in prs])
    for s in rec["steps"][:-1]:
        s["done_at"] = ts(1)
    _added(rec, ("long", long_title, "long-stage"))
    p = project(rec, [row("long-stage", 1, "FORGE_ERROR: long-stage — x")], sess(root))
    assert p.text.endswith(" · no completion recorded: " + long_title)
    assert len(p.text) <= 300 and p.text.startswith("Closed: " + "r" * 100)
    full = "Closed: " + "r" * 200 + " " + words
    assert len(full) + len(" · no completion recorded: " + long_title) > 300      # the cut is exercised


def test_b18_a_historical_fix_qa_alias_without_capture_stays_a_gap(root):
    rec = record("ha", "fix", skip_before="fix-code", prs=[_pr(8, "merged", 9)])
    logs = [done("fix-code", 1), row("fix-qa", 2, "DONE (orchestrator-recorded; callback expired)")]
    p = project(rec, logs, sess(root))
    assert step(p, "fix-qa").state == "unrecorded" and p.text == "PR #8 merged · no completion recorded: Fix QA"
    assert ini.verdict_notes(rec, logs) == ["verdict not captured for the latest fix-qa attempt"]
    rec["attempts"] = [dict(captured("fix-qa", 1, "PASS"), row_fingerprint="sha256:" + "0" * 64)]
    assert step(project(rec, logs, sess(root)), "fix-qa").state == "unrecorded"          # another row's capture
    rec["attempts"] = [captured("fix-qa", 1, "PASS")]
    p = project(rec, logs, sess(root))
    assert step(p, "fix-qa").state == "done" and (p.done, p.total) == (3, 3)


def test_b19_collect_names_a_missing_verdict_for_a_done_alias_and_only_then(root):
    def collect_with(response, verdicts=()):
        rec = record("vn", "fix", skip_before="fix-code")
        logs = [done("fix-code", 1), row("fix-qa", 2, response)]
        rec["attempts"] = [dict(captured("fix-qa", 1, v), row_fingerprint=ini.fingerprint(logs[1])) for v in verdicts]
        writer.atomic_write(root / ".dev/initiatives/vn.yml", rec)
        writer.write_selection(root, "forgetoolkit", INC, "vn", rec["run"]["id"])
        _log(root, "vn", logs)
        return ini.collect(str(root), sess(root))
    note = ["verdict not captured for the latest fix-qa attempt"]
    assert collect_with("DONE (orchestrator-recorded; callback expired)").notes == note   # new by design
    assert collect_with("FORGE_DONE: fix-qa — d").notes == note                          # as on base
    assert collect_with("FORGE_DONE: fix-qa — d", verdicts=("FAIL",)).notes == []
    assert collect_with("fix-qa ran; see report").notes == []                            # not done: no note
