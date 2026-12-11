#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.."&&pwd)"; W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
BR="$ROOT/bin/forge-bridge"; BROKER="$ROOT/bin/forge-broker"; mkdir -p "$W/bin"
cat >"$W/bin/tmux" <<'SH'
#!/bin/sh
case " $* " in *list-sessions*) printf '%s' "${TMUX_TEST_OUT:-}"; printf '%s' "${TMUX_TEST_ERR:-}" >&2; exit "${TMUX_TEST_RC:-0}";; esac
exit 0
SH
chmod +x "$W/bin/tmux"; export PATH="$W/bin:$PATH"
# Hold an exclusive BSD flock on <file> for <seconds>, touching <ready> once held. Python fcntl,
# the same primitive the bridge uses; no flock(1) binary is assumed (stock macOS has none).
hold_lock(){ python3 -c 'import fcntl,sys,time; f=open(sys.argv[1],"a"); fcntl.flock(f,fcntl.LOCK_EX); open(sys.argv[3],"w").close(); time.sleep(float(sys.argv[2]))' "$@"; }
git init -q "$W/p"; mkdir -p "$W/p/.claude" "$W/p/.dev/proposals/s" "$W/p/.dev/forge-tmp/callbacks" "$W/lock"; : >"$W/p/.claude/forge-project.yml"
cat >"$W/lock/infra.holder" <<YAML
held_host: $(hostname)
session_id: \$9
session_created: '10'
held_by: s
held_stage: coding
YAML
TMUX_TEST_OUT='$9|10' FORGE_INFRA_LOCK_DIR="$W/lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10 >"$W/live"
test "$(cat "$W/live")" = HOLDER_LIVE; test -f "$W/lock/infra.holder"
TMUX_TEST_OUT='' TMUX_TEST_RC=1 TMUX_TEST_ERR='no server running' FORGE_INFRA_LOCK_DIR="$W/lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10 --dry-run >"$W/dry"
test "$(cat "$W/dry")" = WOULD_RELEASE; test -f "$W/lock/infra.holder"
if TMUX_TEST_OUT='' TMUX_TEST_RC=1 TMUX_TEST_ERR='permission denied' FORGE_INFRA_LOCK_DIR="$W/lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10 >"$W/inspect"; then exit 1; fi
test "$(cat "$W/inspect")" = INSPECT_FAILED; test -f "$W/lock/infra.holder"
TMUX_TEST_OUT='' TMUX_TEST_RC=1 TMUX_TEST_ERR='no server running' FORGE_INFRA_LOCK_DIR="$W/lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10 >"$W/dead"
test "$(cat "$W/dead")" = RELEASED; test ! -e "$W/lock/infra.holder"
cat >"$W/p/.dev/proposals/s/forge-log.yml" <<'YAML'
entries:
  - timestamp: "1970-01-01T00:00:15Z"
    stage: coding
    to: codex-a
    session: old
    incarnation: "10"
    response: null
YAML
TMUX_TEST_OUT='' FORGE_PROJECT_ROOT="$W/p" "$BR" supersede-dead --root "$W/p" --session old --expected-session-id '$9' --expected-incarnation 10 --ended-at 1970-01-01T00:00:20Z --end-id end-test --dry-run >"$W/super"
python3 - "$W/super" "$W/p/.dev/proposals/s/forge-log.yml" <<'PY'
import sys,yaml
assert 'slug=s stage=coding' in open(sys.argv[1]).read()
assert yaml.safe_load(open(sys.argv[2]))['entries'][0]['response'] is None
PY
TMUX_TEST_OUT='' FORGE_PROJECT_ROOT="$W/p" "$BR" supersede-dead --root "$W/p" --session old --expected-session-id '$9' --expected-incarnation 10 --ended-at 1970-01-01T00:00:20Z --end-id end-test >"$W/super-live"
python3 - "$W/p/.dev/proposals/s/forge-log.yml" <<'PY'
import sys,yaml
assert yaml.safe_load(open(sys.argv[1]))['entries'][0]['response'].startswith('FORGE_SUPERSEDED: session ended')
PY

# Running, blocked and parked rows are selected by exact lifecycle identity; callbacks and asks
# are consumed/archived, the audit preserves prior status and uncommitted, and no-incarnation,
# live-incarnation, other-incarnation and unparseable rows are left untouched or refused.
mkdir -p "$W/p/.dev/proposals/matrix" "$W/p/.dev/attention"
cat >"$W/p/.dev/proposals/matrix/forge-log.yml" <<'YAML'
entries:
  - timestamp: "1970-01-01T00:00:11Z"
    stage: run
    to: codex-a
    session: old
    incarnation: "10"
    response: null
  - timestamp: "1970-01-01T00:00:12Z"
    stage: block
    to: codex-a
    session: old
    incarnation: "10"
    uncommitted: true
    response: null
  - timestamp: "1970-01-01T00:00:13Z"
    stage: park
    to: codex-a
    session: old
    incarnation: "10"
    response: null
  - timestamp: "1970-01-01T00:00:16Z"
    stage: done
    to: codex-a
    session: old
    incarnation: "10"
    response: null
  - timestamp: "1970-01-01T00:00:17Z"
    stage: error
    to: codex-a
    session: old
    incarnation: "10"
    response: null
  - timestamp: "1970-01-01T00:00:14Z"
    stage: other
    to: codex-a
    session: old
    incarnation: "11"
    response: null
  - timestamp: "1970-01-01T00:00:15Z"
    stage: legacy
    to: codex-a
    session: old
    response: null
YAML
for spec in block:BLOCKED:12 park:PARKED:13 done:DONE:16 error:ERROR:17; do
 stage=${spec%%:*}; rest=${spec#*:}; status=${rest%%:*}; sec=${rest##*:}
 cat >"$W/p/.dev/forge-tmp/callbacks/matrix-$stage.old.10.callback" <<YAML
slug: matrix
stage: $stage
status: $status
worker: codex-a
session: old
incarnation: '10'
origin:
callback_id: matrix-$stage
timestamp: 1970-01-01T00:00:19Z
selected_pending_timestamp: "1970-01-01T00:00:${sec}Z"
message: fixture
YAML
done
mkdir -p "$W/p/.dev/proposals/unparseable"; printf '{bad yaml' >"$W/p/.dev/proposals/unparseable/forge-log.yml"
TMUX_TEST_OUT='' FORGE_PROJECT_ROOT="$W/p" "$BR" supersede-dead --root "$W/p" --session old --expected-session-id '$9' --expected-incarnation 10 --ended-at 1970-01-01T00:00:20Z --end-id end-matrix >"$W/matrix.out"
python3 - "$W/p/.dev/proposals/matrix/forge-log.yml" "$W/matrix.out" "$W/p/.dev/forge-tmp/orchestrator-events.log" <<'PY'
import sys,yaml
rows=yaml.safe_load(open(sys.argv[1]))['entries']; by={r['stage']:r for r in rows}
assert all(by[s]['response'].startswith('FORGE_SUPERSEDED:') for s in ('run','block','park','done','error'))
assert by['other']['response'] is None and by['legacy']['response'] is not None
out=open(sys.argv[2]).read(); assert all(word in out for word in ('running slug=matrix stage=run','blocked slug=matrix stage=block','parked slug=matrix stage=park','UNPARSEABLE'))
audit=open(sys.argv[3]).read(); assert all('prior_status='+s in audit for s in ('BLOCKED','PARKED','DONE','ERROR')) and 'uncommitted=true' in audit
PY
mkdir -p "$W/p/.dev/proposals/legacy-successor"
cat >"$W/p/.dev/proposals/legacy-successor/forge-log.yml" <<'YAML'
entries:
  - {timestamp: "1970-01-01T00:00:15Z", stage: coding, to: codex-a, session: old, response: null}
YAML
TMUX_TEST_OUT='$10|11|old|'"$W/p" FORGE_PROJECT_ROOT="$W/p" "$BR" supersede-dead --root "$W/p" --session old --expected-session-id '$9' --expected-incarnation 10 --ended-at 1970-01-01T00:00:20Z --end-id successor >"$W/successor"
python3 - "$W/p/.dev/proposals/legacy-successor/forge-log.yml" <<'PY'
import sys,yaml
assert yaml.safe_load(open(sys.argv[1]))['entries'][0]['response'] is None
PY
# --dry-run is allowed while the identity is live (B2): it lists the owned rows, rc 0, no write.
mkdir -p "$W/p/.dev/proposals/live"
cat >"$W/p/.dev/proposals/live/forge-log.yml" <<'YAML'
entries:
  - {timestamp: "1970-01-01T00:00:12Z", stage: coding, to: codex-a, session: old, incarnation: "10", response: null}
  - {timestamp: "1970-01-01T00:00:13Z", stage: review, to: codex-a, session: unknown, response: null}
  - {timestamp: "1970-01-01T00:00:05Z", stage: old, to: codex-a, session: old, response: null}
  - {timestamp: "1970-01-01T00:00:14Z", stage: other, to: codex-a, session: someone, incarnation: "77", response: null}
YAML
live_before=$(cksum "$W/p/.dev/proposals/live/forge-log.yml")
TMUX_TEST_OUT='$9|10|old|'"$W/p" FORGE_PROJECT_ROOT="$W/p" "$BR" supersede-dead --root "$W/p" --session old --expected-session-id '$9' --expected-incarnation 10 --ended-at 1970-01-01T00:00:20Z --end-id preview --dry-run >"$W/live-dry"
grep -q '^running slug=live stage=coding worker=codex-a reason= uncommitted=false$' "$W/live-dry"
grep -q '^LEFT owner-unknown slug=live stage=review worker=codex-a$' "$W/live-dry"   # in window, sentinel session
grep -q '^LEFT not-owned slug=live stage=old$' "$W/live-dry"                         # before the incarnation began
grep -q '^LEFT not-owned slug=live stage=other$' "$W/live-dry"                       # another session
test "$live_before" = "$(cksum "$W/p/.dev/proposals/live/forge-log.yml")"; rm -rf "$W/p/.dev/proposals/live"

# A row scan that cannot run (here PyYAML cannot be imported) is a failed inspection, never
# "known, none" (round 3, N1): exit 4, INSPECT_FAILED on stderr, no row printed, no byte written,
# for the dry-run preview and for the real close alike.
mkdir -p "$W/p/.dev/proposals/noyaml" "$W/noyaml"
printf 'raise ImportError("forge-end-repair: PyYAML made unimportable")\n' >"$W/noyaml/yaml.py"
cat >"$W/p/.dev/proposals/noyaml/forge-log.yml" <<'YAML'
entries:
  - {timestamp: "1970-01-01T00:00:12Z", stage: coding, to: codex-a, session: old, incarnation: "10", response: null}
YAML
noyaml_before=$(cksum "$W/p/.dev/proposals/noyaml/forge-log.yml")
for mode in --dry-run ''; do
 rc=0; TMUX_TEST_OUT='' PYTHONPATH="$W/noyaml" FORGE_PROJECT_ROOT="$W/p" "$BR" supersede-dead --root "$W/p" --session old --expected-session-id '$9' --expected-incarnation 10 --ended-at 1970-01-01T00:00:20Z --end-id noyaml $mode >"$W/noyaml-out" 2>"$W/noyaml-err" || rc=$?
 test "$rc" -eq 4
 grep -q '^INSPECT_FAILED supersede-dead row scan failed$' "$W/noyaml-err"
 if grep -q 'slug=' "$W/noyaml-out"; then exit 1; fi
 test "$noyaml_before" = "$(cksum "$W/p/.dev/proposals/noyaml/forge-log.yml")"
done
rm -rf "$W/p/.dev/proposals/noyaml"
grep -q 'SUPERSEDE_AUDIT.*end_id=end-matrix ended_session=old ended_session_id=$9 ended_incarnation=10' "$W/p/.dev/forge-tmp/orchestrator-events.log"
before=$(cksum "$W/p/.dev/proposals/matrix/forge-log.yml")
if TMUX_TEST_OUT='$9|10|old|'"$W/p" FORGE_PROJECT_ROOT="$W/p" "$BR" supersede-dead --root "$W/p" --session old --expected-session-id '$9' --expected-incarnation 10 --ended-at 1970-01-01T00:00:20Z --end-id refused; then exit 1; fi
test "$before" = "$(cksum "$W/p/.dev/proposals/matrix/forge-log.yml")"
PROTECTED="$($BROKER paths --root "$W/p" --json|python3 -c 'import json,sys;print(json.load(sys.stdin)["protected"])')"
mkdir -p "$PROTECTED/active" "$PROTECTED/deliveries" "$PROTECTED/audit"
cat >"$PROTECTED/active/old.p1.json" <<'JSON'
{"delivery_id":"d1"}
JSON
cat >"$PROTECTED/deliveries/d1.json" <<'JSON'
{"delivery_id":"d1","state":"open","session_incarnation":"10","session":"old","pane_index":"1"}
JSON
$BROKER end-deliveries --root "$W/p" --session old --incarnation 11 --dry-run --json >"$W/other"
python3 - "$W/other" <<'PY'
import json,sys; assert json.load(open(sys.argv[1]))['deliveries']==[]
PY
$BROKER end-deliveries --root "$W/p" --session old --incarnation 10 --dry-run --json >"$W/owned"
python3 - "$W/owned" <<'PY'
import json,sys; assert json.load(open(sys.argv[1]))['deliveries'][0]['delivery_id']=='d1'
PY
$BROKER end-deliveries --root "$W/p" --session old --incarnation 10 --json >"$W/cancelled"
python3 - "$W/cancelled" "$PROTECTED/deliveries/d1.json" <<'PY'
import json,sys
assert json.load(open(sys.argv[1]))['deliveries']==[{'delivery_id':'d1','state':'cancelled'}]
assert json.load(open(sys.argv[2]))['state']=='cancelled'
PY

# Every release-dead verdict is behavioral: no holder, foreign host, wrong id/creation,
# live, cannot-inspect, dry dead, and released dead. None depends on caller tmux identity.
test "$(TMUX_TEST_OUT='' FORGE_INFRA_LOCK_DIR="$W/lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10)" = NOT_HELD
test "$(TMUX_TEST_OUT='' FORGE_INFRA_LOCK_DIR="$W/missing-lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10)" = NOT_HELD
mkdir -p "$W/timeout-lock"; hold_lock "$W/timeout-lock/infra.flock" 11 "$W/infra-held" & infra_holder=$!
while [ ! -e "$W/infra-held" ]; do :; done
set +e; TMUX_TEST_OUT='' FORGE_INFRA_LOCK_DIR="$W/timeout-lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10 >"$W/infra-timeout"; infra_rc=$?; set -e
wait "$infra_holder"; test "$infra_rc" = 4; test "$(cat "$W/infra-timeout")" = INSPECT_FAILED
write_holder(){ cat >"$W/lock/infra.holder" <<YAML
host: $1
session_id: '$2'
session_created: '$3'
YAML
}
write_holder foreign '$9' 10
test "$(FORGE_INFRA_LOCK_DIR="$W/lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10)" = NOT_OURS
write_holder "$(hostname)" '$8' 10
test "$(FORGE_INFRA_LOCK_DIR="$W/lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10)" = NOT_OURS
write_holder "$(hostname)" '$9' 11
test "$(FORGE_INFRA_LOCK_DIR="$W/lock" "$BR" infra-lock release-dead --expected-session-id '$9' --expected-incarnation 10)" = NOT_OURS

# Patch-before-append and append-before-patch preserve both entries in both physical logs.
mkdir -p "$W/p/.dev/proposals/lock"
for log in "$W/p/.dev/proposals/lock/forge-log.yml" "$W/p/.dev/forge-log.yml"; do
 cat >"$log" <<'YAML'
entries:
  - timestamp: "2026-01-01T00:00:00Z"
    response: null
YAML
done
ready="$W/patch.ready"; release="$W/patch.release"
(cd "$W/p" && FORGE_TEST_HOOKS=1 FORGE_LOG_PATCH_READY="$ready" FORGE_LOG_PATCH_RELEASE="$release" "$BR" __test-patch-response lock 2026-01-01T00:00:00Z patched) & patch_pid=$!
while [ ! -e "$ready" ]; do :; done
printf '  - timestamp: "2026-01-02T00:00:00Z"\n    response: null\n' | (cd "$W/p" && FORGE_TEST_HOOKS=1 "$BR" __test-append-log .dev/proposals/lock/forge-log.yml) & append_pipeline=$!
printf '  - timestamp: "2026-01-02T00:00:00Z"\n    response: null\n' | (cd "$W/p" && FORGE_TEST_HOOKS=1 "$BR" __test-append-log .dev/forge-log.yml) & append_summary=$!
: >"$release"; wait "$patch_pid" "$append_pipeline" "$append_summary"
for log in "$W/p/.dev/proposals/lock/forge-log.yml" "$W/p/.dev/forge-log.yml"; do
 printf '  - timestamp: "2026-01-03T00:00:00Z"\n    response: null\n' | (cd "$W/p" && FORGE_TEST_HOOKS=1 "$BR" __test-append-log "$log")
done
(cd "$W/p" && FORGE_TEST_HOOKS=1 "$BR" __test-patch-response lock 2026-01-02T00:00:00Z second)
python3 - "$W/p/.dev/proposals/lock/forge-log.yml" "$W/p/.dev/forge-log.yml" <<'PY'
import sys,yaml
for path in sys.argv[1:]:
 rows=yaml.safe_load(open(path))['entries']; by={r['timestamp']:r['response'] for r in rows}
 assert by=={'2026-01-01T00:00:00Z':'patched','2026-01-02T00:00:00Z':'second','2026-01-03T00:00:00Z':None}
PY

# A lock held beyond the ten-second bound fails visibly and writes no byte.
timeout_log="$W/p/.dev/proposals/lock/forge-log.yml"; cp "$timeout_log" "$W/before"
# The per-log lock lives in the runtime area, never beside the log (B12): a project that tracks
# .dev/ must not gain a `<log>.lock` beside every log.
test ! -e "$timeout_log.lock" && test ! -e "$W/p/.dev/forge-log.yml.lock"
test -e "$W/p/.dev/forge-tmp/locks/log-proposals--lock--forge-log.yml.lock" && test -e "$W/p/.dev/forge-tmp/locks/log-forge-log.yml.lock"
hold_lock "$W/p/.dev/forge-tmp/locks/log-proposals--lock--forge-log.yml.lock" 11 "$W/held" & holder=$!
while [ ! -e "$W/held" ]; do :; done
if printf 'forbidden\n' | (cd "$W/p" && FORGE_TEST_HOOKS=1 "$BR" __test-append-log "$timeout_log") 2>"$W/lock-busy"; then exit 1; fi
wait "$holder"; cmp "$W/before" "$timeout_log"; grep -q 'LOG_LOCK: busy' "$W/lock-busy"
# A patched log keeps its mode (A3): the atomic replace copies the original permission bits.
chmod 644 "$timeout_log"; printf '  - timestamp: "2026-01-04T00:00:00Z"\n    response: null\n' | (cd "$W/p" && FORGE_TEST_HOOKS=1 "$BR" __test-append-log "$timeout_log")
(cd "$W/p" && FORGE_TEST_HOOKS=1 "$BR" __test-patch-response lock 2026-01-04T00:00:00Z moded); test "$(stat -f %Lp "$timeout_log")" = 644
# No production lock path runs the flock(1) binary.
if grep -nE '^[^#]*(^|[;&|( ])flock +-' "$BR"; then echo 'FAIL: forge-bridge runs flock(1)' >&2; exit 1; fi

# Daemon authority re-reads and cancels exactly the owned incarnation; the other remains open.
cat >"$PROTECTED/active/old.p2.json" <<'JSON'
{"delivery_id":"d2"}
JSON
cat >"$PROTECTED/deliveries/d2.json" <<'JSON'
{"delivery_id":"d2","state":"open","session_incarnation":"other","session":"old","pane_index":"2","opened_at":"2020-01-01T00:00:00Z","expires_at":"2020-01-01T00:01:00Z"}
JSON
cat >"$PROTECTED/active/old.p3.json" <<'JSON'
{"delivery_id":"d3"}
JSON
cat >"$PROTECTED/deliveries/d3.json" <<'JSON'
{"delivery_id":"d3","state":"open","session_incarnation":"10","session":"old","pane_index":"3","opened_at":"2020-01-01T00:00:00Z","expires_at":"2020-01-01T00:01:00Z"}
JSON
export FORGE_BROKER_TEST_ENABLE=1
"$BROKER" start --root "$W/p" --session old --incarnation 10 --mode sidecar >/dev/null
"$BROKER" end-deliveries --root "$W/p" --session old --incarnation 10 --json >"$W/daemon"
python3 - "$W/daemon" "$PROTECTED/deliveries/d2.json" "$PROTECTED/deliveries/d3.json" "$PROTECTED/audit" <<'PY'
import json,os,sys
assert json.load(open(sys.argv[1]))['deliveries']==[{'delivery_id':'d3','state':'cancelled'}]
assert json.load(open(sys.argv[2]))['state']=='open'; assert json.load(open(sys.argv[3]))['state']=='cancelled'
events=[json.load(open(os.path.join(sys.argv[4],n))) for n in os.listdir(sys.argv[4])]
assert any(e.get('event')=='DELIVERY_REAPED' and e.get('delivery_id')=='d3' and e.get('operator_command')=='forge end' for e in events)
PY
"$BROKER" stop --root "$W/p" >/dev/null 2>&1 || true
unset FORGE_BROKER_TEST_ENABLE
echo 'forge-end-repair behavior matrix: PASS'
