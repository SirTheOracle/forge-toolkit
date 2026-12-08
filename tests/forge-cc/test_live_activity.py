import datetime
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "bin" / "forge-cc-hook"


class LiveActivityHookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / ".dev").mkdir()
        # Transcripts live where Claude Code writes them: <HOME>/.claude/projects/<slug>/<id>.jsonl.
        # The hook reads nowhere else (R2), so every test transcript sits under a private HOME.
        self.home = self.root / "home"
        self.projects = self.home / ".claude" / "projects" / "proj"
        self.projects.mkdir(parents=True)
        self.env = {**os.environ, "FORGE_CC_PANE_META": "0\ts\t%s\t5\t$9\t1700000000" % self.root,
                    "FORGE_ROLE": "orchestrator", "FORGE_WATCH_TRIGGER": "0", "TMUX_PANE": "%1",
                    "HOME": str(self.home)}

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, event, payload, env=None):
        return subprocess.run([str(HOOK), event], input=json.dumps(payload), text=True,
                              capture_output=True, env=env or self.env, timeout=5)

    def live(self):
        paths = list((self.root / ".dev/attention/turns").glob("live.*.json"))
        self.assertEqual(len(paths), 1)
        return json.loads(paths[0].read_text())

    def prompt(self, transcript=None):
        """The hook's own output, UNTOUCHED (F-030): the six-field seam has no real host registry
        in this test environment, so production itself writes provider "unknown" here — exactly
        what a real, unregistered deployment writes. No test may edit that field afterwards."""
        payload = {"prompt": "hello", "session_id": "native", "turn_id": "turn"}
        if transcript:
            payload["transcript_path"] = str(transcript)
        self.assertEqual(self.run_hook("userpromptsubmit", payload).returncode, 0)

    def prompt_verified(self, transcript=None):
        """Models a host that corroborated this pane as a qualified native Claude launch."""
        self.prompt(transcript)
        turn_path = next((self.root / ".dev/attention/turns").glob("turn.*.json"))
        turn = json.loads(turn_path.read_text())
        turn["provider"] = "claude"
        turn["provider_observation"] = "verified"
        turn_path.write_text(json.dumps(turn))

    def test_fixtures_do_not_strip_the_provider_field(self):
        # F-030: a test that deletes `provider` after the hook wrote it never exercises the real
        # admission gate. The forbidden substring is built at runtime so this check never matches
        # its own source line.
        forbidden = "pop(" + "'provider'"
        forbidden2 = "pop(" + '"provider"'
        source = Path(__file__).read_text()
        self.assertNotIn(forbidden, source)
        self.assertNotIn(forbidden2, source)

    def test_pretooluse_writes_bounded_redacted_live_record(self):
        self.prompt()
        value = "token=sk-1234567890abcdef"
        result = self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Bash",
            "tool_use_id": "u1", "tool_input": {"command": value}})
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        live = self.live()
        self.assertEqual(live["schema"], "cc-orchestrator-live/1")
        self.assertEqual(len(live["tools_open"]), 1)
        self.assertNotIn("1234567890abcdef", json.dumps(live))

    def test_posttooluse_closes_tool_and_tracks_requested_background(self):
        self.prompt()
        base = {"session_id": "native", "tool_name": "Bash", "tool_use_id": "u1",
                "tool_input": {"command": "sleep 4", "run_in_background": True}}
        self.run_hook("pretooluse", base)
        self.run_hook("posttooluse", {**base, "tool_response": {"backgroundTaskId": "bg-1"}})
        live = self.live()
        self.assertEqual(live["tools_open"], [])
        self.assertEqual([x["id"] for x in live["inflight"]], ["bg-1"])

    def test_auto_background_is_stated_untracked_limit(self):
        self.prompt()
        self.run_hook("posttooluse", {"session_id": "native", "tool_name": "Bash",
            "tool_use_id": "u1", "tool_input": {"command": "sleep 4"},
            "tool_response": {"isBackgrounded": True}})
        self.assertEqual(self.live()["untracked_bg"]["kind"], "background command")

    def test_subagent_stop_after_main_stop_removes_exact_id(self):
        self.prompt()
        self.run_hook("subagentstart", {"session_id": "native", "agent_id": "a1",
                                        "agent_type": "Explore"})
        self.run_hook("stop", {"session_id": "native", "turn_id": "turn",
                               "last_assistant_message": "done"})
        self.assertEqual([x["id"] for x in self.live()["inflight"]], ["a1"])
        self.run_hook("subagentstop", {"session_id": "native", "agent_id": "a1"})
        self.assertEqual(self.live()["inflight"], [])

    def test_transcript_ingest_binds_session_and_keeps_different_cwd(self):
        transcript = self.projects / "native.jsonl"
        transcript.write_text("")
        self.prompt(transcript)
        with transcript.open("a") as stream:
            stream.write(json.dumps({"type": "assistant", "sessionId": "native", "cwd": "/elsewhere",
                "uuid": "m-one", "timestamp": "2026-12-07T00:00:01Z",
                "message": {"content": [{"type": "text", "text": "first"}]}}) + "\n")
            stream.write(json.dumps({"type": "assistant", "sessionId": "other", "uuid": "m-two",
                "timestamp": "2026-12-07T00:00:02Z",
                "message": {"content": [{"type": "text", "text": "wrong"}]}}) + "\n")
        self.run_hook("pretooluse", {"session_id": "native", "transcript_path": str(transcript),
            "tool_name": "Read", "tool_use_id": "u", "tool_input": {"file_path": "/tmp/x"}})
        turn = json.loads(next((self.root / ".dev/attention/turns").glob("turn.*.json")).read_text())
        self.assertEqual([x["key"] for x in turn["interim"]], ["m-one:b0"])

    def test_final_dedupe_after_redaction(self):
        transcript = self.projects / "native.jsonl"
        transcript.write_text("")
        self.prompt(transcript)
        text = "token=sk-1234567890abcdef final"
        with transcript.open("a") as stream:
            stream.write(json.dumps({"type": "assistant", "sessionId": "native", "uuid": "m-one",
                "timestamp": "2026-12-07T00:00:01Z",
                "message": {"content": [{"type": "text", "text": text}]}}) + "\n")
        self.run_hook("pretooluse", {"session_id": "native", "transcript_path": str(transcript),
            "tool_name": "Read", "tool_use_id": "u", "tool_input": {"file_path": "/tmp/x"}})
        self.run_hook("stop", {"session_id": "native", "turn_id": "turn",
            "transcript_path": str(transcript), "last_assistant_message": text})
        turn = json.loads(next((self.root / ".dev/attention/turns").glob("turn.*.json")).read_text())
        self.assertEqual(turn.get("interim"), [])

    def test_workers_are_noop_for_new_events(self):
        env = {**self.env, "FORGE_ROLE": "worker"}
        for event in ("pretooluse", "subagentstart", "subagentstop"):
            result = self.run_hook(event, {"session_id": "native", "tool_name": "Bash"}, env)
            self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertFalse((self.root / ".dev/attention/turns").exists())

    def test_kill_switch_writes_no_live_or_interim(self):
        env = {**self.env, "FORGE_CC_LIVE": "0"}
        result = self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Bash",
                                              "tool_use_id": "u"}, env)
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertFalse(list((self.root / ".dev/attention/turns").glob("live.*.json")))

    def test_lock_contention_exhausts_retry_budget_and_fails_open(self):
        self.prompt()
        lock = next((self.root / ".dev/attention/turns").glob("lock.*.txt"))
        holder = subprocess.Popen(["python3", "-c",
            "import fcntl,time; f=open(%r,'w'); fcntl.flock(f,fcntl.LOCK_EX); time.sleep(2)" % str(lock)])
        time.sleep(0.1)
        result = self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Bash",
                                              "tool_use_id": "u"})
        holder.terminate(); holder.wait()
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_provider_mismatch_rejects_activity_without_write(self):
        self.prompt()
        turn_path = next((self.root / ".dev/attention/turns").glob("turn.*.json"))
        turn = json.loads(turn_path.read_text()); turn["provider"] = "codex"
        turn_path.write_text(json.dumps(turn))
        before = self.live()
        self.run_hook("pretooluse", {"session_id":"native", "tool_name":"Read", "tool_use_id":"u"})
        self.assertEqual(self.live(), before)

    def test_verified_matching_provider_still_authorizes_activity(self):
        self.prompt_verified()
        self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Read",
                                     "tool_use_id": "u", "tool_input": {"file_path": "x"}})
        self.assertEqual([x["id"] for x in self.live()["tools_open"]], ["u"])

    # --- F-011: the host writes 'unknown' on every real, unregistered deployment -------------

    def test_unknown_provider_turn_records_provider_as_the_hook_really_writes_it(self):
        self.prompt()
        turn = json.loads(next((self.root / ".dev/attention/turns").glob("turn.*.json")).read_text())
        self.assertEqual(turn["provider"], "unknown")

    def test_unknown_provider_turn_still_records_tool_agent_and_background(self):
        self.prompt()
        base = {"session_id": "native", "tool_name": "Bash", "tool_use_id": "u1",
                "tool_input": {"command": "sleep 4", "run_in_background": True}}
        self.run_hook("pretooluse", base)
        self.assertEqual(len(self.live()["tools_open"]), 1)
        self.run_hook("posttooluse", {**base, "tool_response": {"backgroundTaskId": "bg-1"}})
        self.run_hook("subagentstart", {"session_id": "native", "agent_id": "ag-1",
                                        "agent_type": "general-purpose"})
        live = self.live()
        self.assertEqual(live["tools_open"], [])
        self.assertEqual(sorted(x["id"] for x in live["inflight"]), ["ag-1", "bg-1"])

    # --- F-012 + F-027: the real <task-id> shape, and an untracked id still opens the turn -----

    NOTE = ("<task-notification>\n<task-id>%s</task-id>\n<tool-use-id>toolu_x</tool-use-id>\n"
            "<output-file>/tmp/x/tasks/%s.output</output-file>\n<status>completed</status>\n"
            "<summary>%s</summary>\n</task-notification>")

    def test_real_task_notification_clears_the_requested_background_command(self):
        self.prompt()
        base = {"session_id": "native", "tool_name": "Bash", "tool_use_id": "u5",
                "tool_input": {"command": "sleep 600", "run_in_background": True}}
        self.run_hook("pretooluse", base)
        self.run_hook("posttooluse", {**base, "tool_response": {"backgroundTaskId": "b125cv83c"}})
        self.run_hook("stop", {"session_id": "native", "last_assistant_message": "started"})
        self.run_hook("userpromptsubmit", {"session_id": "native",
            "prompt": self.NOTE % ("b125cv83c", "b125cv83c",
                                   'Background command "sleep 600" completed (exit code 0)')})
        self.assertEqual(self.live()["inflight"], [])

    def test_notification_for_an_untracked_task_still_opens_a_working_turn(self):
        self.prompt()
        self.run_hook("stop", {"session_id": "native", "last_assistant_message": "x"})
        for task_id, summary in (
                ("bauto1", 'Background command "npm run dev" completed'),               # auto-backgrounded
                ("bzz1", 'Background command "celery inspect task_id=abc123" completed'),  # id-shaped text in <summary>
                ("ag-1", "Agent finished")):                                             # SubagentStop may have come first
            self.run_hook("userpromptsubmit", {"session_id": "native",
                "prompt": self.NOTE % (task_id, task_id, summary)})
            current = json.loads(next((self.root / ".dev/attention/turns").glob("current.*.json")).read_text())
            live = self.live()
            self.assertEqual(live["turn"]["capture_id"], current["capture_id"], task_id)
            self.assertEqual(live["turn"]["harness_tag"], "task-notification", task_id)
            self.run_hook("stop", {"session_id": "native", "last_assistant_message": "noted"})

    # --- F-016: a failed/denied tool (PreToolUse only, no PostToolUse) is not left "running" ---

    def test_failed_tool_with_no_posttooluse_is_cleared_at_the_next_pretooluse(self):
        # A sibling closing cannot prove THIS one resolved too — see the out-of-order test
        # below — only a later completion recorded since it opened can. It clears at the next
        # PreToolUse that happens after some other tool has actually closed.
        self.prompt()
        self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Bash",
                                     "tool_use_id": "f1", "tool_input": {"command": "false"}})
        ok = {"session_id": "native", "tool_name": "Bash", "tool_use_id": "f2",
              "tool_input": {"command": "ls src"}}
        self.run_hook("pretooluse", ok)
        self.run_hook("posttooluse", {**ok, "tool_response": {}})
        self.assertEqual([x["id"] for x in self.live()["tools_open"]], ["f1"])
        self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Bash",
                                     "tool_use_id": "f3", "tool_input": {"command": "pytest"}})
        self.assertEqual([x["id"] for x in self.live()["tools_open"]], ["f3"])

    def test_failed_tool_then_interim_text_clears_it_without_a_new_tool(self):
        # A failed tool followed only by thinking (an interim transcript text block, no new
        # tool event at all) must also clear — proof the batch resolved does not require
        # waiting for another tool.
        transcript = self.projects / "native.jsonl"
        transcript.write_text("")
        self.prompt(transcript)
        self.run_hook("pretooluse", {"session_id": "native", "transcript_path": str(transcript),
            "tool_name": "Bash", "tool_use_id": "f1", "tool_input": {"command": "false"}})
        self.assertEqual([x["id"] for x in self.live()["tools_open"]], ["f1"])
        with transcript.open("a") as stream:
            stream.write(json.dumps({"type": "assistant", "sessionId": "native", "uuid": "m-one",
                "timestamp": "2026-12-07T00:00:01Z",
                "message": {"content": [{"type": "text", "text": "thinking about it"}]}}) + "\n")
        self.run_hook("subagentstart", {"session_id": "native", "transcript_path": str(transcript),
                                        "agent_id": "a-interim", "agent_type": "Explore"})
        self.assertEqual(self.live()["tools_open"], [])

    def test_parallel_tools_in_one_batch_both_stay_open_until_each_closes(self):
        self.prompt()
        for tid in ("p1", "p2"):
            self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Read",
                                         "tool_use_id": tid, "tool_input": {"file_path": "a.py"}})
        self.assertEqual({x["id"] for x in self.live()["tools_open"]}, {"p1", "p2"})
        self.run_hook("posttooluse", {"session_id": "native", "tool_name": "Read",
            "tool_use_id": "p1", "tool_input": {"file_path": "a.py"}, "tool_response": {}})
        self.assertEqual([x["id"] for x in self.live()["tools_open"]], ["p2"])

    def test_out_of_order_parallel_completion_keeps_the_earlier_started_tool_open(self):
        # F-016: when two parallel tools finish out of order (the later-started one closes
        # first), the earlier-started one must remain open until its own PostToolUse.
        self.prompt()
        self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Read",
                                     "tool_use_id": "p1", "tool_input": {"file_path": "a.py"}})
        self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Read",
                                     "tool_use_id": "p2", "tool_input": {"file_path": "b.py"}})
        self.run_hook("posttooluse", {"session_id": "native", "tool_name": "Read",
            "tool_use_id": "p2", "tool_input": {"file_path": "b.py"}, "tool_response": {}})
        self.assertEqual([x["id"] for x in self.live()["tools_open"]], ["p1"])
        self.run_hook("posttooluse", {"session_id": "native", "tool_name": "Read",
            "tool_use_id": "p1", "tool_input": {"file_path": "a.py"}, "tool_response": {}})
        self.assertEqual(self.live()["tools_open"], [])

    # --- F-031: harness input absorbed into a RUNNING turn must not blank live.turn/tools_open --

    def test_midturn_notification_does_not_blank_the_open_turn(self):
        self.prompt()
        self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Bash",
                                     "tool_use_id": "m1", "tool_input": {"command": "make all"}})
        before = self.live()["turn"]
        self.run_hook("userpromptsubmit", {"session_id": "native",
            "prompt": self.NOTE % ("bg-mid", "bg-mid", "Background command done")})
        live = self.live()
        self.assertEqual(live["turn"], before)
        self.assertEqual([x["id"] for x in live["tools_open"]], ["m1"])

    def test_midturn_all_harness_tags_keep_the_open_tool(self):
        for tag, text in (
                ("task-notification", self.NOTE % ("x1", "x1", "done")),
                ("agent-message", "<agent-message>\nchild says hi\n</agent-message>"),
                ("system-reminder", "<system-reminder>\nnote\n</system-reminder>"),
                ("local-command", "<local-command-stdout>ok</local-command-stdout>")):
            self.prompt()
            self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Bash",
                                         "tool_use_id": "p1", "tool_input": {"command": "sleep 300"}})
            self.run_hook("userpromptsubmit", {"session_id": "native", "prompt": text})
            live = self.live()
            self.assertEqual([x["id"] for x in live["tools_open"]], ["p1"], tag)
            self.assertIsNotNone(live["turn"], tag)
            self.run_hook("stop", {"session_id": "native", "last_assistant_message": "x"})

    def test_idle_notification_still_opens_its_own_turn(self):
        # Control: the F-031 fix above must not touch the already-working idle-notification path
        # (the orchestrator was Stopped, so no turn is open/authorized when the notification
        # arrives — it must still open a fresh Working turn, not be swallowed as mid-turn input).
        self.prompt()
        self.run_hook("stop", {"session_id": "native", "last_assistant_message": "started"})
        self.run_hook("userpromptsubmit", {"session_id": "native",
            "prompt": self.NOTE % ("bg7", "bg7", "done")})
        live = self.live()
        self.assertIsNotNone(live["turn"])
        self.assertEqual(live["tools_open"], [])

    # --- F-033: the recorded pane id is refreshed on every prompt, for a resumed session that ---
    # --- continues in a REPLACEMENT pane 0 (same root, session and native id) -------------------

    def test_tmux_pane_is_refreshed_on_every_prompt(self):
        self.prompt()
        self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Bash",
                                     "tool_use_id": "a1", "tool_input": {"command": "ls"}})
        self.run_hook("posttooluse", {"session_id": "native", "tool_name": "Bash",
                                      "tool_use_id": "a1", "tool_input": {"command": "ls"},
                                      "tool_response": {}})
        self.run_hook("stop", {"session_id": "native", "last_assistant_message": "done"})
        self.assertEqual(self.live()["tmux_pane"], "%1")
        env = {**self.env, "TMUX_PANE": "%64"}            # pane 0 replaced; same root/session/native id
        self.assertEqual(self.run_hook("userpromptsubmit",
            {"prompt": "continue", "session_id": "native"}, env).returncode, 0)
        self.assertEqual(self.live()["tmux_pane"], "%64")

    # --- F-013: an expired in-flight entry is not sticky past the next completed turn ----------

    def test_expiry_is_not_sticky_past_the_next_completed_turn(self):
        self.prompt()
        self.run_hook("subagentstart", {"session_id": "native", "agent_id": "ag-9",
                                        "agent_type": "general-purpose"})
        self.run_hook("stop", {"session_id": "native", "last_assistant_message": "started"})
        stale = (datetime.datetime.now(datetime.timezone.utc)
                 - datetime.timedelta(seconds=7300)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        live_path = next((self.root / ".dev/attention/turns").glob("live.*.json"))
        live = json.loads(live_path.read_text())
        for entry in live["inflight"]:
            entry["started_at"] = entry["last_seen_at"] = stale
        live_path.write_text(json.dumps(live))
        self.prompt()                                # a new prompt event; the expiry sweep runs on every event
        self.run_hook("stop", {"session_id": "native", "last_assistant_message": "done"})
        self.assertEqual(self.live()["inflight_expired"], 0)

    def test_unknown_completion_after_stop_is_noop(self):
        self.prompt()
        self.run_hook("stop", {"session_id":"native", "turn_id":"turn", "last_assistant_message":"done"})
        before = self.live()
        self.run_hook("subagentstop", {"session_id":"native", "agent_id":"unknown"})
        self.assertEqual(self.live(), before)

    def test_wrong_native_session_completion_is_noop(self):
        self.prompt()
        self.run_hook("subagentstart", {"session_id":"native", "agent_id":"a1"})
        before = self.live()
        self.run_hook("subagentstop", {"session_id":"other", "agent_id":"a1"})
        self.assertEqual(self.live(), before)

    def test_disabled_requested_background_is_only_stated_untracked(self):
        self.prompt()
        live_path = next((self.root / ".dev/attention/turns").glob("live.*.json"))
        live = json.loads(live_path.read_text()); live["caps"]["bg_commands"]["requested"] = False
        live_path.write_text(json.dumps(live))
        payload = {"session_id":"native", "tool_name":"Bash", "tool_use_id":"u",
                   "tool_input":{"command":"sleep 1", "run_in_background":True},
                   "tool_response":{"backgroundTaskId":"bg"}}
        self.run_hook("posttooluse", payload)
        self.assertEqual(self.live()["inflight"], [])
        self.assertEqual(self.live()["untracked_bg"]["kind"], "background command")

    def test_multiple_blocks_have_distinct_identity_and_missing_session_is_rejected(self):
        transcript = self.projects / "native.jsonl"; transcript.write_text("")
        self.prompt(transcript)
        records = [
            {"type":"assistant", "sessionId":"native", "uuid":"multi", "message":{"content":[
                {"type":"text", "text":"one"}, {"type":"text", "text":"two"}]}},
            {"type":"assistant", "uuid":"missing", "message":{"content":[{"type":"text", "text":"bad"}]}}]
        transcript.write_text("".join(json.dumps(r) + "\n" for r in records))
        self.run_hook("pretooluse", {"session_id":"native", "transcript_path":str(transcript),
            "tool_name":"Read", "tool_use_id":"u", "tool_input":{"file_path":"x"}})
        turn = json.loads(next((self.root / ".dev/attention/turns").glob("turn.*.json")).read_text())
        self.assertEqual([x["key"] for x in turn["interim"]], ["multi:b0", "multi:b1"])

    # --- G0 M4: a subagent's own tool events are never the orchestrator's activity ---------

    def m4_child_payload(self, **extra):
        """A child tool event in the recorded M4 shape: the parent's PreToolUse keys (M1) plus
        exactly the child-only keys the probe observed (g0-evidence.json M4)."""
        evidence = json.loads((ROOT / "tests/forge-orchestrator/evidence/g0-evidence.json").read_text())
        child_only = evidence["measurements"]["M4"]["observed"]["child_only_keys"]
        self.assertEqual(child_only, ["agent_id", "agent_type"])
        payload = {"session_id": "native", "hook_event_name": "PreToolUse", "cwd": str(self.root),
                   "permission_mode": "default", "tool_name": "Bash", "tool_use_id": "child-tool",
                   "tool_input": {"command": "echo CHILD"}, "agent_id": "child-a",
                   "agent_type": "general-purpose"}
        self.assertTrue(set(child_only) <= set(payload))
        payload.update(extra)
        return payload

    def test_m4_child_pretooluse_is_not_recorded_as_the_orchestrators(self):
        self.prompt()
        before = self.live()
        result = self.run_hook("pretooluse", self.m4_child_payload())
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual(self.live(), before)
        self.assertEqual(self.live()["tools_open"], [])

    def test_m4_child_posttooluse_changes_no_live_state_but_still_clears_its_permission(self):
        self.prompt()
        parent = {"session_id": "native", "tool_name": "Read", "tool_use_id": "parent-tool",
                  "tool_input": {"file_path": "x"}}
        self.run_hook("pretooluse", {**parent, "hook_event_name": "PreToolUse"})
        before = self.live()
        self.assertEqual([x["id"] for x in before["tools_open"]], ["parent-tool"])
        # A child's answered permission: the legacy cleanup keys on command hash + tool name.
        h = hashlib.sha256(b"echo CHILD").hexdigest()[:8]
        perm = self.root / ".dev/attention" / ("perm.s.%s.json" % h)
        perm.write_text(json.dumps({"tool_name": "Bash"}))
        child = self.m4_child_payload(hook_event_name="PostToolUse",
                                      tool_response={"backgroundTaskId": "child-bg"},
                                      tool_input={"command": "echo CHILD", "run_in_background": True})
        result = self.run_hook("posttooluse", child)
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual(self.live(), before)
        self.assertFalse(perm.exists())
        self.assertEqual(len(list((self.root / ".dev/attention/archive").glob("perm.s.*"))), 1)

    def test_subagent_lifecycle_events_still_carry_agent_id(self):
        # The guard is for child TOOL events only: SubagentStart/Stop legitimately carry agent_id.
        self.prompt()
        self.run_hook("subagentstart", {"session_id": "native", "agent_id": "a1",
                                        "agent_type": "Explore"})
        self.assertEqual([x["id"] for x in self.live()["inflight"]], ["a1"])

    # --- R2: the hook reads a transcript only under ~/.claude/projects ----------------------

    def write_record(self, path, text="secret plan"):
        path.write_text(json.dumps({"type": "assistant", "sessionId": "native", "uuid": "m1",
            "message": {"content": [{"type": "text", "text": text}]}}) + "\n")

    def ingest_from(self, transcript):
        self.prompt(transcript)
        self.run_hook("pretooluse", {"session_id": "native", "transcript_path": str(transcript),
            "tool_name": "Read", "tool_use_id": "u", "tool_input": {"file_path": "x"}})
        turn = json.loads(next((self.root / ".dev/attention/turns").glob("turn.*.json")).read_text())
        return turn.get("interim"), self.live()["tx"]

    def test_transcript_outside_projects_root_is_refused(self):
        outside = self.root / "native.jsonl"
        self.write_record(outside)
        interim, tx = self.ingest_from(outside)
        self.assertFalse(interim)
        self.assertEqual(tx["state"], "unreadable")

    def test_symlinked_transcript_is_not_followed_out_of_the_root(self):
        outside = self.root / "elsewhere.jsonl"
        self.write_record(outside)
        link = self.projects / "native.jsonl"
        link.symlink_to(outside)
        interim, tx = self.ingest_from(link)
        self.assertFalse(interim)
        self.assertEqual(tx["state"], "unreadable")

    def test_a_final_symlink_is_refused_even_inside_the_root(self):
        target = self.projects / "real.jsonl"
        self.write_record(target)
        link = self.projects / "native.jsonl"
        link.symlink_to(target)
        interim, tx = self.ingest_from(link)
        self.assertFalse(interim)
        self.assertEqual(tx["state"], "unreadable")

    def test_symlinked_directory_inside_the_root_cannot_escape_it(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.write_record(elsewhere / "native.jsonl")
        (self.projects / "escape").symlink_to(elsewhere)
        interim, tx = self.ingest_from(self.projects / "escape" / "native.jsonl")
        self.assertFalse(interim)
        self.assertEqual(tx["state"], "unreadable")

    def test_fifo_transcript_fails_open_without_blocking(self):
        fifo = self.projects / "native.jsonl"
        os.mkfifo(fifo)
        interim, tx = self.ingest_from(fifo)
        self.assertFalse(interim)
        self.assertEqual(tx["state"], "unreadable")

    def test_the_same_record_under_the_root_is_read(self):
        # Positive control for the refusals above: identical bytes at a contained path.
        transcript = self.projects / "native.jsonl"
        transcript.write_text("")
        self.prompt(transcript)
        self.write_record(transcript)
        self.run_hook("pretooluse", {"session_id": "native", "transcript_path": str(transcript),
            "tool_name": "Read", "tool_use_id": "u", "tool_input": {"file_path": "x"}})
        turn = json.loads(next((self.root / ".dev/attention/turns").glob("turn.*.json")).read_text())
        self.assertEqual([x["key"] for x in turn["interim"]], ["m1:b0"])

    # --- worker panes: every invocation keeps its legacy records and writes no live state ---

    def test_worker_pane_invocations_keep_legacy_records_and_write_no_live_state(self):
        env = {**self.env, "FORGE_ROLE": "worker",
               "FORGE_CC_PANE_META": "2\ts\t%s\t5\t$9\t1700000000" % self.root}
        transcript = self.projects / "native.jsonl"
        self.write_record(transcript)
        base = {"session_id": "native", "transcript_path": str(transcript)}
        for event, payload in (("userpromptsubmit", {"prompt": "work"}),
                               ("pretooluse", {"tool_name": "Bash", "tool_use_id": "u"}),
                               ("subagentstart", {"agent_id": "a1", "agent_type": "Explore"}),
                               ("posttooluse", {"tool_name": "Bash", "tool_use_id": "u"}),
                               ("subagentstop", {"agent_id": "a1"}),
                               ("stop", {"last_assistant_message": "finished"})):
            result = self.run_hook(event, {**base, **payload}, env)
            self.assertEqual((result.returncode, result.stdout), (0, ""))
        attention = self.root / ".dev/attention"
        self.assertTrue((attention / "wprompt.s.p2.json").is_file())
        self.assertEqual(len(list(attention.glob("wstop.s.p2.*.json"))), 1)
        turns = attention / "turns"
        self.assertEqual(sorted(turns.glob("live.*")) if turns.exists() else [], [])
        self.assertEqual(sorted(turns.glob("turn.*")) if turns.exists() else [], [])

    # --- T-LA-BOUNDS: open tools, in-flight work and interim segments stay bounded ------------

    def test_open_tools_inflight_and_interims_are_bounded(self):
        transcript = self.projects / "native.jsonl"
        transcript.write_text("")
        self.prompt(transcript)
        for n in range(20):
            self.run_hook("pretooluse", {"session_id": "native", "tool_name": "Read",
                                         "tool_use_id": "t%d" % n, "tool_input": {"file_path": "x"}})
        self.assertEqual(len(self.live()["tools_open"]), 16)
        for n in range(34):
            self.run_hook("subagentstart", {"session_id": "native", "agent_id": "a%d" % n,
                                            "agent_type": "Explore"})
        live = self.live()
        self.assertEqual((len(live["inflight"]), live["inflight_dropped"]), (32, 2))
        transcript.write_text("".join(json.dumps({"type": "assistant", "sessionId": "native",
            "uuid": "m%d" % n, "message": {"content": [{"type": "text", "text": "segment %d" % n}]}}) + "\n"
            for n in range(205)))
        for _ in range(40):                     # the per-event read budget may leave a backlog
            self.run_hook("pretooluse", {"session_id": "native", "transcript_path": str(transcript),
                                         "tool_name": "Read", "tool_use_id": "u", "tool_input": {"file_path": "x"}})
            if self.live()["tx"]["state"] == "ok":
                break
        self.assertEqual(self.live()["tx"]["state"], "ok")
        turn = json.loads(next((self.root / ".dev/attention/turns").glob("turn.*.json")).read_text())
        self.assertEqual((len(turn["interim"]), turn["interim_dropped"]), (200, 5))
        payloads = list((self.root / ".dev/attention/payloads").glob("turn.*.m*.txt"))
        self.assertEqual(len(payloads), 200)

    # --- T-LA-WATCH: new events never reach fire_watch_check ----------------------------

    def test_new_events_never_run_the_watcher_and_leave_attention_records_alone(self):
        self.prompt()
        marker = self.root / "watch-calls"
        stub = self.root / "watch-stub"
        stub.write_text("#!/bin/sh\necho check >> '%s'\n" % marker)
        stub.chmod(0o755)
        env = {**self.env, "FORGE_WATCH_TRIGGER": "1", "FORGE_WATCH_BIN": str(stub)}
        attention = self.root / ".dev/attention"
        before = {p.name: p.read_bytes() for p in attention.glob("*.json")}
        for event, payload in (("pretooluse", {"tool_name": "Read", "tool_use_id": "u"}),
                               ("subagentstart", {"agent_id": "a1", "agent_type": "Explore"}),
                               ("subagentstop", {"agent_id": "a1"})):
            result = self.run_hook(event, {"session_id": "native", **payload}, env)
            self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertEqual({p.name: p.read_bytes() for p in attention.glob("*.json")}, before)
        # Positive control: the legacy posttooluse path still kicks the watcher, exactly once.
        self.run_hook("posttooluse", {"session_id": "native", "tool_name": "Read",
                                      "tool_use_id": "u2"}, env)
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)
        self.assertEqual(marker.read_text().splitlines(), ["check"])

    # --- legacy current/prompt/stop records are identical with and without the live feature ---

    def legacy_records(self, live_enabled):
        root = Path(tempfile.mkdtemp(dir=self.root))
        (root / ".dev").mkdir()
        env = {**self.env, "FORGE_CC_PANE_META": "0\ts\t%s\t5\t$9\t1700000000" % root,
               "FORGE_CC_LIVE": "1" if live_enabled else "0"}
        steps = (("userpromptsubmit", {"prompt": "hello", "session_id": "native", "turn_id": "turn"}),
                 ("pretooluse", {"session_id": "native", "tool_name": "Bash", "tool_use_id": "u",
                                 "tool_input": {"command": "ls"}}),
                 ("subagentstart", {"session_id": "native", "agent_id": "a1", "agent_type": "Explore"}),
                 ("posttooluse", {"session_id": "native", "tool_name": "Bash", "tool_use_id": "u",
                                  "tool_input": {"command": "ls"}}),
                 ("subagentstop", {"session_id": "native", "agent_id": "a1"}),
                 ("stop", {"session_id": "native", "turn_id": "turn", "last_assistant_message": "done"}))
        for event, payload in steps:
            self.assertEqual(self.run_hook(event, payload, env).returncode, 0)
        volatile = re.compile(r"(?i)(_at$|_precise$|^at$|updated|started|ended|capture|"
                              r"^ts$|^seq$|launch_id|incarnation|nonce|sha256|recent|^root$)")

        def norm(value):
            if isinstance(value, dict):
                return {k: norm(v) for k, v in sorted(value.items()) if not volatile.search(k)}
            if isinstance(value, list):
                return [norm(v) for v in value]
            if isinstance(value, str):
                return re.sub(r"\d{8}T\d{6,}Z?|[0-9a-f]{8,}", "#", value)
            return value
        out = {}
        for path in sorted((root / ".dev/attention").rglob("*.json")):
            if path.name.startswith("live."):
                continue
            name = re.sub(r"[0-9a-f]{8,}|\d{8}T\d{6}Z?|c-[A-Za-z0-9_-]+", "#", path.name)
            out[name] = norm(json.loads(path.read_text()))
        return out

    def test_current_prompt_stop_records_are_unchanged_by_the_live_feature(self):
        enabled, disabled = self.legacy_records(True), self.legacy_records(False)
        for prefix in ("current.", "prompt.", "stop."):
            self.assertTrue(any(n.startswith(prefix) for n in enabled), sorted(enabled))
        for name in enabled:
            if name.startswith("turn."):
                # The turn record may gain only the indexed interim list.
                enabled[name].pop("interim", None)
                enabled[name].pop("interim_dropped", None)
        self.assertEqual(enabled, disabled)


if __name__ == "__main__":
    unittest.main()
