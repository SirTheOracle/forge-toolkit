#!/usr/bin/env python3
"""cc-initiative-progress-bar CG1: lib/forge_initiative.py (S1-S5) without tmux.

The writer's half of the shared corpus (tests/fixtures/initiative/, also classified by
web/backend/tests/test_initiative.py), the two shared predicates, the templates, every CLI command's
rules with explicit identity arguments, the bounded lock, scaffold and the closed asset inventory.
The identity-sensitive paths (the bridge resolving the caller's session, incarnation and pane) are
in tests/forge-bridge/run.sh, section "cc-initiative-progress-bar CG1".
"""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("forge_initiative", ROOT / "lib/forge_initiative.py")
fi = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fi
spec.loader.exec_module(fi)
CORPUS = ROOT / "tests/fixtures/initiative"
EXPECTED = json.loads((CORPUS / "expected.json").read_text())
RESPONSES = json.loads((CORPUS / "responses.json").read_text())
INC = "1795283534"
BRIDGE = ROOT / "bin/forge-bridge"


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="forge-initiative-")
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        (self.root / ".dev/initiatives").mkdir(parents=True)
        (self.root / ".dev/proposals").mkdir(parents=True)

    def cli(self, *args, session="forgetoolkit", inc=INC, caller="host"):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = fi.main(["--root", str(self.root), "--session", session, "--incarnation", str(inc),
                          "--caller", caller, *args])
        return rc, out.getvalue(), err.getvalue()

    def record(self, slug):
        return yaml.safe_load((self.root / ".dev/initiatives" / (slug + ".yml")).read_text())

    def selected(self, session="forgetoolkit"):
        path = self.root / (".dev/initiatives/selection.%s.yml" % session)
        return yaml.safe_load(path.read_text()) if path.exists() else None

    def log(self, slug, rows):
        path = self.root / ".dev/proposals" / slug / "forge-log.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump({"entries": rows}))

    def row(self, stage, response=None, to="claude-opus", session="forgetoolkit", inc=INC, ts="2030-01-01T00:00:00Z",
            delivery=None):
        row = {"timestamp": ts, "stage": stage, "to": to, "session": session, "incarnation": inc, "response": response}
        if delivery:
            row["delivery_id"] = delivery
        return row


def log_parity_cases(root, slug):
    """Round 5 B3: the generated half of the log corpus, run by BOTH suites with these expectations
    (web/backend/tests/test_initiative.py repeats it): (name, writer, expected valid)."""
    rows = "".join('  - {timestamp: "2030-01-01T00:%02d:%02dZ", stage: adhoc, response: "%s"}\n'
                   % (n // 60 % 60, n % 60, "x" * 200) for n in range(5000))
    big = "pipeline: %s\nentries:\n%s" % (slug, rows)                     # ~1.2 MiB: over 1 MiB, under 4
    assert 1024 * 1024 < len(big) < 4 * 1024 * 1024
    def text(body):
        return lambda path: path.write_text(body)
    def raw(blob):
        return lambda path: path.write_bytes(blob)
    def link(path):
        other = Path(root) / "elsewhere.yml"
        other.write_text("pipeline: %s\nentries: []\n" % slug)
        path.symlink_to(other)
    return [("between-1-and-4-mib", text(big), True),
            ("over-4-mib", text(big + "#" + "x" * (4 * 1024 * 1024) + "\n"), False),
            ("not-utf8", raw(b"pipeline: s\nentries:\n  - {timestamp: \"2030-01-01T00:00:00Z\", stage: \xff\xfe}\n"), False),
            ("symlink", link, False)]


def sequence_case(case):
    """cc-progress-bar-settles: (record, entries, step) for one responses.json sequence. Run by BOTH
    suites (web/backend/tests/test_initiative.py imports it), so the two copies face one table."""
    kind = case.get("kind", "build")
    t0 = "2030-01-01T00:00:00Z"
    steps = fi.template_steps(kind)
    entries = [{"timestamp": "2030-01-01T00:%02d:00Z" % (n + 1), "stage": stage, "from": "claude", "to": "claude-opus",
                "session": "forgetoolkit", "incarnation": INC, "response": response}
               for n, (stage, response) in enumerate(case["rows"])]
    run_id = "r-20300101T000000Z-seq0"
    record = {"schema": fi.SCHEMA, "id": "seq", "title": "Sequence", "kind": kind, "end_result": "",
              "status": "closed" if case.get("closed") else "active",
              "closed_reason": "sequence closed" if case.get("closed") else None,
              "created_at": t0, "updated_at": t0,
              "run": {"id": run_id, "started_at": t0, "log_floor": 0, "log_anchor": None,
                      "owners": [{"session": "forgetoolkit", "incarnation": INC, "since": t0}]},
              "steps": steps, "prs": [], "attempts": [
                  {"run_id": run_id, "log_index": n, "row_fingerprint": fi.fingerprint(entries[n]), "stage": entries[n]["stage"],
                   "row_timestamp": entries[n]["timestamp"], "verdict": "PASS", "manifest_sha256": None, "captured_at": t0}
                  for n in case.get("pass_at", [])]}
    if case.get("merged"):
        record["prs"] = [{"repo": "o/r", "number": 1, "url": "https://github.com/o/r/pull/1", "state": "merged",
                          "recorded_at": t0}]
    step = next(s for s in steps if s["id"] == case["step"])
    if "confirm_at" in case:
        step.update(confirmed_at=t0, confirmed_index=case["confirm_at"],
                    confirmed_fingerprint=fi.fingerprint(entries[case["confirm_at"]]))
    assert fi.validate_record(record, "seq") == [], fi.validate_record(record, "seq")
    return record, entries, step


class Corpus(Base):
    def test_every_record_and_selection_classifies_as_expected(self):
        for rel, want in sorted(EXPECTED["files"].items()):
            if rel.startswith("logs/"):
                continue
            with self.subTest(rel=rel):
                target = self.root / ".dev/initiatives" / Path(rel).name
                shutil.copy(CORPUS / rel, target)
                got = fi.classify(self.root, target)
                self.assertEqual(got == "valid", want["valid"], got)
                if not want["valid"]:
                    self.assertIn(want["reason"], got)
                target.unlink()

    def test_special_nodes_are_refused(self):
        base = self.root / ".dev/initiatives"
        good = (CORPUS / "valid/adhoc-base.yml").read_text()
        (base / "oversize.yml").write_text(good.replace("adhoc-base", "oversize") + "#" * 65536 + "\n")
        os.mkfifo(base / "fifo.yml")
        elsewhere = self.root / "elsewhere.yml"
        elsewhere.write_text(good.replace("adhoc-base", "linked"))
        (base / "linked.yml").symlink_to(elsewhere)
        (self.root / ".dev/outside.yml").write_text(good.replace("adhoc-base", "outside"))
        self.assertIn("exceeds the 65536 byte cap", fi.classify(self.root, base / "oversize.yml"))
        self.assertIn("not a regular file", fi.classify(self.root, base / "fifo.yml"))
        self.assertIn("outside .dev/initiatives", fi.classify(self.root, base / "linked.yml"))
        self.assertEqual(fi.classify(self.root, self.root / ".dev/outside.yml"), "invalid: outside .dev/initiatives")

    def test_pr_step_done_cases(self):
        for case in EXPECTED["pr_step_done"]:
            with self.subTest(case=case["name"]):
                self.assertIs(fi.pr_step_done(case["prs"]), case["done"])

    def test_shown_pr_cases(self):
        for case in EXPECTED["shown_pr"]:
            with self.subTest(case=case["name"]):
                got = fi.shown_pr(case["prs"])
                self.assertEqual(None if got is None else [got["repo"], got["number"]], case["shown"])

    def test_plan_current_cases(self):
        for case in EXPECTED["plan_current"]:
            with self.subTest(case=case["name"]):
                doc = yaml.safe_load((CORPUS / case["file"]).read_text())
                self.assertIs(fi.plan_current(doc, case["session"], case["incarnation"]), case["current"])

    def test_the_log_shape_rule_matches_the_corpus(self):
        # F5: the writer's reader applies the backend's shape rule (entries a list; the bridge's
        # header-only log is the canonical empty log); per-row rules are the backend's alone.
        # Round 5 B3: and the per-row rules too — every log corpus file (copied into the slug the
        # corpus headers name), plus the generated size/encoding/node cases, classify exactly as in
        # the backend suite.
        for rel in sorted(k for k in EXPECTED["files"] if k.startswith("logs/")):
            with self.subTest(rel=rel):
                self.log("fixture", [])
                shutil.copy(CORPUS / rel, self.root / ".dev/proposals/fixture/forge-log.yml")
                entries, reason = fi.read_log(self.root, "fixture")
                self.assertEqual(entries is not None, EXPECTED["files"][rel]["valid"], reason)
        for name, write, valid in log_parity_cases(self.root, "fixture"):
            with self.subTest(case=name):
                path = self.root / ".dev/proposals/fixture/forge-log.yml"
                path.unlink()
                write(path)
                entries, reason = fi.read_log(self.root, "fixture")
                self.assertEqual(entries is not None, valid, reason)

    def test_the_slug_rule_is_the_readers_rule(self):
        for slug, ok in (("jwt-refresh", True), ("A.b_c-1", True), ("-x", False), (".", False), ("..", False),
                         ("a/b", False), ("", False)):
            self.assertIs(fi.valid_slug(slug), ok, slug)


class Templates(Base):
    def test_templates_validate_and_claim_their_stages_once(self):
        stages = fi.registered_stages()
        for kind in ("build", "fix"):
            steps = fi.template_steps(kind)
            self.assertEqual(steps[-1]["kind"], "pr")
            claimed = [s for step in steps for s in fi.group(step)]
            self.assertEqual(len(claimed), len(set(claimed)), kind)
            # Every template stage is registered except impl-revise, an unregistered rework stage that
            # passes the plan check through the build record's own claim (asserted in PlanCheck).
            self.assertEqual(set(claimed) - stages, {"impl-revise"} if kind == "build" else set())
        self.assertEqual([s["id"] for s in fi.template_steps("build")],
                         ["proposal", "review", "incorporate", "implementation", "impl-review", "coding", "qa",
                          "verify", "pr"])
        self.assertEqual(fi.template_for_stage("coding-fix"), ("build", 6))
        self.assertFalse((ROOT / "prompts/coding-fix.txt").exists())
        self.assertEqual(fi.template_for_stage("fix-reproduce"), ("fix", 0))
        self.assertEqual(fi.template_for_stage("fix-scout"), (None, None))   # registered, needs nothing


class Start(Base):
    def test_kinds_quick_tier_reproduce_and_adhoc_steps(self):
        self.assertEqual(self.cli("start", "--slug", "b", "--kind", "build", "--title", "B")[0], 0)
        self.assertEqual(len(self.record("b")["steps"]), 9)
        self.assertEqual(self.cli("start", "--slug", "f", "--kind", "fix", "--title", "F", "--reproduce")[0], 0)
        self.assertNotIn("skipped_at", self.record("f")["steps"][0])
        self.assertEqual(self.cli("start", "--slug", "q", "--kind", "fix", "--title", "Q", "--tier", "quick")[0], 0)
        # cc-progress-bar-settles Step 4: the quick route never runs fix-qa, so it is pre-skipped too.
        self.assertEqual([s.get("skip_reason") for s in self.record("q")["steps"]],
                         ["not requested", "quick tier", "quick tier", "quick tier", None, "quick tier", None])
        rc, _, _ = self.cli("start", "--slug", "a", "--kind", "adhoc", "--title", "A", "--end-result", "Shipped",
                            "--task", "t1=One", "--task", "t2=Two", "--step", "s3=Three:adhoc")
        self.assertEqual(rc, 0)
        steps = self.record("a")["steps"]
        self.assertEqual([(s["id"], s.get("stages")) for s in steps],
                         [("t1", None), ("t2", None), ("s3", ["adhoc"]), ("pr", None)])

    def test_refusals(self):
        self.assertEqual(self.cli("start", "--slug", "adhoc", "--kind", "adhoc", "--title", "X",
                                  "--end-result", "Y", "--task", "t1=One")[0], 2)
        self.assertEqual(self.cli("start", "--slug", "x", "--kind", "adhoc", "--title", "X", "--task", "t1=One")[0], 2)
        self.assertEqual(self.cli("start", "--slug", "x", "--kind", "adhoc", "--title", "X", "--end-result", "Y")[0], 2)
        self.assertEqual(self.cli("start", "--slug", "x", "--kind", "build", "--title", "X", "--tier", "quick")[0], 2)
        self.assertEqual(self.cli("start", "--slug", "x", "--kind", "build", "--title", "X", inc="")[0], 2)
        self.assertFalse(any((self.root / ".dev/initiatives").glob("*.yml")))

    def test_selection_rules_live_select_and_new_run(self):
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")
        before = (self.root / ".dev/initiatives/selection.forgetoolkit.yml").read_bytes()
        rc, out, err = self.cli("start", "--slug", "p-fix", "--kind", "fix", "--title", "PF")
        self.assertIn("INFO: selection stays on p", out)
        self.assertIn("WARN: follow-up on p?", err)
        self.assertEqual((self.root / ".dev/initiatives/selection.forgetoolkit.yml").read_bytes(), before)
        rec = self.record("p")
        rec["prs"] = [{"repo": "o/r", "number": 1, "url": "https://github.com/o/r/pull/1", "state": "merged",
                       "recorded_at": "2030-01-01T00:00:00Z"},
                      {"repo": "o/r", "number": 2, "url": "https://github.com/o/r/pull/2", "state": "open",
                       "recorded_at": "2030-01-01T00:00:00Z"}]
        fi.atomic_write(self.root / ".dev/initiatives/p.yml", rec)
        self.assertEqual(fi.selection_live(self.root, "forgetoolkit", INC)[0], True)     # merged + open: live
        rec["prs"][1]["state"] = "closed"
        fi.atomic_write(self.root / ".dev/initiatives/p.yml", rec)
        self.assertEqual(fi.selection_live(self.root, "forgetoolkit", INC)[:2], (False, "selected record p has its PR merged"))
        self.cli("start", "--slug", "n", "--kind", "build", "--title", "N")
        self.assertEqual(self.selected()["slug"], "n")
        self.cli("start", "--slug", "s", "--kind", "build", "--title", "S", "--select")
        self.assertEqual(self.selected()["slug"], "s")
        old = self.record("s")["run"]["id"]
        time.sleep(1.05)                                                                   # a fresh run id
        self.assertEqual(self.cli("start", "--new-run", "--slug", "s", "--kind", "build", "--title", "S")[0], 0)
        new = self.record("s")["run"]["id"]
        self.assertNotEqual(old, new)
        self.assertEqual(self.selected()["run_id"], new)
        self.assertTrue((self.root / (".dev/initiatives/archive/s.%s.yml" % old)).exists())

    def test_start_sets_the_run_boundary_from_the_current_log(self):
        self.cli("start", "--slug", "e", "--kind", "build", "--title", "E")
        self.assertEqual((self.record("e")["run"]["log_floor"], self.record("e")["run"]["log_anchor"]), (0, None))
        rows = [self.row("proposal", "FORGE_DONE: proposal — x", ts="2030-01-01T00:00:00Z"),
                self.row("review", "FORGE_DONE: review — y", ts="2030-01-01T00:00:01Z")]
        self.log("g", rows)
        self.cli("start", "--slug", "g", "--kind", "build", "--title", "G")
        run = self.record("g")["run"]
        self.assertEqual(run["log_floor"], 2)
        self.assertEqual(run["log_anchor"], fi.fingerprint(rows[1]))
        # the anchor ignores `response` (log-response rewrites it in place) but not the row's identity
        self.assertEqual(fi.fingerprint(dict(rows[1], response=None)), run["log_anchor"])
        self.assertNotEqual(fi.fingerprint(dict(rows[1], stage="qa")), run["log_anchor"])
        self.log("bad", [])
        (self.root / ".dev/proposals/bad/forge-log.yml").write_text("entries: [unclosed\n")
        rc, _, err = self.cli("start", "--slug", "bad", "--kind", "build", "--title", "B")
        self.assertEqual(rc, 2)
        self.assertIn("cannot set the run boundary", err)

    def test_same_second_reuse_never_counts_the_old_row(self):
        # F2/U2: an old closed row from the SAME owner in the SAME second as the new run is below the floor.
        self.cli("start", "--slug", "s", "--kind", "build", "--title", "S")
        ts = fi.now_ts()
        self.log("s", [self.row("proposal", "FORGE_DONE: proposal — old", ts=ts)])
        self.assertEqual(self.cli("start", "--new-run", "--slug", "s", "--kind", "build", "--title", "S")[0], 0)
        rec = self.record("s")
        self.assertEqual(rec["run"]["log_floor"], 1)
        self.assertEqual(rec["run"]["started_at"][:16], ts[:16])
        entries, _ = fi.read_log(self.root, "s")
        self.assertEqual(fi.run_rows(rec, entries), [])
        early = self.row("proposal", None, ts="2000-01-01T00:00:00Z")                   # an EARLIER timestamp
        self.log("s", entries + [early])
        self.assertEqual([n for n, _ in fi.run_rows(rec, fi.read_log(self.root, "s")[0])], [1])   # still counted
        self.log("s", [self.row("review", "FORGE_DONE: review — rewritten", ts=ts), early])       # log rewritten
        self.assertFalse(fi.boundary_holds(rec, fi.read_log(self.root, "s")[0]))
        self.assertIn("run boundary lost", self.cli("check", "--slug", "s")[1])

    def test_selection_live_reasons(self):
        self.assertIn("absent", fi.selection_live(self.root, "forgetoolkit", INC)[1])
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")
        self.assertEqual(fi.selection_live(self.root, "forgetoolkit", "1")[1], "selection belongs to an earlier session incarnation")
        self.cli("close", "--slug", "p", "--reason", "abandoned")
        self.assertEqual(fi.selection_live(self.root, "forgetoolkit", INC)[1], "selected record p is closed")


class Resume(Base):
    def test_resume_adds_the_new_incarnation_and_refuses_closed_without_reopen(self):
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")
        self.assertEqual(self.cli("resume", "--slug", "p", inc="1800000000")[0], 0)
        self.assertEqual([o["incarnation"] for o in self.record("p")["run"]["owners"]], [INC, "1800000000"])
        self.assertEqual(self.selected()["incarnation"], "1800000000")
        self.cli("close", "--slug", "p", "--reason", "done")
        self.assertEqual(self.cli("resume", "--slug", "p")[0], 2)
        self.assertEqual(self.cli("resume", "--slug", "p", "--reopen")[0], 0)
        self.assertEqual(self.record("p")["status"], "active")


class Steps(Base):
    def test_step_rules(self):
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")
        self.assertEqual(self.cli("step", "add", "--slug", "p", "--id", "p-fix", "--title", "Follow-up")[0], 0)
        self.assertEqual(self.record("p")["steps"][-2]["id"], "p-fix")                   # before pr by default
        self.assertEqual(self.cli("step", "add", "--slug", "p", "--id", "doc", "--title", "Docs", "--before", "qa")[0], 0)
        ids = [s["id"] for s in self.record("p")["steps"]]
        self.assertEqual(ids.index("doc") + 1, ids.index("qa"))
        self.assertEqual(self.cli("step", "add", "--slug", "p", "--id", "dup", "--title", "D", "--stages", "coding")[0], 2)
        self.assertEqual(self.cli("step", "done", "--slug", "p", "--step", "verify")[0], 2)
        self.assertEqual(self.cli("step", "done", "--slug", "p", "--step", "pr")[0], 2)
        self.assertEqual(self.cli("step", "done", "--slug", "p", "--step", "p-fix")[0], 0)
        first = self.record("p")["steps"][-2]["done_at"]
        self.assertEqual(self.cli("step", "done", "--slug", "p", "--step", "p-fix")[0], 0)
        self.assertEqual(self.record("p")["steps"][-2]["done_at"], first)                # idempotent
        self.assertEqual(self.cli("step", "skip", "--slug", "p", "--step", "p-fix", "--reason", "x")[0], 2)   # done
        self.assertEqual(self.cli("step", "skip", "--slug", "p", "--step", "review", "--reason", "not needed")[0], 0)
        self.assertEqual(self.cli("step", "done", "--slug", "p", "--step", "review")[0], 2)  # skipped
        self.assertEqual(self.cli("step", "unskip", "--slug", "p", "--step", "review")[0], 0)
        self.assertEqual(self.cli("step", "remove", "--slug", "p", "--step", "doc")[0], 0)
        self.assertEqual(self.cli("step", "remove", "--slug", "p", "--step", "review")[0], 2)  # a stage step

    def test_confirmation_binds_to_the_terminal_attempt_index(self):
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")
        rc, _, err = self.cli("step", "done", "--slug", "p", "--step", "incorporate")
        self.assertEqual(rc, 2)
        self.assertIn("no closed attempt in this run", err)
        self.log("p", [self.row("incorporate", "FORGE_DONE: incorporate — a"), self.row("review", None),
                       self.row("incorporate", "FORGE_BLOCKED: incorporate — b")])
        self.assertEqual(self.cli("step", "done", "--slug", "p", "--step", "incorporate")[0], 0)
        step = next(s for s in self.record("p")["steps"] if s["id"] == "incorporate")
        self.assertEqual(step["confirmed_index"], 2)                                       # by index, not time
        self.assertEqual(step["confirmed_fingerprint"], fi.fingerprint(fi.read_log(self.root, "p")[0][2]))

    def skip(self, slug, step):
        return self.cli("step", "skip", "--slug", slug, "--step", step, "--reason", "not needed")

    def test_a_completed_stage_step_cannot_be_skipped(self):
        # F4: a FORGE_DONE attempt in this run makes the step done; skipping it would hide completion.
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")
        self.log("p", [self.row("proposal", "FORGE_DONE: proposal — x")])
        before = (self.root / ".dev/initiatives/p.yml").read_bytes()
        rc, _, err = self.skip("p", "proposal")
        self.assertEqual(rc, 2)
        self.assertIn("is done (its attempt at log index 0); a completed step cannot be skipped", err)
        self.assertEqual((self.root / ".dev/initiatives/p.yml").read_bytes(), before)
        self.log("p", [self.row("proposal", "FORGE_BLOCKED: proposal — y")])            # not completed: allowed
        self.assertEqual(self.skip("p", "proposal")[0], 0)

    def test_skip_follows_the_plan_completion_rules(self):
        # Round 5 B2: the refusal is exactly the S6 "done" of the current terminal attempt.
        self.cli("start", "--slug", "b", "--kind", "build", "--title", "B")
        self.log("b", [self.row("verify", "FORGE_DONE: verify — ISSUES remain")])
        self.assertEqual(self.skip("b", "verify")[0], 0)                                # ISSUES: not done
        self.cli("step", "unskip", "--slug", "b", "--step", "verify")
        self.log("b", [self.row("verify", "FORGE_DONE: verify — ISSUES remain"), self.row("verify", "FORGE_DONE: verify — CLEAR")])
        self.assertEqual(self.skip("b", "verify")[0], 2)                                # CLEAR: done
        self.log("b", [self.row("verify", "FORGE_DONE: verify — CLEAR"), self.row("verify", "FORGE_DONE: verify — ISSUES")])
        self.assertEqual(self.skip("b", "verify")[0], 0)                                # the TERMINAL attempt decides
        # a looping step (rework): done only once a later step has an attempt
        self.cli("start", "--slug", "l", "--kind", "build", "--title", "L")
        self.log("l", [self.row("implementation", "FORGE_DONE: implementation — x")])
        self.assertEqual(self.skip("l", "implementation")[0], 0)                        # awaiting a later attempt
        self.cli("step", "unskip", "--slug", "l", "--step", "implementation")
        self.log("l", [self.row("implementation", "FORGE_DONE: implementation — x"), self.row("impl-review", None)])
        self.assertEqual(self.skip("l", "implementation")[0], 2)                        # the later step started
        # fix QA: a captured PASS on the terminal row is done; a failed or missing verdict is not
        self.cli("start", "--slug", "v", "--kind", "fix", "--title", "V")
        self.log("v", [self.row("fix-qa", "FORGE_DONE: fix-qa — d")])
        entries, _ = fi.read_log(self.root, "v")
        for verdict, want in (("FAIL", 0), (None, 0), ("PASS", 2)):
            with self.subTest(verdict=verdict):
                rec = self.record("v")
                rec["steps"][5].pop("skipped_at", None); rec["steps"][5].pop("skip_reason", None)
                rec["attempts"] = [] if verdict is None else [
                    {"run_id": rec["run"]["id"], "log_index": 0, "row_fingerprint": fi.fingerprint(entries[0]),
                     "stage": "fix-qa", "verdict": verdict, "row_timestamp": "2030-01-01T00:00:00Z",
                     "manifest_sha256": None, "captured_at": "2030-01-01T00:00:00Z"}]
                fi.atomic_write(self.root / ".dev/initiatives/v.yml", rec)
                self.assertEqual(self.skip("v", "fix-qa")[0], want)
        # a captured PASS whose row was REPLACED afterwards (B1) no longer makes the step done
        rec = self.record("v")
        rec["steps"][5].pop("skipped_at", None); rec["steps"][5].pop("skip_reason", None)
        fi.atomic_write(self.root / ".dev/initiatives/v.yml", rec)
        self.log("v", [self.row("fix-qa", "FORGE_DONE: fix-qa — d", delivery="delivery-other")])
        self.assertEqual(self.skip("v", "fix-qa")[0], 0)

    def test_a_confirmation_names_its_row_by_fingerprint(self):
        self.cli("start", "--slug", "c", "--kind", "build", "--title", "C")
        self.log("c", [self.row("incorporate", "FORGE_BLOCKED: incorporate — b")])
        self.assertEqual(self.cli("step", "done", "--slug", "c", "--step", "incorporate")[0], 0)
        step = next(s for s in self.record("c")["steps"] if s["id"] == "incorporate")
        self.assertEqual(step["confirmed_fingerprint"], fi.fingerprint(fi.read_log(self.root, "c")[0][0]))
        self.assertEqual(self.skip("c", "incorporate")[0], 2)                           # confirmed: done
        self.log("c", [self.row("incorporate", "FORGE_BLOCKED: incorporate — b", delivery="delivery-new")])
        self.assertEqual(self.skip("c", "incorporate")[0], 0)                           # replaced row: not done


class SizeCap(Base):
    def test_a_write_over_the_read_cap_is_refused_and_the_last_record_kept(self):
        # F6: a schema-valid 24-step plan with legal task arrays can exceed 64 KiB; the writer refuses it
        # before replacing the last valid record, so writer and reader never disagree.
        flat = [v for n in range(22) for v in ("--task", "t%02d=%s" % (n, "x" * 120))]
        self.assertEqual(self.cli("start", "--slug", "big", "--kind", "adhoc", "--title", "B", "--end-result", "E",
                                  *flat)[0], 0)
        before = (self.root / ".dev/initiatives/big.yml").read_bytes()
        many = [v for n in range(24) for v in ("--task", "k%02d=%s" % (n, "y" * 120))]
        last = None
        for n in range(22):
            rc, out, err = self.cli("task", "set", "--slug", "big", "--step", "t%02d" % n, *many)
            if "over the 65536 byte cap" in err:
                last = n
                break
            before = (self.root / ".dev/initiatives/big.yml").read_bytes()
        self.assertIsNotNone(last, "the cap was never reached")
        self.assertEqual(rc, 0)                                                             # task set: WARN, exit 0
        self.assertEqual((self.root / ".dev/initiatives/big.yml").read_bytes(), before)    # last valid record kept
        self.assertLessEqual(len(before), fi.MAX_BYTES)
        self.assertIsNotNone(fi.load_record(self.root, "big")[0])                          # still readable
        rc, _, err = self.cli("step", "add", "--slug", "big", "--id", "z", "--title", "z" * 120)
        self.assertIn(rc, (0, 2))
        self.assertIsNotNone(fi.load_record(self.root, "big")[0])


class Tasks(Base):
    def setUp(self):
        super().setUp()
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")

    def coding(self):
        return next(s for s in self.record("p")["steps"] if s["id"] == "coding")

    def test_declare_noop_refuse_replace(self):
        args = ("task", "set", "--slug", "p", "--step", "coding", "--noun", "commit group", "--task", "g1=One", "--task", "g2=Two")
        self.assertIn("DECLARED 2", self.cli(*args)[1])
        self.assertIn("UNCHANGED", self.cli(*args)[1])
        self.cli("task", "done", "--slug", "p", "--step", "coding", "--task", "g1")
        before = (self.root / ".dev/initiatives/p.yml").read_bytes()
        rc, _, err = self.cli("task", "set", "--slug", "p", "--step", "coding", "--task", "g1=One", "--task", "g3=Three")
        self.assertEqual(rc, 0)
        self.assertIn("refused without --replace", err)
        self.assertEqual((self.root / ".dev/initiatives/p.yml").read_bytes(), before)
        self.assertEqual(self.cli("task", "set", "--slug", "p", "--step", "coding", "--replace",
                                  "--task", "g1=One", "--task", "g3=Three")[0], 0)
        tasks = self.coding()["tasks"]
        self.assertEqual([t["id"] for t in tasks], ["g1", "g3"])
        self.assertIsNotNone(tasks[0]["done_at"])                                         # ticked g1 kept
        self.assertEqual(self.coding()["task_noun"], "commit group")
        self.assertEqual(self.coding()["tasks_declared_by"], "orchestrator")

    def test_every_refusal_is_one_warn_and_exit_zero(self):
        for args in (("task", "done", "--slug", "nope", "--step", "coding", "--task", "g1"),
                     ("task", "done", "--slug", "p", "--step", "nope", "--task", "g1"),
                     ("task", "done", "--slug", "p", "--step", "coding", "--task", "g9"),
                     ("task", "set", "--slug", "p", "--step", "coding", "--task", "BAD ID=x"),
                     ("task", "set", "--slug", "p", "--step", "pr", "--task", "g1=x")):
            with self.subTest(args=args):
                rc, out, err = self.cli(*args)
                self.assertEqual(rc, 0)
                self.assertEqual(err.count("WARN"), 1, err)

    def test_worker_needs_an_open_owned_row_on_a_claimed_stage(self):
        rc, _, err = self.cli("task", "set", "--slug", "p", "--step", "coding", "--task", "g1=One", caller="claude-sonnet")
        self.assertIn("has no open row", err)
        self.log("p", [self.row("coding", to="claude-sonnet")])
        self.assertIn("DECLARED", self.cli("task", "set", "--slug", "p", "--step", "coding", "--task", "g1=One",
                                           caller="claude-sonnet")[1])
        self.assertEqual(self.coding()["tasks_declared_by"], "claude-sonnet")
        self.log("p", [self.row("coding", to="claude-sonnet", session="other", inc="1")])       # not an owner
        self.assertIn("has no open row", self.cli("task", "done", "--slug", "p", "--step", "coding", "--task", "g1",
                                                   caller="claude-sonnet")[2])
        self.log("p", [self.row("coding", "FORGE_DONE: coding — x", to="claude-sonnet")])      # closed
        self.assertIn("has no open row", self.cli("task", "done", "--slug", "p", "--step", "coding", "--task", "g1",
                                                   caller="claude-sonnet")[2])

    def test_a_busy_lock_is_one_warn_and_exit_zero(self):
        with fi.locked(self.root, "p"):
            started = time.monotonic()
            rc, _, err = self.cli("task", "done", "--slug", "p", "--step", "coding", "--task", "g1")
            self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(rc, 0)
        self.assertIn("lock for p is busy", err)

    def test_parallel_ticks_both_land(self):
        self.cli("task", "set", "--slug", "p", "--step", "coding", "--task", "g1=One", "--task", "g2=Two")
        procs = [subprocess.Popen([sys.executable, str(ROOT / "lib/forge_initiative.py"), "--root", str(self.root),
                                   "--session", "forgetoolkit", "--incarnation", INC, "task", "done", "--slug", "p",
                                   "--step", "coding", "--task", t], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for t in ("g1", "g2")]
        for p in procs:
            p.communicate(timeout=20)
        self.assertTrue(all(t["done_at"] for t in self.coding()["tasks"]))


class Prs(Base):
    def test_url_parsing_identity_and_mismatch(self):
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")
        self.assertEqual(self.cli("pr", "--slug", "p", "--url", "https://github.com/o/r/pull/12", "--state", "open")[0], 0)
        self.assertEqual(self.cli("pr", "--slug", "p", "--repo", "x/y", "--number", "12", "--state", "merged")[0], 0)
        self.assertEqual(self.cli("pr", "--slug", "p", "--url", "https://github.com/o/r/pull/12", "--state", "merged")[0], 0)
        self.assertEqual(sorted((p["repo"], p["number"], p["state"]) for p in self.record("p")["prs"]),
                         [("o/r", 12, "merged"), ("x/y", 12, "merged")])
        self.assertEqual(self.cli("pr", "--slug", "p", "--url", "https://github.com/o/r/pull/12", "--number", "13",
                                  "--state", "open")[0], 2)
        self.assertEqual(self.cli("pr", "--slug", "p", "--url", "http://github.com/o/r/pull/1", "--state", "open")[0], 2)
        self.assertEqual(self.cli("pr", "--slug", "p", "--url", "https://github.com/o/r/pull/1", "--state", "draft")[0], 2)
        run_id = self.record("p")["run"]["id"]
        self.assertEqual(self.cli("pr-list", "--slug", "p")[1].splitlines(), ["run\t" + run_id, "o/r\t12", "x/y\t12"])

    def test_a_refresh_result_for_an_old_run_is_discarded(self):
        # S3 (R3): pr-refresh writes with --run-id; a new run (or an unrecorded pair) discards it.
        self.cli("start", "--slug", "p", "--kind", "build", "--title", "P")
        self.cli("pr", "--slug", "p", "--repo", "o/r", "--number", "7", "--state", "open")
        old = self.record("p")["run"]["id"]
        self.assertEqual(self.cli("pr", "--slug", "p", "--repo", "o/r", "--number", "7", "--state", "merged",
                                  "--run-id", old)[0], 0)
        self.assertEqual(self.record("p")["prs"][0]["state"], "merged")
        time.sleep(1.05)
        self.cli("start", "--new-run", "--slug", "p", "--kind", "build", "--title", "P")
        before = (self.root / ".dev/initiatives/p.yml").read_bytes()
        rc, _, err = self.cli("pr", "--slug", "p", "--repo", "o/r", "--number", "7", "--state", "closed", "--run-id", old)
        self.assertEqual(rc, 0)
        self.assertIn("WARN: run changed during refresh; result discarded", err)
        self.assertEqual((self.root / ".dev/initiatives/p.yml").read_bytes(), before)
        new = self.record("p")["run"]["id"]
        self.assertIn("result discarded", self.cli("pr", "--slug", "p", "--repo", "o/r", "--number", "8",
                                                   "--state", "open", "--run-id", new)[2])   # never adds a pair
        self.assertEqual(self.record("p")["prs"], [])


class Scaffold(Base):
    def scaffold(self, slug, stage, session="forgetoolkit", inc=INC, ts="2030-01-01T00:00:00Z", delivery=""):
        # cmd_log appends the row before it calls scaffold, and passes that row's anchor fields: do the same.
        entries = fi.log_rows(self.root, slug)
        self.log(slug, entries + [self.row(stage, session=session, inc=inc, ts=ts, delivery=delivery or None)])
        out = fi.Out()
        fi.scaffold(self.root, slug, stage, session, inc, ts, out, to="claude-opus", delivery_id=delivery)
        return out

    def test_the_scaffolded_run_starts_at_its_own_row(self):
        self.log("m", [self.row("proposal", "FORGE_DONE: proposal — x", ts="2030-01-01T00:00:00Z")])
        self.scaffold("m", "qa", ts="2030-01-01T00:00:00Z")                             # same second, index 1
        run = self.record("m")["run"]
        self.assertEqual(run["log_floor"], 1)
        entries, _ = fi.read_log(self.root, "m")
        self.assertEqual(run["log_anchor"], fi.fingerprint(entries[0]))
        self.assertEqual([n for n, _ in fi.run_rows(self.record("m"), entries)], [1])
        out = fi.Out()
        fi.scaffold(self.root, "missing-row", "proposal", "forgetoolkit", INC, "2030-01-01T00:00:00Z", out)
        self.assertIn("its row is not in the slug log", out.err[0])
        self.assertFalse((self.root / ".dev/initiatives/missing-row.yml").exists())

    def test_scaffold_finds_its_exact_row_never_a_lookalike(self):
        # Round 5 B1: a same-second row of the same stage and owner with ANOTHER delivery is not this
        # row; the record's floor is this row's own index. Two identical rows are ambiguous: no record.
        self.log("d", [self.row("proposal", None, delivery="delivery-mine"),
                       self.row("proposal", None, delivery="delivery-other")])
        out = fi.Out()
        fi.scaffold(self.root, "d", "proposal", "forgetoolkit", INC, "2030-01-01T00:00:00Z", out,
                    to="claude-opus", delivery_id="delivery-mine")
        self.assertEqual(self.record("d")["run"]["log_floor"], 0)
        self.log("e", [self.row("proposal", None), self.row("proposal", None)])
        out = fi.Out()
        fi.scaffold(self.root, "e", "proposal", "forgetoolkit", INC, "2030-01-01T00:00:00Z", out, to="claude-opus")
        self.assertIn("ambiguous (2 identical rows)", out.err[0])
        self.assertFalse((self.root / ".dev/initiatives/e.yml").exists())

    def test_new_record_skips_earlier_template_steps_and_selects_only_when_nothing_is_live(self):
        self.scaffold("a", "proposal")
        self.assertEqual(self.selected()["slug"], "a")
        out = self.scaffold("b", "qa")
        self.assertEqual(self.selected()["slug"], "a")
        self.assertIn("WARN: b planned; selection stays on a", out.err[0])
        rec = self.record("b")
        self.assertEqual([s["id"] for s in rec["steps"] if s.get("skip_reason") == "started at qa"],
                         ["proposal", "review", "incorporate", "implementation", "impl-review", "coding"])
        self.assertEqual(rec["run"]["started_at"], "2030-01-01T00:00:00Z")
        self.assertEqual(rec["title"], "b")
        self.scaffold("c", "fix-code")
        self.assertEqual([s["id"] for s in self.record("c")["steps"] if s.get("skip_reason") == "started at fix-code"],
                         ["reproduce", "investigate", "plan", "plan-review"])

    def test_existing_record_inserts_unskips_and_never_selects(self):
        self.cli("start", "--slug", "f", "--kind", "fix", "--title", "F")
        self.cli("start", "--slug", "other", "--kind", "build", "--title", "O", "--select")
        rec = self.record("f")
        rec["steps"] = [s for s in rec["steps"] if s["id"] != "reproduce"]
        fi.atomic_write(self.root / ".dev/initiatives/f.yml", rec)
        self.cli("close", "--slug", "other", "--reason", "parked")                       # nothing live now
        self.scaffold("f", "fix-reproduce")
        self.assertEqual(self.record("f")["steps"][0]["id"], "reproduce")
        self.assertEqual(self.selected()["slug"], "other")                               # 1b: never selected
        self.cli("step", "skip", "--slug", "f", "--step", "reproduce", "--reason", "x")
        self.scaffold("f", "fix-reproduce")
        self.assertNotIn("skipped_at", self.record("f")["steps"][0])

    def test_foreign_rows_and_closed_records_change_nothing(self):
        self.cli("start", "--slug", "f", "--kind", "fix", "--title", "F")
        before = (self.root / ".dev/initiatives/f.yml").read_bytes()
        self.scaffold("f", "fix-reproduce", session="sibling", inc="42")
        self.assertEqual((self.root / ".dev/initiatives/f.yml").read_bytes(), before)
        self.cli("close", "--slug", "f", "--reason", "done")
        closed = (self.root / ".dev/initiatives/f.yml").read_bytes()
        self.scaffold("f", "fix-reproduce")
        self.assertEqual((self.root / ".dev/initiatives/f.yml").read_bytes(), closed)

    def test_non_template_stages_no_incarnation_and_busy_lock(self):
        self.scaffold("s", "sync-main")
        self.scaffold("s", "fix-scout")
        self.assertFalse((self.root / ".dev/initiatives/s.yml").exists())
        self.assertIn("no session incarnation", self.scaffold("t", "proposal", inc="").err[0])
        with fi.locked(self.root, "u"):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = fi.main(["--root", str(self.root), "--session", "forgetoolkit", "--incarnation", INC,
                              "scaffold", "--slug", "u", "--stage", "proposal", "--ts", "2030-01-01T00:00:00Z"])
        self.assertEqual((rc, out.getvalue()), (0, ""))
        self.assertIn("WARN: initiative scaffold for u not written", err.getvalue())
        self.assertFalse((self.root / ".dev/initiatives/u.yml").exists())


class PlanCheck(Base):
    def check(self, slug, stage, session="forgetoolkit", inc=INC):
        return fi.plan_check(self.root, slug, stage, session, inc)

    def test_registered_exempt_and_template_stages_always_pass(self):
        for stage in sorted(fi.registered_stages()) + list(fi.EXEMPT):
            with self.subTest(stage=stage):
                self.assertEqual(self.check("none", stage), (True, 0, []))
        self.assertEqual(self.check("nobuild", "impl-revise"), (True, 0, []))     # unregistered template stage
        self.assertFalse(self.check("nobuild", "impl-revisit")[0])                # a stage no template has

    def run_printed(self, lines, **subs):
        """Run the first printed command (placeholders filled), as the operator would."""
        line = next(l.strip() for l in lines if l.strip().startswith("~/bin/forge-bridge initiative "))
        for key, value in subs.items():
            line = line.replace(key, value)
        import shlex
        args = shlex.split(line)[2:]
        return self.cli(*args)

    def test_each_requirement_and_its_printed_command(self):
        # S15 (R3) requirements 1-7; every printed command is accepted by cmd_initiative as printed.
        ok, number, lines = self.check("adhoc", "adhoc")
        self.assertEqual((ok, number), (False, 1))
        self.assertIn("re-run the same log/dispatch with --slug <descriptive-slug>", "\n".join(lines))
        self.assertEqual(self.run_printed(lines, **{"<descriptive-slug>": "fix-docs", '"..."': "D",
                                                     "<id>": "s1", "<title>": "Do"})[0], 0)
        self.assertEqual(self.check("fix-docs", "adhoc"), (True, 0, []))
        ok, number, lines = self.check("x", "adhoc")                                   # 2: no record
        self.assertEqual(number, 2)
        self.assertEqual(self.run_printed(lines, **{'"..."': "X", "<id>": "s1", "<title>": "Do"})[0], 0)
        self.assertEqual(self.check("x", "adhoc")[0], True)
        (self.root / ".dev/initiatives/broken.yml").write_text("schema: nope\n")       # 2: invalid
        ok, number, lines = self.check("broken", "adhoc")
        self.assertEqual(number, 2)
        self.assertIn("initiative check --slug broken", "\n".join(lines))
        self.cli("close", "--slug", "x", "--reason", "done")                            # 3: closed
        ok, number, lines = self.check("x", "adhoc")
        self.assertEqual(number, 3)
        self.assertEqual(self.run_printed(lines)[0], 0)                                  # resume --reopen
        self.assertTrue(self.check("x", "adhoc")[0])
        self.cli("pr", "--slug", "x", "--repo", "o/r", "--number", "1", "--state", "merged")   # 4: PR merged
        ok, number, lines = self.check("x", "adhoc")
        self.assertEqual(number, 4)
        time.sleep(1.05)
        self.assertEqual(self.run_printed(lines, **{'"..."': "X", "<id>": "s1", "<title>": "Do"})[0], 0)
        self.assertTrue(self.check("x", "adhoc")[0])
        ok, number, lines = self.check("x", "adhoc", inc="1900000000")                  # 5: earlier/other owner
        self.assertEqual(number, 5)
        self.assertFalse(self.check("x", "adhoc", session="sibling")[0])
        self.assertEqual(self.cli(*__import__("shlex").split(
            next(l.strip() for l in lines if "resume" in l))[2:], inc="1900000000")[0], 0)
        self.assertTrue(self.check("x", "adhoc", inc="1900000000")[0])
        rec = self.record("x")                                                            # 6: boundary lost
        rec["run"]["log_floor"], rec["run"]["log_anchor"] = 3, "sha256:" + "0" * 64
        fi.atomic_write(self.root / ".dev/initiatives/x.yml", rec)
        ok, number, lines = self.check("x", "adhoc")
        self.assertEqual(number, 6)
        time.sleep(1.05)
        self.assertEqual(self.run_printed(lines, **{'"..."': "X", "<id>": "s1", "<title>": "Do"})[0], 0)
        self.assertTrue(self.check("x", "adhoc")[0])
        good = (self.root / ".dev/proposals/x/forge-log.yml")                            # 6: UNREADABLE log
        good.parent.mkdir(parents=True, exist_ok=True)
        saved = good.read_bytes() if good.exists() else None
        good.write_text("entries: [unclosed\n")
        ok, number, lines = self.check("x", "adhoc")
        self.assertEqual(number, 6)
        text = "\n".join(lines)
        self.assertIn("is unusable evidence: slug log does not parse", text)
        self.assertIn(str(good), text)
        self.assertNotIn("--new-run", text)                       # a new run cannot start from it either
        self.assertEqual(self.run_printed(lines)[0], 1)           # check, as printed: reports INVALID log
        self.assertIn("INVALID log for x", self.run_printed(lines)[1])
        self.assertEqual(self.cli("start", "--new-run", "--slug", "x", "--kind", "adhoc", "--title", "X",
                                  "--end-result", "E", "--step", "s1=Do:adhoc")[0], 2)   # why --new-run is not offered
        good.unlink() if saved is None else good.write_bytes(saved)                      # restore valid evidence
        self.assertTrue(self.check("x", "adhoc")[0])
        ok, number, lines = self.check("x", "review-docs")                              # 7: unclaimed
        self.assertEqual(number, 7)
        self.assertEqual(self.run_printed(lines, **{"<id>": "rd", '"..."': '"Review docs"'})[0], 0)
        self.assertTrue(self.check("x", "review-docs")[0])
        self.cli("step", "skip", "--slug", "x", "--step", "rd", "--reason", "later")    # 7: skipped claim
        ok, number, lines = self.check("x", "review-docs")
        self.assertEqual(number, 7)
        self.assertIn("step unskip --slug x --step rd", "\n".join(lines))
        self.assertEqual(self.run_printed(lines)[0], 0)
        self.assertTrue(self.check("x", "review-docs")[0])
        self.cli("start", "--slug", "par", "--kind", "build", "--title", "P")
        self.assertIn("Follow-up on par?", self.check("par-review", "adhoc")[2][0])

    def test_a_fresh_run_of_a_build_or_fix_record_still_claims_the_stage(self):
        # Round 5 B4: the printed --new-run carries the claimed custom stage for every kind.
        for kind in ("build", "fix"):
            with self.subTest(kind=kind):
                slug = "k-" + kind
                self.cli("start", "--slug", slug, "--kind", kind, "--title", "K")
                self.cli("pr", "--slug", slug, "--repo", "o/r", "--number", "9", "--state", "merged")
                ok, number, lines = self.check(slug, "docs-pass")
                self.assertEqual(number, 4)
                self.assertIn('--step "<id>=<title>:docs-pass"', "\n".join(lines))
                time.sleep(1.05)
                self.assertEqual(self.run_printed(lines, **{'"..."': "K", "<id>": "d1", "<title>": "Docs"})[0], 0)
                self.assertTrue(self.check(slug, "docs-pass")[0])


class Capture(Base):
    def manifest(self, text="verdict: PASS\n", when=2000000000):
        manifest = self.root / ".dev/qa/v/fix-manifest.yaml"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(text)
        os.utime(manifest, (when, when))
        return manifest

    def ident(self, slug, stage, ts, delivery="", session="forgetoolkit", inc=INC):
        return fi.identify(self.root, slug, stage, ts, session, inc, delivery)

    def test_capture_is_bound_to_run_and_index_once_and_nudge_names_the_next_step(self):
        self.cli("start", "--slug", "v", "--kind", "fix", "--title", "V")
        ts = "2030-01-01T00:00:00Z"
        self.log("v", [self.row("fix-qa", "FORGE_DONE: fix-qa — done", ts=ts)])
        self.manifest()
        out = fi.Out()
        n, fp = self.ident("v", "fix-qa", ts)
        fi.capture(self.root, "v", ts, "fix-qa", out, n, fp)
        fi.capture(self.root, "v", ts, "fix-qa", out, n, fp)
        run_id = self.record("v")["run"]["id"]
        attempts = self.record("v")["attempts"]
        self.assertEqual([(a["run_id"], a["log_index"], a["row_fingerprint"], a["stage"], a["verdict"]) for a in attempts],
                         [(run_id, 0, fp, "fix-qa", "PASS")])
        self.manifest(when=1000000000)
        self.log("v", [self.row("fix-qa", "FORGE_DONE: fix-qa — done", ts=ts),
                       self.row("fix-qa-retry", "FORGE_DONE: fix-qa-retry — d", ts=ts)])
        fi.capture(self.root, "v", ts, "fix-qa-retry", out, *self.ident("v", "fix-qa-retry", ts))
        self.assertEqual(self.record("v")["attempts"][-1]["note"], "manifest predates attempt")
        self.assertEqual(self.record("v")["attempts"][-1]["log_index"], 1)
        self.log("v", fi.log_rows(self.root, "v") + [self.row("fix-qa", "FORGE_DONE: fix-qa — d",
                                                              ts="2030-01-02T00:00:00Z", session="x", inc="1")])
        with self.assertRaises(fi.Invalid):                                              # a foreign row: nothing
            fi.capture(self.root, "v", "2030-01-02T00:00:00Z", "fix-qa", out,
                       *self.ident("v", "fix-qa", "2030-01-02T00:00:00Z", session="x", inc="1"))
        self.assertEqual(len(self.record("v")["attempts"]), 2)
        self.cli("start", "--slug", "a", "--kind", "adhoc", "--title", "A", "--end-result", "E", "--task", "t1=One",
                 "--task", "t2=Two")
        self.cli("step", "done", "--slug", "a", "--step", "t1")
        out = fi.Out()
        fi.nudge(self.root, "a", out)
        self.assertIn("next step of a is t2", out.err[0])
        self.assertIn("initiative step done --slug a --step t2", out.err[0])
        out = fi.Out()
        fi.nudge(self.root, "v", out)
        self.assertEqual(out.err, [])                                                    # not adhoc: silent

    def test_reads_are_bounded_and_refusals_write_nothing(self):
        # S17 (R3, F8; round 5 B5): manifest over 64 KiB, log over 4 MiB -> no attempt, exit 4 and the
        # cause on stdout (the bridge turns it into its ONE WARN) — the same result for both.
        self.cli("start", "--slug", "v", "--kind", "fix", "--title", "V")
        ts = "2030-01-01T00:00:00Z"
        self.log("v", [self.row("fix-qa", "FORGE_DONE: fix-qa — done", ts=ts)])
        n, fp = self.ident("v", "fix-qa", ts)
        args = ("capture", "--slug", "v", "--stage", "fix-qa", "--row-ts", ts, "--row-index", str(n), "--row-fp", fp)
        self.manifest("verdict: PASS\n#" + "x" * 70000 + "\n")
        before = (self.root / ".dev/initiatives/v.yml").read_bytes()
        rc, out, err = self.cli(*args)
        self.assertEqual(rc, 4)                    # a capture that was due but could not be made exits 4
        self.assertIn("NOT CAPTURED: fix manifest", out)
        self.assertIn("exceeds the 65536 byte cap", out)
        self.assertEqual(err, "")
        self.assertEqual((self.root / ".dev/initiatives/v.yml").read_bytes(), before)
        self.manifest()
        log = self.root / ".dev/proposals/v/forge-log.yml"
        log.write_text(log.read_text() + "#" + "x" * (4 * 1024 * 1024) + "\n")
        rc, out, err = self.cli(*args)
        self.assertEqual(rc, 4)
        self.assertIn("NOT CAPTURED: slug log", out)
        self.assertIn("exceeds the 4194304 byte cap", out)
        self.assertEqual((self.root / ".dev/initiatives/v.yml").read_bytes(), before)
        rc, out, _ = self.cli("capture", "--slug", "v", "--stage", "fix-qa", "--row-ts", ts)   # no identity
        self.assertEqual((rc, "the closed row was not identified" in out), (4, True))

    def test_the_exact_closed_row_is_credited_never_a_replacement(self):
        # Round 5 B1: duplicate same-second rows, a replacement between the identity read and the
        # lock, and a replacement after the capture (the projection then credits nothing).
        self.cli("start", "--slug", "v", "--kind", "fix", "--title", "V")
        ts = "2030-01-01T00:00:00Z"
        self.manifest()
        self.log("v", [self.row("fix-qa", "FORGE_DONE: fix-qa — a", ts=ts, delivery="delivery-a"),
                       self.row("fix-qa", "FORGE_DONE: fix-qa — b", ts=ts, delivery="delivery-b")])
        with self.assertRaises(fi.Invalid):                                            # ambiguous without a delivery
            self.ident("v", "fix-qa", ts)
        n, fp = self.ident("v", "fix-qa", ts, delivery="delivery-b")
        self.assertEqual(n, 1)
        rows = fi.log_rows(self.root, "v")
        rows[1] = self.row("fix-qa", "FORGE_DONE: fix-qa — c", ts=ts, delivery="delivery-c")   # replaced before the lock
        self.log("v", rows)
        out = fi.Out()
        with self.assertRaises(fi.Invalid) as raised:
            fi.capture(self.root, "v", ts, "fix-qa", out, n, fp, "delivery-b")
        self.assertIn("is no longer the row closed", str(raised.exception))
        self.assertEqual(self.record("v")["attempts"], [])
        n, fp = self.ident("v", "fix-qa", ts, delivery="delivery-c")
        fi.capture(self.root, "v", ts, "fix-qa", out, n, fp, "delivery-c")
        self.assertEqual(len(self.record("v")["attempts"]), 1)
        entries, _ = fi.read_log(self.root, "v")
        step = self.record("v")["steps"][5]
        self.assertTrue(fi.step_held(self.record("v"), entries, step)[0])            # credited while it stands
        rows[1] = self.row("fix-qa", "FORGE_DONE: fix-qa — d", ts=ts, delivery="delivery-d")   # replaced AFTER
        self.log("v", rows)
        entries, _ = fi.read_log(self.root, "v")
        self.assertFalse(fi.step_held(self.record("v"), entries, self.record("v")["steps"][5])[0])

    def test_a_new_run_between_read_and_lock_writes_nothing(self):
        self.cli("start", "--slug", "v", "--kind", "fix", "--title", "V")
        ts = "2030-01-01T00:00:00Z"
        self.log("v", [self.row("fix-qa", "FORGE_DONE: fix-qa — done", ts=ts)])
        self.manifest()
        real = fi.locked

        @contextlib.contextmanager
        def racing(root, slug, wait=fi.LOCK_WAIT_S):
            fi.locked = real                       # the racing start takes the real lock
            time.sleep(1.05)
            self.cli("start", "--new-run", "--slug", "v", "--kind", "fix", "--title", "V")
            with real(root, slug, wait):
                yield
        n, fp = fi.identify(self.root, "v", "fix-qa", ts, "forgetoolkit", INC)
        fi.locked = racing
        try:
            out = fi.Out()
            with self.assertRaises(fi.Invalid) as raised:
                fi.capture(self.root, "v", ts, "fix-qa", out, n, fp)
        finally:
            fi.locked = real
        self.assertIn("is not a fix-qa run row of this run", str(raised.exception))   # the new run starts past it
        self.assertEqual(self.record("v")["attempts"], [])


class Settles(Base):
    """cc-progress-bar-settles W1-W8: quick tier, the shared classifier, confirmations, settled-run
    skips, response-check, show and close. Fixtures are synthetic."""

    T = ["2030-01-01T00:%02d:00Z" % n for n in range(60)]

    def merge(self, slug, close=False):
        rec = self.record(slug)
        rec["prs"] = [{"repo": "o/r", "number": 3, "url": "https://github.com/o/r/pull/3", "state": "merged",
                       "recorded_at": "2030-01-01T01:00:00Z"}]
        if close:
            rec["status"], rec["closed_reason"] = "closed", "merged"
        fi.atomic_write(self.root / (".dev/initiatives/%s.yml" % slug), rec)

    def built(self, slug, last):
        """A build record whose proposal..coding closed FORGE_DONE, then `last` (stage, response) rows."""
        self.cli("start", "--slug", slug, "--kind", "build", "--title", slug.upper())
        stages = ("proposal", "review", "incorporate", "implementation", "impl-review", "coding")
        rows = [self.row(s, "FORGE_DONE: %s — x" % s, ts=self.T[n]) for n, s in enumerate(stages)]
        rows += [self.row(stage, response, ts=self.T[10 + n]) for n, (stage, response) in enumerate(last)]
        self.log(slug, rows)
        return rows

    def skip(self, slug, sid):
        return self.cli("step", "skip", "--slug", slug, "--step", sid, "--reason", "not needed")

    def test_w1_quick_tier_skips_fix_qa_and_a_logged_row_unskips_it(self):
        self.assertEqual(self.cli("start", "--slug", "q", "--kind", "fix", "--title", "Q", "--tier", "quick")[0], 0)
        fq = lambda: next(s for s in self.record("q")["steps"] if s["id"] == "fix-qa")
        self.assertEqual((fq().get("skip_reason"), bool(fq().get("skipped_at"))), ("quick tier", True))
        self.log("q", [self.row("fix-qa", None)])
        fi.scaffold(self.root, "q", "fix-qa", "forgetoolkit", INC, "2030-01-01T00:00:00Z", fi.Out(), to="claude-opus")
        self.assertNotIn("skipped_at", fq())
        self.assertNotIn("skip_reason", fq())
        self.assertEqual(self.record("q")["steps"][1].get("skip_reason"), "quick tier")      # the rest unchanged
        self.assertEqual(self.cli("start", "--slug", "full", "--kind", "fix", "--title", "F")[0], 0)
        self.assertEqual([s.get("skip_reason") for s in self.record("full")["steps"]],
                         ["not requested", None, None, None, None, None, None])
        sub = next(x for x in fi.build_parser()._actions if x.__class__.__name__ == "_SubParsersAction")
        self.assertIn("fix-qa", sub.choices["start"].format_help())

    def test_w2_the_writer_classifies_the_corpus_and_capture_accepts_only_done(self):
        for case in RESPONSES["responses"]:
            with self.subTest(response=case["response"]):
                self.assertEqual(fi.classify_response(case["response"]), case["class"])
                self.assertEqual(fi.done_message(case["response"]), case["message"])
        self.assertIsNone(fi.classify_response(None))
        self.cli("start", "--slug", "v", "--kind", "fix", "--title", "V")
        manifest = self.root / ".dev/qa/v/fix-manifest.yaml"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text("verdict: PASS\n")
        os.utime(manifest, (2000000000, 2000000000))
        for n, case in enumerate(RESPONSES["responses"]):
            with self.subTest(capture=case["response"]):
                ts = self.T[n]
                self.log("v", [self.row("fix-qa", case["response"], ts=ts)])
                rec = self.record("v")
                rec["attempts"] = []
                fi.atomic_write(self.root / ".dev/initiatives/v.yml", rec)
                idx, fp = fi.identify(self.root, "v", "fix-qa", ts, "forgetoolkit", INC)
                if case["class"] == "done":
                    fi.capture(self.root, "v", ts, "fix-qa", fi.Out(), idx, fp)
                    self.assertEqual([a["verdict"] for a in self.record("v")["attempts"]], ["PASS"])
                else:
                    with self.assertRaises(fi.Invalid) as raised:
                        fi.capture(self.root, "v", ts, "fix-qa", fi.Out(), idx, fp)
                    self.assertIn("log index 0 did not close with a done result", str(raised.exception))
                    self.assertEqual(self.record("v")["attempts"], [])

    def test_w3_step_done_binds_the_newest_closed_row_and_holds_past_a_note(self):
        self.cli("start", "--slug", "c", "--kind", "build", "--title", "C")
        rows = [self.row("coding", "FORGE_ERROR: coding — group 2 failed", ts=self.T[1]),
                self.row("coding", "continuation 2 committed", ts=self.T[2])]
        self.log("c", rows)
        self.assertEqual(self.cli("step", "done", "--slug", "c", "--step", "coding")[0], 0)
        coding = next(s for s in self.record("c")["steps"] if s["id"] == "coding")
        self.assertEqual(coding["confirmed_index"], 1)                                   # binding unchanged
        self.assertEqual(fi.step_held(self.record("c"), fi.read_log(self.root, "c")[0], coding), (True, 0))
        self.log("c", rows + [self.row("coding", "FORGE_ERROR: coding — group 3 failed", ts=self.T[3])])
        self.assertEqual(fi.step_held(self.record("c"), fi.read_log(self.root, "c")[0], coding), (False, 2))

    def test_w3b_a_bool_or_non_int_confirmed_index_never_confirms(self):
        # True == 1 in Python: without the _is_index guard (which rejects bool) True would confirm row 1.
        case = {"step": "incorporate", "rows": [["incorporate", "FORGE_BLOCKED: incorporate — a"],
                                                ["incorporate", "FORGE_BLOCKED: incorporate — b"]], "confirm_at": 1}
        record, entries, step = sequence_case(case)
        self.assertEqual(fi.step_held(record, entries, step), (True, 1))                  # control: the int confirms
        for bad in (True, None, "1", 1.0):
            with self.subTest(confirmed_index=bad):
                step["confirmed_index"] = bad
                self.assertEqual(fi.step_held(record, entries, step), (False, 1))

    def test_w4_skip_on_a_settled_record_refuses_a_step_that_ran(self):
        self.built("m", [("qa", "FORGE_DONE: qa — issues.md")])                          # B4
        self.merge("m")
        rc, _, err = self.skip("m", "qa")
        self.assertEqual(rc, 2)
        self.assertIn("step qa is done (its attempt at log index 6)", err)
        self.assertEqual(self.skip("m", "verify")[0], 0)                                 # never reached: allowed
        self.built("g", [("qa", "FORGE_DONE: qa — x"), ("verify", "FORGE_DONE: verify — ISSUES_REMAIN")])   # B3
        self.merge("g")
        before = (self.root / ".dev/initiatives/g.yml").read_bytes()
        rc, _, err = self.skip("g", "verify")
        self.assertEqual(rc, 2)
        self.assertIn("step verify ran in this run; a settled run keeps it as a named gap (no completion recorded)", err)
        self.assertEqual((self.root / ".dev/initiatives/g.yml").read_bytes(), before)
        self.built("o", [("qa", None)])                                                  # closed, open row only
        self.cli("close", "--slug", "o", "--reason", "stopped")
        self.assertIn("ran in this run", self.skip("o", "qa")[2])
        self.built("u", [("qa", "FORGE_DONE: qa — x"), ("verify", "FORGE_DONE: verify — ISSUES_REMAIN")])   # unsettled
        self.assertEqual(self.skip("u", "verify")[0], 0)                                 # as today

    def test_w5_the_writer_holds_every_sequence_as_the_corpus_says(self):
        for case in RESPONSES["sequences"]:
            with self.subTest(case=case["name"]):
                record, entries, step = sequence_case(case)
                self.assertIs(fi.step_held(record, entries, step)[0], case["held"])

    def response_check(self, slug, stage, index, fp):
        return self.cli("response-check", "--slug", slug, "--stage", stage, "--row-index", str(index), "--row-fp", fp)

    def test_w6_response_check_warns_once_for_the_exact_uncredited_row(self):
        self.cli("start", "--slug", "b", "--kind", "build", "--title", "B")
        rows = [self.row("review", "review completed fine", ts=self.T[1]),
                self.row("verify", "verify ran clean", ts=self.T[2]),
                self.row("incorporate", "FORGE_DONE: incorporate — x", ts=self.T[3]),
                self.row("coding", "coding landed; FORGE_DONE: coding — x", ts=self.T[4]),
                self.row("adhoc", "side work done", ts=self.T[5]),
                self.row("qa", "qa ran", ts=self.T[6], session="other", inc="1"),
                self.row("implementation", "DONE (orchestrator-recorded; callback expired)", ts=self.T[7]),
                self.row("coding", "continuation 2 committed", ts=self.T[8]),
                self.row("review", " FORGE_DONE: review — leading space", ts=self.T[9])]
        self.log("b", rows)
        entries, _ = fi.read_log(self.root, "b")
        fp = [fi.fingerprint(e) for e in entries]
        before = (self.root / ".dev/initiatives/b.yml").read_bytes()
        rc, out, err = self.response_check("b", "review", 0, fp[0])
        self.assertEqual((rc, out, err.count("INITIATIVE:")), (0, "", 1), err)
        self.assertIn('INITIATIVE: b/review was closed without a done result; the bar will not credit it. Close recovered '
                      'work as "FORGE_DONE: review — <result> (recovered: <why>)".', err)
        self.assertIn("Or, if it completed: ~/bin/forge-bridge initiative step done --slug b --step review.", err)
        err = self.response_check("b", "verify", 1, fp[1])[2]
        self.assertIn("Verify needs FORGE_DONE: verify — CLEAR.", err)
        self.assertNotIn("step done", err)                                               # Verify cannot be confirmed
        err = self.response_check("b", "coding", 3, fp[3])[2]
        self.assertTrue(err.rstrip().endswith("(FORGE_DONE must come first)"), err)
        self.assertEqual(self.response_check("b", "coding", 7, fp[7])[2].count("INITIATIVE:"), 1)   # a note credits nothing
        err = self.response_check("b", "review", 8, fp[8])[2]                            # " FORGE_DONE…": not done
        self.assertEqual(err.count("INITIATIVE:"), 1, err)
        self.assertTrue(err.rstrip().endswith("(FORGE_DONE must come first)"), err)
        for args in (("review", 0, "sha256:" + "0" * 64),                                # fingerprint mismatch
                     ("incorporate", 2, fp[2]),                                          # FORGE_DONE: credited
                     ("implementation", 6, fp[6]),                                      # DONE (...): credited
                     ("adhoc", 4, fp[4]),                                                # no step claims it
                     ("qa", 5, fp[5]),                                                   # not a run row (owner)
                     ("review", 1, fp[1]),                                               # index names another stage
                     ("review", 99, fp[0])):                                             # out of range
            with self.subTest(args=args):
                self.assertEqual(self.response_check("b", *args), (0, "", ""))
                direct = fi.Out()                                                        # the CLI swallows errors;
                fi.response_check(self.root, "b", args[0], args[1], args[2], direct)     # a direct call does not
                self.assertEqual((direct.lines, direct.err), ([], []))
        self.assertEqual((self.root / ".dev/initiatives/b.yml").read_bytes(), before)    # never writes
        self.skip("b", "review")
        self.assertEqual(self.response_check("b", "review", 0, fp[0]), (0, "", ""))     # skipped step
        self.cli("close", "--slug", "b", "--reason", "done")
        self.assertEqual(self.response_check("b", "verify", 1, fp[1]), (0, "", ""))     # closed record
        self.assertEqual(self.response_check("none", "verify", 1, fp[1]), (0, "", ""))  # no record
        self.cli("start", "--slug", "f", "--kind", "fix", "--title", "F")
        self.log("f", [self.row("fix-qa", "fix-qa ran", ts=self.T[1])])
        # The bridge never runs response-check for fix-qa (BR7: capture warns there); the verdict-step hint
        # is reachable from the CLI only, and pinned here, directly.
        err = self.response_check("f", "fix-qa", 0, fi.fingerprint(fi.read_log(self.root, "f")[0][0]))[2]
        self.assertIn("Fix QA needs a passing fix-qa verdict.", err)
        self.assertNotIn("step done", err)

    def test_w7_show_prints_the_derived_standing(self):
        self.built("g", [("qa", "FORGE_DONE: qa — x"), ("verify", "FORGE_DONE: verify — ISSUES_REMAIN private-detail")])
        self.merge("g")
        rc, out, _ = self.cli("show", "--slug", "g")
        lines = out.splitlines()
        at = lines.index(next(l for l in lines if l.startswith("  - verify (Verify)")))
        self.assertEqual(lines[at + 1], "    standing: NOT HELD (terminal log index 7, FORGE_DONE) — named gap")
        self.assertIn("    standing: held (log index 0)", lines)                           # proposal
        self.assertIn("    standing: held (log index 6)", lines)                           # qa: credited by the merge
        self.assertNotIn("ISSUES_REMAIN", out)
        self.assertNotIn("private-detail", out)
        self.assertEqual(lines[-1], "the Command Center bar uses the same rules (standing above)")
        self.assertNotRegex(out, r"[0-9]+ of [0-9]+")
        # B1's record shape: an older quick fix (fix-qa not pre-skipped), closed and merged, no fix-qa row
        self.cli("start", "--slug", "f", "--kind", "fix", "--title", "F")
        for sid in ("investigate", "plan", "plan-review"):
            self.skip("f", sid)
        self.log("f", [self.row("fix-code", "FORGE_DONE: fix-code — x")])
        self.merge("f", close=True)
        lines = self.cli("show", "--slug", "f")[1].splitlines()
        at = lines.index(next(l for l in lines if l.startswith("  - fix-qa (Fix QA)")))
        self.assertEqual(lines[at + 1], "    standing: no attempt — shown skipped")
        self.assertIn("    standing: skipped", lines)                                      # reproduce
        # unsettled: no settled suffix; an open-only attempt names its row
        self.cli("start", "--slug", "u", "--kind", "build", "--title", "U")
        self.log("u", [self.row("proposal", None)])
        lines = self.cli("show", "--slug", "u")[1].splitlines()
        self.assertIn("    standing: NOT HELD (open attempt at log index 0)", lines)
        self.assertIn("    standing: no attempt", lines)
        # an unusable log: one line says why, and no step claims a standing
        self.cli("start", "--slug", "bad", "--kind", "build", "--title", "Bad")
        path = self.root / ".dev/proposals/bad/forge-log.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("entries: 5\n")
        rc, out, _ = self.cli("show", "--slug", "bad")
        self.assertEqual(rc, 0)
        self.assertIn("standing: not derived (slug log entries is not a list)", out)
        self.assertEqual(out.count("standing:"), 1)                                      # once, not per step
        self.assertNotIn("    standing:", out)
        self.assertNotRegex(out, r"[0-9]+ of [0-9]+")
        path.write_text("entries: [\n  - {timestamp: private-detail\n")                 # a YAML parse error
        out = self.cli("show", "--slug", "bad")[1]
        self.assertIn("standing: not derived (slug log does not parse)\n", out)          # the reason's head only
        self.assertNotIn("private-detail", out)
        self.assertNotIn(str(self.root), out)
        # a record with no stage step prints no standing line at all, even with an unusable log
        self.cli("start", "--slug", "plain", "--kind", "adhoc", "--title", "Plain", "--end-result", "x", "--task", "t1=T")
        path = self.root / ".dev/proposals/plain/forge-log.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("entries: 5\n")
        self.assertNotIn("standing:", self.cli("show", "--slug", "plain")[1])
        # a settled stage step never attempted but with a ticked task is a named gap (= the reader, B10)
        self.cli("start", "--slug", "tk", "--kind", "adhoc", "--title", "Tk", "--end-result", "x", "--step", "s4=Stage four:adhoc")
        rec = self.record("tk")
        rec["steps"][0]["tasks"] = [{"id": "k1", "title": "K", "done_at": self.T[2]}]
        fi.atomic_write(self.root / ".dev/initiatives/tk.yml", rec)
        self.merge("tk")
        lines = self.cli("show", "--slug", "tk")[1].splitlines()
        self.assertEqual(lines[lines.index(next(l for l in lines if l.startswith("  - s4 (Stage four)"))) + 1],
                         "    standing: no attempt — named gap")
        # the first word: anchored at the first non-space character, [A-Za-z0-9_]+, at most 24 characters
        for response, word in (("FORGE_DONE: verify — x", "FORGE_DONE"), ("  review ok", "review"), ("**Done**", "?"),
                               ("", "?"), (None, "?"), ("/private/path/file", "?"), ("x" * 40, "x" * 24)):
            with self.subTest(first_word=response):
                self.assertEqual(fi._first_word(response), word)

    def test_w8_close_changes_only_status_reason_and_updated_at(self):
        self.built("k", [("qa", "FORGE_DONE: qa — x")])
        self.cli("pr", "--slug", "k", "--repo", "o/r", "--number", "5", "--state", "merged")
        before = self.record("k")
        self.assertEqual(self.cli("close", "--slug", "k", "--reason", "merged")[0], 0)
        after = self.record("k")
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        self.assertTrue({"status", "closed_reason"} <= changed <= {"status", "closed_reason", "updated_at"}, changed)
        self.assertEqual(after["steps"], before["steps"])
        self.assertFalse(any(s.get("skipped_at") for s in fi.load_record(self.root, "k")[0]["steps"]))


STUB = """import os, runpy, sys, time
with open(os.environ["STUB_TRACE"], "a") as trace:
    trace.write(" ".join(sys.argv[1:]) + "\\n")
if "response-check" in sys.argv:
    if os.environ.get("STUB_MODE") == "sleep":
        time.sleep(10)
    if os.environ.get("STUB_MODE") == "fail":
        sys.exit(1)
sys.argv[0] = %r
runpy.run_path(%r, run_name="__main__")
"""


class BridgeLogResponse(Base):
    """cc-progress-bar-settles BR1-BR6: the real bin/forge-bridge log-response, headless, in a temp
    project root. No tmux server is reachable (a stub `tmux` that exits 1 is first on PATH and the TMUX
    variables are removed); a stub library traces every initiative process and delegates to the real one."""

    def setUp(self):
        super().setUp()
        (self.root / ".claude").mkdir()
        (self.root / ".claude/forge-project.yml").write_text("")
        self.bin = self.root / "stub-bin"
        self.bin.mkdir()
        (self.bin / "tmux").write_text("#!/bin/sh\nexit 1\n")
        (self.bin / "tmux").chmod(0o755)
        self.tmux_list = self.root / "stub-tmux-list.tsv"                                   # the bridge's own seam:
        self.tmux_list.write_text("")                                                    # no live session
        self.trace = self.root / "stub-trace.txt"
        self.stub = self.root / "stub-lib.py"
        real = str(ROOT / "lib/forge_initiative.py")
        self.stub.write_text(STUB % (real, real))

    def pending(self, slug, rows):
        """The bridge's own log shape (quoted timestamps: log-response anchors its patch on them)."""
        lines = ["pipeline: %s" % slug, "entries:"]
        for row in rows:
            for n, key in enumerate(("timestamp", "stage", "from", "to", "session", "incarnation", "response")):
                value = row.get(key) if key != "from" else "claude"
                lines.append(("  - " if n == 0 else "    ") + "%s: %s" % (key, "null" if value is None else json.dumps(str(value))))
        path = self.root / ".dev/proposals" / slug / "forge-log.yml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")

    def respond(self, slug, stage, response, stub=False, mode=""):
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE", "TMUX_SESSION")}
        env.update(PATH="%s:%s" % (self.bin, os.environ.get("PATH", "")), FORGE_WATCH_TRIGGER="0",
                   FORGE_TMUX_LIST=str(self.tmux_list),
                   STUB_TRACE=str(self.trace), STUB_MODE=mode,
                   FORGE_INITIATIVE_LIB=str(self.stub if stub else ROOT / "lib/forge_initiative.py"))
        if self.trace.exists():
            self.trace.unlink()
        started = time.monotonic()
        done = subprocess.run([str(BRIDGE), "log-response", "--slug", slug, "--stage", stage, "--response", response],
                              cwd=str(self.root), env=env, capture_output=True, text=True, timeout=60)
        calls = self.trace.read_text().splitlines() if self.trace.exists() else []
        return done.returncode, done.stdout.replace("slug=%s" % slug, "slug=X").replace("Updated: %s |" % slug, "Updated: X |"), \
            done.stderr, calls, time.monotonic() - started

    @staticmethod
    def verbs(calls):
        return [next(w for w in c.split() if w in ("identify", "response-check", "nudge", "capture")) for c in calls]

    WARNING = "closed without a done result"          # nudge/capture print other INITIATIVE: lines

    def two(self, response, stage="review"):
        """The same close on a planned (build) slug and on a plan-less slug."""
        self.cli("start", "--slug", "planned", "--kind", "build", "--title", "P")
        self.pending("planned", [self.row(stage, None)])
        self.pending("planless", [self.row(stage, None)])
        return self.respond("planned", stage, response), self.respond("planless", stage, response)

    def test_br1_prose_on_a_claimed_stage_warns_once_on_stderr_only(self):
        (rc, out, err, _, _), (rc0, out0, err0, _, _) = self.two("review completed fine")
        self.assertEqual(err.count(self.WARNING), 1, err)
        self.assertIn("INITIATIVE: planned/review was closed without a done result", err)
        self.assertEqual((rc, out), (rc0, out0))
        self.assertNotIn("INITIATIVE", out)
        self.assertNotIn(self.WARNING, err0)
        (rc, _, err, _, _), _ = self.two(" FORGE_DONE: review — leading space")           # = capture: not done
        self.assertEqual((rc, err.count(self.WARNING)), (0, 1), err)

    def test_br2_a_forge_done_close_starts_no_new_process(self):
        self.cli("start", "--slug", "planned", "--kind", "build", "--title", "P")
        self.pending("planned", [self.row("review", None)])
        rc, _, err, calls, _ = self.respond("planned", "review", "FORGE_DONE: review — ok", stub=True)
        self.assertEqual(rc, 0)
        self.assertNotIn(self.WARNING, err)
        self.assertEqual(self.verbs(calls), ["nudge"])                                    # the existing nudge only
        self.pending("planned", [self.row("review", None)])
        rc, _, err, calls, _ = self.respond("planned", "review", "DONE (orchestrator-recorded; callback expired)", stub=True)
        self.assertEqual(rc, 0)
        self.assertNotIn(self.WARNING, err)                                              # credited: silent
        self.assertEqual(self.verbs(calls), ["identify", "response-check", "nudge"])

    def test_br3_a_plan_less_slug_is_silent_and_spawns_nothing_new(self):
        self.pending("planless", [self.row("review", None)])
        rc, _, err, calls, _ = self.respond("planless", "review", "review completed fine", stub=True)
        self.assertEqual(rc, 0)
        self.assertNotIn(self.WARNING, err)
        self.assertEqual(self.verbs(calls), ["nudge"])

    def test_br4_a_stalled_check_is_cut_at_three_seconds(self):
        self.cli("start", "--slug", "planned", "--kind", "build", "--title", "P")
        self.pending("planned", [self.row("review", None)])
        rc, out, err, calls, took = self.respond("planned", "review", "review completed fine", stub=True, mode="sleep")
        self.assertEqual(rc, 0)
        self.assertIn("Updated: X |", out)
        self.assertTrue(any("response-check" in c for c in calls), calls)
        self.assertLess(took, 9.0)                                                       # the 10 s sleep was cut at 3 s

    def test_br5_a_failing_check_changes_nothing(self):
        self.cli("start", "--slug", "planned", "--kind", "build", "--title", "P")
        self.pending("planned", [self.row("review", None)])
        rc, out, err, calls, _ = self.respond("planned", "review", "review completed fine", stub=True, mode="fail")
        self.assertEqual(rc, 0)
        self.assertIn("Updated: X |", out)
        self.assertNotIn(self.WARNING, err)
        self.assertTrue(any("response-check" in c for c in calls), calls)

    def test_br6_an_ambiguous_row_is_silent(self):
        self.cli("start", "--slug", "planned", "--kind", "build", "--title", "P")
        self.pending("planned", [self.row("review", "FORGE_DONE: review — a"), self.row("review", None)])   # same ts
        rc, _, err, calls, _ = self.respond("planned", "review", "review completed fine", stub=True)
        self.assertEqual(rc, 0)
        self.assertNotIn(self.WARNING, err)
        self.assertEqual(self.verbs(calls), ["identify", "nudge"])                        # no identity: no check

    def test_br7_a_prose_fix_qa_close_keeps_only_its_capture_path(self):
        # plan Step 5c: fix-qa is outside the gate; its capture already warns, so response-check never runs.
        self.cli("start", "--slug", "fx", "--kind", "fix", "--title", "F")
        self.pending("fx", [self.row("fix-code", "FORGE_DONE: fix-code — x", ts="2030-01-01T00:01:00Z"),
                            self.row("fix-qa", None, ts="2030-01-01T00:02:00Z")])
        rc, out, err, calls, _ = self.respond("fx", "fix-qa", "fix-qa ran; see report", stub=True)
        self.assertEqual(rc, 0)
        self.assertIn("Updated: X |", out)
        self.assertNotIn("response-check", self.verbs(calls))
        self.assertEqual(self.verbs(calls)[:2], ["identify", "capture"])
        self.assertNotIn(self.WARNING, err)
        self.assertEqual(err.count("did not close with a done result"), 1, err)           # the one capture WARN


class Inventory(unittest.TestCase):
    def test_the_library_is_declared_in_both_install_paths(self):
        self.assertIn("lib/forge_initiative.py", (ROOT / "install.sh").read_text())
        self.assertIn("lib/forge_initiative.py", json.loads((ROOT / "config/orchestrator-files.json").read_text())["files"])
        done = subprocess.run([sys.executable, str(ROOT / "lib/forge_assets.py"), "check"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=1)
