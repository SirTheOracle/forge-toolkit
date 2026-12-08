#!/usr/bin/env python3
import base64, importlib.util, json, multiprocessing, os, pathlib, shutil, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("forge_ask", ROOT / "lib" / "forge_ask.py")
forge_ask = importlib.util.module_from_spec(spec); __import__('sys').modules['forge_ask']=forge_ask; spec.loader.exec_module(forge_ask)
LIVE_LOG = ROOT/".dev/proposals/orchestrator-live-activity/forge-log.yml"
LIVE_ASKS = tuple(ROOT/".dev/attention/archive"/name for name in
  ("ask-20261207T011721Z-13936f.json","ask-20261207T014236Z-3027fb.json"))

def _close_worker(root, ask_id, queue):
    result=forge_ask.close(root,ask_id,kind="dismissed",via="cli_dismiss",
      actor={"who":"owner","tool":"forge"},reason="race")
    queue.put(result.status)

class AskLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = pathlib.Path(self.tmp.name)
        (self.root / ".dev/attention").mkdir(parents=True)
    def tearDown(self): self.tmp.cleanup()
    def seed(self, ask_id="ask-20260101T000000Z-a", **extra):
        rec={"schema":"cc-attention/1","event":"ask","ask_id":ask_id,"mode":"stage",
             "slug":"s","stage":"coding","session":"forge-x","emitted_at":"2026-01-01T00:01:00Z"}
        rec.update(extra); (self.root/".dev/attention"/(ask_id+".json")).write_text(json.dumps(rec)); return ask_id
    def rows(self):
        return [{"timestamp":"2026-01-01T00:00:00Z","stage":"coding","session":"forge-x","response":"done"}]
    def test_close_library_is_declared_for_install_and_package(self):
        install=(ROOT/"install.sh").read_text(); manifest=json.loads((ROOT/"config/orchestrator-files.json").read_text())
        self.assertIn("lib/forge_ask.py",install)
        self.assertIn("lib/forge_ask.py",manifest["files"])
    def test_explicit_unbound_never_derives_but_absent_binding_does(self):
        aid=self.seed(stage_binding={"binding":"unbound","pending_timestamp":None})
        rec=json.loads((self.root/".dev/attention"/(aid+".json")).read_text())
        self.assertIsNone(forge_ask.stage_run_of(rec,self.rows()))
        del rec["stage_binding"]
        self.assertEqual(forge_ask.stage_run_of(rec,self.rows())[0],"derived")
    def test_legacy_log_without_session_matches_only_sessionless_ask(self):
        ask={"stage":"coding","session":None,"emitted_at":"2026-01-01T00:01:00Z"}
        rows=[{"timestamp":"2026-01-01T00:00:00Z","stage":"coding","response":"done"}]
        how,selected=forge_ask.stage_run_of(ask,rows)
        self.assertEqual((how,selected),("derived",rows))
        self.assertIsNone(forge_ask.stage_run_of({**ask,"session":"forge-x"},rows))
    def test_empty_ambiguous_binding_is_fail_safe(self):
        ask={"slug":"s","stage":"coding",
             "stage_binding":{"binding":"ambiguous","candidates":[]}}
        self.assertIsNone(forge_ask.stage_run_of(ask,[]))
    def test_ambiguous_evidence_names_every_candidate(self):
        rows=[{"timestamp":"a","stage":"coding","response":"one"},{"timestamp":"b","stage":"coding","response":"two"}]
        ask={"slug":"s","stage":"coding","stage_binding":{"binding":"ambiguous","candidates":["b","a"]}}
        how,selected=forge_ask.stage_run_of(ask,rows)
        evidence=forge_ask._stage_evidence(ask,how,selected,"callback")
        self.assertEqual(evidence["pending_timestamp"],None)
        self.assertEqual(evidence["candidate_timestamps"],["a","b"])
        self.assertEqual(evidence["response_prefixes"],{"a":"one","b":"two"})
    def test_recorded_binding_filters_timestamp_collisions_by_stage_session_and_worker(self):
        ask={"stage":"coding","stage_binding":{"binding":"unique","pending_timestamp":"same",
             "session":"forge-x","to":"codex-a"}}
        rows=[{"timestamp":"same","stage":"review","session":"forge-x","to":"codex-a","response":"wrong stage"},
              {"timestamp":"same","stage":"coding","session":"forge-y","to":"codex-a","response":"wrong session"},
              {"timestamp":"same","stage":"coding","session":"forge-x","to":"codex-b","response":"wrong worker"},
              {"timestamp":"same","stage":"coding","session":"forge-x","to":"codex-a","response":"right"}]
        how,selected=forge_ask.stage_run_of(ask,rows)
        self.assertEqual(how,"recorded"); self.assertEqual(selected[0]["response"],"right")
    def test_close_never_writes_answer_fields(self):
        aid=self.seed(); result=forge_ask.close(self.root,aid,kind="dismissed",via="cli_dismiss",
          actor={"who":"owner","tool":"forge"},reason="test")
        self.assertEqual(result.status,"CLOSED")
        data=json.loads((self.root/".dev/attention/archive"/(aid+".json")).read_text())
        self.assertTrue(all(k not in data for k in ("answer","answer_sha256","answered_at")))
    def test_gc_close_preserves_unreadable_source_bytes_losslessly(self):
        aid="ask-20260101T000000Z-unreadable"; raw=b"{not-json\x00owner-bytes}"
        (self.root/".dev/attention"/(aid+".json")).write_bytes(raw)
        result=forge_ask.close(self.root,aid,kind="expired",via="gc_expired",
          actor={"who":"system","tool":"forge gc"},reason="expired")
        self.assertEqual(result.status,"CLOSED")
        data=json.loads((self.root/".dev/attention/archive"/(aid+".json")).read_text())
        self.assertEqual(base64.b64decode(data["source_bytes_base64"]),raw)
    def test_ambiguous_reconcile_waits_for_all_and_records_every_candidate(self):
        log=self.root/".dev/proposals/s/forge-log.yml"; log.parent.mkdir(parents=True)
        log.write_text('entries:\n  - timestamp: "a"\n    stage: coding\n    response: "done-a"\n  - timestamp: "b"\n    stage: coding\n    response: null\n')
        aid=self.seed(stage_binding={"binding":"ambiguous","pending_timestamp":None,"candidates":["a","b"]})
        self.assertEqual(forge_ask.reconcile(self.root,trigger="callback"),[])
        log.write_text(log.read_text().replace('response: null','response: "done-b"'))
        result=forge_ask.reconcile(self.root,trigger="callback")
        self.assertEqual([r.status for r in result],["CLOSED"])
        record=json.loads((self.root/".dev/attention/archive"/(aid+".json")).read_text())
        evidence=record["closed"]["stage_evidence"]
        self.assertEqual(evidence["candidate_timestamps"],["a","b"])
        self.assertEqual(evidence["pending_timestamp"],None)
    def test_multirun_orphan_and_stranded_sweep_use_recorded_run_not_stage_gate(self):
        log=self.root/".dev/proposals/s/forge-log.yml"; log.parent.mkdir(parents=True)
        log.write_text('entries:\n  - timestamp: "run-1"\n    stage: coding\n    session: forge-a\n    response: "done"\n  - timestamp: "run-2"\n    stage: coding\n    session: forge-b\n    response: null\n  - timestamp: "run-y"\n    stage: review\n    session: forge-b\n    response: "done"\n')
        run1=self.seed("ask-20260101T000000Z-run1",session="forge-a",
          stage_binding={"binding":"unique","pending_timestamp":"run-1"})
        run2=self.seed("ask-20260101T000000Z-run2",session="forge-b",
          stage_binding={"binding":"unique","pending_timestamp":"run-2"})
        stranded=self.seed("ask-20260101T000000Z-stranded",session="forge-b",stage="review",
          stage_binding={"binding":"unique","pending_timestamp":"run-y"})
        closed=forge_ask.reconcile(self.root,slug="s",trigger="callback")
        self.assertEqual({r.record["ask_id"] for r in closed},{run1,stranded})
        self.assertTrue((self.root/".dev/attention"/(run2+".json")).exists())
        log.write_text(log.read_text().replace('timestamp: "run-2"\n    stage: coding\n    session: forge-b\n    response: null',
          'timestamp: "run-2"\n    stage: coding\n    session: forge-b\n    response: "done"'))
        self.assertEqual([r.record["ask_id"] for r in forge_ask.reconcile(self.root,slug="s",trigger="callback")],[run2])
    def test_unparseable_log_is_fail_safe_and_evidence_replays(self):
        log=self.root/".dev/proposals/s/forge-log.yml"; log.parent.mkdir(parents=True)
        aid=self.seed(stage_binding={"binding":"unique","pending_timestamp":"run-1"})
        log.write_text("entries: [broken")
        self.assertEqual(forge_ask.reconcile(self.root,trigger="callback"),[])
        self.assertTrue((self.root/".dev/attention"/(aid+".json")).exists())
        log.write_text('entries:\n  - timestamp: "run-1"\n    stage: coding\n    response: "done"\n')
        self.assertEqual([r.status for r in forge_ask.reconcile(self.root,trigger="reconcile")],["CLOSED"])
        saved=json.loads((self.root/".dev/attention/archive"/(aid+".json")).read_text())
        self.assertEqual(saved["closed"]["stage_evidence"]["trigger"],"reconcile")
    def test_synthetic_evidence_fixture_replays_without_gitignored_files(self):
        log=self.root/".dev/proposals/synthetic/forge-log.yml"; log.parent.mkdir(parents=True)
        log.write_text('entries:\n  - timestamp: "2026-01-01T00:00:00Z"\n    stage: review\n    session: forge-x\n    to: codex-a\n    response: "DONE"\n')
        aid=self.seed("ask-20260101T000100Z-synthetic",slug="synthetic",stage="review",
          stage_binding={"binding":"unique","pending_timestamp":"2026-01-01T00:00:00Z",
                         "session":"forge-x","to":"codex-a"})
        closed=forge_ask.reconcile(self.root,slug="synthetic",trigger="reconcile")
        self.assertEqual([result.record["ask_id"] for result in closed],[aid])
        self.assertTrue((self.root/".dev/attention/archive"/(aid+".json")).exists())
    @unittest.skipUnless(LIVE_LOG.exists() and all(path.exists() for path in LIVE_ASKS),
                         "private live evidence is absent from this checkout")
    def test_named_live_evidence_fixture_replays(self):
        proposal=self.root/".dev/proposals/orchestrator-live-activity"; proposal.mkdir(parents=True)
        shutil.copyfile(LIVE_LOG,proposal/"forge-log.yml")
        names=tuple(path.name for path in LIVE_ASKS)
        for source in LIVE_ASKS:
            name=source.name
            record=json.loads(source.read_text()); record.pop("closed",None); record["root"]=str(self.root)
            (self.root/".dev/attention"/name).write_text(json.dumps(record))
        closed=forge_ask.reconcile(self.root,slug="orchestrator-live-activity",trigger="reconcile")
        self.assertEqual({r.record["ask_id"] for r in closed},{pathlib.Path(n).stem for n in names})
        for name in names:
            self.assertTrue((self.root/".dev/attention/archive"/name).exists())
    def test_show_finishes_a_claim_sidecar_after_crash(self):
        aid=self.seed(); real_replace=forge_ask.os.replace; calls=[]
        def crash_after_claim(src,dst):
            calls.append((str(src),str(dst)))
            if len(calls)==2: raise RuntimeError("simulated crash")
            return real_replace(src,dst)
        forge_ask.os.replace=crash_after_claim
        try:
            with self.assertRaises(RuntimeError):
                forge_ask.close(self.root,aid,kind="dismissed",via="cli_dismiss",
                  actor={"who":"owner","tool":"forge"},reason="crash")
        finally: forge_ask.os.replace=real_replace
        shown=forge_ask.show(self.root,aid)
        self.assertEqual(shown["state"],"closed")
        self.assertEqual(shown["closed"]["via"],"cli_dismiss")
        self.assertFalse(list((self.root/".dev/attention/archive").glob(".*.closing.*.json")))
    def test_live_sidecar_finisher_does_not_make_the_winning_closer_fail(self):
        aid=self.seed(); real_replace=forge_ask.os.replace; calls=[]
        def interleaved_replace(src,dst):
            calls.append((pathlib.Path(src),pathlib.Path(dst)))
            if len(calls)==2:
                forge_ask.os.replace=real_replace
                try: forge_ask._finish_sidecar(pathlib.Path(dst))
                finally: forge_ask.os.replace=interleaved_replace
            return real_replace(src,dst)
        forge_ask.os.replace=interleaved_replace
        try:
            result=forge_ask.close(self.root,aid,kind="dismissed",via="cli_dismiss",
              actor={"who":"owner","tool":"forge"},reason="race")
        finally: forge_ask.os.replace=real_replace
        self.assertEqual(result.status,"CLOSED")
        self.assertEqual(result.record["closed"]["via"],"cli_dismiss")
    def test_keep_set_retains_archive_and_verified_turn_pointer(self):
        aid=self.seed(); cid="t20260101T000000000000Z-ffffffff"
        turn=self.root/".dev/attention/turns"/("turn."+cid+".json"); turn.parent.mkdir()
        payload=self.root/".dev/attention/payloads"/("turn."+cid+".owner.txt"); payload.parent.mkdir()
        turn.write_text(json.dumps({"schema":"cc-orchestrator-turn/1","capture_id":cid})); payload.write_text("answer")
        forge_ask.close(self.root,aid,kind="answered_in_terminal",via="terminal_reply",
          actor={"who":"owner","tool":"forge-cc-hook"},reason="terminal reply",
          owner_message={"kind":"terminal_turn","capture_id":cid})
        keep=forge_ask.keep_set(self.root/".dev/attention")
        self.assertIn(os.path.realpath(turn),keep); self.assertIn(os.path.realpath(payload),keep)
    def test_multiple_sidecars_never_guess_the_winner(self):
        aid=self.seed(); src=self.root/".dev/attention"/(aid+".json")
        archive=self.root/".dev/attention/archive"/(aid+".json"); archive.parent.mkdir()
        os.replace(src,archive)
        stale=json.loads(archive.read_text()); stale["closed"]=forge_ask.close_record(
          kind="dismissed",via="cli_dismiss",actor={"who":"owner","tool":"forge"},reason="stale")
        winner=json.loads(archive.read_text()); winner["closed"]=forge_ask.close_record(
          kind="stage_finished",via="stage_reconcile",actor={"who":"system","tool":"forge-bridge"},reason="winner")
        stale_path=archive.parent/("."+aid+".closing.100.json")
        winner_path=archive.parent/("."+aid+".closing.200.json")
        stale_path.write_text(json.dumps(stale)); winner_path.write_text(json.dumps(winner))
        shown=forge_ask.show(self.root,aid)
        self.assertEqual(shown["closed"],"unrecorded (legacy or manual)")
        self.assertNotIn("closed",json.loads(archive.read_text()))
        stale_path.unlink()
        shown=forge_ask.show(self.root,aid)
        self.assertEqual(shown["closed"]["via"],"stage_reconcile")
        self.assertFalse(winner_path.exists())
    def test_two_processes_have_one_exactly_once_winner(self):
        aid=self.seed(); queue=multiprocessing.Queue()
        ps=[multiprocessing.Process(target=_close_worker,args=(str(self.root),aid,queue)) for _ in range(2)]
        for p in ps: p.start()
        for p in ps: p.join(5); self.assertEqual(p.exitcode,0)
        self.assertEqual(sorted([queue.get(),queue.get()]),["ALREADY_CLOSED","CLOSED"])
        self.assertEqual(len(list((self.root/".dev/attention/archive").glob(aid+".json"))),1)

if __name__ == "__main__": unittest.main()
