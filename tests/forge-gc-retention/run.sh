#!/bin/bash
# cc-thread-from-session-transcript G2 proof: conversation content (everything in payloads/ and
# turns/) and reply records (top-level dispatch-*.json, stop.*.json) are never aged out by any gc
# caller (rooted, fleet/launchd argv, per-dispatch) at any TTL; every other record keeps its rules.
# Same sandboxed harness as tests/forge-gc-guard; starts with a one-decoy preflight (exit 2 if the
# refusal does not hold). Prints RETENTION PROOF OK. Any failure prints "FAIL: R.n" and exits 1.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
FORGE="$ROOT/bin/forge"; HOOK="$ROOT/bin/forge-cc-hook"
BASE_SHA=046d53b
USERSITE="$(python3 -c 'import site; print(site.getusersitepackages())')"
S="$(mktemp -d "${TMPDIR:-/tmp}/fgr-s.XXXXXX")"; S="$(cd "$S" && pwd -P)"
D="$(mktemp -d "${TMPDIR:-/tmp}/fgr-d.XXXXXX")"; D="$(cd "$D" && pwd -P)"
trap 'rm -rf "$S" "$D"' EXIT
fail(){ echo "FAIL: $1"; exit 1; }
OLD=202001010000

mkdir -p "$S/home" "$S/stubbin" "$S/wc"
: > "$S/reg-empty.yml"; : > "$S/wr-empty"; : > "$S/tmux-empty.tsv"
export HOME="$S/home" PYTHONPATH="$USERSITE" FORGE_TEST_SANDBOX="$S" FORGE_WATCH_TRIGGER=0
export FORGE_REGISTRY_FILE="$S/reg-empty.yml" FORGE_WATCH_ROOTS_FILE="$S/wr-empty"
export FORGE_TMUX_LIST="$S/tmux-empty.tsv" FORGE_WATCH_CACHE_DIR="$S/wc"
export FORGE_RECOVER_STATE_FILE="$S/recover-state.json" FORGE_RECOVER_TMUX_STATUS=no-server
cat > "$S/stubbin/forge-bridge-stub" <<SH
#!/bin/bash
printf '%s\n' "\$*" >> "$S/bridge.log"
exit 0
SH
chmod +x "$S/stubbin/forge-bridge-stub"
export FORGE_BRIDGE_BIN="$S/stubbin/forge-bridge-stub"

# ── preflight: the guard must refuse a decoy outside S and leave it intact ───────────────────
mkdir -p "$D/dec/.dev/attention"; git -C "$D/dec" init -q
echo '{}' > "$D/dec/.dev/attention/stop-old.json"; touch -t "$OLD" "$D/dec/.dev/attention/stop-old.json"
printf '%s\n' "$D/dec" > "$S/wr-pre"; pre_rc=0
FORGE_WATCH_ROOTS_FILE="$S/wr-pre" "$FORGE" gc >/dev/null 2>"$S/pre.err" || pre_rc=$?
if [ "$pre_rc" -ne 65 ] || ! grep -qF 'REFUSED gc: outside FORGE_TEST_SANDBOX' "$S/pre.err" \
   || [ ! -f "$D/dec/.dev/attention/stop-old.json" ]; then
  echo "ISOLATION GUARD BROKEN (rc=$pre_rc): $(cat "$S/pre.err")"; exit 2
fi

# ── base binary (case 6 and the base controls; missing object = FAIL) ────────────────────────
mkdir -p "$S/base/bin"
git -C "$ROOT" show "$BASE_SHA:bin/forge" > "$S/base/bin/forge" 2>/dev/null || fail "R.setup base object $BASE_SHA:bin/forge missing"
chmod +x "$S/base/bin/forge"; ln -s "$ROOT/lib" "$S/base/lib"
ln -s "$ROOT/bin/forge-orchestrator-host" "$S/base/bin/forge-orchestrator-host"
BASE="$S/base/bin/forge"

# ── fixture G (every file aged to 2020, except the fresh control) ────────────────────────────
C1=t20200101T000000000000Z-0000c001; C2=t20200101T000000000000Z-0000c002; C3=t20200101T000000000000Z-0000c003
RETAINED="turns/turn.$C1.json
payloads/turn.$C1.owner.txt
payloads/turn.$C1.assistant.txt
payloads/turn.$C1.m001.txt
payloads/turn.$C1.m009.txt
turns/turn.$C2.json
dispatch-cc-a.json
payloads/cc-a.txt
payloads/display.cc-a.txt
payloads/response.cc-a.txt
dispatch-cc-b.json
payloads/cc-b.txt
payloads/response.cc-gone.txt
payloads/display.cc-gone.txt
payloads/turn.$C3.m001.txt
payloads/response.forge-x.txt
payloads/response.orch é 1.txt
stop.s.json
stop.orch é 1.json
payloads/cc-20260101T000000Z-abcdef.txt
turns/live.s.json
turns/current.s.json
turns/lock.k.txt
turns/turn.garbage.json
payloads/misc.txt
payloads/cc-stray.txt
dispatch-bad name.json"
DELETED="prompt.s.json
perm.s.0123abcd.json
stop-x.json
archive/flat.json
wprompt.s.p1.json
wstop.s.p1.t1.json"
FRESH="prompt.fresh.json"
mkG(){   # mkG <root>
  local g="$1" a="$1/.dev/attention"; rm -rf "$g"; mkdir -p "$a/payloads" "$a/turns" "$a/archive"
  while IFS= read -r f; do printf 'x\n' > "$a/$f"; done <<< "$RETAINED
$DELETED"
  printf '{"schema":"cc-orchestrator-turn/1","capture_id":"%s","owner_payload":".dev/attention/payloads/turn.%s.owner.txt","assistant_payload":".dev/attention/payloads/turn.%s.assistant.txt","interim":[{"n":1}]}' "$C1" "$C1" "$C1" > "$a/turns/turn.$C1.json"
  printf '{' > "$a/turns/turn.$C2.json"
  printf '{"schema":"cc-dispatch/1","dispatch_id":"cc-a","display_path":".dev/attention/payloads/display.cc-a.txt"}' > "$a/dispatch-cc-a.json"
  printf '{"schema":"cc-dispatch/1","dispatch_id":"cc-b"}' > "$a/dispatch-cc-b.json"
  printf '{"task_id":"t1"}' > "$a/wprompt.s.p1.json"; printf '{"task_id":"t1"}' > "$a/wstop.s.p1.t1.json"
  find "$a" -type f -exec touch -t "$OLD" {} +
  echo '{}' > "$a/$FRESH"
}
present(){   # present <case> <root> <list>: every listed file exists
  local f; while IFS= read -r f; do [ -z "$f" ] || [ -f "$2/.dev/attention/$f" ] || fail "$1: retained file missing: $f"; done <<< "$3"; }
absent(){
  local f; while IFS= read -r f; do [ -z "$f" ] || [ ! -f "$2/.dev/attention/$f" ] || fail "$1: status file kept: $f"; done <<< "$3"; }
check_ttl(){   # check_ttl <case> <root> <fresh: kept|gone>
  present "$1" "$2" "$RETAINED"; absent "$1" "$2" "$DELETED"
  if [ "$3" = kept ]; then [ -f "$2/.dev/attention/$FRESH" ] || fail "$1: fresh control deleted"
  else [ ! -f "$2/.dev/attention/$FRESH" ] || fail "$1: fresh control kept under --days 0"; fi; }
run0(){ local c="$1"; shift; local rc=0; "$@" >"$S/out" 2>"$S/err" || rc=$?; [ "$rc" = 0 ] || fail "$c: rc=$rc: $(head -c 600 "$S/err")"; }

# ── 1-3. rooted gc at TTL 7, --days 1, --days 0 ──────────────────────────────────────────────
mkG "$S/G1"; run0 R.1 "$FORGE" gc --root "$S/G1"; check_ttl R.1 "$S/G1" kept
mkG "$S/G2"; run0 R.2 "$FORGE" gc --root "$S/G2" --days 1; check_ttl R.2 "$S/G2" kept
mkG "$S/G3"; run0 R.3 "$FORGE" gc --root "$S/G3" --days 0; check_ttl R.3 "$S/G3" gone
[ ! -s "$S/out" ] || fail "R.3: gc --root printed output"

# ── 4. fleet (launchd argv shape) at a short TTL ─────────────────────────────────────────────
mkG "$S/G4"; printf '%s\n' "$S/G4" > "$S/wr4"
run0 R.4 env FORGE_WATCH_ROOTS_FILE="$S/wr4" "$FORGE" gc --days 1; check_ttl R.4 "$S/G4" kept

# ── 5. per-dispatch entry path, non-dry (cmd_dispatch → gc_root) ─────────────────────────────
mkG "$S/G5"; printf 'gs\t%s\n' "$S/G5" > "$S/t5.tsv"
run0 R.5 env FORGE_TMUX_LIST="$S/t5.tsv" FORGE_ATTENTION_TTL_D=0 "$FORGE" dispatch @gs "x" --allow-api-billing
check_ttl R.5 "$S/G5" gone
ls "$S/G5/.dev/attention"/dispatch-cc-2*.json >/dev/null 2>&1 || fail "R.5: new dispatch record missing"
ls "$S/G5/.dev/attention/payloads"/display.cc-2*.txt >/dev/null 2>&1 || fail "R.5: new display copy missing"
norm(){ sed -E 's/cc-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}/cc-ID/g; s#'"$1"'#ROOT#g' "$2"; }
cp "$S/out" "$S/out5.new"
mkG "$S/G5b"; printf 'gs\t%s\n' "$S/G5b" > "$S/t5b.tsv"
run0 R.5-base env -u FORGE_TEST_SANDBOX FORGE_TMUX_LIST="$S/t5b.tsv" FORGE_ATTENTION_TTL_D=0 "$BASE" dispatch @gs "x" --allow-api-billing
[ "$(norm "$S/G5" "$S/out5.new")" = "$(norm "$S/G5b" "$S/out")" ] || fail "R.5: dispatch stdout shape differs from base"
! grep -qi 'gc' "$S/out5.new" || fail "R.5: dispatch printed a gc line"

# ── 6. everything-else-unchanged diff against the base binary ────────────────────────────────
mkG "$S/G6n"; mkG "$S/G6b"
inv(){ ( cd "$1/.dev/attention" && find . -type f | sed 's#^\./##' | LC_ALL=C sort ); }
inv "$S/G6n" > "$S/inv6.before"
run0 R.6-new "$FORGE" gc --root "$S/G6n" --days 0
run0 R.6-base env -u FORGE_TEST_SANDBOX "$BASE" gc --root "$S/G6b" --days 0
inv "$S/G6n" > "$S/inv6.new"; inv "$S/G6b" > "$S/inv6.base"
python3 - "$S/inv6.before" "$S/inv6.new" "$S/inv6.base" <<'PY' || fail "R.6: deletion set is not base minus the G2-retained set"
import sys
before, new, base = (set(open(p).read().splitlines()) for p in sys.argv[1:4])
def g2(rel):   # the location/prefix rule, duplicated: payloads/, turns/, top-level dispatch-*/stop.*.json
    parts = rel.split("/")
    if len(parts) == 2 and parts[0] in ("payloads", "turns"): return True
    return len(parts) == 1 and rel.endswith(".json") and (rel.startswith("dispatch-") or rel.startswith("stop."))
retained = {r for r in before if g2(r)}
deleted_new, deleted_base = before - new, before - base
assert deleted_new == deleted_base - retained, (sorted(deleted_new), sorted(deleted_base - retained))
assert retained <= new, sorted(retained - new)
PY

# ── 7. ask interplay unchanged ───────────────────────────────────────────────────────────────
for v in n b; do
  mkG "$S/G7$v"
  printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20200101T000000Z-r7","mode":"session-scope","emitted_at":"2020-01-01T00:00:00Z"}\n' > "$S/G7$v/.dev/attention/ask-20200101T000000Z-r7.json"
  touch -t "$OLD" "$S/G7$v/.dev/attention/ask-20200101T000000Z-r7.json"
done
run0 R.7-new "$FORGE" gc --root "$S/G7n"
run0 R.7-base env -u FORGE_TEST_SANDBOX "$BASE" gc --root "$S/G7b"
for v in n b; do
  python3 - "$S/G7$v/.dev/attention" <<'PY' || fail "R.7: ask not closed via gc_expired ($v)"
import json, os, sys
a = sys.argv[1]
assert not os.path.exists(os.path.join(a, "ask-20200101T000000Z-r7.json"))
assert json.load(open(os.path.join(a, "archive", "ask-20200101T000000Z-r7.json")))["closed"]["via"] == "gc_expired"
PY
done

# ── 8. writer boundary: session-fallback names, real hook ────────────────────────────────────
hook(){   # hook <session> <root> <event> <json>
  printf '%s' "$4" | FORGE_CC_PANE_META="$(printf '0\t%s\t%s\t5\t$7\t1700000000' "$1" "$2")" \
    HOME="$S/home" "$HOOK" "$3" >/dev/null 2>&1; }
snapW(){ ( cd "$1" && find .dev -type f | LC_ALL=C sort ); }
i=0
for N in "orch é 1" "forge-x"; do
  i=$((i+1)); G8="$S/G8-$i"; mkdir -p "$G8/.dev/attention"; B="reply body for session $i"
  snapW "$G8" > "$S/w8.before"
  hook "$N" "$G8" userpromptsubmit '{"prompt":"hello"}'
  hook "$N" "$G8" stop "$(python3 -c 'import json,sys; print(json.dumps({"last_assistant_message":sys.argv[1]}))' "$B")"
  snapW "$G8" > "$S/w8.after"
  comm -13 "$S/w8.before" "$S/w8.after" > "$S/w8.all"
  # W = the hook-written files in G2's classes (payloads/, turns/, stop.*). The hook's prompt.<N>.json
  # is a status record (fix-plan per-class table: prompt.* keeps today's rules) and must age out.
  grep -v '^\.dev/attention/prompt\.' "$S/w8.all" > "$S/w8.files"
  grep -qxF ".dev/attention/prompt.$N.json" "$S/w8.all" || fail "R.8 ($i): hook wrote no prompt record"
  python3 - "$G8" "$N" "$B" "$S/w8.files" <<'PY' || fail "R.8 ($i): hook writer precondition"
import json, os, sys
root, n, body, wf = sys.argv[1:5]
w = set(open(wf).read().splitlines())
stop = ".dev/attention/stop.%s.json" % n
assert stop in w, sorted(w)
rel = json.load(open(os.path.join(root, stop)))["response_paths"][0]
assert rel in w, (rel, sorted(w))
assert body in open(os.path.join(root, rel), encoding="utf-8").read()
PY
  ( cd "$G8" && while IFS= read -r f; do touch -t "$OLD" "$f"; done < "$S/w8.all"; while IFS= read -r f; do shasum "$f"; done < "$S/w8.files" ) > "$S/w8.sha"
  cp -R "$G8" "$G8-base"
  run0 "R.8 ($i) rooted" "$FORGE" gc --root "$G8" --days 0
  printf '%s\n' "$G8" > "$S/wr8"
  run0 "R.8 ($i) fleet" env FORGE_WATCH_ROOTS_FILE="$S/wr8" "$FORGE" gc --days 0
  ( cd "$G8" && while IFS= read -r f; do shasum "$f"; done < "$S/w8.files" ) > "$S/w8.sha2" 2>/dev/null
  cmp -s "$S/w8.sha" "$S/w8.sha2" || { diff "$S/w8.sha" "$S/w8.sha2"; fail "R.8 ($i): a hook-written file changed or was deleted"; }
  [ ! -f "$G8/.dev/attention/prompt.$N.json" ] || fail "R.8 ($i): aged prompt status record kept (status TTL changed)"
  printf '%s\t%s\n' "$N" "$G8" > "$S/t8.tsv"
  run0 "R.8 ($i) reply" env FORGE_TMUX_LIST="$S/t8.tsv" "$FORGE" reply @"$N"
  grep -qF "$B" "$S/out" || fail "R.8 ($i): forge reply lacks the reply body"
  env -u FORGE_TEST_SANDBOX "$BASE" gc --root "$G8-base" --days 0 >/dev/null 2>&1
  printf '%s\t%s\n' "$N" "$G8-base" > "$S/t8b.tsv"; brc=0
  env -u FORGE_TEST_SANDBOX FORGE_TMUX_LIST="$S/t8b.tsv" "$BASE" reply @"$N" >/dev/null 2>&1 || brc=$?
  [ "$brc" = 3 ] || fail "R.8 ($i) base control: forge reply rc=$brc want 3"
done

# ── 9. writer boundary: open-preview records, real hook ──────────────────────────────────────
G9="$S/G9"; mkdir -p "$G9/.dev/attention"; N="orch é 1"
hook "$N" "$G9" userpromptsubmit '{"prompt":"hello","session_id":"native","turn_id":"turn"}'
hook "$N" "$G9" pretooluse '{"session_id":"native","tool_name":"Bash","tool_use_id":"u1","tool_input":{"command":"ls"}}'
python3 - "$G9" > "$S/r9.files" <<'PY' || fail "R.9: writer preconditions (current working + live capture_id)"
import glob, json, os, sys
t = os.path.join(sys.argv[1], ".dev/attention/turns")
cur, live = glob.glob(t + "/current.*.json"), glob.glob(t + "/live.*.json")
assert len(cur) == 1 and len(live) == 1, (cur, live)
c, l = json.load(open(cur[0])), json.load(open(live[0]))
assert c.get("state") == "working", c.get("state")
assert (l.get("turn") or {}).get("capture_id") == c.get("capture_id"), (l.get("turn"), c.get("capture_id"))
print(cur[0]); print(live[0])
PY
find "$G9/.dev" -type f -exec touch -t "$OLD" {} +; cp -R "$G9" "$G9-base"
while IFS= read -r f; do shasum "$f"; done < "$S/r9.files" > "$S/r9.sha"
run0 R.9 "$FORGE" gc --root "$G9" --days 0
while IFS= read -r f; do shasum "$f"; done < "$S/r9.files" > "$S/r9.sha2" 2>/dev/null
cmp -s "$S/r9.sha" "$S/r9.sha2" || fail "R.9: current/live changed or deleted"
env -u FORGE_TEST_SANDBOX "$BASE" gc --root "$G9-base" --days 0 >/dev/null 2>&1
! ls "$G9-base/.dev/attention/turns"/current.*.json "$G9-base/.dev/attention/turns"/live.*.json >/dev/null 2>&1 \
  || fail "R.9 base control: base gc kept current/live"

echo "RETENTION PROOF OK"
