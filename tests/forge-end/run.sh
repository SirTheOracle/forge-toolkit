#!/bin/bash
# forge end: private-socket CLI matrix (command-center-end-session, plan section 5, cases 1-16).
# No case touches the default tmux server: every tmux call goes through a shim that pins
# `-L <private socket>`, and the suite unsets the caller's TMUX so it runs the same inside a
# forge pane as outside one. Cases 1-7, 9, 11, 12, 14 drive lib/forge_end.py with stub sibling
# tools whose output is the REAL text format of each tool. Cases 7, 8, 10, 13 and 16 run the REAL
# forge-bridge, forge-broker, forge recover, forge-watch and orchestrator host.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(cd "$(mktemp -d)" && pwd -P)"; S="forge-end-$$"
REAL="$(command -v tmux)"; FB="$ROOT/bin"
cleanup(){ "$REAL" -L "$S" kill-server >/dev/null 2>&1 || true
  [ -n "${BROKER_ROOTS:-}" ] && for r in $BROKER_ROOTS; do FORGE_BROKER_TEST_ENABLE=1 "$FB/forge-broker" stop --root "$r" >/dev/null 2>&1 || true; done
  chmod -R u+rwx "$T" 2>/dev/null || true; rm -rf "$T"; }
trap cleanup EXIT
unset TMUX TMUX_PANE TMUX_SESSION
# The packaged Command Center runs children with LC_ALL=C; tmux >= 3.6 then rewrites a tab in
# -F/-p output to "_" unless the client passes -u. Run every case in that locale.
export LC_ALL=C LANG=C
mkdir -p "$T/bin" "$T/home" "$T/state" "$T/protected" "$T/infra"
cat >"$T/bin/tmux" <<EOF
#!/bin/bash
exec "$REAL" -L "$S" -f /dev/null "\$@"
EOF
# Stub bridge: prints the bridge's real line format (supersede-dead rows, release-dead verdicts).
cat >"$T/bin/bridge" <<'EOF'
#!/bin/bash
echo "bridge $*" >>"$CALLS"
case "$*" in
 *supersede-dead*--dry-run*) printf '%b' "${DRY_ROWS:-}" ;;
 *supersede-dead*) [ "${FAIL_PENDING:-0}" = 1 ] && { echo INSPECT_FAILED; exit 4; }
   printf '%b' "${CLOSE_ROWS:-running slug=x stage=coding worker=codex-a reason= uncommitted=false callback_id=none prior_status=RUNNING\n}" ;;
 *release-dead*--dry-run*) echo NOT_HELD ;;
 *release-dead*) [ "${FAIL_LOCK:-0}" = 1 ] && { echo INSPECT_FAILED; exit 4; }; echo RELEASED ;;
esac
EOF
cat >"$T/bin/broker" <<'EOF'
#!/bin/bash
echo "broker $*" >>"$CALLS"
case "$1" in
 status) [ -s "$BROKER_JSON" ] && cat "$BROKER_JSON" || echo '{"state":"stopped","live":false}' ;;
 paths) printf '{"protected":"%s"}\n' "$PROTECTED" ;;
 end-deliveries) [ "${FAIL_DELIVERIES:-0}" = 1 ] && { echo 'broker unavailable' >&2; exit 4; }; printf '{"deliveries":%s}\n' "${DELIVERIES:-[]}" ;;
esac
EOF
cat >"$T/bin/forge" <<'EOF'
#!/bin/bash
echo "forge $*" >>"$CALLS"
if [ "$1" = recover ]; then
 [[ " $* " == *' --dry-run '* ]] && { printf '{"schema":"cc-recover-report/1","roots":[{"candidates":%s,"archive_id":null}]}\n' "${DRY_COUNT:-0}"; exit "${DRY_RC:-0}"; }
 printf '{"schema":"cc-recover-report/1","roots":[{"candidates":%s,"archive_id":"a1"}]}\n' "${APPLY_COUNT:-0}"; exit "${APPLY_RC:-0}"
fi
EOF
printf '#!/bin/bash\necho "watch $*" >>"$CALLS"\n' >"$T/bin/watch"
printf '#!/bin/bash\n[ "$1" = route ] && echo "${HOST_ROUTE:-legacy}"\n' >"$T/bin/host"
chmod +x "$T/bin/"*
export PATH="$T/bin:$PATH" HOME="$T/home" FORGE_END_DIR="$T/state" CALLS="$T/calls" PROTECTED="$T/protected" BROKER_JSON="$T/broker.json"
# The real forge-bridge (cases 7, 8, 10, 13) needs PyYAML in the python3 on PATH, as every bridge
# call does; the backend's child PATH provides it. Checked AFTER HOME is replaced, with the
# environment the cases use: a per-user (~/Library/Python, ~/.local) PyYAML is not visible under
# the suite's HOME (round 3, N5). Refuse loudly rather than fail mid-case.
python3 -c 'import yaml' 2>/dev/null || { echo "forge-end: python3 on PATH cannot import PyYAML with the suite's HOME (a per-user install is not visible); put a python3 with PyYAML first on PATH, e.g. web/backend/.venv/bin" >&2; exit 1; }
stub_tools(){ export FORGE_TMUX_BIN="$T/bin/tmux" FORGE_BRIDGE_BIN="$T/bin/bridge" FORGE_BROKER_BIN="$T/bin/broker" FORGE_FORGE_BIN="$T/bin/forge" FORGE_WATCH_BIN="$T/bin/watch" FORGE_ORCHESTRATOR_HOST_BIN="$T/bin/host"; }
real_tools(){ export FORGE_TMUX_BIN="$T/bin/tmux" FORGE_BRIDGE_BIN="$FB/forge-bridge" FORGE_BROKER_BIN="$FB/forge-broker" FORGE_FORGE_BIN="$FB/forge" FORGE_WATCH_BIN="$FB/forge-watch" FORGE_ORCHESTRATOR_HOST_BIN="$FB/forge-orchestrator-host"; }
export FORGE_INFRA_LOCK_DIR="$T/infra" FORGE_WATCH_TRIGGER=0 FORGE_WATCH_ROOTS_FILE="$T/watch-roots" FORGE_WATCH_SINK_CAPTURE="$T/sink" FORGE_WATCH_CONFIG_DIR="$T/home/.config/forge" FORGE_WATCH_CACHE_DIR="$T/home/.cache/forge-watch" FORGE_BROKER_TEST_ENABLE=1
stub_tools
END=(/usr/bin/python3 -I "$ROOT/lib/forge_end.py"); : >"$CALLS"; : >"$T/watch-roots"
fail(){ echo "FAIL: $*" >&2; exit 1; }
root(){ local r="$T/r$1"; mkdir -p "$r/.dev/attention"; git -C "$r" init -q; git -C "$r" config user.email t@e; git -C "$r" config user.name t; echo x >"$r/f"; git -C "$r" add f; git -C "$r" commit -qm x; echo "$r"; }
# A session started with a clean environment (the server must not inherit this shell's forge
# identity variables), stamped like forge-start: layout generation 2 and one @forge-worker per pane.
session(){ env -i HOME="$HOME" PATH="$PATH" TERM=xterm "$T/bin/tmux" new-session -d -s "$1" -c "$2" -x 200 -y 50 -e FORGE_LAYOUT=2
  local i w; for i in 1 2 3 4; do "$T/bin/tmux" split-window -d -t "$1:0" -c "$2"; "$T/bin/tmux" select-layout -t "$1:0" tiled >/dev/null; done
  i=0; for w in claude claude-opus claude-sonnet codex-a codex-b; do "$T/bin/tmux" set-option -p -t "$1:0.$i" @forge-worker "$w"; i=$((i+1)); done
  "$T/bin/tmux" display-message -p -t "$1" '#{session_id} #{session_created}'; }
end(){ "${END[@]}" "$1" --expected-root "$2" --expected-session-id "$3" --expected-incarnation "$4" --json "${@:5}"; }
journals(){ find "$FORGE_END_DIR" -name END.json | wc -l | tr -d ' '; }
# Run a command in pane 0 of a session (as the orchestrator would) and wait for it to finish.
in_pane(){ local name="$1" tag="$2"; shift 2; rm -f "$T/$tag.rc"
  # A login shell's /etc/profile reorders PATH, so the suite's PATH is restated in the pane.
  "$T/bin/tmux" send-keys -t "$name:0.0" "export PATH='$PATH'; $* >'$T/$tag.out' 2>&1; echo \$? >'$T/$tag.rc'" Enter
  local n=0; while [ ! -s "$T/$tag.rc" ]; do n=$((n+1)); [ "$n" -lt 1200 ] || fail "$tag did not finish in 60 s"; sleep .05; done; }
project(){ mkdir -p "$1/.claude" "$1/.dev/proposals" "$1/.dev/forge-tmp/callbacks"; printf 'name: %s\nforge:\n  expected_root: %s\n' "$(basename "$1")" "$1" >"$1/.claude/forge-project.yml"; printf '%s\n' "$1" >>"$T/watch-roots"; }
# Fixture state a running pipeline leaves for one incarnation: an open log entry (pipeline and
# summary log), an open question, the pipeline pointer and the session marker.
pipeline_state(){ local r="$1" name="$2" created="$3" slug="$4" now; now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  mkdir -p "$r/.dev/proposals/$slug"
  for log in "$r/.dev/proposals/$slug/forge-log.yml" "$r/.dev/forge-log.yml"; do
    printf 'pipeline: %s\nentries:\n\n  - timestamp: "%s"\n    stage: coding\n    from: claude\n    to: claude-sonnet\n    session: %s\n    incarnation: %s\n    prompt: |\n      fixture\n    response: null\n    files: []\n' "$slug" "$now" "$name" "$created" >"$log"; done
  printf 'active_pipeline: %s\nlast_stage_completed: proposal\nnext_stage: coding\nupdated_at: %s\n' "$slug" "$now" >"$r/.dev/forge-context.$name.yml"
  printf '%s\n' "$name" >"$r/.dev/.forge-session"
  printf '{"schema":"cc-attention/1","event":"ask","variant":"ask","session":"%s","root":"%s","pane_index":"2","role":"worker","emitted_at":"%s","ask_id":"ask-20991231T000000Z-aaaaaa","mode":"stage","question_snippet":"q","question_text":"q","slug":"%s","stage":"coding","worker":"claude-sonnet"}\n' "$name" "$r" "$now" "$slug" >"$r/.dev/attention/ask-20991231T000000Z-aaaaaa.json"; }
# forge-watch status for one session/slug. End fires one detached `forge-watch check`; while it
# holds the watcher's state lock, status prints "skipped", so wait for a real scan (30 s bound).
watch_lines(){ local out n=0; while :; do out="$("$FB/forge-watch" status 2>&1 || true)"
  printf '%s' "$out" | grep -q 'state.lock held' || break; n=$((n+1)); [ "$n" -lt 300 ] || fail "forge-watch stayed locked"; sleep .1; done
  printf '%s\n' "$out" | grep -F -e "$1" -e "$2" || true; }

# 1: wrong created, wrong name and a non-existent id kill nothing (exit 3); the identity lives.
R1="$(root 1)"; read -r I1 C1 < <(session one "$R1")
for spec in "one $I1 1" "bad $I1 $C1" "one \$999 $C1"; do read -r n s c <<<"$spec"
  set +e; end "$n" "$R1" "$s" "$c" >/dev/null 2>&1; rc=$?; set -e; [ "$rc" -eq 3 ] || fail "case 1 $spec rc=$rc"; "$T/bin/tmux" has-session -t "$I1"; done

# 2: clean end: exit 0, stdout equals the journal, journal outside the root, tmux gone.
before="$(cd "$R1" && find . -path ./.git -prune -o -print | sort)"
end one "$R1" "$I1" "$C1" >"$T/2.json" || fail "case 2 rc=$?"; ! "$T/bin/tmux" has-session -t "$I1" 2>/dev/null
[ "$before" = "$(cd "$R1" && find . -path ./.git -prune -o -print | sort)" ] || fail "case 2 the verb created a file under the root"
python3 -c 'import json,sys;v=json.load(open(sys.argv[1]))["next_start"];assert v["state"]=="not_applicable",v' "$T/2.json" || fail "case 2 next_start"
python3 - "$T/2.json" "$FORGE_END_DIR" <<'PY'
import json,pathlib,sys
d=json.load(open(sys.argv[1])); j=pathlib.Path(sys.argv[2])/d['end_id']/'END.json'
assert d==json.load(open(j)) and oct(j.stat().st_mode&0o777)=='0o600' and oct(j.parent.stat().st_mode&0o777)=='0o700'
assert d['result']=='ended' and d['finished_at'] and d['components']['worktree']['state']=='kept'
assert all(v['state'] in ('done','nothing','not_owned','kept') for v in d['components'].values()), d['components']
assert d['closed'][0]['slug']=='x' and d['components']['pending_work']['state']=='done', d   # real-format row parsed (B1)
PY

# 3: missing --expected-* is exit 2; a mismatch on each of name, id, created and root is exit 3
#    with no journal; step-0 "cannot tell" is a pre-mutation refusal too.
n="$(journals)"; set +e; "${END[@]}" x >/dev/null 2>&1; rc=$?; set -e; [ "$rc" -eq 2 ]
R3="$(root 3)"; read -r I3 C3 < <(session three "$R3")
for spec in "x $R3 $I3 $C3" "three $R3 \$999 $C3" "three $R3 $I3 1" "three $T $I3 $C3"; do read -r n2 r s c <<<"$spec"
  set +e; end "$n2" "$r" "$s" "$c" >/dev/null 2>&1; rc=$?; set -e; [ "$rc" = 3 ] || fail "case 3 $spec rc=$rc"; done
printf '#!/bin/bash\necho transport-failure >&2; exit 1\n' >"$T/bin/tmux-broken"; chmod +x "$T/bin/tmux-broken"
set +e; FORGE_TMUX_BIN="$T/bin/tmux-broken" end three "$R3" "$I3" "$C3" >/dev/null 2>"$T/3.err"; rc=$?; set -e
[ "$rc" = 3 ] && grep -q identity_unverifiable "$T/3.err"; [ "$n" = "$(journals)" ]; "$T/bin/tmux" has-session -t "$I3"; "$T/bin/tmux" kill-session -t "$I3"

# 4: run from a pane of the target session -> exit 3 inside_target, session alive, no journal.
#    A caller in ANOTHER tmux server ($TMUX names a different socket) is not refused.
R4="$(root 4)"; read -r I4 C4 < <(session four "$R4"); n="$(journals)"
in_pane four c4 "env HOME='$HOME' PATH='$PATH' FORGE_END_DIR='$FORGE_END_DIR' FORGE_TMUX_BIN='$T/bin/tmux' FORGE_BRIDGE_BIN='$T/bin/bridge' FORGE_BROKER_BIN='$T/bin/broker' FORGE_FORGE_BIN='$T/bin/forge' FORGE_WATCH_BIN='$T/bin/watch' FORGE_ORCHESTRATOR_HOST_BIN='$T/bin/host' CALLS='$CALLS' PROTECTED='$PROTECTED' BROKER_JSON='$BROKER_JSON' /usr/bin/python3 -I '$ROOT/lib/forge_end.py' four --expected-root '$R4' --expected-session-id '$I4' --expected-incarnation '$C4' --json"
[ "$(cat "$T/c4.rc")" = 3 ] || fail "case 4 rc=$(cat "$T/c4.rc") $(cat "$T/c4.out")"; grep -q '"reason": "inside_target"' "$T/c4.out"; "$T/bin/tmux" has-session -t "$I4"; [ "$n" = "$(journals)" ]
TMUX="/nonexistent/other-server,1,0" end four "$R4" "$I4" "$C4" >/dev/null || fail "case 4 foreign-server caller was refused"
! "$T/bin/tmux" has-session -t "$I4" 2>/dev/null

# 5: probe "cannot tell" after the kill -> tmux unknown, the rest pending, exit 4, nothing cleaned.
#    The kill's own exit status never decides: a non-zero kill rc with the identity proven gone is done.
cat >"$T/bin/tmux-unknown" <<EOF
#!/bin/bash
c="\$1"; [ "\$c" = -u ] && c="\$2"   # forge end passes -u first; key on the command word
if [ -f "$T/unknown" ] && [ "\$c" != if-shell ]; then echo transport-failure >&2; exit 1; fi
"$T/bin/tmux" "\$@"; rc=\$?; [ "\$c" = if-shell ] && : >"$T/unknown"; exit \$rc
EOF
cat >"$T/bin/tmux-kill-rc" <<EOF
#!/bin/bash
c="\$1"; [ "\$c" = -u ] && c="\$2"
"$T/bin/tmux" "\$@"; rc=\$?; [ "\$c" = if-shell ] && exit 1; exit \$rc
EOF
chmod +x "$T/bin/tmux-unknown" "$T/bin/tmux-kill-rc"
R5="$(root 5)"; read -r I5 C5 < <(session five "$R5"); : >"$CALLS"
set +e; FORGE_TMUX_BIN="$T/bin/tmux-unknown" end five "$R5" "$I5" "$C5" >"$T/5"; rc=$?; set -e
[ "$rc" = 4 ] || fail "case 5 rc=$rc"; ! grep -q end-deliveries "$CALLS"
python3 - "$T/5" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); c=d['components']
assert d['result']=='unknown' and d['finished_at'] is None and c['tmux']['state']=='unknown'
assert all(c[k]['state']=='pending' for k in ('processes','deliveries','broker','infra_lock','pending_work','attention','session_files','verify'))
PY
E5="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["end_id"])' "$T/5")"
R5B="$(root 5b)"; read -r I5B C5B < <(session fiveb "$R5B")
FORGE_TMUX_BIN="$T/bin/tmux-kill-rc" end fiveb "$R5B" "$I5B" "$C5B" >"$T/5b" || fail "case 5b rc=$? $(cat "$T/5b")"
python3 - "$T/5b" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); assert d['components']['tmux']['state']=='done' and 'kill rc=1' in d['components']['tmux']['detail'] and d['result']=='ended'
PY

# 5c (Check again, B3): Finish on the unknown journal re-proves the identity gone, records
#     tmux done, runs the pending steps and finishes; a second Finish changes nothing.
HOST_ROUTE=qualified "${END[@]}" --finish "$E5" --root "$R5" --json >"$T/5c" || fail "case 5c rc=$? $(cat "$T/5c")"
# A qualified root has a host record: next start reads unknown and says why, never yes/no.
python3 -c 'import json,sys;v=json.load(open(sys.argv[1]))["next_start"];assert v["state"]=="unknown" and "host record" in v["detail"],v' "$T/5c" || fail "case 5c next_start"
python3 - "$T/5c" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); c=d['components']
assert d['result']=='ended' and d['finished_at'] and c['tmux']=={'state':'done','detail':'proven gone at finish'}, d
assert not any(v['state'] in ('failed','unknown','pending') for v in c.values())
PY
cp "$FORGE_END_DIR/$E5/END.json" "$T/5c.before"; "${END[@]}" --finish "$E5" --root "$R5" --json >/dev/null; cmp "$T/5c.before" "$FORGE_END_DIR/$E5/END.json"

# 5d (not ended, B3): tmux still lists the identity after the kill -> not_ended, finished (nothing
#     was changed, so it is dismissible and prunable); Finish never kills it.
cat >"$T/bin/tmux-nokill" <<EOF
#!/bin/bash
c="\$1"; [ "\$c" = -u ] && c="\$2"
[ "\$c" = if-shell ] && exit 0; exec "$T/bin/tmux" "\$@"
EOF
chmod +x "$T/bin/tmux-nokill"; R5D="$(root 5d)"; read -r I5D C5D < <(session fived "$R5D")
set +e; FORGE_TMUX_BIN="$T/bin/tmux-nokill" end fived "$R5D" "$I5D" "$C5D" >"$T/5d"; rc=$?; set -e; [ "$rc" = 4 ]
python3 - "$T/5d" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); assert d['result']=='not_ended' and d['finished_at'] and d['components']['tmux']['state']=='failed'
PY
E5D="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["end_id"])' "$T/5d")"; : >"$CALLS"
set +e; "${END[@]}" --finish "$E5D" --root "$R5D" --json >/dev/null 2>&1; set -e; "$T/bin/tmux" has-session -t "$I5D"; "$T/bin/tmux" kill-session -t "$I5D"

# 6: broker recorded for another incarnation -> not_owned, untouched. Ours ignoring SIGTERM ->
#    failed, never SIGKILLed. A successor daemon that replaced ours (pid.json names another pid)
#    is never signalled and the stop is still proven.
R6="$(root 6)"; read -r I6 C6 < <(session six "$R6")
echo '{"pid":999999,"pid_started":"x","session":"other","session_incarnation":"x","live":true,"state":"running"}' >"$BROKER_JSON"
end six "$R6" "$I6" "$C6" >"$T/6"; grep -q '"broker": {"detail": "another incarnation", "state": "not_owned"}' "$T/6"; : >"$BROKER_JSON"
R6B="$(root 6b)"; read -r I6B C6B < <(session sixb "$R6B")
python3 -c 'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(120)' & BPID=$!; sleep .2
BSTAMP="$(ps -p "$BPID" -o lstart= | sed 's/^ *//;s/ *$//')"
printf '{"pid":%s,"pid_started":"%s","session":"sixb","session_incarnation":"%s","live":true,"state":"running"}\n' "$BPID" "$BSTAMP" "$C6B" >"$BROKER_JSON"; cp "$BROKER_JSON" "$PROTECTED/pid.json"
set +e; end sixb "$R6B" "$I6B" "$C6B" >"$T/6b"; rc=$?; set -e; [ "$rc" = 4 ]; kill -0 "$BPID"
grep -q '"broker": {"detail": "pid/start or pid.json did not settle", "state": "failed"}' "$T/6b"; kill -KILL "$BPID"; wait "$BPID" 2>/dev/null || true
R6C="$(root 6c)"; read -r I6C C6C < <(session sixc "$R6C")
sleep 120 & OURS=$!; sleep 120 & SUCC=$!; sleep .2
OSTAMP="$(ps -p "$OURS" -o lstart= | sed 's/^ *//;s/ *$//')"
printf '{"pid":%s,"pid_started":"%s","session":"sixc","session_incarnation":"%s","live":true,"state":"running"}\n' "$OURS" "$OSTAMP" "$C6C" >"$BROKER_JSON"
printf '{"pid":%s,"state":"running","session":"sixc-successor"}\n' "$SUCC" >"$PROTECTED/pid.json"
end sixc "$R6C" "$I6C" "$C6C" >"$T/6c" || fail "case 6c rc=$?"; grep -q '"broker": {"detail": "exact broker stopped", "state": "done"}' "$T/6c"
kill -0 "$SUCC" || fail "case 6c successor daemon was signalled"; kill "$SUCC"; wait "$OURS" "$SUCC" 2>/dev/null || true; : >"$BROKER_JSON"; rm -f "$PROTECTED/pid.json"

# 7: a same-name successor is live while Finish re-runs every step against the REAL tools: its
#    context, .forge-session, stall cache, infra lock, broker pid.json and newer records are
#    byte-identical afterwards, and forge-watch reports the same findings before and after.
real_tools; R7="$(root 7)"; project "$R7"; read -r I7 C7 < <(session seven "$R7")
end seven "$R7" "$I7" "$C7" >"$T/7" || fail "case 7 first end rc=$? $(cat "$T/7")"
E7="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["end_id"])' "$T/7")"
read -r NI7 NC7 < <(session seven "$R7"); pipeline_state "$R7" seven "$NC7" s7
in_pane seven c7lock "cd '$R7' && FORGE_INFRA_LOCK_DIR='$T/infra' '$FB/forge-bridge' infra-lock acquire --slug s7 --stage coding"
grep -q ACQUIRED "$T/c7lock.out" || fail "case 7 successor lock: $(cat "$T/c7lock.out")"
mkdir -p "$HOME/.cache/forge"; echo keep >"$HOME/.cache/forge/seven-pane0"
python3 - "$FORGE_END_DIR/$E7/END.json" <<'PY'
import json,sys
p=sys.argv[1];d=json.load(open(p))
for k in ('infra_lock','pending_work','attention','session_files','verify'):d['components'][k]['state']='failed'
json.dump(d,open(p,'w'))
PY
snap(){ (cd "$R7" && find .dev -type f ! -path '.dev/forge-tmp/*' -exec cksum {} + | sort; cksum "$T/infra/infra.holder" "$HOME/.cache/forge/seven-pane0"); }
snap >"$T/7.before"; watch_lines seven s7 >"$T/7.watch.before"; [ -s "$T/7.watch.before" ] || fail "case 7 forge-watch saw nothing for the successor (control)"
set +e; "${END[@]}" --finish "$E7" --root "$R7" --json >"$T/7f"; set -e
snap >"$T/7.after"; diff "$T/7.before" "$T/7.after" || fail "case 7 successor state changed"
watch_lines seven s7 >"$T/7.watch.after"; diff "$T/7.watch.before" "$T/7.watch.after" || fail "case 7 successor findings changed"
grep -q '"session_files": {"detail": "same-name successor live", "state": "not_owned"}' "$T/7f"
"$T/bin/tmux" kill-session -t "$NI7"; rm -f "$T/infra/infra.holder"; stub_tools

# 8: mid-stage worker, open question, held infra lock, live broker with an open delivery, real
#    tools: afterwards no broker for the root, no infra.holder, no open owned log entry, the ask
#    and pointer archived, and forge-watch has no finding for the session or its slug.
real_tools; R8="$(root 8)"; project "$R8"; read -r I8 C8 < <(session eight "$R8"); pipeline_state "$R8" eight "$C8" s8
in_pane eight c8lock "cd '$R8' && FORGE_INFRA_LOCK_DIR='$T/infra' '$FB/forge-bridge' infra-lock acquire --slug s8 --stage coding"
grep -q ACQUIRED "$T/c8lock.out" || fail "case 8 lock: $(cat "$T/c8lock.out")"
"$FB/forge-broker" start --root "$R8" --session eight --incarnation "$C8" --mode sidecar >/dev/null; BROKER_ROOTS="$R8"
P8="$("$FB/forge-broker" paths --root "$R8" --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["protected"])')"
mkdir -p "$P8/active" "$P8/deliveries"; echo '{"delivery_id":"d8"}' >"$P8/active/eight.p2.json"
printf '{"delivery_id":"d8","state":"open","session":"eight","session_incarnation":"%s","pane_index":"2","opened_at":"2099-01-01T00:00:00Z","expires_at":"2099-01-01T02:00:00Z"}\n' "$C8" >"$P8/deliveries/d8.json"
"$FB/forge-broker" status --root "$R8" --json | grep -q '"live": true' || fail "case 8 broker did not start"
[ -n "$(watch_lines eight s8)" ] || fail "case 8 forge-watch saw nothing before End (control)"
end eight "$R8" "$I8" "$C8" --dry-run >"$T/8.dry"
python3 - "$T/8.dry" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); f=d['facts']
assert f['worker_mid_stage']['state']=='yes' and f['open_questions']['state']=='yes' and f['infra_lock_held']['state']=='yes', f   # B2: dry-run while live
assert f['pipeline_running']['state']=='yes' and any(r.get('slug')=='s8' and r.get('kind')=='running' for r in d['will_close']), d
PY
end eight "$R8" "$I8" "$C8" >"$T/8" || fail "case 8 rc=$? $(cat "$T/8")"
python3 - "$T/8" "$R8" "$T/infra" <<'PY'
import json,os,sys,yaml
d=json.load(open(sys.argv[1])); r=sys.argv[2]; c=d['components']
assert d['result']=='ended', c
assert c['broker']['state']=='done' and c['infra_lock']['state']=='done' and c['pending_work']['state']=='done' and c['deliveries']['state']=='done', c
assert [(x['slug'],x['stage'],x['kind']) for x in d['closed']]==[('s8','coding','running')], d['closed']
assert not os.path.exists(os.path.join(sys.argv[3],'infra.holder'))
for log in (r+'/.dev/proposals/s8/forge-log.yml',r+'/.dev/forge-log.yml'):
    assert all(e['response'] for e in yaml.safe_load(open(log))['entries']), log
assert not os.path.exists(r+'/.dev/attention/ask-20991231T000000Z-aaaaaa.json') and not os.path.exists(r+'/.dev/forge-context.eight.yml')
assert not os.path.exists(r+'/.dev/.forge-session')
PY
"$FB/forge-broker" status --root "$R8" --json >"$T/8.broker" || true; python3 - "$T/8.broker" <<'PY' || fail "case 8 broker still live: $(cut -c1-400 "$T/8.broker")"
import json,sys
d=json.load(open(sys.argv[1])); assert d['live'] is False and d.get('state')=='stopped', {k:d.get(k) for k in ('live','state','pid')}
PY
python3 -c 'import json,sys;assert json.load(open(sys.argv[1]))["state"]=="cancelled"' "$P8/deliveries/d8.json" || fail "case 8 delivery not cancelled"
[ -z "$(watch_lines eight s8)" ] || fail "case 8 forge-watch still reports: $(watch_lines eight s8)"
# Next start is informational (plan 3.7): the real host reports this root legacy → not_applicable.
python3 -c 'import json,sys;v=json.load(open(sys.argv[1]));assert v["next_start"]["state"]=="not_applicable",v["next_start"]' "$T/8" || fail "case 8 next_start: $(cat "$T/8")"
stub_tools

# 9: verb killed after step 1 (no later component recorded): Finish runs every missing step and
#    never the kill; a second Finish changes nothing; Finish against a live identity or the wrong
#    --root is refused.
R9="$(root 9)"; read -r I9 C9 < <(session nine "$R9"); end nine "$R9" "$I9" "$C9" >"$T/9"
E9="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["end_id"])' "$T/9")"
python3 - "$FORGE_END_DIR/$E9/END.json" <<'PY'
import json,sys
p=sys.argv[1];d=json.load(open(p))
for k in ('processes','deliveries','broker','infra_lock','pending_work','attention','session_files','verify'):d['components'].pop(k)
d['result']=None;d['finished_at']=None;json.dump(d,open(p,'w'))
PY
: >"$CALLS"; "${END[@]}" --finish "$E9" --root "$R9" --json >"$T/9f" || fail "case 9 rc=$?"
! grep -q if-shell "$CALLS"; grep -q end-deliveries "$CALLS"; grep -q 'supersede-dead' "$CALLS"
python3 - "$T/9f" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); assert d['result']=='ended' and set(d['components'])>={'processes','deliveries','broker','infra_lock','pending_work','attention','session_files','verify'}
PY
cp "$FORGE_END_DIR/$E9/END.json" "$T/9.before"; : >"$CALLS"; "${END[@]}" --finish "$E9" --root "$R9" --json >/dev/null
cmp "$T/9.before" "$FORGE_END_DIR/$E9/END.json"; ! grep -q 'supersede-dead\|end-deliveries' "$CALLS"
set +e; "${END[@]}" --finish "$E9" --root "$T" >/dev/null 2>&1; rc=$?; set -e; [ "$rc" = 3 ]
python3 - "$FORGE_END_DIR/$E9/END.json" <<'PY'
import json,sys
p=sys.argv[1];d=json.load(open(p));d['components']['verify']['state']='failed';d['finished_at']=None;json.dump(d,open(p,'w'))
PY
read -r NI9 NC9 < <(session nine "$R9")
python3 - "$FORGE_END_DIR/$E9/END.json" "$NI9" "$NC9" <<'PY'
import json,sys
p=sys.argv[1];d=json.load(open(p));d['identity']['session_id']=sys.argv[2];d['identity']['created']=sys.argv[3];json.dump(d,open(p,'w'))
PY
set +e; "${END[@]}" --finish "$E9" --root "$R9" --json >/dev/null 2>"$T/9live"; rc=$?; set -e
[ "$rc" = 3 ] && grep -q identity_live "$T/9live"; "$T/bin/tmux" has-session -t "$NI9"; "$T/bin/tmux" kill-session -t "$NI9"

# 10: two .dev fixtures, real tools. Ignored .dev: worktree list, branch sha, stash list and
#     `git status --porcelain` are byte-identical. Tracked .dev (committed, clean tree): the same
#     except that every changed path is one the dry-run listed, the journal lists exactly the
#     changed paths, and no path outside .dev/ appears.
real_tools
for mode in ignored tracked; do
  R10="$(root "10$mode")"; project "$R10"; read -r I10 C10 < <(session "ten$mode" "$R10"); pipeline_state "$R10" "ten$mode" "$C10" s10
  echo stashed >>"$R10/f"; git -C "$R10" stash -q; echo dirty >>"$R10/f"; echo untracked >"$R10/u"
  if [ "$mode" = ignored ]; then printf '.dev/\n.claude/\nu\n' >"$R10/.gitignore"; git -C "$R10" add .gitignore; git -C "$R10" commit -qm ignore
  else printf '.claude/\nu\n' >"$R10/.gitignore"; git -C "$R10" add .gitignore .dev; git -C "$R10" commit -qm track; fi
  st(){ git -C "$R10" status --porcelain --untracked-files=all; }
  wt="$(git -C "$R10" worktree list --porcelain)"; h="$(git -C "$R10" rev-parse HEAD)"; b="$(git -C "$R10" branch --show-current)"; sl="$(git -C "$R10" stash list)"; s0="$(st)"
  end "ten$mode" "$R10" "$I10" "$C10" --dry-run >"$T/10$mode.dry"
  end "ten$mode" "$R10" "$I10" "$C10" >"$T/10$mode" || fail "case 10 $mode rc=$?"
  [ "$wt" = "$(git -C "$R10" worktree list --porcelain)" ] && [ "$h" = "$(git -C "$R10" rev-parse HEAD)" ] && [ "$b" = "$(git -C "$R10" branch --show-current)" ] && [ "$sl" = "$(git -C "$R10" stash list)" ] || fail "case 10 $mode worktree/branch/stash changed"
  [ "$(cat "$R10/f")" = "$(printf 'x\ndirty')" ] && [ "$(cat "$R10/u")" = untracked ] || fail "case 10 $mode working files changed"
  if [ "$mode" = ignored ]; then [ "$s0" = "$(st)" ] || fail "case 10 ignored porcelain changed"
  else python3 - "$T/10$mode.dry" "$T/10$mode" "$ROOT/lib" <(printf '%s\n' "$s0") <(st) <<'PY'
import json,sys
sys.path.insert(0,sys.argv[3]); import forge_end
dry=json.load(open(sys.argv[1])); j=json.load(open(sys.argv[2]))
before={l[3:] for l in open(sys.argv[4]).read().splitlines() if l}; after={l[3:] for l in open(sys.argv[5]).read().splitlines() if l}
changed=sorted(before^after); planned=dry['tracking']['planned_paths']
assert dry['tracking']['mode']=='tracked' and dry['facts']['dev_tracked']['state']=='yes', dry['tracking']
assert changed and all(p.startswith('.dev/') for p in changed), changed
assert all(forge_end.covered(p,planned) for p in changed), (changed,planned)
assert j['tracking']['changed_paths']==sorted(p for p in changed), (j['tracking']['changed_paths'],changed)
PY
  fi
done
stub_tools

# 11: --dry-run writes nothing; each unreadable fact source reads unknown, never no.
R11="$(root 11)"; read -r I11 C11 < <(session eleven "$R11"); printf 'active_pipeline: x\n' >"$R11/.dev/forge-context.eleven.yml"
snapshot(){ { find "$R11" -exec stat -f '%N %z %m' {} + 2>/dev/null || true; } | sort; }
chmod 000 "$R11/.dev/attention" "$R11/.dev/forge-context.eleven.yml"; before="$(snapshot)"
end eleven "$R11" "$I11" "$C11" --dry-run >"$T/11"; after="$(snapshot)"; chmod 700 "$R11/.dev/attention"; chmod 600 "$R11/.dev/forge-context.eleven.yml"
# Includes .git/index: the facts' `git status` must not refresh the index stat cache (it runs with
# --no-optional-locks; without it a racy index made this comparison fail intermittently).
[ "$before" = "$after" ] || fail "case 11 --dry-run wrote: $(diff <(echo "$before") <(echo "$after") | head -5)"
DRY_ROWS='UNPARSEABLE path=/x/.dev/proposals/y/forge-log.yml\n' end eleven "$R11" "$I11" "$C11" --dry-run >"$T/11b"
python3 - "$T/11" "$T/11b" <<'PY'
import json,sys
a=json.load(open(sys.argv[1]))['facts']; b=json.load(open(sys.argv[2]))['facts']
assert a['open_questions']['state']=='unknown' and a['pipeline_running']['state']=='unknown', a
assert b['worker_mid_stage']['state']=='unknown' and b['parked_or_blocked']['state']=='unknown', b   # B1: UNPARSEABLE is unknown
PY
DRY_ROWS='LEFT owner-unknown slug=y stage=coding worker=codex-a\n' end eleven "$R11" "$I11" "$C11" --dry-run | grep -q '"worker_mid_stage": {"detail": "LEFT owner-unknown slug=y stage=coding worker=codex-a", "state": "unknown"}'
"$T/bin/tmux" kill-session -t "$I11"

# 12: a descendant in another process group is stopped; an outsider with the same name and cwd is not.
R12="$(root 12)"; read -r I12 C12 < <(session twelve "$R12")
"$T/bin/tmux" send-keys -t "$I12:0.0" "python3 -c 'import os,time;(os.getpgid(0)!=os.getpgid(os.getppid())) or os.setpgid(0,0);open(\"$T/member\",\"w\").write(str(os.getpid()));time.sleep(600)' &" Enter
(cd "$R12" && exec -a python3 python3 -c 'import time;time.sleep(600)') & outsider=$!
n=0; while [ ! -s "$T/member" ]; do n=$((n+1)); [ "$n" -lt 200 ] || fail "case 12 member did not start"; sleep .05; done
end twelve "$R12" "$I12" "$C12" >"$T/12"; ! kill -0 "$(cat "$T/member")" 2>/dev/null; kill -0 "$outsider"; kill "$outsider"

# 13: resume after End (risk 13): a new same-name session in the same worktree dispatches the
#     same slug and stage with the REAL bridge. It passes the terminal-state and open-pending
#     guards and stops only at the worker-health gate (no worker CLI runs in a hermetic test).
real_tools; read -r I13 C13 < <(session eight "$R8")
in_pane eight c13 "cd '$R8' && printf 'Fixture {{slug}} {{stage}} {{worker}}\n' >'$T/coding.txt' && FORGE_PROMPTS_DIR='$T' FORGE_INFRA_LOCK_DIR='$T/infra' FORGE_WATCH_TRIGGER=0 '$FB/forge-bridge' infra-lock acquire --slug s8 --stage coding && FORGE_PROMPTS_DIR='$T' FORGE_INFRA_LOCK_DIR='$T/infra' FORGE_WATCH_TRIGGER=0 FORGE_BROKER_BIN=/usr/bin/false '$FB/forge-bridge' dispatch --slug s8 --stage coding --worker claude-sonnet"
grep -q 'claude-sonnet not idle' "$T/c13.out" || fail "case 13 dispatch was refused before the worker gate: $(cat "$T/c13.out")"
! grep -qi 'open pending\|terminal state' "$T/c13.out"
grep -q 'reason=worker-not-idle' "$R8/.dev/forge-tmp/orchestrator-events.log"
"$T/bin/tmux" kill-session -t "$I13"; rm -f "$T/infra/infra.holder"; stub_tools

# 14: the inside_target refusal carries the reason code the backend maps and no terminal instruction.
grep -q '"reason": "inside_target"' "$T/c4.out"; ! grep -Eqi 'terminal|run `|tmux kill' "$T/c4.out"

# 15: more than 50 journals with the unfinished ones oldest: a clean End prunes none of them and the
#     backend's bounded reader lists every unfinished one first and reports the remainder.
export FORGE_END_DIR="$T/state15"; mkdir -p "$FORGE_END_DIR"
python3 - "$FORGE_END_DIR" <<'PY'
import json,os,sys
base=sys.argv[1]
for n in range(55):
    os.makedirs(f"{base}/u{n:02d}",exist_ok=True)
    json.dump({"schema":"forge-end/1","end_id":f"u{n:02d}","identity":{"name":"u","session_id":"$1","created":"1","root":"/tmp/u"},"started_at":f"2020-01-01T00:00:{n:02d}Z","finished_at":None,"result":"partial","components":{"tmux":{"state":"done"},"verify":{"state":"pending"}}},open(f"{base}/u{n:02d}/END.json","w"))
PY
R15="$(root 15)"; read -r I15 C15 < <(session fifteen "$R15"); end fifteen "$R15" "$I15" "$C15" >/dev/null
[ "$(find "$FORGE_END_DIR" -path '*/u*/END.json' | wc -l | tr -d ' ')" = 55 ] || fail "case 15 an unfinished journal was pruned"
python3 -I - "$ROOT/web/backend/src" "$FORGE_END_DIR" <<'PY'
import sys
sys.path.insert(0,sys.argv[1]); from forge_web import readers
rows,hidden,incomplete=readers.end_journals(sys.argv[2])
assert len(rows)==50 and all(not r.get('finished_at') for r in rows) and hidden==5 and not incomplete, (len(rows),hidden,incomplete)
assert [r['end_id'] for r in rows[:3]]==['u54','u53','u52'], [r['end_id'] for r in rows[:3]]
PY

# `forge --help` shows the end usage and keeps the full usage block (A1).
"$FB/forge" --help >"$T/help"; grep -q 'forge end --finish END_ID' "$T/help" && grep -q 'forge orchestrator-recover' "$T/help" || fail "forge --help lost lines"

# 16: V-6. A path already dirty BEFORE End starts, whose content a real supersede-dead patches
#     in place, must still show up in changed_paths even though it was never newly dirtied: a
#     name-only before/after diff cannot see a path that stayed a member of both sets.
real_tools
R16="$(root 16)"; project "$R16"; read -r I16 C16 < <(session sixteen "$R16"); pipeline_state "$R16" sixteen "$C16" s16
printf '.claude/\nu\n' >"$R16/.gitignore"; git -C "$R16" add .gitignore .dev; git -C "$R16" commit -qm track
printf '# pre-dirty\n' >>"$R16/.dev/forge-log.yml"
st16(){ git -C "$R16" status --porcelain --untracked-files=all -- .dev; }
before16="$(st16)"
end sixteen "$R16" "$I16" "$C16" >"$T/16" || fail "case 16 rc=$?"
after16="$(st16)"
printf '%s\n' "$before16" | grep -q '\.dev/forge-log\.yml$' || fail "case 16 setup: forge-log.yml was not dirty before End"
printf '%s\n' "$after16" | grep -q '\.dev/forge-log\.yml$' || fail "case 16 setup: forge-log.yml was not dirty after End"
python3 - "$T/16" <<'PY'
import json,sys
j=json.load(open(sys.argv[1]))
assert '.dev/forge-log.yml' in (j['tracking']['changed_paths'] or []), (j['tracking']['changed_paths'],)
PY
stub_tools

echo 'forge-end cases 1-16: PASS'
