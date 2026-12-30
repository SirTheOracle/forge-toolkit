"""Simulated checks for generated route documentation and read-only replay."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_routing_decide import POLICY, TREE, assets, decide


class RouteReporting(unittest.TestCase):
    def test_generated_route_table(self):
        table = subprocess.check_output([TREE / "bin/forge", "route", "--table"], text=True)
        self.assertIn("| `verify` | HIGH | `claude-opus` |", table)
        self.assertIn("Always refuses the latest QA worker", table)
        self.assertIn("| `fix-code-author` | HIGH | `claude-opus`, `codex-a` |", table)
        self.assertIn("Quick fix pins eligible Codex A", table)
        for stage in POLICY["stages"]:
            self.assertIn(f"| `{stage}` |", table)
        for relative in ("skills/forge-orchestrator/references/workflow-routes.md",
                         "skills/forge-orchestrator/SKILL.md"):
            with self.subTest(relative=relative):
                doc = (TREE / relative).read_text()
                start = doc.index("<!-- forge-route-table:begin -->")
                end_tag = "<!-- forge-route-table:end -->\n"
                end = doc.index(end_tag, start) + len(end_tag)
                self.assertEqual(doc[start:end], table)

    def test_replay_fail_closed_on_changed_decision(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            proposal = root / ".dev/proposals/sample"
            proposal.mkdir(parents=True)
            route_dir = root / ".dev/forge-routing/sample"
            route_dir.mkdir(parents=True)
            log = proposal / "forge-log.yml"
            events = root / "orchestrator-events.log"
            events.write_text(
                "HYGIENE_DECISION: pipeline=sample worker=claude-opus action=RESET_CONFIRMED"
                " event_session=fixture event_incarnation=1\n"
                "HYGIENE_DECISION: pipeline=sample worker=codex-b action=SEND_CONTINUATION"
                " event_session=fixture event_incarnation=1\n"
                "WORKER_LOW_CONTEXT: pipeline=sample worker=codex-b event_session=fixture event_incarnation=1\n"
                "WORKER_LOW_CONTEXT: pipeline=sample worker=codex-b event_session=other event_incarnation=1\n"
            )
            normal = decide("coding-author", history={"decision_id": "normal"})
            collapsed = decide("coding-author", roster=["claude-sonnet"], history={"decision_id": "collapsed"})
            superseded = decide("coding", history={"decision_id": "superseded"})
            rows = []
            for decision, response in ((normal, "FORGE_DONE: author"), (collapsed, "FORGE_DONE: coding"),
                                       (superseded, "FORGE_SUPERSEDED: retry")):
                route = {field: decision[field] for field in ("decision_id", "selected", "reason")}
                (route_dir / (decision["decision_id"] + ".json")).write_text(json.dumps(decision))
                rows.append(dict(session="fixture", incarnation=1, to=decision["selected"], route=route,
                                 stage=decision["dispatch_stage"], response=response))
            log.write_text(json.dumps({"pipeline": "sample", "input_kind": "simulated", "entries": rows}))
            before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
            result = subprocess.run([TREE / "bin/forge", "route", "replay", "--log", log, "--events", events],
                                    capture_output=True, text=True, check=True)
            report = json.loads(result.stdout)
            self.assertEqual(report["label"], "SIMULATED")
            self.assertEqual(report["superseded"], 1)
            self.assertEqual(report["workers"]["claude-sonnet"]["interchangeable"], 1)
            self.assertEqual(report["workers"]["claude-sonnet"]["size_weighted_load"], collapsed["cost"])
            self.assertEqual(report["workers"]["claude-opus"]["resets"], 1)
            self.assertEqual(report["workers"]["codex-b"]["continuations"], 1)
            self.assertEqual(report["workers"]["codex-b"]["low_headroom"], 1)
            self.assertEqual(report["tiers"]["throughput"]["forge_done"], 2)
            self.assertEqual(report["tiers"]["throughput"]["attempts"], 3)
            self.assertEqual({path: path.read_bytes() for path in root.rglob("*") if path.is_file()}, before)
            normal["reason"] = "rank:wrong"
            (route_dir / "normal.json").write_text(json.dumps(normal))
            mismatch = subprocess.run([TREE / "bin/forge", "route", "replay", "--log", log, "--events", events],
                                      capture_output=True, text=True)
            self.assertNotEqual(mismatch.returncode, 0)
            self.assertIn("routing replay mismatch normal reason", mismatch.stderr)

    def test_source_auto_records_replay_under_the_previous_release(self):
        # T-SOURCE-ROLLBACK-REPLAY: decision records written by this release for source-auto
        # stages must replay under the pre-release reporter and libraries (rollback safety).
        baseline = "0f4010c"
        with tempfile.TemporaryDirectory() as temporary:
            old = Path(temporary) / "old"
            old.mkdir()
            archive = subprocess.run(["git", "-C", str(TREE), "archive", baseline, "lib", "config"],
                                     capture_output=True)
            if archive.returncode:
                self.skipTest("baseline checkout unavailable: " + archive.stderr.decode(errors="replace")[:120])
            subprocess.run(["tar", "-x", "-C", str(old)], input=archive.stdout, check=True)
            root = Path(temporary) / "root"
            proposal = root / ".dev/proposals/sample"
            proposal.mkdir(parents=True)
            route_dir = root / ".dev/forge-routing/sample"
            route_dir.mkdir(parents=True)
            events = root / "orchestrator-events.log"
            events.write_text("")
            rows, records = [], {}
            for stage in ("adhoc", "avatar-lock-ltx23", "coding"):
                record = assets.select_route(stage, worker="auto", record=True,
                                             decision={"root": root, "slug": "sample"})
                self.assertEqual(record["status"], "selected", record)
                records[record["decision_id"]] = record
                (route_dir / (record["decision_id"] + ".json")).write_text(json.dumps(record))
                route = {field: record[field] for field in ("decision_id", "selected", "reason")}
                rows.append(dict(session="fixture", incarnation=1, to=record["selected"], route=route,
                                 stage=record["dispatch_stage"], response="FORGE_DONE: " + stage))
            log = proposal / "forge-log.yml"
            log.write_text(json.dumps({"pipeline": "sample", "input_kind": "simulated", "entries": rows}))
            before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
            command = ["python3", str(old / "lib/forge_assets.py"), "replay", "--tree", str(old), "--root", str(root),
                       "--log", str(log), "--events", str(events), "--input-kind", "simulated"]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(sorted(json.loads(result.stdout)["replayed"]), sorted(records))
            self.assertEqual({path: path.read_bytes() for path in root.rglob("*") if path.is_file()}, before)
            changed = next(r for r in records.values() if r["stage"] == "adhoc")
            changed = dict(changed, policy_sha256="0" * 64)
            (route_dir / (changed["decision_id"] + ".json")).write_text(json.dumps(changed))
            mismatch = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(mismatch.returncode, 2)
            self.assertIn(f"ASSET_REQUIRED: routing replay mismatch {changed['decision_id']} policy_sha256", mismatch.stderr)

    def test_calibration_is_read_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger = root / ".dev/forge-usage.fixture.yml"
            ledger.parent.mkdir()
            def reading(headroom, **overrides):
                return dict(session="fixture", incarnation=1, pane="%4", stage="coding-author",
                            confidence="high", headroom=headroom) | overrides
            boundaries = {
                "first/dispatch": reading(98), "first/terminal": reading(88),
                "second/dispatch": reading(96), "second/terminal": reading(72),
                "bad/dispatch": reading(100), "bad/terminal": reading(40, reason="stale-generation"),
                "wrong-pane/dispatch": reading(90), "wrong-pane/terminal": reading(35, pane="%5"),
                "missing/dispatch": reading(77),
            }
            ledger.write_text(json.dumps({"input_kind": "simulated", "boundaries": boundaries}))
            existing = ledger.read_bytes()
            result = subprocess.check_output([TREE / "bin/forge", "route", "calibrate", "--report", "--root", root], text=True)
            self.assertEqual(json.loads(result), {"label": "SIMULATED", "stages": {
                "coding-author": {"median_headroom_consumed": 17, "samples": 2}}})
            self.assertEqual(ledger.read_bytes(), existing)
            with self.assertRaisesRegex(ValueError, "cannot be labeled live"):
                assets.calibration_report(root, "live")
