"""G0 probe for orchestrator-live-activity: recorder, isolation, analysers, decisions, evidence.

No test here starts a model. The two tmux tests use a private tmux server and the fake agent in
fixtures/live_activity_fake_agent.py; they are skipped when tmux is not installed.
"""
import contextlib
import importlib.util
import io
import json
import os
import shlex
import signal
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("live_activity_probe", HERE / "live_activity_probe.py")
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)
WSPEC = importlib.util.spec_from_file_location("live_activity_work_model", HERE / "fixtures/live_activity_work_model.py")
WORK = importlib.util.module_from_spec(WSPEC)
WSPEC.loader.exec_module(WORK)
CAPTURE = HERE / "fixtures/hook_capture.py"
FAKE = HERE / "fixtures/live_activity_fake_agent.py"
SECRET = "sk-" + "A1b2C3d4E5f6G7h8"


def rec(event, t, **payload):
    payload["hook_event_name"] = event
    payload.setdefault("session_id", "main")
    return {"time_ns": int(t * 1e9), "payload": payload, "probe": {"received_ns": int(t * 1e9)}}


def turn(t, prompt, stop_after=1.0, **stop):
    return [rec("UserPromptSubmit", t, prompt=prompt), rec("Stop", t + stop_after, **stop)]


def raw_of(records, **extra):
    base = {"token": "ABC123", "records": sorted(records, key=lambda r: r["time_ns"]), "screens": [],
            "sizes": [], "transcript_blocks": None, "async": [], "replay": {}, "codex": {},
            "static": {"stall_table_max_s": 1800, "bash_max_timeout_ms_setting": None,
                       "longest_background_agent_s": None}}
    base.update(extra)
    return base


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="forge-g0-capture-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.evidence = self.root / "events"
        self.evidence.mkdir()
        self.adapter = self.root / "adapter.py"
        self.adapter.write_text("import json,sys\njson.dump({'argv':sys.argv[1:]},open('received.json','w'))\n")

    def run_hook(self, payload, probe=None):
        config = {"provider": "claude", "python": sys.executable, "adapter": str(self.adapter),
                  "root": str(self.root), "environment": dict(os.environ), "evidence": str(self.evidence)}
        if probe is not None:
            config["probe"] = probe
        path = self.root / "config.json"
        path.write_text(json.dumps(config))
        done = subprocess.run([sys.executable, str(CAPTURE), str(path)], input=json.dumps(payload),
                              text=True, capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "")
        records = [json.loads(p.read_text()) for p in sorted(self.evidence.glob("*.json"))]
        for p in self.evidence.glob("*.json"):
            p.unlink()
        return records[-1]

    def test_default_mode_records_new_events_without_forwarding_or_probe_fields(self):
        for event in ("PreToolUse", "SubagentStart", "SubagentStop"):
            record = self.run_hook({"hook_event_name": event, "agent_id": "a1"})
            self.assertIsNone(record["adapter_argv"])
            self.assertNotIn("probe", record)
            self.assertFalse((self.root / "received.json").exists())
        record = self.run_hook({"hook_event_name": "Stop"})
        self.assertNotIn("duration_ns", record["adapter_result"])
        self.assertNotIn("probe", record)

    def test_probe_mode_adds_receipt_stat_duration_and_timed_work_model(self):
        transcript = self.root / "t.jsonl"
        transcript.write_text("")
        work = self.root / "work"
        probe = {"work_model": str(HERE / "fixtures/live_activity_work_model.py"), "work_state": str(work)}
        first = self.run_hook({"hook_event_name": "PreToolUse", "session_id": "s", "tool_name": "Bash",
                               "tool_use_id": "t1", "tool_input": {"command": "printf " + SECRET},
                               "transcript_path": str(transcript)}, probe)
        self.assertFalse((self.root / "received.json").exists(), "PreToolUse must never be forwarded")
        self.assertIsInstance(first["probe"]["work_model"]["ns"], int)
        self.assertEqual(first["probe"]["transcript_stat"]["size"], 0)
        with transcript.open("a") as stream:
            stream.write(json.dumps({"type": "assistant", "sessionId": "s", "message": {"content": [
                {"type": "text", "text": "token=" + SECRET + " done"}]}}) + "\n")
        second = self.run_hook({"hook_event_name": "PreToolUse", "session_id": "s", "tool_name": "Read",
                                "tool_use_id": "t2", "tool_input": {}, "transcript_path": str(transcript)}, probe)
        self.assertEqual(second["probe"]["work_model"]["result"]["segments"], 1)
        written = "".join(p.read_text() for p in (work / "payloads").glob("*.txt"))
        written += (work / "live.json").read_text()
        self.assertNotIn(SECRET, written)
        stop = self.run_hook({"hook_event_name": "Stop"}, probe)
        self.assertIsInstance(stop["adapter_result"]["duration_ns"], int)
        self.assertIsNone(stop["probe"]["work_model"])


class WorkModelTests(unittest.TestCase):
    def test_ingests_only_main_chain_text_of_the_session_and_persists_its_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            transcript = tmp / "t.jsonl"
            transcript.write_text(json.dumps({"type": "assistant", "sessionId": "s",
                                              "message": {"content": [{"type": "text", "text": "old"}]}}) + "\n")
            payload = {"session_id": "s", "transcript_path": str(transcript), "tool_input": {}}
            self.assertEqual(WORK.run(payload, tmp / "w")["segments"], 0, "starts at the current size")
            lines = [{"type": "assistant", "sessionId": "s", "isSidechain": True, "message": {"content": [{"type": "text", "text": "child"}]}},
                     {"type": "assistant", "sessionId": "other", "message": {"content": [{"type": "text", "text": "x"}]}},
                     {"type": "user", "sessionId": "s", "message": {"content": "assistant"}},
                     {"type": "assistant", "sessionId": "s", "message": {"content": [{"type": "text", "text": "mine"}]}}]
            with transcript.open("a") as stream:
                stream.write("".join(json.dumps(x) + "\n" for x in lines) + '{"partial":')
            self.assertEqual(WORK.run(payload, tmp / "w")["segments"], 1)
            live = json.loads((tmp / "w/live.json").read_text())
            self.assertEqual(live["tx"]["offset"], transcript.stat().st_size - len('{"partial":'))
            self.assertEqual(oct((tmp / "w/live.json").stat().st_mode & 0o777), "0o600")


class IsolationTests(unittest.TestCase):
    def sandbox(self, display=None):
        sb = PROBE.build_sandbox("/usr/bin/true", None)
        self.addCleanup(shutil.rmtree, sb["scratch"], True)
        sb["pane_env"] = PROBE.scrubbed_env()
        pane = {"pane_id": "%7", "pane_index": "0", "session_name": sb["session"], "window_panes": "2",
                "session_id": "$3", "session_created": "1700000000", "pid": "42",
                "socket_path": str(sb["socket"])}
        meta = "\t".join(["0", sb["session"], str(sb["root"]), "2", "$3", "1700000000"])
        env = PROBE.adapter_env(sb["pane_env"], meta, pane["socket_path"] + ",42,0", "%7")
        sb["capture_cfg"] = PROBE.write_capture_config(sb, env)
        sb["capture_extra_cfg"] = PROBE.write_capture_config(sb, env, name="capture-extra.json",
                                                            evidence=sb["hooks_extra"])
        settings = PROBE.write_settings(sb, display or {})
        return sb, pane, env, settings

    def test_scrubbed_env_keeps_no_inherited_tmux_forge_or_provider_variable(self):
        noisy = dict(os.environ, TMUX="/tmp/tmux-501/default,1,0", TMUX_PANE="%1", FORGE_ROLE="worker",
                     ANTHROPIC_API_KEY="x", CLAUDE_CONFIG_DIR="/x", CODEX_HOME="/x", CLOUDFLARE_API_TOKEN="x")
        with mock.patch.dict(os.environ, noisy, clear=True):
            env = PROBE.scrubbed_env()
        self.assertLessEqual(set(env), set(PROBE.ENV_KEEP) | {"TERM"})

    def test_the_checked_sandbox_is_accepted(self):
        sb, pane, env, settings = self.sandbox()
        PROBE.confine(sb, sb["capture_cfg"], settings, env, pane)

    def test_every_escape_is_refused_before_launch(self):
        sb, pane, env, settings = self.sandbox()
        outside = str(PROBE.ROOT)
        cases = {
            "meta root": dict(env, FORGE_CC_PANE_META=env["FORGE_CC_PANE_META"].replace(str(sb["root"]), outside)),
            "watch bin": dict(env, FORGE_WATCH_BIN=str(Path.home() / "bin/forge-watch")),
            "default socket": dict(env, TMUX="/private/tmp/tmux-%d/default,1,0" % os.getuid()),
            "other pane": dict(env, TMUX_PANE="%1"),
            "stray forge var": dict(env, FORGE_STATE_DIR="/tmp/x"),
        }
        for name, bad in cases.items():
            cfg = PROBE.write_capture_config(sb, bad, name="bad.json")
            with self.subTest(name), self.assertRaises(PROBE.Refused):
                PROBE.confine(sb, cfg, settings, bad, pane)
        cfg = PROBE.write_capture_config(sb, env, name="bad.json", evidence=PROBE.ROOT / ".dev")
        with self.assertRaises(PROBE.Refused):
            PROBE.confine(sb, cfg, settings, env, pane)
        hostile = [dict(settings[0], hooks={"Stop": [{"hooks": [{"type": "command", "command": "/bin/rm -rf " + outside}]}]})]
        with self.assertRaises(PROBE.Refused):
            PROBE.confine(sb, sb["capture_cfg"], hostile, env, pane)

    def test_generated_settings_have_no_status_line_and_no_command_outside_scratch(self):
        sb, pane, env, settings = self.sandbox(display=PROBE.display_settings())
        for doc in settings:
            self.assertNotIn("statusLine", doc)
            for groups in doc["hooks"].values():
                for group in groups:
                    for hook in group["hooks"]:
                        argv = shlex.split(hook["command"])
                        self.assertEqual(argv[0], sys.executable)
                        for arg in argv[1:]:
                            self.assertTrue(PROBE.inside(arg, sb["scratch"]), arg)
        with mock.patch.object(Path, "home", return_value=Path(tempfile.mkdtemp())) as home:
            self.addCleanup(shutil.rmtree, home.return_value, True)
            (home.return_value / ".claude").mkdir()
            (home.return_value / ".claude/settings.json").write_text(json.dumps(
                {"statusLine": {"type": "command", "command": "/bin/sh -c 'touch /tmp/x'"}, "tui": "fullscreen"}))
            self.assertEqual(PROBE.display_settings(), {"tui": "fullscreen"})
        with self.assertRaises(PROBE.Refused):
            PROBE.check_settings(sb, [dict(settings[0], statusLine={"type": "command", "command": "true"})])

    def test_launch_never_skips_permissions_and_loads_only_project_settings(self):
        sb, _, _, settings = self.sandbox()
        argv = PROBE.launch_argv(sb)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "project")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(settings[0]["permissions"]["allow"], PROBE.ALLOW)
        self.assertTrue(all(not a.startswith("Bash(*") and a != "Bash" for a in PROBE.ALLOW))


def blocks(*items):
    return [{"end": end, "ts": ts, "text": text} for end, ts, text in items]


class AnalyserTests(unittest.TestCase):
    def test_no_data_is_never_pass_or_fail(self):
        out = PROBE.analyze(raw_of([]))
        self.assertEqual(set(out), {"M%d" % i for i in range(1, 14)})
        for key, value in out.items():
            if key in ("M12",):
                continue        # part (a) reads the committed Codex trace
            self.assertIn(value["status"], ("NOT-MEASURED", "INFO"), key)

    def test_m1_needs_three_events_and_all_four_keys(self):
        full = {"transcript_path": "/t", "tool_name": "Bash", "tool_input": {}, "tool_use_id": "x"}
        ups = rec("UserPromptSubmit", 0, prompt="p")
        self.assertEqual(PROBE.m1([ups] + [rec("PreToolUse", i, **full) for i in (1, 2)], "main")["status"], "NOT-MEASURED")
        self.assertEqual(PROBE.m1([rec("PreToolUse", i, **full) for i in (1, 2, 3)], "main")["status"], "PASS")
        part = dict(full)
        del part["tool_use_id"]
        got = PROBE.m1([rec("PreToolUse", 1, **full), rec("PreToolUse", 2, **full), rec("PreToolUse", 3, **part)], "main")
        self.assertEqual((got["status"], got["observed"]["missing_keys"]), ("FAIL", ["tool_use_id"]))

    def test_m2_times_blocks_from_size_samples(self):
        b = blocks(*[(100 * i, 10.0 * i, "t") for i in range(1, 7)])
        fast = [[0.0, 50]] + [[10.0 * i + 0.3, 100 * i] for i in range(1, 7)]
        self.assertEqual(PROBE.m2({"transcript_blocks": b, "sizes": fast})["status"], "PASS")
        slow = [[0.0, 50]] + [[10.0 * i + 2.0, 100 * i] for i in range(1, 7)]
        self.assertEqual(PROBE.m2({"transcript_blocks": b, "sizes": slow})["status"], "FAIL")
        nostamp = blocks(*[(100 * i, None, "t") for i in range(1, 7)])
        self.assertEqual(PROBE.m2({"transcript_blocks": nostamp, "sizes": fast})["status"], "NOT-MEASURED")
        self.assertEqual(PROBE.m2({"transcript_blocks": b[:3], "sizes": fast})["status"], "NOT-MEASURED")

    def test_m2_rejects_negative_delays(self):
        b = blocks(*[(100 * i, 10.0 * i, "t") for i in range(1, 7)])
        early = [[0.0, 50]] + [[10.0 * i - 3.0, 100 * i] for i in range(1, 7)]
        got = PROBE.m2({"transcript_blocks": b, "sizes": early})
        self.assertEqual(got["status"], "NOT-MEASURED", "on disk before its own timestamp never helps a PASS")

    def test_m3_prices_ingest_worker_and_async_separately(self):
        def pre(ms):
            r = rec("PreToolUse", ms, tool_input={})
            r["probe"]["work_model"] = {"ns": int(ms * 1e6)}
            return r
        cheap = [pre(10), pre(12), pre(14)]
        replay = {"PreToolUse": [40] * 5, "PostToolUse": [40] * 5, "candidate": "applied", "traversed": 5}
        self.assertEqual(PROBE.m3(cheap, raw_of(cheap, replay=replay))["status"], "PASS")
        costly = [pre(300), pre(310), pre(320)]
        got = PROBE.m3(costly, raw_of(costly, replay=replay))
        self.assertEqual((got["status"], got["parts"]["ingest"]), ("FAIL", "FAIL"))
        slow_worker = dict(replay, PreToolUse=[400] * 5)
        untraversed = dict(replay, traversed=0)
        self.assertEqual(PROBE.m3(cheap, raw_of(cheap, replay=untraversed))["parts"]["worker"], "NOT-MEASURED")
        got = PROBE.m3(cheap, raw_of(cheap, replay=slow_worker))
        self.assertEqual((got["status"], got["parts"]["worker"]), ("PASS", "INFO"),
                         "the worker no-op cannot fail: its cost is INFO and never decides M3")
        self.assertEqual(got["observed"]["worker_delta_ms"], 360.0)
        self.assertEqual(PROBE.m3(cheap[:2], raw_of(cheap[:2], replay=replay))["parts"]["ingest"], "NOT-MEASURED")
        post = rec("PostToolUse", 5, tool_input={"command": "./probe-sleep 0 ASYNC-CAL"},
                   tool_response={"stdout": "PROBE-SLEEP-START 1000200000"})
        got = PROBE.m3(cheap + [post], raw_of(cheap, replay=replay, **{"async": [{"hook_start_ns": 1000000000}]}))
        self.assertEqual(got["observed"]["async"], "HONOURED")

    def test_m4_names_the_single_child_only_key_and_ignores_the_agent_call(self):
        parent = rec("PreToolUse", 1, tool_name="Bash", tool_input={"command": "printf 'PARENT-ABC123'"}, tool_use_id="p")
        agent = rec("PostToolUse", 2, tool_name="Agent", tool_input={"prompt": "run printf 'CHILD-ABC123'"}, tool_use_id="a")
        child = rec("PreToolUse", 3, tool_name="Bash", tool_input={"command": "printf 'CHILD-ABC123'"},
                    tool_use_id="c", agent_id="sub1")
        got = PROBE.m4([parent, agent, child], raw_of([]))
        self.assertEqual((got["status"], got["child_key"]), ("PASS", "agent_id"))
        self.assertEqual(PROBE.m4([parent, agent], raw_of([]))["status"], "FAIL")
        self.assertEqual(PROBE.m4([parent], raw_of([]))["status"], "NOT-MEASURED")

    def s4(self, k, t, stop_late=True, same=True):
        out = turn(t, "G0-ABC123-S4-%d. go" % k)
        out.append(rec("PreToolUse", t + 0.5, tool_name="Agent", tool_input={}))
        out.append(rec("SubagentStart", t + 0.6, agent_id="ag-%d" % k))
        out.append(rec("SubagentStop", t + (5 if stop_late else 0.8), agent_id="ag-%d" % k if same else "zz"))
        return out

    def test_m5_needs_shared_id_and_late_stop_in_three_runs(self):
        recs = self.s4(1, 0) + self.s4(2, 10) + self.s4(3, 20)
        ts = PROBE.turns(sorted(recs, key=lambda r: r["time_ns"]), "main")
        got = PROBE.m5(recs, raw_of(recs), ts)
        self.assertEqual((got["status"], got["agent_id_path"]), ("PASS", "agent_id"))
        early = self.s4(1, 0) + self.s4(2, 10, stop_late=False) + self.s4(3, 20)
        ts = PROBE.turns(sorted(early, key=lambda r: r["time_ns"]), "main")
        self.assertEqual(PROBE.m5(early, raw_of(early), ts)["status"], "FAIL")
        idle = turn(0, "G0-ABC123-S4-1. go")
        self.assertEqual(PROBE.m5(idle, raw_of(idle), PROBE.turns(idle, "main"))["status"], "NOT-MEASURED")
        unloaded = raw_of(recs, extra_settings_loaded=False)
        self.assertEqual(PROBE.m5(recs, unloaded, PROBE.turns(sorted(recs, key=lambda r: r["time_ns"]), "main"))["status"],
                         "NOT-MEASURED")

    def test_m5_rejects_a_shared_session_id_without_an_agent_id(self):
        recs = []
        for k, t in ((1, 0), (2, 10), (3, 20)):
            recs += turn(t, "G0-ABC123-S4-%d. go" % k)
            recs.append(rec("PreToolUse", t + 0.5, tool_name="Agent", tool_input={}))
            recs.append(rec("SubagentStart", t + 0.6, transcript_path="/same/t.jsonl"))
            recs.append(rec("SubagentStop", t + 5, transcript_path="/same/t.jsonl"))
        recs = sorted(recs, key=lambda r: r["time_ns"])
        got = PROBE.m5(recs, raw_of(recs), PROBE.turns(recs, "main"))
        self.assertEqual((got["status"], got.get("agent_id_path")), ("FAIL", None))
        same = [dict(r, payload=dict(r["payload"], agent_id="ag-same")) if PROBE.event_of(r).startswith("Subagent") else r
                for r in recs]
        self.assertEqual(PROBE.m5(same, raw_of(same), PROBE.turns(same, "main"))["status"], "FAIL",
                         "one id for three agents is not an agent id")

    def test_m6_finds_the_launch_id_path_in_the_notification(self):
        recs = []
        for k, t in ((1, 0), (2, 10), (3, 20)):
            recs += turn(t, "G0-ABC123-S5-%d. go" % k)
            recs.append(rec("PostToolUse", t + 0.5, tool_name="Bash", tool_input={"command": "./probe-sleep 20"},
                            tool_response={"backgroundTaskId": "bg%04d" % k}))
            recs += turn(t + 5, "<task-notification><task-id>bg%04d</task-id></task-notification>" % k)
        recs = sorted(recs, key=lambda r: r["time_ns"])
        got = PROBE.m6(recs, PROBE.turns(recs, "main"))
        self.assertEqual(got["observed"]["requested"]["status"], "PASS")
        self.assertEqual(got["observed"]["requested"]["launch_id_path"], "tool_response.backgroundTaskId")
        self.assertEqual(got["observed"]["auto"]["status"], "NOT-MEASURED")
        self.assertEqual(got["status"], "NOT-MEASURED", "one type unmeasured: not an overall PASS")
        decided = PROBE.decisions(PROBE.analyze(raw_of(recs)))
        self.assertEqual((decided["CAP_BG_REQUESTED"], decided["CAP_BG_AUTO"]), (True, False))

    def test_m6_rejects_echoed_stdout_and_needs_every_run(self):
        def build(k_runs, response):
            recs = []
            for k, t in k_runs:
                recs += turn(t, "G0-ABC123-S5-%d. go" % k)
                recs.append(rec("PostToolUse", t + 0.5, tool_name="Bash", tool_input={"command": "./probe-sleep 20"},
                                tool_use_id="toolu_shared", tool_response=response(k)))
                recs += turn(t + 5, "<task-notification><output>PROBE-SLEEP-START %d</output> main "
                                    "toolu_shared</task-notification>" % (1000 + k))
            return sorted(recs, key=lambda r: r["time_ns"])
        echoed = build(((1, 0), (2, 10), (3, 20)), lambda k: {"stdout": "PROBE-SLEEP-START %d" % (1000 + k)})
        got = PROBE.m6(echoed, PROBE.turns(echoed, "main"))
        self.assertEqual(got["observed"]["requested"]["status"], "FAIL", "stdout and shared ids are not launch ids")
        missing = [r for r in self.bg_runs() if "S5-3" not in json.dumps(r["payload"]) and "bg0003" not in json.dumps(r["payload"])]
        got = PROBE.m6(missing, PROBE.turns(missing, "main"))
        self.assertEqual(got["observed"]["requested"]["status"], "NOT-MEASURED")

    def bg_runs(self):
        recs = []
        for k, t in ((1, 0), (2, 10), (3, 20)):
            recs += turn(t, "G0-ABC123-S5-%d. go" % k)
            recs.append(rec("PostToolUse", t + 0.5, tool_name="Bash", tool_input={"command": "./probe-sleep 20"},
                            tool_response={"backgroundTaskId": "bg%04d" % k}))
            recs += turn(t + 5, "<task-notification><task-id>bg%04d</task-id></task-notification>" % k)
        return sorted(recs, key=lambda r: r["time_ns"])

    def test_m7_compares_with_the_last_text_block_of_the_turn(self):
        recs, b = [], []
        for i in range(3):
            recs += turn(10 * i, "p%d" % i, last_assistant_message="final %d" % i)
            b += blocks((100 * i + 50, 10 * i + 0.2, "mid %d" % i), (100 * i + 90, 10 * i + 0.8, "final %d" % i))
        ts = PROBE.turns(recs, "main")
        self.assertEqual(PROBE.m7({"transcript_blocks": b}, ts)["status"], "PASS")
        b[-1]["text"] = "something else"
        self.assertEqual(PROBE.m7({"transcript_blocks": b}, ts)["status"], "FAIL")
        self.assertEqual(PROBE.m7({"transcript_blocks": None}, ts)["status"], "NOT-MEASURED")

    def screens(self, phases):
        out, t = [], 0.0
        for phase, n, changing in phases:
            for i in range(n):
                out.append({"t": t, "phase": phase, "command": "claude",
                            "digest": "%s-%d" % (phase, i if changing else 0)})
                t += 2.0
        return out

    def test_m8_stability_and_working_gap(self):
        good = self.screens([("idle", 10, False), ("thinking", 10, True), ("command", 10, True), ("after-esc", 10, False)])
        got = PROBE.m8({"screens": good})
        self.assertEqual((got["status"], got["observed"]["candidate_pane_quiet_s"]), ("INFO", 90))
        self.assertNotIn("pane_quiet_s", got)
        noisy = self.screens([("idle", 10, True), ("thinking", 10, True), ("command", 10, True), ("after-esc", 10, False)])
        got = PROBE.m8({"screens": noisy})
        self.assertEqual((got["status"], got["observed"]["without_status_line_would_pass"]), ("INFO", False))
        self.assertEqual(PROBE.m8({"screens": self.screens([("idle", 10, False)])})["status"], "NOT-MEASURED")
        self.assertEqual(PROBE.m8({"screens": good})["parts"]["with_operator_status_line"], "NOT-MEASURED")

    def test_m8_escape_without_a_running_command_is_not_measured(self):
        unproved = self.screens([("idle", 10, False), ("thinking", 10, True), ("command", 10, True),
                                 ("after-esc-unproved", 10, False)])
        self.assertEqual(PROBE.m8({"screens": unproved})["status"], "NOT-MEASURED")

    def test_m9_reads_the_foreground_command_it_saw(self):
        s = [{"t": 0, "phase": "idle", "command": "claude", "digest": "a"},
             {"t": 2, "phase": "after-exit", "command": "zsh", "digest": "b"}]
        self.assertEqual(PROBE.m9({"screens": s})["status"], "PASS")
        s[0]["command"] = "zsh"
        self.assertEqual(PROBE.m9({"screens": s})["status"], "FAIL")
        self.assertEqual(PROBE.m9({"screens": s[:1]})["status"], "NOT-MEASURED")

    def test_m10_counts_tagged_turns_that_end_in_a_stop(self):
        recs = []
        for i in range(3):
            recs += turn(10 * i, "<task-notification>x</task-notification>")
        got = PROBE.m10(PROBE.turns(recs, "main"))
        self.assertEqual((got["status"], got["proved_tags"]), ("PASS", ["task-notification"]))
        recs.append(rec("UserPromptSubmit", 50, prompt="<agent-message>y"))
        self.assertEqual(PROBE.m10(PROBE.turns(recs, "main"))["status"], "FAIL")

    def test_m12_needs_both_parts(self):
        trace = json.loads(PROBE.CODEX_TRACE.read_text())["provider_version"]
        ok = PROBE.m12({"codex": {"version": trace, "rollout_kinds": ["text", "tool", "text", "tool", "text"]}})
        self.assertEqual(ok["status"], "PASS")
        self.assertEqual(PROBE.m12({"codex": {"version": trace, "rollout_kinds": ["tool", "text"]}})["status"], "FAIL")
        self.assertEqual(PROBE.m12({"codex": {"version": "other", "rollout_kinds": None}})["status"], "NOT-MEASURED")


class DecisionTests(unittest.TestCase):
    def test_nothing_measured_selects_every_fallback_and_the_stop_rule(self):
        got = PROBE.decisions(PROBE.analyze(raw_of([])))
        for key in ("CAP_TOOL_START", "REGISTER_PRETOOLUSE", "HOOK_INGEST", "BUILD_G5", "CAP_SUBAGENTS",
                    "CAP_BG_REQUESTED", "CAP_BG_AUTO", "CAP_PANE_CHURN", "CAP_AGENT_EXIT", "CODEX_MID_TEXT"):
            self.assertFalse(got[key], key)
        self.assertFalse(got["STOP_BEFORE_G1"], "nothing measured is never the stop rule")
        self.assertTrue(got["INCONCLUSIVE"])
        self.assertIsNone(got["PANE_QUIET_S"])
        self.assertEqual(got["FINAL_DEDUPE"], "equality-or-containment")
        self.assertEqual(got["WORK_HARNESS_TAGS"], ["agent-message", "task-notification"])
        self.assertEqual(got["STAGE_WAIT_MAX_S"], 1800)
        self.assertEqual(got["UNMEASURED_CONSTANTS"], ["INFLIGHT_MAX_S", "TOOL_OPEN_MAX_S"])

    def base(self):
        m = PROBE.analyze(raw_of([]))
        m["M2"] = PROBE.result("FAIL")
        m["M3"] = PROBE.result("FAIL", {}, parts={"ingest": "FAIL", "worker": "INFO"})
        return m

    def test_stop_rule_needs_both_mid_turn_paths_measured_and_failed(self):
        m = self.base()
        got = PROBE.decisions(m)
        self.assertEqual((got["STOP_BEFORE_G1"], got["INCONCLUSIVE"]), (True, False))
        m["M2"] = PROBE.result("PASS")
        self.assertEqual((PROBE.decisions(m)["STOP_BEFORE_G1"], PROBE.decisions(m)["INCONCLUSIVE"]), (False, False))
        for unmeasured in ("M2", "M3"):
            m = self.base()
            m[unmeasured] = PROBE.result("NOT-MEASURED", {}, parts={"ingest": "NOT-MEASURED", "worker": "NOT-MEASURED"})
            got = PROBE.decisions(m)
            self.assertEqual((got["STOP_BEFORE_G1"], got["INCONCLUSIVE"]), (False, True), unmeasured)
        m = self.base()
        m["M2"] = PROBE.result("PASS")
        m["M3"] = PROBE.result("NOT-MEASURED", {}, parts={"ingest": "NOT-MEASURED", "worker": "INFO"})
        self.assertTrue(PROBE.decisions(m)["INCONCLUSIVE"], "M2 PASS does not cover an unmeasured ingest")

    def test_tool_start_and_pretooluse_follow_m1_and_ingest_only(self):
        m = self.base()
        m["M1"] = PROBE.result("PASS")
        m["M3"] = PROBE.result("PASS", {}, parts={"ingest": "PASS", "worker": "INFO"})
        got = PROBE.decisions(m)
        self.assertEqual((got["HOOK_INGEST"], got["REGISTER_PRETOOLUSE"], got["CAP_TOOL_START"]), (True, True, True))
        m["M1"] = PROBE.result("FAIL")
        got = PROBE.decisions(m)
        self.assertEqual((got["HOOK_INGEST"], got["REGISTER_PRETOOLUSE"], got["CAP_TOOL_START"]), (True, False, False))
        m["M1"] = PROBE.result("PASS")
        m["M3"] = PROBE.result("NOT-MEASURED", {}, parts={"ingest": "NOT-MEASURED", "worker": "INFO"})
        got = PROBE.decisions(m)
        self.assertEqual((got["REGISTER_PRETOOLUSE"], got["CAP_TOOL_START"]), (False, False))

    def test_pane_churn_stays_off_while_the_status_line_part_is_unmeasured(self):
        m = self.base()
        m["M8"] = PROBE.result("INFO", {"without_status_line_would_pass": True, "candidate_pane_quiet_s": 90},
                               parts={"without_status_line": "INFO", "with_operator_status_line": "NOT-MEASURED"})
        got = PROBE.decisions(m)
        self.assertEqual((got["CAP_PANE_CHURN"], got["PANE_QUIET_S"]), (False, None))

    def test_static_m13_reads_the_committed_stall_table(self):
        self.assertEqual(PROBE.static_m13()["stall_table_max_s"], 1800)

    def test_stated_limits_follow_ruling_three(self):
        got = PROBE.decisions(PROBE.analyze(raw_of([])))
        summary = PROBE.public_summary(raw_of([]), PROBE.analyze(raw_of([])), got,
                                       {"ran_at": "x", "wall_clock_s": 1, "versions": {}})
        self.assertEqual(len(summary["stated_limits"]), 4, "three from ruling 3, one for pane churn")


class EvidenceTests(unittest.TestCase):
    def summary(self):
        m = PROBE.analyze(raw_of([]))
        return PROBE.public_summary(raw_of([]), m, PROBE.decisions(m),
                                    {"ran_at": "2026-12-06T00:00:00Z", "wall_clock_s": 1, "versions": {"claude": "x"}})

    def test_markdown_covers_every_measurement_and_the_decision_table(self):
        md = PROBE.render_markdown(self.summary())
        for i in range(1, 14):
            self.assertIn("| M%d |" % i, md)
        for heading in ("## Branch-decision table", "## Stop rule", "## Stated limits", "## Isolation contract"):
            self.assertIn(heading, md)

    def test_evidence_pair_is_written_once_recovers_a_partial_pair_and_carries_no_local_path(self):
        with tempfile.TemporaryDirectory() as out:
            paths = PROBE.write_evidence(out, self.summary())
            self.assertEqual([p.name for p in paths], ["g0-evidence.json", "g0-evidence.md"])
            with self.assertRaises(FileExistsError):
                PROBE.write_evidence(out, self.summary())
        with tempfile.TemporaryDirectory() as out:
            (Path(out) / "g0-evidence.md").write_text("# G0 evidence — partial")
            PROBE.write_evidence(out, self.summary())
            self.assertIn("## Branch-decision table", (Path(out) / "g0-evidence.md").read_text())
            self.assertEqual(sorted(p.name for p in Path(out).iterdir()), ["g0-evidence.json", "g0-evidence.md"])
        leaky = dict(self.summary(), residue=[str(Path.home() / ".claude")])
        with tempfile.TemporaryDirectory() as out, self.assertRaises(PROBE.Refused):
            PROBE.write_evidence(out, leaky)


# The project-trust dialog exactly as the real probe captured it (coder-report.md, p1r7 Step 8 run).
REAL_TRUST_SCREEN = """\
 Quick safety check: Is this a project you created or one you trust? (Like your own code, a
 well-known open source project, or work from your team). If not, take a moment to review
 what's in this folder first.

 Claude Code'll be able to read, edit, and execute files here.

 \u26a0 This folder pre-approves 6 tool permissions in .claude/settings.json:
   Bash(printf:*), Bash(./probe-sleep:*), Bash(false), Agent, and Read(./probe-input.txt)
 These will apply without asking. Only proceed if you trust this configuration.
 \u26a0 This folder configures hooks that can run commands without asking, declared in
 .claude/settings.json

 Trusting this folder loads .claude/settings.json (runs commands).

 \u276f No, exit
   Yes, I trust this folder

 Enter to confirm \u00b7 Esc to cancel
"""


class TrustDialogTests(unittest.TestCase):
    """p1r8: the trust dialog is read, never assumed; any other dialog is recognised and left alone."""

    def test_the_real_dialog_is_recognised_with_no_selected(self):
        self.assertTrue(PROBE.TRUST_RE.search(REAL_TRUST_SCREEN))
        self.assertEqual(PROBE.trust_rows(REAL_TRUST_SCREEN), (["no", "yes"], 0),
                         "the default row is No: a bare Enter would exit")
        moved = REAL_TRUST_SCREEN.replace(" \u276f No, exit", "   No, exit").replace(
            "   Yes, I trust this folder", " \u276f Yes, I trust this folder")
        self.assertEqual(PROBE.trust_rows(moved), (["no", "yes"], 1))

    def test_the_older_numbered_layout_is_recognised(self):
        older = "Do you trust the files in this folder?\n\n \u276f 1. Yes, proceed\n   2. No, exit\n"
        self.assertEqual(PROBE.trust_rows(older), (["yes", "no"], 0))

    def test_an_unrecognised_layout_is_never_guessed(self):
        unmarked = REAL_TRUST_SCREEN.replace("\u276f No, exit", "  No, exit")
        two_marks = REAL_TRUST_SCREEN.replace("   Yes, I trust", " \u276f Yes, I trust")
        no_yes = REAL_TRUST_SCREEN.replace("   Yes, I trust this folder", "   Yes, trust this folder")
        stray = REAL_TRUST_SCREEN + " \u276f Something else\n"
        for name, screen in (("unmarked", unmarked), ("two marks", two_marks), ("unknown Yes", no_yes),
                             ("stray marker", stray)):
            with self.subTest(name):
                self.assertIsNone(PROBE.trust_rows(screen))

    @staticmethod
    def in_block(path):
        """The real screen with one more line inside the dialog block, above its option rows."""
        return REAL_TRUST_SCREEN.replace(" Trusting this folder", " " + path + "\n Trusting this folder")

    @staticmethod
    def launch_echo(sb, binary):
        return "host%% cd %s && %s --setting-sources project --settings %s\n" % (
            sb["root"], binary, sb["scratch"] / "probe-settings.json")

    def test_the_dialog_must_be_for_the_scratch_folder(self):
        sb = PROBE.build_sandbox("claude", None)
        self.addCleanup(shutil.rmtree, sb["scratch"], True)
        root = str(sb["root"])
        self.assertTrue(PROBE.trust_paths_ok(REAL_TRUST_SCREEN, root, sb), "./probe-sleep is not an absolute path")
        self.assertTrue(PROBE.trust_paths_ok(self.in_block(root), root, sb))
        self.assertFalse(PROBE.trust_paths_ok(REAL_TRUST_SCREEN, str(Path.home()), sb), "pane cwd outside scratch")
        self.assertFalse(PROBE.trust_paths_ok(REAL_TRUST_SCREEN, "", sb))
        self.assertFalse(PROBE.trust_paths_ok(self.in_block("/usr/share/elsewhere"), root, sb))
        self.assertFalse(PROBE.trust_paths_ok(self.in_block("~/projects/x"), root, sb))

    def test_the_launch_echo_above_the_dialog_is_not_part_of_it(self):
        # p1r9: Claude Code draws on the main screen, so the shell's echo of the launch line (the agent binary,
        # outside scratch) stays above the dialog. Fails if the folder check reads the whole capture.
        sb = PROBE.build_sandbox("claude", None)
        self.addCleanup(shutil.rmtree, sb["scratch"], True)
        root = str(sb["root"])
        screen = self.launch_echo(sb, str(Path.home() / ".local/bin/claude")) + "\n" + REAL_TRUST_SCREEN
        self.assertEqual(PROBE.trust_rows(screen), (["no", "yes"], 0))
        self.assertTrue(PROBE.trust_paths_ok(screen, root, sb), "the binary path in the launch echo is scrollback")
        block, head = PROBE.trust_block(screen)
        self.assertTrue(block[0].lstrip().startswith("Quick safety check"))
        self.assertTrue(block[-1].strip().endswith("Yes, I trust this folder"))

    def test_an_outside_path_inside_the_block_is_refused_with_scratch_paths_above(self):
        sb = PROBE.build_sandbox("claude", None)
        self.addCleanup(shutil.rmtree, sb["scratch"], True)
        root = str(sb["root"])
        screen = self.launch_echo(sb, str(sb["bin"] / "claude")) + "\n" + self.in_block("/usr/share/elsewhere")
        self.assertFalse(PROBE.trust_paths_ok(screen, root, sb))

    def test_a_dialog_that_cannot_be_delimited_is_refused(self):
        sb = PROBE.build_sandbox("claude", None)
        self.addCleanup(shutil.rmtree, sb["scratch"], True)
        headless = "\n".join(l for l in REAL_TRUST_SCREEN.splitlines() if "Quick safety check" not in l)
        self.assertIsNone(PROBE.trust_block(headless))
        self.assertIsNone(PROBE.trust_rows(headless))
        self.assertFalse(PROBE.trust_paths_ok(headless, str(sb["root"]), sb), "fails closed")

    def test_the_ready_screen_must_be_recognised_positively(self):
        self.assertTrue(PROBE.ready_screen("fake agent ready\n>\n"))
        self.assertTrue(PROBE.ready_screen("\u256d\u2500\u2500\u256e\n\u2502 > Try \"fix lint errors\"\n\u2570\u2500\u2500\u256f\n? for shortcuts\n"))
        self.assertTrue(PROBE.ready_screen("Welcome\n\u276f \n"))
        self.assertFalse(PROBE.ready_screen(REAL_TRUST_SCREEN), "a dialog is not the ready screen")
        self.assertFalse(PROBE.ready_screen("fake agent ready\n"), "no input-prompt row")
        self.assertFalse(PROBE.ready_screen("host% cd /tmp/x && claude --model m\n"))
        self.assertFalse(PROBE.ready_screen(""))

    def test_dialogs_are_detected_and_an_idle_agent_is_not(self):
        login = "Select login method:\n\n \u276f 1. Claude account with subscription\n   2. Anthropic Console account\n"
        self.assertTrue(PROBE.DIALOG_RE.search(REAL_TRUST_SCREEN))
        self.assertTrue(PROBE.DIALOG_RE.search(login))
        self.assertTrue(PROBE.DIALOG_RE.search("Settings error\n \u276f 1. Exit and fix manually\n   2. Continue\n"))
        idle = "fake agent ready\nWorking on: G0-ABC123-S0. Reply with exactly: READY\nDone.\n"
        self.assertIsNone(PROBE.DIALOG_RE.search(idle))
        self.assertIsNone(PROBE.DIALOG_RE.search("> G0-ABC123-S1-1. Write one short sentence\n? for shortcuts\n"))

    def test_the_shell_echo_of_the_launch_line_is_not_the_agents_screen(self):
        launch = "cd /private/var/folders/x/T/forge-g0-abc/root && /usr/local/bin/claude --setting-sources project " \
                 "--settings /private/var/folders/x/T/forge-g0-abc/probe-settings.json --session-id 1234"
        echo = "host% " + launch + "\n\n"
        wrapped = "host% " + launch[:120] + "\n" + launch[120:] + "\n"
        self.assertFalse(PROBE.agent_drawn(echo, launch))
        self.assertFalse(PROBE.agent_drawn(wrapped, launch), "a wrapped echo is still only the echo")
        self.assertFalse(PROBE.agent_drawn("", launch))
        self.assertTrue(PROBE.agent_drawn(wrapped + "fake agent ready\n", launch))
        self.assertTrue(PROBE.agent_drawn(REAL_TRUST_SCREEN, launch))

    def test_trust_and_dialog_reasons_are_machine_readable(self):
        self.assertIn("dialog-open", PROBE.ABORT_CODES)
        PROBE.ScriptAborted("dialog-open", "x")      # accepted by the code check
        self.assertEqual(PROBE.READY_CODE, "ready-screen-unrecognised")
        self.assertEqual(set(PROBE.TRUST_CODES) - {"agent-exited", "wall-cap"},
                         {"trust-dialog-unrecognised", "trust-dialog-outside-scratch", "trust-selection-unverified",
                          "trust-dialog-not-dismissed"})


def snapshot(root):
    out = {}
    for path in root.rglob("*") if root.exists() else []:
        try:
            if path.is_file():
                st = path.stat()
                out[str(path)] = (st.st_size, st.st_mtime_ns)
        except OSError:
            continue
    return out


@unittest.skipUnless(shutil.which("tmux"), "tmux not installed")
class PrivateServerTests(unittest.TestCase):
    def sandboxes(self):
        made = []
        real = PROBE.build_sandbox

        def spy(*a, **k):
            sb = real(*a, **k)
            made.append(sb)
            self.addCleanup(shutil.rmtree, sb["scratch"], True)   # inconclusive runs keep scratch
            return sb
        return made, mock.patch.object(PROBE, "build_sandbox", spy)

    def assert_gone(self, sb):
        self.assertFalse(sb["scratch"].exists(), "scratch removed")
        self.assertFalse(os.path.lexists(sb["socket"]), "private socket removed")
        alive = subprocess.run(["tmux", "-S", str(sb["socket"]), "list-sessions"], capture_output=True)
        self.assertNotEqual(alive.returncode, 0, "private server gone")

    def fake(self, tmp, *modes):
        wrapper = Path(tmp) / "fake-claude"
        wrapper.write_text("#!/bin/sh\nexec %s %s %s \"$@\"\n" % (sys.executable, FAKE, " ".join(modes)))
        wrapper.chmod(0o755)
        return wrapper

    def assert_no_leak(self, before, sb):
        after = snapshot(PROBE.ROOT / ".dev")
        changed = [p for p, v in after.items() if before.get(p) != v]
        for path in changed:     # a live session may write here concurrently: look for the probe's marks
            self.assertNotIn(sb["label"], path)
            try:
                text = Path(path).read_text(errors="replace")
            except OSError:
                continue
            self.assertNotIn(sb["label"], text, path)
            self.assertNotIn(str(sb["scratch"]), text, path)

    def test_dry_run_launches_no_agent_and_leaves_nothing(self):
        made, patch = self.sandboxes()
        before = snapshot(PROBE.ROOT / ".dev")
        with patch, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(PROBE.main(["dry-run", "--claude", "/usr/bin/false"]), 0)
        report = json.loads(out.getvalue())
        self.assertGreaterEqual(report["self_check"]["capture_records"], 1)
        self.assertNotIn("--dangerously-skip-permissions", report["launch"])
        self.assert_gone(made[0])
        self.assert_no_leak(before, made[0])

    def test_a_fake_agent_run_writes_evidence_and_nothing_outside_scratch(self):
        made, patch = self.sandboxes()
        before = snapshot(PROBE.ROOT / ".dev")
        with tempfile.TemporaryDirectory() as tmp:
            wrapper = self.fake(tmp)
            out = Path(tmp) / "out"
            with patch, contextlib.redirect_stdout(io.StringIO()):
                rc = PROBE.main(["run", "--claude", str(wrapper), "--no-codex", "--out", str(out),
                                 "--time-scale", "0.05", "--scenarios", "s1,s2,exit", "--replay-repeats", "2"])
            self.assertIn(rc, (0, 2))
            data = json.loads((out / "g0-evidence.json").read_text())
            self.assertEqual(set(data["measurements"]), {"M%d" % i for i in range(1, 14)})
            for key, value in data["measurements"].items():
                self.assertIn(value["status"], PROBE.STATUSES, key)
            self.assertEqual(data["measurements"]["M5"]["status"], "NOT-MEASURED")
            self.assertEqual(data["measurements"]["M1"]["status"], "PASS")
            self.assertTrue(data["extra_settings_loaded"])
            self.assertTrue(data["completed"])
            self.assertEqual([(q["name"], q["accepted"], q["stopped"]) for q in data["prompts"]],
                             [("first", True, True), ("s1-1", True, True), ("s1-2", True, True), ("s2", True, True)])
            self.assertEqual(data["inconclusive_reasons"], [])
            self.assertIn("## Branch-decision table", (out / "g0-evidence.md").read_text())
        self.assert_gone(made[0])
        self.assert_no_leak(before, made[0])

    def test_rejected_extra_settings_leave_project_hooks_active(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            with patch, contextlib.redirect_stdout(io.StringIO()):
                rc = PROBE.main(["run", "--claude", str(self.fake(tmp, "--fake-reject-settings")), "--no-codex",
                                 "--out", str(out), "--time-scale", "0.05", "--scenarios", "s1,s2,exit",
                                 "--replay-repeats", "1"])
            self.assertIn(rc, (0, 2))
            data = json.loads((out / "g0-evidence.json").read_text())
            self.assertFalse(data["extra_settings_loaded"], "the --settings document was not loaded")
            self.assertEqual(data["measurements"]["M1"]["status"], "PASS", "project hooks still fired")
            self.assertEqual(data["measurements"]["M5"]["status"], "NOT-MEASURED")
        self.assert_gone(made[0])

    def test_a_failed_launch_is_inconclusive_not_the_stop_rule(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            with patch, contextlib.redirect_stdout(io.StringIO()) as printed:
                rc = PROBE.main(["run", "--claude", str(self.fake(tmp, "--fake-silent")), "--no-codex", "--keep",
                                 "--out", str(out), "--time-scale", "0.05", "--replay-repeats", "1"])
            self.assertEqual(rc, PROBE.EXIT_INCONCLUSIVE)
            self.assertNotEqual(rc, PROBE.EXIT_STOP_RULE)
            report = json.loads(printed.getvalue().strip().splitlines()[-1])
            self.assertEqual((report["status"], report["phase"], report["human_required"], report["evidence_written"],
                              report["reason_code"]), ("INCONCLUSIVE", "launch", True, False, "prompt-not-accepted"))
            self.assertFalse(out.exists(), "no evidence for a launch failure")
            sb = made[0]
            self.assertTrue((sb["raw"] / "startup-screen.txt").is_file(), "--keep keeps the startup screen")
            self.assertFalse(os.path.lexists(sb["socket"]), "--keep never keeps the server")
            shutil.rmtree(sb["scratch"])

    def test_a_session_that_dies_after_its_first_prompt_is_inconclusive(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            with patch, contextlib.redirect_stdout(io.StringIO()) as printed:
                rc = PROBE.main(["run", "--claude", str(self.fake(tmp, "--fake-die-after-first")), "--no-codex",
                                 "--out", str(out), "--time-scale", "0.05", "--scenarios", "s1,s2,exit",
                                 "--replay-repeats", "1"])
            self.assertEqual(rc, PROBE.EXIT_INCONCLUSIVE, "not the stop rule (exit 2)")
            report = json.loads(printed.getvalue().strip().splitlines()[-1])
            self.assertEqual((report["status"], report["phase"], report["evidence_written"], report["reason_code"]),
                             ("INCONCLUSIVE", "session", False, "prompt-not-accepted"))
            self.assertEqual(report["next"], "probe inconclusive - rerun")
            self.assertFalse(out.exists(), "nothing on the committed-evidence path")
            sb = made[0]
            self.assertTrue((sb["raw"] / "raw.json").is_file(), "the raw records survive")
            raw = json.loads((sb["raw"] / "raw.json").read_text())
            self.assertEqual([(e["name"], e["accepted"]) for e in raw["scenarios"] if e.get("prompt")],
                             [("first", True), ("s1-1", False)], "aborted at the first refused prompt; s2 never sent")
            data = json.loads((sb["scratch"] / "evidence/g0-evidence.json").read_text())
            self.assertEqual((data["decisions"]["STOP_BEFORE_G1"], data["decisions"]["INCONCLUSIVE"]), (False, True))
            self.assertFalse(os.path.lexists(sb["socket"]))
            shutil.rmtree(sb["scratch"])

    def run_fake(self, tmp, modes, scenarios, extra=()):
        out = Path(tmp) / "out"
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            rc = PROBE.main(["run", "--claude", str(self.fake(tmp, *modes)), "--no-codex", "--out", str(out),
                             "--time-scale", "0.05", "--scenarios", scenarios, "--replay-repeats", "1"] + list(extra))
        last = printed.getvalue().strip().splitlines()[-1]
        return rc, out, json.loads(last) if last.startswith("{") else None

    def prompt_states(self, sb):
        data = json.loads((sb["scratch"] / "evidence/g0-evidence.json").read_text())
        return data, [(q["name"], q["accepted"], q["stopped"]) for q in data["prompts"]]

    def test_an_agent_that_exits_during_its_fourth_turn_is_inconclusive(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            rc, out, report = self.run_fake(tmp, ["--fake-exit-during", "4"], "s1,s2,s3,exit")
            self.assertEqual(rc, PROBE.EXIT_INCONCLUSIVE)
            self.assertEqual((report["phase"], report["evidence_written"], report["reason_code"]),
                             ("session", False, "agent-exited"))
            self.assertFalse(out.exists(), "no evidence pair")
            data, states = self.prompt_states(made[0])
            self.assertFalse(data["completed"])
            self.assertEqual(states, [("first", True, True), ("s1-1", True, True), ("s1-2", True, True),
                                      ("s2", True, False)], "nothing is typed into the shell after the agent exits")

    def test_a_turn_that_stops_reaching_stop_from_turn_13_is_inconclusive(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            rc, out, report = self.run_fake(tmp, ["--fake-no-stop-from", "13"], "s1,s2,s3,s4,s5,s6,m8,exit")
            self.assertEqual(rc, PROBE.EXIT_INCONCLUSIVE)
            self.assertFalse(out.exists(), "no evidence pair")
            self.assertEqual((report["phase"], report["reason_code"]), ("session", "prompt-not-stopped"))
            data = json.loads((made[0]["scratch"] / "evidence/g0-evidence.json").read_text())
            prompts = data["prompts"]
            self.assertEqual(len(prompts), 13)
            self.assertTrue(all(q["accepted"] and q["stopped"] for q in prompts[:12]))
            self.assertEqual((prompts[12]["accepted"], prompts[12]["stopped"]), (True, False))
            self.assertFalse(data["completed"])

    def test_a_turn_that_never_stops_from_turn_2_aborts_within_its_bound(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            started = time.monotonic()
            rc, out, report = self.run_fake(tmp, ["--fake-no-stop-from", "2"], "s1,s2,exit")
            elapsed = time.monotonic() - started
            self.assertEqual((rc, report["phase"], report["reason_code"]),
                             (PROBE.EXIT_INCONCLUSIVE, "session", "prompt-not-stopped"))
            _, states = self.prompt_states(made[0])
            self.assertEqual(states, [("first", True, True), ("s1-1", True, False)], "aborted at once at s1-1")
            self.assertLess(elapsed, PROBE.WALL_CAP_S / 4, "the per-prompt bound, not the wall-clock cap")
            self.assertFalse(out.exists())

    def test_an_escape_interrupted_turn_counts_as_completed(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            self.run_fake(tmp, ["--fake-m8e-running"], "m8,exit", ["--keep"])
            raw = json.loads((made[0]["raw"] / "raw.json").read_text())
            esc = next(e for e in raw["scenarios"] if e["name"] == "m8-escape")
            entry = next(e for e in raw["scenarios"] if e["name"] == "m8-escape-prompt")
            self.assertEqual((esc["command_proved_running"], esc["escape_sent"]), (True, True))
            self.assertEqual((entry["accepted"], entry["stopped"], entry["completion"]),
                             (True, True, "interrupted-by-escape"))
            self.assertTrue(raw["completed"])
            measured = PROBE.analyze(raw)
            reasons = PROBE.inconclusive_reasons(raw, measured)
            self.assertFalse([r for r in reasons if "prompt" in r or "complete" in r], reasons)

    def test_m2_pass_with_ingest_not_measured_is_inconclusive(self):
        made, patch = self.sandboxes()
        unmeasured = lambda recs, raw: PROBE.result("NOT-MEASURED", {}, "test: ingest unmeasured",
                                                    parts={"ingest": "NOT-MEASURED", "worker": "INFO"})
        with tempfile.TemporaryDirectory() as tmp, patch, mock.patch.object(PROBE, "m3", unmeasured):
            rc, out, report = self.run_fake(tmp, [], "s1,s2,exit")
            self.assertEqual((rc, report["reason_code"]), (PROBE.EXIT_INCONCLUSIVE, "measurement-not-taken"))
            self.assertFalse(out.exists())
            data = json.loads((made[0]["scratch"] / "evidence/g0-evidence.json").read_text())
            self.assertEqual((data["measurements"]["M2"]["status"], data["completed"]), ("PASS", True))
            self.assertTrue(data["decisions"]["INCONCLUSIVE"])

    def test_preflight_needs_the_first_turns_stop(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            started = time.monotonic()
            rc, out, report = self.run_fake(tmp, ["--fake-no-stop"], "s1,exit")
            self.assertEqual((rc, report["phase"], report["human_required"], report["reason_code"]),
                             (PROBE.EXIT_INCONCLUSIVE, "launch", True, "prompt-not-stopped"))
            self.assertLess(time.monotonic() - started, PROBE.WALL_CAP_S / 4, "stops at the preflight, not the wall-clock cap")
            self.assertFalse(out.exists())

    def test_analyze_raw_applies_the_same_gate(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            rc, _, _ = self.run_fake(tmp, [], "s1,s2,exit", ["--keep"])
            self.assertIn(rc, (0, 2))
            raw_dir = made[0]["raw"]
            out = Path(tmp) / "again"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(PROBE.main(["analyze", "--raw", str(raw_dir), "--out", str(out)]), rc)
            self.assertTrue((out / "g0-evidence.json").is_file())
            versions = json.loads((out / "g0-evidence.json").read_text())["versions"]
            self.assertEqual(versions["claude"], "0.0.0 (fake agent)", "analyze fills versions from the raw run")
            raw = json.loads((raw_dir / "raw.json").read_text())
            raw["completed"] = False
            (raw_dir / "raw.json").write_text(json.dumps(raw))
            out2 = Path(tmp) / "again2"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(PROBE.main(["analyze", "--raw", str(raw_dir), "--out", str(out2)]),
                                 PROBE.EXIT_INCONCLUSIVE)
            self.assertFalse(out2.exists())
            out3 = Path(tmp) / "again3"
            with mock.patch.object(PROBE, "analyze", side_effect=ValueError("bad\nraw")), \
                    contextlib.redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(PROBE.main(["analyze", "--raw", str(raw_dir), "--out", str(out3)]),
                                 PROBE.EXIT_INCONCLUSIVE)
            lines = printed.getvalue().strip().splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["reason"], "analysis failed: ValueError: bad")
            self.assertEqual(json.loads(lines[0])["reason_code"], "analysis-failed")
            self.assertFalse(out3.exists())

    def test_a_wall_cap_hit_during_preflight_is_inconclusive(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            # The cap is absolute seconds (never time-scaled), far below the preflight Stop bound's 30 s floor.
            rc, out, report = self.run_fake(tmp, ["--fake-no-stop"], "s1,exit", ["--wall-cap", "5"])
            self.assertEqual((rc, report["phase"], report["reason_code"]), (PROBE.EXIT_INCONCLUSIVE, "launch", "wall-cap"))
            self.assertFalse(out.exists())

    def test_escape_is_not_sent_unless_the_command_is_seen_running(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp:
            sent = []
            real_call = PROBE.Tmux.__call__

            def spy(tmux, *args, **kw):
                if args[:1] == ("send-keys",) and "Escape" in args:
                    sent.append(args)
                return real_call(tmux, *args, **kw)
            with patch, mock.patch.object(PROBE.Tmux, "__call__", spy), contextlib.redirect_stdout(io.StringIO()):
                PROBE.main(["run", "--claude", str(self.fake(tmp)), "--no-codex", "--keep", "--out", str(Path(tmp) / "out"),
                            "--time-scale", "0.05", "--scenarios", "m8,exit", "--replay-repeats", "1"])
            sb = made[0]
            self.addCleanup(shutil.rmtree, sb["scratch"], True)
            log = json.loads((sb["raw"] / "raw.json").read_text())["scenarios"]
            esc = [e for e in log if e["name"] == "m8-escape"]
            self.assertEqual([(e["command_proved_running"], e["escape_sent"]) for e in esc], [(False, False)])
            self.assertEqual(sent, [], "the fake agent never runs probe-sleep 60, so no Escape is sent")

    def test_an_analysis_failure_keeps_the_raw_records(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            with patch, mock.patch.object(PROBE, "analyze", side_effect=KeyError("boom")), \
                    contextlib.redirect_stdout(io.StringIO()) as printed:
                rc = PROBE.main(["run", "--claude", str(self.fake(tmp)), "--no-codex", "--out", str(out),
                                 "--time-scale", "0.05", "--scenarios", "exit", "--replay-repeats", "1"])
            self.assertEqual(rc, PROBE.EXIT_INCONCLUSIVE)
            report = json.loads(printed.getvalue().strip().splitlines()[-1])
            self.assertEqual((report["phase"], report["reason_code"]), ("analysis", "analysis-failed"))
            self.assertFalse(out.exists())
            self.assertTrue((made[0]["raw"] / "raw.json").is_file())
            shutil.rmtree(made[0]["scratch"])

    def dialog_keys(self, sb):
        path = sb["root"] / ".fake-dialog-keys"
        return path.read_text().split() if path.exists() else []

    def test_a_default_no_trust_dialog_is_answered_by_selecting_yes(self):
        # Regression guard for the p1r7 real-probe failure: a bare Enter here picks "No, exit", the fake agent
        # exits, and the run ends INCONCLUSIVE (agent-exited) instead of completing.
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            rc, out, _ = self.run_fake(tmp, ["--fake-trust-default-no"], "s1,s2,exit", ["--keep"])
            self.assertIn(rc, (0, 2), "the agent started: Yes was selected before Enter")
            sb = made[0]
            self.assertEqual(self.dialog_keys(sb), ["Down", "Enter"], "one verified move to Yes, then one Enter")
            startup = next(e for e in json.loads((sb["raw"] / "raw.json").read_text())["scenarios"]
                           if e["name"] == "startup")
            self.assertEqual((startup["trust_dialog_answered"], startup["trust_default"], startup["trust_keys"]),
                             (True, "no", ["Down", "Enter"]))
            data = json.loads((out / "g0-evidence.json").read_text())
            self.assertTrue(data["completed"])
            self.assertIn({"name": "startup", "trust_dialog_answered": True, "trust_default": "no",
                           "trust_keys": ["Down", "Enter"]}, data["scenario_log"])

    def test_a_default_yes_trust_dialog_is_confirmed_without_moving(self):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            rc, out, _ = self.run_fake(tmp, ["--fake-trust-default-yes"], "s1,s2,exit", ["--keep"])
            self.assertIn(rc, (0, 2))
            self.assertEqual(self.dialog_keys(made[0]), ["Enter"])
            self.assertTrue((out / "g0-evidence.json").is_file())

    def assert_launch_refused(self, modes, code):
        made, patch = self.sandboxes()
        with tempfile.TemporaryDirectory() as tmp, patch:
            rc, out, report = self.run_fake(tmp, modes, "s1,exit")
            self.assertEqual((rc, report["status"], report["phase"], report["reason_code"], report["evidence_written"]),
                             (PROBE.EXIT_INCONCLUSIVE, "INCONCLUSIVE", "launch", code, False))
            self.assertFalse(out.exists(), "no evidence pair")
            sb = made[0]
            self.assertEqual(self.dialog_keys(sb), [], "no key, Enter included, reached the dialog")
            self.assertTrue((sb["raw"] / "startup-screen.txt").is_file(), "the dialog's screen is kept")
            self.assertEqual(list(sb["hooks"].glob("*.json")), [], "no prompt was typed: no UserPromptSubmit")
            self.assertFalse(os.path.lexists(sb["socket"]))

    def test_an_unrecognised_trust_dialog_is_inconclusive_and_gets_no_key(self):
        self.assert_launch_refused(["--fake-trust-unrecognised"], "trust-dialog-unrecognised")

    def test_a_trust_dialog_naming_another_folder_is_inconclusive_and_gets_no_key(self):
        self.assert_launch_refused(["--fake-trust-outside"], "trust-dialog-outside-scratch")

    def test_any_other_startup_dialog_is_never_typed_into(self):
        self.assert_launch_refused(["--fake-startup-dialog"], "dialog-open")

    def test_a_trust_dialog_drawn_below_the_launch_echo_is_answered(self):
        # p1r9: the screen is not cleared, so the launch echo (the fake's wrapper path, outside scratch) stays
        # above the dialog. Fails if the folder check reads it (trust-dialog-outside-scratch, exit 3).
        made, patch = self.sandboxes()
        seen = []
        real_rows = PROBE.trust_rows

        def spy(screen):
            seen.append(screen)
            return real_rows(screen)
        with tempfile.TemporaryDirectory() as tmp, patch, mock.patch.object(PROBE, "trust_rows", spy):
            rc, out, _ = self.run_fake(tmp, ["--fake-trust-no-clear"], "s1,s2,exit", ["--keep"])
            wrapper = str(Path(tmp) / "fake-claude")
            self.assertTrue(any(wrapper in "".join(x.split()) or wrapper in x for x in seen if real_rows(x)),
                            "the launch echo was on screen above the recognised dialog")
            self.assertFalse(PROBE.inside(wrapper, made[0]["scratch"]))
            self.assertIn(rc, (0, 2))
            self.assertEqual(self.dialog_keys(made[0]), ["Down", "Enter"])
            self.assertTrue((out / "g0-evidence.json").is_file())

    def test_an_outside_path_inside_the_dialog_below_the_launch_echo_aborts(self):
        self.assert_launch_refused(["--fake-trust-outside-no-clear"], "trust-dialog-outside-scratch")

    def test_an_unrecognised_ready_screen_is_never_typed_into(self):
        self.assert_launch_refused(["--fake-no-ready"], "ready-screen-unrecognised")

    def signalled(self, signum, point, extra=()):
        with tempfile.TemporaryDirectory() as tmp:
            ready = Path(tmp) / "ready.json"
            argv = [sys.executable, str(HERE / "live_activity_probe.py")] + list(extra) + [
                "--pause-after", point, "--ready-file", str(ready)]
            proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            deadline = time.monotonic() + 60
            while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertTrue(ready.exists(), proc.stderr.read() if proc.poll() is not None else "no ready file")
            where = json.loads(ready.read_text())
            proc.send_signal(signum)
            rc = proc.wait(timeout=30)
            self.assertEqual(rc, PROBE.EXIT_INTERRUPTED, proc.stderr.read())
            self.assert_gone({"scratch": Path(where["scratch"]), "socket": Path(where["socket"])})

    def test_sigint_sigterm_sighup_after_prepare_clean_up(self):
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=signum):
                self.signalled(signum, "prepare", ["dry-run", "--claude", "/usr/bin/false"])

    def test_sighup_with_the_agent_running_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.signalled(signal.SIGHUP, "launch", ["run", "--claude", str(self.fake(tmp)), "--no-codex",
                                                     "--out", str(Path(tmp) / "out"), "--time-scale", "0.05"])


def poll(predicate, seconds=60, every=0.1):
    """Event-driven wait for the tmux tests: true as soon as predicate() holds; the bound only has to be finite."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(every)
    return bool(predicate())


class TmuxOwnershipTests(unittest.TestCase):
    def scratch(self):
        d = Path(tempfile.mkdtemp(prefix="g0t-", dir="/private/tmp")).resolve()
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def test_an_existing_socket_path_is_refused_and_never_killed(self):
        d = self.scratch()
        sock = d / "tmux.sock"
        subprocess.run(["tmux", "-S", str(sock), "-f", "/dev/null", "new-session", "-d", "-s", "other"], check=True)
        self.addCleanup(subprocess.run, ["tmux", "-S", str(sock), "kill-server"], capture_output=True)
        t = PROBE.Tmux(shutil.which("tmux"), sock, PROBE.scrubbed_env())
        with self.assertRaises(PROBE.Refused):
            t.start("g0", d, 60)
        t.kill()
        alive = subprocess.run(["tmux", "-S", str(sock), "has-session", "-t", "=other"], capture_output=True)
        self.assertEqual(alive.returncode, 0, "a server the probe did not start survives its cleanup")

    def test_a_replaced_server_is_not_killed(self):
        d = self.scratch()
        t = PROBE.Tmux(shutil.which("tmux"), d / "tmux.sock", PROBE.scrubbed_env())
        t.start("g0", d, 60)
        t.pid = "1"                       # the server on the socket is no longer the one recorded
        t.kill()
        self.assertEqual(subprocess.run(["tmux", "-S", str(d / "tmux.sock"), "list-sessions"],
                                        capture_output=True).returncode, 0)
        subprocess.run(["tmux", "-S", str(d / "tmux.sock"), "kill-server"], capture_output=True)

    def test_cleanup_cancels_the_deadline_and_leaves_no_sleep(self):
        d = self.scratch()
        t = PROBE.Tmux(shutil.which("tmux"), d / "tmux.sock", PROBE.scrubbed_env())
        t.start("g0", d, 600)
        self.assertTrue(poll(lambda: t.deadline_pid.exists() and t.deadline_pid.read_text().strip()), "deadline armed")
        pid = int(t.deadline_pid.read_text())
        t.kill()
        gone = poll(lambda: not subprocess.run(["ps", "-o", "comm=", "-p", str(pid)],
                                               capture_output=True, text=True).stdout.strip())
        self.assertTrue(gone, "the deadline sleep is gone after cleanup")
        self.assertFalse((d / "deadline.armed").exists())

    def test_the_deadline_checks_the_server_pid_when_it_fires(self):
        d = self.scratch()
        t = PROBE.Tmux(shutil.which("tmux"), d / "tmux.sock", PROBE.scrubbed_env())
        t.start("g0", d, 600)
        self.addCleanup(t.kill)
        ps = lambda: subprocess.run(["ps", "-ax", "-o", "command="], capture_output=True, text=True).stdout
        self.assertTrue(poll(lambda: str(d / "deadline.armed") in ps()), "the armed deadline is running")
        script = ps()
        self.assertNotIn("display-message -p '%s'" % t.pid, script, "not expanded when armed")
        self.assertIn("display-message -p '#{pid}'", script, "the pid is read when the deadline fires")

    def test_the_in_session_deadline_kills_the_server_without_the_supervisor(self):
        d = self.scratch()
        t = PROBE.Tmux(shutil.which("tmux"), d / "tmux.sock", PROBE.scrubbed_env())
        t.start("g0", d, 2)
        self.addCleanup(t.kill)
        dead = poll(lambda: subprocess.run(["tmux", "-S", str(d / "tmux.sock"), "list-sessions"],
                                           capture_output=True).returncode != 0)
        self.assertTrue(dead, "server still alive after its deadline")


class WorkerReplayTests(unittest.TestCase):
    def sandbox(self):
        sb = PROBE.build_sandbox("/usr/bin/true", None)
        self.addCleanup(shutil.rmtree, sb["scratch"], True)
        return sb

    def payloads(self, sb):
        tool = {"tool_name": "Bash", "tool_use_id": "toolu_1", "tool_input": {"command": "true"},
                "session_id": "s", "transcript_path": "", "cwd": str(sb["replay_root"])}
        return [rec("PreToolUse", 1, **tool), rec("PostToolUse", 2, tool_response={"stdout": ""}, **tool)]

    def test_todays_hook_exits_early_on_pretooluse(self):
        sb = self.sandbox()
        trace = sb["scratch"] / "trace"
        env = dict(PROBE.scrubbed_env(), G0_TRACE=str(trace), FORGE_WATCH_TRIGGER="0", FORGE_WATCH_BIN="/usr/bin/true",
                   FORGE_CC_PANE_META="\t".join(["1", sb["session"], str(sb["replay_root"]), "2", "$1", "1"]))
        subprocess.run([sys.executable, str(PROBE.HOOK), "pretooluse"], input=json.dumps(self.payloads(sb)[0]["payload"]),
                       text=True, capture_output=True, env=env, cwd=sb["replay_root"], timeout=15)
        self.assertFalse(trace.exists(), "today's hook never reaches a worker branch on pretooluse")

    def test_replay_reaches_the_candidate_worker_noop(self):
        sb = self.sandbox()
        replay = PROBE.replay_worker(sb, self.payloads(sb), repeats=2)
        self.assertEqual(replay["candidate"], "applied")
        self.assertEqual(replay["traversed"], len(replay["PreToolUse"]))
        self.assertEqual(len(replay["PreToolUse"]), 2)

    def test_replaying_todays_unchanged_hook_cannot_pass_m3(self):
        sb = self.sandbox()
        moved = sb["scratch"] / "hook-today"
        moved.write_text(PROBE.HOOK.read_text().replace(PROBE.ADMISSION_ANCHOR, "if event not in ALLOWED:"))
        replay = PROBE.replay_worker(sb, self.payloads(sb), repeats=5, source=moved)
        self.assertEqual(replay["candidate"], "anchor-missing")
        pre = [rec("PreToolUse", t, probe={}) for t in (1, 2, 3)]
        self.assertEqual(PROBE.m3(pre, raw_of(pre, replay=replay))["parts"]["worker"], "NOT-MEASURED")


if __name__ == "__main__":
    unittest.main()
