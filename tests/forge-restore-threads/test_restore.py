"""forge-restore-threads fixture test (sandboxed; fixture roots and HOME only)."""
import datetime
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

REPO = pathlib.Path(sys.argv[1]).resolve()
TOOL = str(REPO / "bin" / "forge-restore-threads")
passed = failed = 0


def check(cond, label):
    global passed, failed
    if cond:
        passed += 1
        print("ok   " + label)
    else:
        failed += 1
        print("FAIL " + label)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (dt.microsecond // 1000)


def wjson(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj))


def tree(path):
    out = {}
    for p in sorted(pathlib.Path(path).rglob("*")):
        if p.is_file():
            out[str(p.relative_to(path))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


UTC = datetime.timezone.utc
CREATED = datetime.datetime(2026, 12, 1, tzinfo=UTC)
T = lambda d, h, m=0, s=0: datetime.datetime(2026, 12, d, h, m, s, 250000, tzinfo=UTC)


def prompt(sid, at, text, uuid):
    return {"type": "user", "sessionId": sid, "uuid": uuid, "timestamp": iso(at),
            "message": {"role": "user", "content": text}}


def say(sid, at, text, uuid, mid, extra=None):
    content = [{"type": "text", "text": text}] + (extra or [])
    return {"type": "assistant", "sessionId": sid, "uuid": uuid, "timestamp": iso(at),
            "message": {"id": mid, "role": "assistant", "content": content}}


def tool_result(sid, at, uuid):
    return {"type": "user", "sessionId": sid, "uuid": uuid, "timestamp": iso(at),
            "message": {"role": "user", "content": [{"type": "tool_result", "content": "SENTINEL-TOOL"}]}}


with tempfile.TemporaryDirectory(prefix="frt-") as work:
    sb = pathlib.Path(work).resolve()
    home = sb / "home"
    claude = home / ".claude"
    ra, rb, rc = sb / "root-a", sb / "root-b", sb / "root-c"
    for r in (ra, rb, rc):
        (r / ".dev" / "attention").mkdir(parents=True)
    created = str(int(CREATED.timestamp()))
    sess = {"session": "alpha", "root": str(ra), "session_id": "$7", "session_created": created}
    adir = ra / ".dev" / "attention"
    for did, at in (("cc-1", T(10, 9)), ("cc-2", T(5, 9))):
        wjson(adir / ("dispatch-%s.json" % did),
              {"schema": "cc-dispatch/1", "dispatch_id": did, "target_pane": 0, "sender": "seat",
               "dispatched_at": iso(at).split(".")[0] + "Z", "instruction_snippet": "x", **sess})
    S0, S1, S2, W1 = ("aaaaaaaa-0000-0000-0000-000000000000", "bbbbbbbb-0000-0000-0000-000000000000",
                      "cccccccc-0000-0000-0000-000000000000", "dddddddd-0000-0000-0000-000000000000")
    wjson(claude / "sessions" / "5001.json", {"pid": 5001, "sessionId": S0})
    wjson(claude / "sessions" / "6001.json", {"pid": 6001, "sessionId": W1})
    proj = claude / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(ra))
    proj.mkdir(parents=True)
    survivor_prompt = "already here SENTINEL-SURV"
    s0 = [
        prompt(S0, datetime.datetime(2026, 11, 20, 1, tzinfo=UTC), "old incarnation", "u0"),
        say(S0, datetime.datetime(2026, 11, 20, 1, 1, tzinfo=UTC), "old reply", "a0", "m0"),
        prompt(S0, T(10, 8), "hello SENTINEL-OWNER token=abc123", "u1"),
        say(S0, T(10, 8, 0, 5), "working on it SENTINEL-INTERIM", "a1", "m1",
            [{"type": "tool_use", "id": "x", "name": "Bash", "input": {}}]),
        tool_result(S0, T(10, 8, 0, 9), "u1r"),
        {"type": "assistant", "sessionId": S0, "isSidechain": True, "uuid": "sc", "timestamp": iso(T(10, 8, 0, 10)),
         "message": {"id": "msc", "content": [{"type": "text", "text": "SENTINEL-SIDECHAIN"}]}},
        say(S0, T(10, 8, 1), "done SENTINEL-FINAL", "a2", "m2"),
        prompt(S0, T(10, 9, 0, 1), "please do X [dispatch_id:cc-1]", "u2"),
        say(S0, T(10, 9, 2), "X is done SENTINEL-DREPLY", "a3", "m3"),
        prompt(S0, T(10, 10), "<task-notification><task-id>b1</task-id></task-notification>", "u3"),
        say(S0, T(10, 10, 1), "agent finished SENTINEL-HREPLY", "a4", "m4"),
        prompt(S0, T(11, 7), "<command-name>/clear</command-name>", "u4"),
        prompt(S0, T(12, 7), survivor_prompt, "u5"),
        say(S0, T(12, 7, 1), "survivor reply", "a5", "m5"),
    ]
    (proj / ("%s.jsonl" % S0)).write_text("\n".join(json.dumps(r) for r in s0) + "\n")
    (proj / ("%s.jsonl" % S1)).write_text("\n".join(json.dumps(r) for r in [
        prompt(S1, T(5, 9, 0, 1), "earlier ask [dispatch_id:cc-2]", "v1"),
        say(S1, T(5, 9, 3), "earlier answer SENTINEL-INFERRED", "b1", "n1")]) + "\n")
    (proj / ("%s.jsonl" % W1)).write_text("\n".join(json.dumps(r) for r in [
        prompt(W1, T(10, 9, 0, 1), "worker saw [dispatch_id:cc-1]", "w1"),
        say(W1, T(10, 9, 3), "SENTINEL-WORKER", "c1", "o1")]) + "\n")
    (proj / ("%s.jsonl" % S2)).write_text(json.dumps(prompt(S2, T(6, 1), "unrelated", "z1")) + "\n")
    # A survivor turn (post-#146) for the T(12,7) prompt.
    wjson(adir / "turns" / "turn.t20261212T070000250000Z-0badc0de.json", {
        "schema": "cc-orchestrator-turn/1", "kind": "orchestrator-turn",
        "capture_id": "t20261212T070000250000Z-0badc0de", "native_session_id": S0, "pane_index": 0,
        "started_at": "2026-12-12T07:00:00.250000Z", "state": "complete", "origin": "terminal",
        "dispatch_ids": [], "prompt_sha256": hashlib.sha256(survivor_prompt.encode()).hexdigest(),
        "provider": "claude", "provider_observation": "verified", **sess})
    tl = sb / "tmux.tsv"
    tl.write_text("alpha\t%s\t$7\t%s\t5001\t2.1.330\nbeta\t%s\t$8\t%s\t7001\tcodex\n"
                  % (ra, created, rb, created))
    wr = sb / "watch-roots"
    wr.write_text("%s\n# comment\n" % rc)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_")}
    env.update(HOME=str(home), FORGE_TEST_SANDBOX=str(sb), FORGE_TMUX_LIST=str(tl),
               FORGE_WATCH_ROOTS_FILE=str(wr), FORGE_REGISTRY_FILE=str(sb / "none.yml"))

    def run(*args, extra=None):
        e = dict(env, **(extra or {}))
        return subprocess.run([sys.executable, TOOL, *args], env=e, capture_output=True, text=True)

    def row(out, name):
        line = next(l for l in out.splitlines() if l.startswith("| ") and "| %s |" % name in l)
        return [c.strip() for c in line.strip("|").split("|")]

    before = tree(sb)
    d = run()
    check(d.returncode == 0, "dry run exits 0 (%s)" % d.stderr.strip()[:200])
    check(tree(sb) == before, "dry run (default) writes nothing")
    check("DRY RUN" in d.stdout, "default mode is the dry run")
    a = row(d.stdout, "alpha")
    # found: S0 6 prompts + S1 1 = 7; present 1; skipped old 1 + /clear no reply 1; restore 4
    check(a[3] == "exact+inferred" and a[4] == "2", "alpha links exact + inferred, worker/unrelated excluded: %s" % a[3:5])
    check(a[5:8] == ["7", "1", "4"], "alpha counts found/present/would-restore = 7/1/4: %s" % a[5:8])
    check("before this tmux incarnation ×1" in a[8] and "no reply text ×1" in a[8], "skip reasons reported")
    b = row(d.stdout, "beta")
    check(b[2] == "codex" and "codex orchestrator" in b[8] and b[7] == "0", "codex session reported, not restored")
    check(any(str(rc) in l and "no live tmux session" in l for l in d.stdout.splitlines()),
          "a root with no live session is still accounted for")
    check("SENTINEL" not in d.stdout + d.stderr, "dry-run report quotes no transcript text")

    bdir = sb / "backup"
    ap = run("--apply", "--backup-dir", str(bdir))
    check(ap.returncode == 0, "apply exits 0 (%s)" % ap.stderr.strip()[:200])
    check("SENTINEL" not in ap.stdout + ap.stderr, "apply report quotes no transcript text")
    check(row(ap.stdout, "alpha")[7] == "4", "apply restored 4")
    bk = bdir / re.sub(r"[^A-Za-z0-9]", "-", str(ra)) / "attention"
    check(bk.is_dir() and tree(bk) == {k[len("root-a/.dev/attention/"):]: v for k, v in before.items()
                                       if k.startswith("root-a/.dev/attention/")},
          "backup of .dev/attention taken before writing, outside .dev")
    after = tree(sb)
    check(all(after.get(k) == v for k, v in before.items()), "apply overwrote/deleted nothing")
    turns = [json.loads(p.read_text()) for p in sorted((adir / "turns").glob("turn.*.json"))
             if "0badc0de" not in p.name]
    check(len(turns) == 4, "4 new turn records")
    by_origin = {}
    for t in turns:
        by_origin.setdefault(t["origin"], []).append(t)
    term = [t for t in by_origin.get("terminal", []) if t["started_at"].startswith("2026-12-10")][0]
    pl = lambda rel: (ra / rel).read_text()
    check(term["state"] == "complete" and "SENTINEL-FINAL" in pl(term["assistant_payload"])
          and "SENTINEL-INTERIM" not in pl(term["assistant_payload"]), "final reply = last message")
    check(len(term["interim"]) == 1 and "SENTINEL-INTERIM" in pl(".dev/attention/payloads/turn.%s.m001.txt"
                                                                  % term["capture_id"]), "earlier text is an interim")
    check("SENTINEL-SIDECHAIN" not in json.dumps([pl(t["assistant_payload"]) for t in turns if t.get("assistant_payload")]),
          "sidechain text excluded")
    owner = pl(term["owner_payload"])
    check("SENTINEL-OWNER" in owner and "abc123" not in owner, "owner text restored and redacted")
    check(term["provider"] == "claude" and term["session_id"] == "$7" and term["pane_index"] == 0,
          "identity + provider copied from the session's survivors")
    dsp = sorted(by_origin.get("dispatch", []), key=lambda t: t["started_at"])
    check([t["dispatch_ids"] for t in dsp] == [["cc-2"], ["cc-1"]], "dispatch turns carry backed dispatch ids")
    check({t["restore_link"] for t in dsp} == {"exact", "inferred"}, "restore_link records exact vs inferred")
    check(len(by_origin.get("harness", [])) == 1, "harness reply restored once")
    modes = {oct((ra / ".dev/attention/payloads" / n).stat().st_mode & 0o777)
             for n in os.listdir(ra / ".dev/attention/payloads")}
    check(modes == {"0o600"}, "payloads are 0600")
    check(all(not t["looks_like_question"] for t in turns), "restored turns never raise a question")

    snap = tree(sb)
    ap2 = run("--apply", "--backup-dir", str(sb / "backup2"))
    check(ap2.returncode == 0 and row(ap2.stdout, "alpha")[7] == "0" and row(ap2.stdout, "alpha")[6] == "5",
          "second apply restores 0 (idempotent): %s" % row(ap2.stdout, "alpha")[5:8])
    check(tree(sb) == snap and not (sb / "backup2").exists(), "second apply changes nothing, needs no backup")

    # Reader round trip: the real Command Center reader pairs the restored replies.
    sys.path.insert(0, str(REPO / "web" / "backend" / "src"))
    try:
        from forge_web.discovery import LiveSession
        from forge_web.orchestrator import ConversationIndex
    except ImportError as exc:
        check(False, "import forge_web reader (%s)" % exc)
    else:
        idx = ConversationIndex(session=LiveSession("alpha", str(ra), "$7", created, True))
        for _ in range(4):
            pub = idx.refresh()
        roles = [(i.message_id.split(":")[0], i.role, i.dispatch_ids) for i in pub.items]
        check(not idx.malformed, "reader accepts every restored record")
        ids = [i.message_id for i in pub.items]
        d1 = ids.index("d:cc-1")
        nxt = pub.items[d1 + 1]
        check(nxt.role == "orchestrator" and nxt.dispatch_ids == ("cc-1",) and nxt.message_id.endswith(":assistant"),
              "reader shows the reply under the owner's dispatch")
        check(sum(1 for i in pub.items if i.role == "orchestrator") >= 4, "reader shows restored orchestrator rows")
        check("cc-1" in pub.accepted, "dispatch now renders as accepted")

    # Sandbox refusal: a root outside the sandbox.
    outside = tempfile.mkdtemp(prefix="frt-outside-")
    try:
        rf = sb / "roots-out"
        rf.write_text(outside + "\n")
        ref = run("--roots-file", str(rf))
        check(ref.returncode == 65 and "REFUSED" in ref.stderr, "root outside FORGE_TEST_SANDBOX refused rc 65")
        ref2 = run(extra={"FORGE_TMUX_LIST": ""})
        check(ref2.returncode == 65, "real tmux refused under the sandbox")
    finally:
        os.rmdir(outside)

    # Conflict path: corrupt one restored payload's sibling slot for a fresh session.
    for p in (adir / "turns").glob("turn.*.json"):
        if "0badc0de" not in p.name and json.loads(p.read_text())["origin"] == "harness":
            cid = json.loads(p.read_text())["capture_id"]
            p.unlink()
    (adir / "payloads" / ("turn.%s.assistant.txt" % cid)).write_text("different")
    ap3 = run("--apply", "--backup-dir", str(sb / "backup3"))
    check("payload conflict" in row(ap3.stdout, "alpha")[8] and
          (adir / "payloads" / ("turn.%s.assistant.txt" % cid)).read_text() == "different",
          "a differing existing payload is reported, never overwritten")

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
