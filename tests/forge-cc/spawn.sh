#!/bin/bash
# Harness for bin/forge spawn/registry (Phase C) — hermetic sibling of run.sh
# (run.sh stays pristine; this file carries the registry + spawn assertions).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
FORGE="$ROOT/bin/forge"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/fcs.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
PASS=0; FAIL=0
# Isolate HOME (watch-roots + hook merge) AND the registry file. PyYAML lives in
# the REAL user-site (Python derives it from HOME), so pin it via PYTHONPATH or
# every registry call would see ModuleNotFoundError under the fake HOME.
FHOME="$WORK/home"; mkdir -p "$FHOME"
USERSITE="$(python3 -c 'import site; print(site.getusersitepackages())')"
REG="$WORK/registry.yml"
reg(){ HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$REG" "$FORGE" register "$@"; }
spawn(){ HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$REG" FORGE_SPAWN_READY_TIMEOUT_S="${FORGE_SPAWN_READY_TIMEOUT_S:-0}" "$FORGE" spawn "$@"; }
ok(){ PASS=$((PASS+1)); printf '  ok: %s\n' "$1"; }
bad(){ FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$1"; }
new_repo(){ R="$WORK/$1"; mkdir -p "$R/.dev"; git -C "$R" init -q 2>/dev/null; echo '.dev/' > "$R/.gitignore"; R="$(cd "$R" && pwd -P)"; }
rid_of(){ ( cd "$(git -C "$1" rev-parse --path-format=absolute --git-common-dir)" && pwd -P ); }

echo "── registry: entry shape (T1) ──"
new_repo r1
reg "$R" --alias apiserver >/dev/null 2>&1 || bad "register r1 failed"
python3 - "$REG" "$(rid_of "$R")" "$R" <<'PY' && ok "T1 entry: schema/alias/repo_id/reserved-null fields" || bad "T1 entry shape wrong"
import sys, yaml
reg = yaml.safe_load(open(sys.argv[1])); rid = sys.argv[2]; path = sys.argv[3]
assert reg["schema"] == "cc-registry/1"
e = reg["repos"][rid]
assert e["alias"] == "apiserver" and e["repo_id"] == rid and e["path"] == path
assert e["path_exists"] is True
assert e["color_slot"] is None and e["port_range"] is None   # reserved — declaration, not allocation
assert e["registered_at"]
PY

echo "── registry: duplicate alias refused (T2) ──"
new_repo r2
out=$(reg "$R" --alias apiserver 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q "already registered"; } \
  && ok "T2 dup alias for a different repo refused loud" || bad "T2 dup alias accepted (rc=$rc): $out"

echo "── registry: corrupt file refused, bytes untouched (T3) ──"
new_repo r3
cp "$REG" "$WORK/reg.bak"
printf '{unclosed' > "$REG"   # genuinely unparseable ('':: x ['' would parse as a dict)
before=$(md5 -q "$REG" 2>/dev/null || md5sum "$REG" | cut -d' ' -f1)
out=$(reg "$R" 2>&1); rc=$?
after=$(md5 -q "$REG" 2>/dev/null || md5sum "$REG" | cut -d' ' -f1)
{ [ "$rc" -ne 0 ] && echo "$out" | grep -qi "corrupt" && [ "$before" = "$after" ]; } \
  && ok "T3 corrupt registry: loud refuse, file untouched" || bad "T3 corrupt handling wrong (rc=$rc): $out"

echo "── registry: foreign YAML dict never adopted (T3b) ──"
printf 'forge:\n  workers: 2\nname: some-project\n' > "$REG"   # valid YAML dict, not a registry
before=$(md5 -q "$REG" 2>/dev/null || md5sum "$REG" | cut -d' ' -f1)
out=$(reg "$R" 2>&1); rc=$?
after=$(md5 -q "$REG" 2>/dev/null || md5sum "$REG" | cut -d' ' -f1)
{ [ "$rc" -ne 0 ] && echo "$out" | grep -qi "unexpected shape" && [ "$before" = "$after" ]; } \
  && ok "T3b foreign dict (no cc-registry/1 schema): loud refuse, file untouched" \
  || bad "T3b foreign dict adopted (rc=$rc): $out"

echo "── registry: non-dict repos entry refused (T3c) ──"
printf 'schema: cc-registry/1\nrepos:\n  /some/repo/.git: "not a map"\n' > "$REG"
before=$(md5 -q "$REG" 2>/dev/null || md5sum "$REG" | cut -d' ' -f1)
out=$(reg "$R" 2>&1); rc=$?
after=$(md5 -q "$REG" 2>/dev/null || md5sum "$REG" | cut -d' ' -f1)
{ [ "$rc" -ne 0 ] && echo "$out" | grep -qi "unexpected shape" && [ "$before" = "$after" ]; } \
  && ok "T3c non-dict repos entry: loud refuse, file untouched" \
  || bad "T3c non-dict entry silently rewritten (rc=$rc): $out"
cp "$WORK/reg.bak" "$REG"

echo "── registry: concurrent writes flock-serialized (T4) ──"
rm -f "$REG"
for i in 1 2 3 4 5 6 7 8; do new_repo "c$i"; done
for i in 1 2 3 4 5 6 7 8; do reg "$WORK/c$i" >/dev/null 2>&1 & done
wait
python3 - "$REG" <<'PY' && ok "T4 flock: valid YAML, 8 distinct repos survived concurrency" || bad "T4 flock lost writes"
import sys, yaml
reg = yaml.safe_load(open(sys.argv[1]))
entries = list(reg["repos"].values())
assert len({e["repo_id"] for e in entries}) == 8, len(entries)
PY
ls "$REG".tmp.* >/dev/null 2>&1 && bad "T4 tmp residue left" || ok "T4 no tmp residue"

echo "── registry: seed from watch-roots (T5) ──"
rm -f "$REG"
new_repo s1; S1="$R"; new_repo s2; S2="$R"
NOTGIT="$WORK/notgit"; mkdir -p "$NOTGIT"
mkdir -p "$FHOME/.config/forge"
printf '%s\n%s\n%s\n' "$S1" "$S2" "$NOTGIT" > "$FHOME/.config/forge/watch-roots"
out=$(reg --seed 2>&1); rc=$?
python3 - "$REG" <<'PY' && ok "T5 seed: 2 git roots imported" || bad "T5 seed entries wrong"
import sys, yaml
reg = yaml.safe_load(open(sys.argv[1]))
assert len(reg["repos"]) == 2
PY
echo "$out" | grep -q "skip (not a git repo)" && ok "T5 non-git line skipped with warning" || bad "T5 non-git skip warning missing: $out"
test ! -e "$S1/.claude/settings.json" && ok "T5 seed bypasses hook merge (no settings.json)" || bad "T5 seed installed hooks"

# ── spawn decision logic (T6-T14): fake tmux via FORGE_TMUX_BIN ────────────
# Recording fake: logs argv; behavior tuned via FAKE_NEW_RC (new-session exit)
# and FAKE_PANES (list-panes line count). list-sessions always fails (the
# at-root listing goes through FORGE_TMUX_LIST when a session should be seen).
FAKE="$WORK/faketmux"; cat > "$FAKE" <<'SH'
#!/bin/bash
echo "$@" >> "${TMUX_LOG:?}"
case "$1" in
  list-sessions) exit 1 ;;
  new-session)   exit "${FAKE_NEW_RC:-0}" ;;
  list-panes)    n="${FAKE_PANES:-5}"; i=0; while [ "$i" -lt "$n" ]; do echo "$i"; i=$((i+1)); done ;;
  show-environment) shift; while [ "${1:-}" != "-t" ] && [ $# -gt 0 ]; do shift; done; echo "TMUX_SESSION=${2:-}" ;;
  *) exit 0 ;;
esac
SH
chmod +x "$FAKE"
TL(){ TMUX_LOG="$WORK/tmux.$1.log"; : > "$TMUX_LOG"; }

echo "── spawn: sanitize + default name + dry-run billing=OK (T6) ──"
new_repo "my app"
TL t6
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$R" --dry-run 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q 'new-session -d -s forge-my-app-my-app' && echo "$out" | grep -q 'billing=OK'; } \
  && ok "T6 sanitized default name + billing=OK in dry-run" || bad "T6 wrong (rc=$rc): $out"
echo "$out" | grep -q 'forge-my app' && bad "T6 unsanitized space leaked" || ok "T6 no raw space in the tmux target"

echo "── spawn: name collision at a different root (T7) ──"
new_repo colroot; CR="$R"; new_repo otherroot; OR="$R"
printf 'colname\t%s\n' "$OR" > "$WORK/t7.tsv"
TL t7
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" FAKE_NEW_RC=1 FORGE_TMUX_LIST="$WORK/t7.tsv" spawn colname --root "$CR" --no-populate 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'COLLISION'; } \
  && ok "T7 same-name/other-root refused loud" || bad "T7 collision not refused (rc=$rc): $out"

echo "── spawn: ensure no-op + stale-event clear (T8) ──"
new_repo ensroot
printf 'sess-at-root\t%s\n' "$R" > "$WORK/t8.tsv"
mkdir -p "$R/.dev/attention"
echo '{}' > "$R/.dev/attention/spawn-sess-at-root-needs-repair.json"
TL t8
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" FAKE_PANES=5 FORGE_TMUX_LIST="$WORK/t8.tsv" spawn --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q 'no-op'; } && ok "T8 healthy session at root → ensure no-op" || bad "T8 ensure failed (rc=$rc): $out"
test ! -f "$R/.dev/attention/spawn-sess-at-root-needs-repair.json" \
  && ok "T8 stale needs-repair cleared on ATTACH" || bad "T8 stale event kept"
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" FAKE_PANES=5 FORGE_TMUX_LIST="$WORK/t8.tsv" spawn --root "$R" --dry-run 2>&1)
echo "$out" | grep -q 'PLAN ATTACH session=sess-at-root' && ok "T8 dry-run reports PLAN ATTACH" || bad "T8 dry-run plan wrong: $out"

echo "── spawn: unhealthy session → needs-repair, never killed (T9) ──"
new_repo reproot
printf 'sick-sess\t%s\n' "$R" > "$WORK/t9.tsv"
TL t9
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" FAKE_PANES=1 FORGE_TMUX_LIST="$WORK/t9.tsv" spawn --root "$R" 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'needs-repair'; } && ok "T9 unhealthy → refused with needs-repair" || bad "T9 (rc=$rc): $out"
grep -q 'kill-session' "$TMUX_LOG" && bad "T9 kill-session was invoked" || ok "T9 kill-session never invoked"
python3 -c 'import json,sys;e=json.load(open(sys.argv[1]));assert e["schema"]=="cc-spawn/1" and e["event"]=="spawn-state" and e["state"]=="needs-repair" and e["session"]=="sick-sess"' \
  "$R/.dev/attention/spawn-sick-sess-needs-repair.json" 2>/dev/null \
  && ok "T9 needs-repair event written (cc-spawn/1)" || bad "T9 event missing/wrong"
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" FAKE_PANES=1 FORGE_TMUX_LIST="$WORK/t9.tsv" spawn --root "$R" --dry-run 2>&1); rc=$?
{ [ "$rc" -eq 3 ] && echo "$out" | grep -q 'PLAN NEEDS-REPAIR'; } && ok "T9 dry-run PLAN NEEDS-REPAIR rc=3" || bad "T9 dry-run (rc=$rc): $out"

echo "── spawn: a path-less tmux session is never the session at the root (new-project-hook-registration DC2) ──"
# Run from cd "$R": the Command Center runs forge spawn with cwd = the new worktree, and an
# empty session_path resolved with `cd ''` would print that cwd.
new_repo emptyroot
printf 'ghost\t\n' > "$WORK/tempty1.tsv"
TL tempty1
out=$(cd "$R" && TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" FAKE_NEW_RC=1 FAKE_PANES=5 FORGE_TMUX_LIST="$WORK/tempty1.tsv" spawn ghost --root "$R" --no-populate 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && ! echo "$out" | grep -q 'ENSURE @' && echo "$out" | grep -q 'COLLISION'; } \
  && ok "T-EMPTYPATH-SAME-NAME: empty-path row prints no ENSURE; COLLISION refusal" \
  || bad "T-EMPTYPATH-SAME-NAME (rc=$rc): $out"
printf 'leak\t\n' > "$WORK/tempty2.tsv"
TL tempty2
out=$(cd "$R" && TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" FAKE_NEW_RC=1 FAKE_PANES=5 FORGE_TMUX_LIST="$WORK/tempty2.tsv" spawn fresh --root "$R" --no-populate 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && ! echo "$out" | grep -q 'ENSURE @'; } \
  && ok "T-EMPTYPATH-OTHER-NAME: a leaked path-less session is never taken for the root" \
  || bad "T-EMPTYPATH-OTHER-NAME (rc=$rc): $out"
printf 'eqsess\t%s\n' "$R" > "$WORK/tempty3.tsv"
TL tempty3
out=$(cd "$R" && TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" FAKE_PANES=5 FORGE_TMUX_LIST="$WORK/tempty3.tsv" spawn --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q 'ENSURE @eqsess'; } \
  && ok "T-EQUALPATH-STILL-ENSURES: a session whose path equals the root is still ENSURE" \
  || bad "T-EQUALPATH-STILL-ENSURES (rc=$rc): $out"

echo "── spawn: billing gates; dry-run reports the verdict (T10) ──"
new_repo billroot
TL t10
out=$(ANTHROPIC_API_KEY=sk-x TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$R" 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'billing preflight'; } && ok "T10 real spawn refused with API key" || bad "T10 (rc=$rc): $out"
test ! -e "$R/.claude/settings.json" && ok "T10 refused before register (no mutation)" || bad "T10 mutated before billing gate"
out=$(ANTHROPIC_API_KEY=sk-x TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$R" --dry-run 2>&1); rc=$?
{ [ "$rc" -eq 2 ] && echo "$out" | grep -q 'billing=FAIL' && echo "$out" | grep -q 'DRY-RUN new-session'; } \
  && ok "T10 dry-run still prints the plan with billing=FAIL, rc=2" || bad "T10 dry verdict (rc=$rc): $out"

echo "── spawn: on_spawn parse — valid and malformed (T11) ──"
new_repo osroot
mkdir -p "$R/.claude"
printf 'forge:\n  control_center:\n    on_spawn: ["echo", "POPULATED"]\n' > "$R/.claude/forge-project.yml"
TL t11
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$R" --dry-run 2>&1)
echo "$out" | grep -q 'DRY-RUN on_spawn: echo POPULATED  *forge-' && ok "T11 declared on_spawn parsed + name appended" || bad "T11 parse: $out"
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q 'SPAWNED'; } \
  && ok "T11 real path runs declared on_spawn (portable argv read)" || bad "T11 real on_spawn (rc=$rc): $out"
printf 'forge:\n  control_center:\n    on_spawn: "not-a-list"\n' > "$R/.claude/forge-project.yml"
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$R" 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'must be a non-empty list'; } && ok "T11 malformed on_spawn dies loud" || bad "T11 malformed (rc=$rc): $out"

echo "── spawn: gitignore gate + --force (T12) ──"
# C5: empty .gitignore self-heals now; only an unprovable exclusion refuses.
UG="$WORK/ungit"; mkdir -p "$UG/.dev"; git -C "$UG" init -q
printf '!/.dev/\n!/.dev/**\n' > "$UG/.gitignore"; UG="$(cd "$UG" && pwd -P)"
TL t12
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$UG" --no-populate 2>&1); rc=$?
[ "$rc" -ne 0 ] && ok "T12 unprovable .dev exclusion refused" || bad "T12 accepted a negated root"
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$UG" --no-populate --force 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q 'SPAWNED'; } && ok "T12 --force proceeds to SPAWNED" || bad "T12 --force (rc=$rc): $out"

echo "── spawn: stale .forge-session does not block CREATE (T13) ──"
new_repo staleroot
echo "dead-session-name" > "$R/.dev/.forge-session"
TL t13
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$R" --dry-run 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q 'DRY-RUN new-session'; } \
  && ok "T13 stale .forge-session ignored (identity is session_path)" || bad "T13 (rc=$rc): $out"

echo "── spawn: dry-run mutates nothing (T14) ──"
new_repo dryroot
TL t14
rm -f "$REG"; : > "$FHOME/.config/forge/watch-roots"
out=$(TMUX_LOG="$TMUX_LOG" FORGE_TMUX_BIN="$FAKE" spawn --root "$R" --dry-run 2>&1)
{ test ! -e "$R/.claude/settings.json" && test ! -s "$FHOME/.config/forge/watch-roots" \
  && test ! -e "$REG" && [ -z "$(ls "$R/.dev/attention" 2>/dev/null)" ]; } \
  && ok "T14 dry-run wrote nothing (hooks/watch-roots/registry/events)" || bad "T14 dry-run mutated state"

echo "── register: brand-new root without an existing .dev dir (T15) ──"
NR="$WORK/newroot"; mkdir -p "$NR"; git -C "$NR" init -q; echo '.dev/' > "$NR/.gitignore"; NR="$(cd "$NR" && pwd -P)"
out=$(reg "$NR" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && [ -d "$NR/.dev" ]; } \
  && ok "T15 gate creates .dev so the trailing-slash pattern can match" || bad "T15 fresh root refused (rc=$rc): $out"

# ── panes-ready / spawn readiness (headless-start-update-prompts Phase 2) ──────
# RFAKE: a richer fake tmux. list-panes with pane_pid fields prints five panes whose
# pane_current_command is FAKE_CMD_<i> (default the CLI; "gone" drops the pane); capture-pane
# prints FAKE_SCREEN_<i>. RBR: a fake bridge whose pane-state prints FAKE_STATE_<i> (default
# idle) and logs every call. FORGE_PANES_PS_FIXTURE stands in for ps.
RFAKE="$WORK/faketmux-ready"; cat > "$RFAKE" <<'SH'
#!/bin/bash
if [ "${1:-}" = -u ]; then shift          # tab-format readers pass -u (tests/forge-orchestrator/test_tmux_locale.py)
else case "$*" in *list-panes*$'\t'*) echo "NO-U $*" >> "${TMUX_LOG:?}" ;; esac; fi
echo "$@" >> "${TMUX_LOG:?}"
case "$1" in
  list-sessions) exit 1 ;;
  new-session)   exit 0 ;;
  show-environment)
    case "$*" in
      *FORGE_INITIATIVE*) [ -n "${FAKE_INITIATIVE:-}" ] || exit 1; echo "FORGE_INITIATIVE=$FAKE_INITIATIVE" ;;
      *FORGE_WORKERS*)
        if [ "${FAKE_ROSTER+x}" = x ]; then echo "FORGE_WORKERS=$FAKE_ROSTER"
        else echo 'unknown variable: FORGE_WORKERS' >&2; exit 1; fi ;;
      *) shift; while [ "${1:-}" != "-t" ] && [ $# -gt 0 ]; do shift; done; echo "TMUX_SESSION=${2:-}" ;;
    esac ;;
  display-message)
    case "$*" in
      *@forge-provider*) [ "${FAKE_PROVIDER_FAIL:-0}" = 1 ] && exit 1; echo "${FAKE_PROVIDER_0:-}" ;;
      *pane_id*) a="$*"; t="${a##*-t }"; t="${t%% *}"; echo "%fake-${t##*.}" ;;
      *) exit 0 ;;
    esac ;;
  list-panes)
    tgt=""; prev=""
    for a in "$@"; do [ "$prev" = -t ] && tgt="$a"; prev="$a"; done
    case "$*" in
      *pane_pid*)
        if [ -n "${FAKE_SECOND_WINDOW:-}" ] && [ "$tgt" != "${FAKE_SECOND_WINDOW}" ]; then
          # Simulates real tmux: an unqualified -t target (no window) returns the
          # session's currently-ACTIVE window, not window 0's five forge panes —
          # here, a lone unrelated pane from an operator's second tmux window.
          printf '0\t9999\tbash\t\t\n'
        else
          for i in 0 1 2 3 4; do
            eval "c=\${FAKE_CMD_$i:-}"; [ "$c" = gone ] && continue
            case "$i" in 0) w=claude; d=claude ;; 1) w=claude-opus; d=claude ;; 2) w=claude-sonnet; d=claude ;;
                         3) w=codex-a; d=codex ;; 4) w=codex-b; d=codex ;; esac
            p=""; [ "$i" = 0 ] && p="${FAKE_PROVIDER_0:-}"
            a=""; [ "$i" -lt 3 ] || a="${FAKE_ABSENT:-}"
            eval "h=\${FAKE_HEIGHT_$i:-}"
            printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$i" "$((7000+i))" "${c:-$d}" "$w" "$p" "$a" "$h"
          done
        fi ;;
      *) for i in 0 1 2 3 4; do echo "$i"; done ;;
    esac ;;
  capture-pane) t="${*##*-t }"; i="${t##*.}"; i="${i%% *}"; eval "s=\${FAKE_SCREEN_$i:-}"
                printf '%b\n' "${s:-booting\\nlast line of pane $i}" ;;
  *) exit 0 ;;
esac
SH
chmod +x "$RFAKE"
RBR="$WORK/fake-bridge-ready"; cat > "$RBR" <<'SH'
#!/bin/bash
echo "$*" >> "${BRIDGE_LOG:?}"
[ "$1" = pane-state ] || exit 0
p=""; while [ $# -gt 0 ]; do case "$1" in --pane) p="$2"; shift 2 ;; *) shift ;; esac; done
eval "s=\${FAKE_STATE_$p:-idle}"; echo "$s"
SH
chmod +x "$RBR"
PSFX="$WORK/ps-none.txt"; : > "$PSFX"
rdy_repo(){ new_repo "$1"; mkdir -p "$R/.claude"; printf 'forge:\n  control_center:\n    on_spawn: ["true"]\n' > "$R/.claude/forge-project.yml"; }
# Logs are set in the CALLER's shell (rlogs), never inside rspawn: rspawn runs inside $(...).
rlogs(){ TL "$1"; BRIDGE_LOG="$WORK/bridge.$1.log"; : > "$BRIDGE_LOG"; }
rspawn(){
  TMUX_LOG="$TMUX_LOG" BRIDGE_LOG="$BRIDGE_LOG" FORGE_TMUX_BIN="$RFAKE" FORGE_BRIDGE_BIN="$RBR" \
    FORGE_PANES_PS_FIXTURE="${PSFX_USE:-$PSFX}" FORGE_PANES_READY_INTERVAL_S=0.1 \
    FORGE_SPAWN_READY_TIMEOUT_S="${READY_T:-1}" spawn "$@"; }
rec_of(){ printf '%s' "$1/.dev/attention/spawn-$2-panes-not-ready.json"; }

echo "── spawn readiness: all idle → SPAWNED, no marker, no record, one poll (T-READY-1) ──"
rdy_repo rdy1
rlogs r1
out=$(rspawn rdyall --root "$R" 2>"$WORK/r1.err"); rc=$?; err=$(cat "$WORK/r1.err")
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q '^SPAWNED @rdyall ' && ! echo "$err" | grep -q PANES-NOT-READY \
  && [ ! -e "$(rec_of "$R" rdyall)" ] && [ "$(grep -c '^pane-state ' "$BRIDGE_LOG")" = 5 ]; } \
  && ok "T-READY-1 all idle: SPAWNED, no marker, no record; populate route probed exactly once (5 pane reads)" \
  || bad "T-READY-1 rc=$rc out=$out err=$err reads=$(grep -c '^pane-state ' "$BRIDGE_LOG")"

echo "── spawn readiness: pane 3 unrecognised → marker + record with excerpt and relaunch (T-READY-2) ──"
rdy_repo rdy2
rlogs r2
out=$(FAKE_STATE_3=unknown FAKE_SCREEN_3='Update available! 0.176.0\ntoken=sk-abcdefgh12345678 here\n1. Update now\n2. Skip' \
      rspawn rdyunrec --root "$R" 2>"$WORK/r2.err"); rc=$?; err=$(cat "$WORK/r2.err")
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q '^SPAWNED @rdyunrec ' \
  && echo "$err" | grep -qx 'PANES-NOT-READY @rdyunrec 3:codex-a:unrecognised' \
  && echo "$err" | grep -q 'pane 3 codex-a (unrecognised): 2. Skip'; } \
  && ok "T-READY-2 marker on stderr names pane/worker/state and the last visible line; SPAWNED kept, rc 0" \
  || bad "T-READY-2 rc=$rc out=$out err=$err"
python3 - "$(rec_of "$R" rdyunrec)" <<'PY' && ok "T-READY-2 record: cc-spawn/1 panes[] with redacted excerpt and the relaunch command" || bad "T-READY-2 record wrong"
import json, sys
r = json.load(open(sys.argv[1]))
assert (r["schema"], r["event"], r["state"], r["session"], r["route"]) == ("cc-spawn/1", "spawn-state", "panes-not-ready", "rdyunrec", "legacy"), r
assert [p["idx"] for p in r["panes"]] == [3], r["panes"]
p = r["panes"][0]
assert (p["worker"], p["state"]) == ("codex-a", "unrecognised"), p
assert p["relaunch"] == "forge pane-relaunch --session rdyunrec --pane 3", p
assert "2. Skip" in p["excerpt"] and "sk-abcdefgh" not in p["excerpt"] and "«redacted»" in p["excerpt"], p["excerpt"]
assert len(p["excerpt"].splitlines()) <= 12
PY

echo "── spawn readiness: a pane at a shell is exited; a shell with a live codex-launch child is starting (T-READY-3, M4) ──"
rdy_repo rdy3
printf '7999 7003 /bin/bash %s/bin/forge codex-launch --root /r --session rdystate --pane 3 --effort high\n' "$ROOT" > "$WORK/ps-starting.txt"
rlogs r3
out=$(FAKE_CMD_3=bash FAKE_CMD_4=zsh FAKE_CMD_2=gone PSFX_USE="$WORK/ps-starting.txt" \
      rspawn rdystate --root "$R" 2>"$WORK/r3.err"); rc=$?; err=$(cat "$WORK/r3.err")
{ echo "$err" | grep -qx 'PANES-NOT-READY @rdystate 2:claude-sonnet:dead 3:codex-a:starting 4:codex-b:exited' \
  && ! grep -q -- '--pane 3 ' "$BRIDGE_LOG" && ! grep -q -- '--pane 4 ' "$BRIDGE_LOG"; } \
  && ok "T-READY-3 dead/starting/exited from process facts; shell panes never read through the screen" \
  || bad "T-READY-3 err=$err bridge=$(cat "$BRIDGE_LOG")"

echo "── spawn readiness: FORGE_SPAWN_READY_TIMEOUT_S=0 skips the check (T-READY-4) ──"
rdy_repo rdy4
rlogs r4
out=$(READY_T=0 FAKE_STATE_3=unknown rspawn rdyskip --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && ! echo "$out" | grep -q PANES-NOT-READY && [ ! -s "$BRIDGE_LOG" ] && [ ! -e "$(rec_of "$R" rdyskip)" ]; } \
  && ok "T-READY-4 timeout 0: no probe, no marker, no record" || bad "T-READY-4 rc=$rc out=$out"

echo "── ENSURE: a busy pane writes nothing; all up removes the record; a stuck pane keeps it (T-READY-5) ──"
rdy_repo rdy5
printf 'rdyens\t%s\n' "$R" > "$WORK/rdyens.tsv"
rlogs r5a
out=$(FORGE_TMUX_LIST="$WORK/rdyens.tsv" FAKE_STATE_1=busy rspawn --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q '^ENSURE @rdyens' && [ ! -e "$(rec_of "$R" rdyens)" ]; } \
  && ok "T-READY-5 ENSURE with a busy pane writes no record" || bad "T-READY-5 busy rc=$rc out=$out"
[ ! -s "$BRIDGE_LOG" ] && ok "T-READY-5 ENSURE with no record reads no pane (short-circuit)" || bad "T-READY-5 ENSURE read panes with no record: $(cat "$BRIDGE_LOG")"
mkdir -p "$R/.dev/attention"; echo '{}' > "$(rec_of "$R" rdyens)"
rlogs r5b
FORGE_TMUX_LIST="$WORK/rdyens.tsv" FAKE_STATE_3=unknown rspawn --root "$R" >/dev/null 2>&1
[ -e "$(rec_of "$R" rdyens)" ] && ok "T-READY-5 ENSURE keeps the record while a pane is unrecognised" || bad "T-READY-5 record removed early"
rlogs r5c
FORGE_TMUX_LIST="$WORK/rdyens.tsv" FAKE_STATE_1=busy rspawn --root "$R" >/dev/null 2>&1
[ ! -e "$(rec_of "$R" rdyens)" ] && ok "T-READY-5 ENSURE removes the record once no pane is unrecognised/exited/dead" || bad "T-READY-5 record kept"
grep -q 'send-keys\|respawn-pane\|kill-session' "$TMUX_LOG" && bad "T-READY-5 ENSURE typed into a pane" || ok "T-READY-5 ENSURE never types into or relaunches a pane"

echo "── qualified route: host JSON stays the last stdout line, exit = host's (T-READY-6, review B1) ──"
QTK="$WORK/qtk"; mkdir -p "$QTK/bin" "$QTK/lib"
cp "$ROOT/bin/forge" "$ROOT/bin/forge-cc-hook" "$QTK/bin/"; cp "$ROOT/lib/forge_panes.py" "$QTK/lib/"
cat > "$QTK/bin/forge-orchestrator-host" <<'PY'
import json, os, sys
cmd = sys.argv[1]
if cmd == "route":
    print("qualified"); sys.exit(0)
if cmd == "spawn":
    session = sys.argv[sys.argv.index("--session") + 1]
    if "--dry-run" in sys.argv:
        print(json.dumps({"plan": "create", "session": session})); sys.exit(0)
    print(json.dumps({"admission": "verified", "role": "orchestrator", "session": session}))
    sys.exit(int(os.environ.get("FAKE_HOST_RC", "0")))
sys.exit(64)
PY
qspawn(){
  HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$REG" TMUX_LOG="$TMUX_LOG" BRIDGE_LOG="$BRIDGE_LOG" \
    FORGE_TMUX_BIN="$RFAKE" FORGE_BRIDGE_BIN="$RBR" FORGE_PANES_PS_FIXTURE="$PSFX" FORGE_PANES_READY_INTERVAL_S=0.1 \
    FORGE_SPAWN_READY_TIMEOUT_S=1 "$QTK/bin/forge" spawn "$@"; }
new_repo qroot
rlogs q1
out=$(FAKE_STATE_3=unknown FAKE_PROVIDER_0=codex qspawn qsess --root "$R" 2>"$WORK/q1.err"); rc=$?; err=$(cat "$WORK/q1.err")
last=$(printf '%s\n' "$out" | awk 'NF{l=$0} END{print l}')
{ [ "$rc" -eq 0 ] && printf '%s' "$last" | python3 -c 'import json,sys; assert json.load(sys.stdin)["session"]=="qsess"' \
  && echo "$err" | grep -qx 'PANES-NOT-READY @qsess 3:codex-a:unrecognised' && ! echo "$out" | grep -q PANES-NOT-READY; } \
  && ok "T-READY-6 qualified: marker on stderr only, host JSON last on stdout, rc = host's" \
  || bad "T-READY-6 rc=$rc out=$out err=$err"
python3 - "$(rec_of "$R" qsess)" <<'PY' && ok "T-READY-6 qualified record: route=qualified, relaunch null, remedy names no command that would refuse" || bad "T-READY-6 record wrong"
import json, sys
r = json.load(open(sys.argv[1]))
assert r["route"] == "qualified" and r["panes"][0]["relaunch"] is None, r
assert "No single-pane relaunch exists" in r["remedy"] and "qsess" in r["remedy"], r["remedy"]
PY
rlogs q2
out=$(FAKE_HOST_RC=3 FAKE_STATE_3=unknown qspawn qfail --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 3 ] && [ ! -s "$BRIDGE_LOG" ]; } && ok "T-READY-6 host non-zero: exit 3 kept, no probe" || bad "T-READY-6 rc=$rc out=$out"
rlogs q3
out=$(FAKE_STATE_3=unknown qspawn qdry --root "$R" --dry-run 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && [ ! -s "$BRIDGE_LOG" ] && ! echo "$out" | grep -q PANES-NOT-READY; } \
  && ok "T-READY-6 --dry-run: no probe" || bad "T-READY-6 dry rc=$rc out=$out"
rlogs q4
out=$(qspawn qidle --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && ! echo "$out" | grep -q PANES-NOT-READY && [ "$(grep -c '^pane-state ' "$BRIDGE_LOG")" = 5 ]; } \
  && ok "T-READY-6 qualified all idle: no marker" || bad "T-READY-6 idle rc=$rc out=$out"

echo "── panes-ready: list_panes targets the forge window explicitly; a second active tmux window must not misread forge panes as dead (T-READY-7, QA Finding 1) ──"
rdy_repo rdy7
rlogs r7
out=$(TMUX_LOG="$TMUX_LOG" BRIDGE_LOG="$BRIDGE_LOG" FAKE_SECOND_WINDOW="rdywin:0" FORGE_TMUX_BIN="$RFAKE" FORGE_BRIDGE_BIN="$RBR" FORGE_PANES_PS_FIXTURE="$PSFX" \
      "$FORGE" panes-ready --session rdywin --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q '^PANES-READY @rdywin ' && ! echo "$out" | grep -q dead; } \
  && ok "T-READY-7 a second tmux window active does not turn live forge panes into dead" \
  || bad "T-READY-7 rc=$rc out=$out"

echo "── panes-ready: a short unrecognised pane says why; a tall one does not; token line unchanged (T-READY-SHORT, headless-session-size) ──"
rdy_repo rdyshort
rlogs rs
out=$(TMUX_LOG="$TMUX_LOG" BRIDGE_LOG="$BRIDGE_LOG" FORGE_TMUX_BIN="$RFAKE" FORGE_BRIDGE_BIN="$RBR" FORGE_PANES_PS_FIXTURE="$PSFX" \
      FAKE_STATE_1=unknown FAKE_STATE_2=unknown FAKE_STATE_3=busy FAKE_HEIGHT_1=6 FAKE_HEIGHT_2=17 FAKE_HEIGHT_3=5 \
      "$FORGE" panes-ready --session rdyshort --root "$R" --timeout 0 2>&1); rc=$?
{ [ "$rc" -eq 1 ] \
  && printf '%s\n' "$out" | grep -qx 'PANES-NOT-READY @rdyshort 1:claude-opus:unrecognised 2:claude-sonnet:unrecognised 3:codex-a:busy' \
  && printf '%s\n' "$out" | grep -qx '  pane 1 claude-opus (unrecognised): last line of pane 1 - pane is only 6 rows tall, too short to show its prompt' \
  && printf '%s\n' "$out" | grep -qx '  pane 2 claude-sonnet (unrecognised): last line of pane 2' \
  && printf '%s\n' "$out" | grep -qx '  pane 3 codex-a (busy): last line of pane 3'; } \
  && ok "T-READY-SHORT 6-row unrecognised pane names its height; 17-row pane and a short busy pane do not; token line byte-identical" \
  || bad "T-READY-SHORT rc=$rc out=$out"
grep -q 'pane_height' "$TMUX_LOG" && ok "T-READY-SHORT list-panes reads #{pane_height}" || bad "T-READY-SHORT no pane_height read: $(cat "$TMUX_LOG")"

echo "── spawn: detached new-session carries a working size; overrides honoured; bad override falls back (T-SIZE, headless-session-size) ──"
rdy_repo size1
rlogs sz1
out=$(READY_T=0 rspawn sizedef --root "$R" 2>"$WORK/sz1.err"); rc=$?
{ [ "$rc" -eq 0 ] && grep -q '^new-session -d -s sizedef -x 200 -y 60 -c ' "$TMUX_LOG" && [ ! -s "$WORK/sz1.err" ]; } \
  && ok "T-SIZE-1 default: new-session argv carries -x 200 -y 60, no warning" || bad "T-SIZE-1 rc=$rc log=$(grep new-session "$TMUX_LOG") err=$(cat "$WORK/sz1.err")"
rlogs sz2
out=$(READY_T=0 FORGE_DETACHED_COLS=240 FORGE_DETACHED_ROWS=70 rspawn sizeenv --root "$R" 2>"$WORK/sz2.err"); rc=$?
{ [ "$rc" -eq 0 ] && grep -q '^new-session -d -s sizeenv -x 240 -y 70 -c ' "$TMUX_LOG" && [ ! -s "$WORK/sz2.err" ]; } \
  && ok "T-SIZE-2 FORGE_DETACHED_COLS/ROWS overrides are honoured" || bad "T-SIZE-2 rc=$rc log=$(grep new-session "$TMUX_LOG")"
rlogs sz3
out=$(READY_T=0 FORGE_DETACHED_COLS=20 FORGE_DETACHED_ROWS=abc rspawn sizebad --root "$R" 2>"$WORK/sz3.err"); rc=$?
{ [ "$rc" -eq 0 ] && grep -q '^new-session -d -s sizebad -x 200 -y 60 -c ' "$TMUX_LOG" \
  && [ "$(grep -c 'FORGE_DETACHED_COLS=20 is not an integer in 80..500; using 200' "$WORK/sz3.err")" = 1 ] \
  && [ "$(grep -c 'FORGE_DETACHED_ROWS=abc is not an integer in 40..200; using 60' "$WORK/sz3.err")" = 1 ]; } \
  && ok "T-SIZE-3 out-of-range / non-integer overrides fall back to 200x60 with one warning each" \
  || bad "T-SIZE-3 rc=$rc log=$(grep new-session "$TMUX_LOG") err=$(cat "$WORK/sz3.err")"
rlogs sz4
out=$(FORGE_DETACHED_ROWS=45 rspawn sizedry --root "$R" --dry-run 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q "^DRY-RUN new-session -d -s sizedry -x 200 -y 45 -c " && ! grep -q '^new-session' "$TMUX_LOG"; } \
  && ok "T-SIZE-4 DRY-RUN line shows the size and creates nothing" || bad "T-SIZE-4 rc=$rc out=$out"

echo "── pane-relaunch: launch table == forge-start's launch lines, populate and plain forms (T-RELAUNCH-TABLE, step 16) ──"
new_repo relroot
printf 'relsess\t%s\n' "$R" > "$WORK/rel.tsv"
# orchestrator-delegation F1: pane 0 is the launcher-owned legacy role line, an independently
# frozen literal (never derived from the formatter or forge-start's source).
mkdir -p "$FHOME/.claude/skills/forge-orchestrator"
printf '%s\n' '# fixture' '<!-- forge-legacy-role:begin version=1 -->' 'Coordinate only.' \
  '<!-- forge-legacy-role:end version=1 -->' > "$FHOME/.claude/skills/forge-orchestrator/SKILL.md"
python3 - "$ROOT/bin/forge-start" "$R" relsess "$ROOT" "$FHOME" > "$WORK/rel.expected" <<'PY'
import re, sys
src = open(sys.argv[1]).read(); root, sess, toolkit, home = sys.argv[2:6]
pane0 = "'" + toolkit + "/bin/forge' __legacy-pane0 --skill '" + home + "/.claude/skills/forge-orchestrator/SKILL.md'"
assert '_RP0="FORGE_ROLE=orchestrator "; _RP1="FORGE_ROLE=worker "; _RP2="FORGE_ROLE=worker "' in src
assert '_RP0=""; _RP1=""; _RP2=""' in src
forms = {"populate": {"${_RP0}": "FORGE_ROLE=orchestrator ", "${_RP1}": "FORGE_ROLE=worker ", "${_RP2}": "FORGE_ROLE=worker "},
         "plain": {"${_RP0}": "", "${_RP1}": "", "${_RP2}": ""}}
lines = [(pane, body) for pane, body in re.findall(r'^ *tmux send-keys -t "\$SESSION:\.(\d)" "(.*)" Enter$', src, re.M)
         if not body.startswith("forge seat-absent ")]
assert [i for i, _ in lines] == ["0", "1", "2", "3", "4"], lines
for form, roles in forms.items():
    for i, body in lines:
        for k, v in roles.items():
            body = body.replace(k, v)
        if i == "0":
            assert body == "$_pane0_line", body
            body = ("FORGE_ROLE=orchestrator " if form == "populate" else "") + pane0
        print(form, i, body.replace("$PHYSICAL_ROOT", root).replace("$SESSION", sess).replace("${_settings}", ""))
PY
: > "$WORK/rel.actual"
for form in populate plain; do
  init=""; [ "$form" = populate ] && init=relsess
  for p in 0 1 2 3 4; do
    printf '%s %s %s\n' "$form" "$p" "$(HOME="$FHOME" FAKE_INITIATIVE="$init" TMUX_LOG="$WORK/rel.table.log" FORGE_TMUX_BIN="$RFAKE" \
      FORGE_TMUX_LIST="$WORK/rel.tsv" "$FORGE" pane-relaunch --session relsess --pane "$p" --print)" >> "$WORK/rel.actual"
  done
done
cmp -s "$WORK/rel.expected" "$WORK/rel.actual" \
  && ok "T-RELAUNCH-TABLE the relaunch table equals bin/forge-start's five launch lines (populate form for a spawn session, plain form otherwise)" \
  || bad "T-RELAUNCH-TABLE drift: $(diff "$WORK/rel.expected" "$WORK/rel.actual" | head -6)"

echo "── legacy pane-0 launcher: exact Claude argv from the versioned block (T-RELAUNCH-TABLE argv, F1/F2) ──"
LH="$WORK/legacy home's dir"; LB="$WORK/legacy bin"; mkdir -p "$LH/.claude/skills/forge-orchestrator" "$LH/.config/forge" "$LB"
LSK="$LH/.claude/skills/forge-orchestrator/SKILL.md"; LST="$LH/.config/forge/claude-pane-settings.json"
printf '%s\n' '# Forge Orchestrator' '<!-- forge-legacy-role:begin version=1 -->' 'Line one of the role.' "Line two's text." \
  '<!-- forge-legacy-role:end version=1 -->' 'Rest of the workflow.' > "$LSK"
printf '{}\n' > "$LST"
cat > "$LB/claude" <<'SH'
#!/usr/bin/env python3
import json, os, sys
json.dump({"argv": sys.argv[1:], "role": os.environ.get("FORGE_ROLE", "")}, open(os.environ["LEGACY_ARGV"], "w"))
SH
chmod +x "$LB/claude"
# Frozen expectations: the digest of the fixture bytes above and the literal system append.
LDG=bec58d6d4f9c6d8fde4dbe8ef93813ff50a5bd89ab3e6b0dc16785041e08fa20
[ "$(shasum -a 256 "$LSK" | cut -d' ' -f1)" = "$LDG" ] && ok "T-RELAUNCH-TABLE fixture bytes match the frozen digest" || bad "T-RELAUNCH-TABLE fixture digest drifted"
LAPPEND="$(printf 'Line one of the role.\nLine two'"'"'s text.\n\nLaunch snapshot: canonical workflow %s sha256 %s (forge-legacy-role/1). This digest identifies what the launcher supplied; it is not a full read of the workflow.' "$LSK" "$LDG")"
for withset in yes no; do
  [ "$withset" = no ] && mv "$LST" "$LST.off"
  for pop in 1 0; do
    line="$(HOME="$LH" "$FORGE" __legacy-pane0-line --populate "$pop" --operation start)"; rc=$?
    exp="'$ROOT/bin/forge' __legacy-pane0 --skill '${LSK//\'/\'\\\'\'}'"
    [ "$withset" = yes ] && exp="$exp --settings '${LST//\'/\'\\\'\'}'"
    [ "$pop" = 1 ] && exp="FORGE_ROLE=orchestrator $exp"
    [ "$rc" = 0 ] && [ "$line" = "$exp" ] && ok "T-RELAUNCH-TABLE legacy line settings=$withset populate=$pop is the frozen literal" \
      || bad "T-RELAUNCH-TABLE legacy line settings=$withset populate=$pop rc=$rc got=$line want=$exp"
    env -u FORGE_ROLE LEGACY_ARGV="$WORK/legacy-argv.json" PATH="$LB:$PATH" HOME="$WORK/elsewhere" bash -c "$line"
    want="$(python3 -c 'import json,sys; a=["--model","claude-opus-5-5"]+(["--settings",sys.argv[1]] if sys.argv[2]=="yes" else [])+["--append-system-prompt",sys.argv[3]]; print(json.dumps({"argv":a,"role":"orchestrator" if sys.argv[4]=="1" else ""}, sort_keys=True))' "$LST" "$withset" "$LAPPEND" "$pop")"
    got="$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), sort_keys=True))' "$WORK/legacy-argv.json")"
    [ "$got" = "$want" ] && ok "T-RELAUNCH-TABLE executed line gives one system append, no positional prompt (settings=$withset populate=$pop)" \
      || bad "T-RELAUNCH-TABLE argv settings=$withset populate=$pop got=$got"
  done
  [ "$withset" = no ] && mv "$LST.off" "$LST"
done
cp "$LSK" "$WORK/legacy-good.md"
legacy_err="$WORK/legacy-fallback.err"
legacy_fallback(){   # <label>
  line="$(HOME="$LH" "$FORGE" __legacy-pane0-line --populate 0 --operation relaunch 2>"$legacy_err")"; rc=$?
  { [ "$rc" = 0 ] \
    && python3 -c 'import os,shlex,sys; assert shlex.split(sys.argv[1]) == ["claude","--model","claude-opus-5-5","--settings",os.path.normpath(sys.argv[2])]' "$line" "$LST" \
    && [ "$(grep -c 'LEGACY_ROLE_UNAVAILABLE: relaunch:' "$legacy_err")" = 1 ] \
    && grep -qF "$LSK" "$legacy_err"; } \
    && ok "T-RELAUNCH-TABLE $1 warns once and formats the pre-fix launch" \
    || bad "T-RELAUNCH-TABLE $1 rc=$rc line=$line stderr=$(cat "$legacy_err")"
  out="$(HOME="$LH" "$FORGE" __legacy-pane0 --skill "$LSK" --validate-only 2>&1)"; rc=$?
  { [ "$rc" = 3 ] && grep -q 'LEGACY_ROLE_UNAVAILABLE' <<<"$out"; } \
    && ok "T-RELAUNCH-TABLE validator still rejects $1" || bad "T-RELAUNCH-TABLE validator $1 rc=$rc out=$out"
}
legacy_bad(){   # <label> <content-writer>
  "$2" > "$LSK"
  legacy_fallback "$1"
}
_nobegin(){ printf 'x\n<!-- forge-legacy-role:end version=1 -->\n'; }
_dup(){ cat "$WORK/legacy-good.md" "$WORK/legacy-good.md"; }
_ver2(){ printf '<!-- forge-legacy-role:begin version=2 -->\nx\n<!-- forge-legacy-role:end version=2 -->\n'; }
_empty(){ printf '<!-- forge-legacy-role:begin version=1 -->\n\n<!-- forge-legacy-role:end version=1 -->\n'; }
_big(){ printf '<!-- forge-legacy-role:begin version=1 -->\n'; head -c 5000 /dev/zero | tr '\0' a; printf '\n<!-- forge-legacy-role:end version=1 -->\n'; }
_order(){ printf '<!-- forge-legacy-role:end version=1 -->\nx\n<!-- forge-legacy-role:begin version=1 -->\n'; }
_loose(){ cat "$WORK/legacy-good.md"; printf 'forge-legacy-role: stray\n'; }
_latin(){ printf '<!-- forge-legacy-role:begin version=1 -->\n\xff\n<!-- forge-legacy-role:end version=1 -->\n'; }
for c in nobegin dup ver2 empty big order loose latin; do legacy_bad "$c" "_$c"; done
printf '# Older workflow\n' > "$LSK"
legacy_fallback markerless
grep -qF '.config/forge/redeploy-backup' "$legacy_err" && grep -qF 'skills/forge-orchestrator/.' "$legacy_err" \
  && grep -qF 'absolute path' "$legacy_err" \
  && ok "T-RELAUNCH-TABLE warning gives backup, redeploy and absolute validation instructions" \
  || bad "T-RELAUNCH-TABLE warning lacks recovery instructions"
rm -f "$WORK/legacy-argv.json"
env -u FORGE_ROLE LEGACY_ARGV="$WORK/legacy-argv.json" PATH="$LB:$PATH" HOME="$LH" \
  "$FORGE" __legacy-pane0 --skill "$LSK" --settings "$LST" 2>"$legacy_err"; rc=$?
{ [ "$rc" = 0 ] && [ "$(grep -c 'LEGACY_ROLE_UNAVAILABLE' "$legacy_err")" = 1 ] \
  && python3 -c 'import json,sys; assert json.load(open(sys.argv[1])) == {"argv":["--model","claude-opus-5-5","--settings",sys.argv[2]],"role":""}' "$WORK/legacy-argv.json" "$LST"; } \
  && ok "T-RELAUNCH-TABLE direct launch falls back to the exact argv if the runtime copy is stale" \
  || bad "T-RELAUNCH-TABLE direct fallback rc=$rc stderr=$(cat "$legacy_err")"
rm -f "$LSK"
legacy_fallback missing
mkdir "$LSK"
legacy_fallback non-file
rmdir "$LSK"
cp "$WORK/legacy-good.md" "$LSK"
out="$(HOME="$LH" "$FORGE" __legacy-pane0 --skill "$LSK" --validate-only 2>&1)"; rc=$?
{ [ "$rc" = 0 ] && echo "$out" | grep -qx "sha256=$LDG"; } && ok "T-RELAUNCH-TABLE validate-only reports the snapshot digest" || bad "T-RELAUNCH-TABLE validate rc=$rc out=$out"

echo "── pane-relaunch: refuses work in flight, the qualified route and its own pane; relaunches an idle pane (T-RELAUNCH) ──"
RBRK="$WORK/fake-broker-paths"; cat > "$RBRK" <<'SH'
#!/bin/bash
[ "$1" = paths ] || exit 0
[ "${FAKE_BROKER_FAIL:-0}" = 1 ] && exit 3
printf '{"schema":"forge-broker-paths/1","protected":"%s"}\n' "$FAKE_PROTECTED"
SH
chmod +x "$RBRK"
PROT="$WORK/prot"; mkdir -p "$PROT/active" "$PROT/deliveries"
relaunch(){ HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_TMUX_LIST="$WORK/rel.tsv" TMUX_LOG="$TMUX_LOG" BRIDGE_LOG="$BRIDGE_LOG" \
  FORGE_TMUX_BIN="$RFAKE" FORGE_BRIDGE_BIN="$RBR" FORGE_BROKER_BIN="$RBRK" FAKE_PROTECTED="$PROT" \
  FORGE_PANES_PS_FIXTURE="$PSFX" FORGE_PANES_READY_INTERVAL_S=0.1 FORGE_SPAWN_READY_TIMEOUT_S=1 "${RELAUNCH_FORGE:-$FORGE}" pane-relaunch "$@"; }
rlogs rel1
out=$(FAKE_STATE_3=busy relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'REFUSED .*pane 3 (codex-a) is busy' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH refuses a busy pane, no override" || bad "T-RELAUNCH busy rc=$rc out=$out"
rlogs rel2
printf 'entries:\n  - timestamp: "2026-12-10T00:00:00Z"\n    pipeline: relp\n    stage: coding\n    to: codex-a\n    session: relsess\n    response: null\n' > "$R/.dev/forge-log.yml"
out=$(relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'codex-a has an open pending stage: relp/coding' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH refuses a pane whose worker has an open pending stage (the dispatch gate's summary log)" || bad "T-RELAUNCH pending rc=$rc out=$out"
rlogs rel2b
printf 'entries:\n  - timestamp: "2026-12-10T00:00:00Z"\n    pipeline: relp\n    stage: coding\n    to: codex\n    session: relsess\n    response: null\n' > "$R/.dev/forge-log.yml"
out=$(relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'codex-a has an open pending stage: relp/coding' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH a historical 'to: codex' pending row is normalised to codex-a and refuses" || bad "T-RELAUNCH alias rc=$rc out=$out"
rm -f "$R/.dev/forge-log.yml"
rlogs rel2c
mkdir -p "$R/.dev/proposals/legacy"; printf 'entries:\n  - files:-\n  - : :\n' > "$R/.dev/proposals/legacy/forge-log.yml"
out=$(relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q '^RELAUNCHED @relsess pane 3: '; } \
  && ok "T-RELAUNCH a malformed legacy per-pipeline log does not refuse (only the summary log is read)" || bad "T-RELAUNCH legacy log rc=$rc out=$out"
rm -rf "$R/.dev/proposals/legacy"
rlogs rel3
printf '{"delivery_id":"delivery-rel"}\n' > "$PROT/active/relsess.p3.json"
printf '{"state":"open"}\n' > "$PROT/deliveries/delivery-rel.json"
out=$(relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'pane 3 has an open broker delivery delivery-rel' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH refuses a pane with an open broker delivery" || bad "T-RELAUNCH delivery rc=$rc out=$out"
printf '{"state":"completed"}\n' > "$PROT/deliveries/delivery-rel.json"
rlogs rel4
out=$(FAKE_BROKER_FAIL=1 relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'could not confirm the pane has no work in flight' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH refuses when in-flight work cannot be ruled out (fail closed)" || bad "T-RELAUNCH unverifiable rc=$rc out=$out"
rlogs rel5
out=$(FAKE_PROVIDER_0=codex relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'REFUSED — relsess is on the qualified orchestrator route' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH refuses a qualified-route session (pane 0 carries @forge-provider)" || bad "T-RELAUNCH qualified rc=$rc out=$out"
rlogs rel5b
out=$(FAKE_STATE_3=prompting relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'pane 3 (codex-a) is at an approval prompt' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH refuses a pane at an approval prompt (work in flight)" || bad "T-RELAUNCH prompting rc=$rc out=$out"
rlogs rel5c
out=$(TMUX_PANE=%fake-3 relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'is the pane this command runs in' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH refuses to relaunch the pane it runs in" || bad "T-RELAUNCH self-pane rc=$rc out=$out"
rlogs rel6
out=$(relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q '^RELAUNCHED @relsess pane 3: ' \
  && grep -qx "respawn-pane -k -t relsess:0.3 -c $R" "$TMUX_LOG" \
  && grep -qx "send-keys -t relsess:0.3 forge codex-launch --root '$R' --session 'relsess' --pane 3 --effort high Enter" "$TMUX_LOG" \
  && grep -q '^pane-state ' "$BRIDGE_LOG" && echo "$out" | grep -q '^PANES-READY @relsess'; } \
  && ok "T-RELAUNCH an idle pane is respawned, its launch line typed, then panes-ready re-checks (closed delivery no longer blocks)" \
  || bad "T-RELAUNCH success rc=$rc out=$out tmux=$(cat "$TMUX_LOG")"
# Qualified, self-pane and in-flight refusals precede asset lookup and pane mutation.
mv "$FHOME/.claude/skills/forge-orchestrator/SKILL.md" "$WORK/fhome-skill.md"
for prov in codex claude; do
  rlogs "rel0q-$prov"
  out=$(FAKE_PROVIDER_0=$prov relaunch --session relsess --pane 0 2>&1); rc=$?
  { [ "$rc" -ne 0 ] && echo "$out" | grep -q 'REFUSED — relsess is on the qualified orchestrator route' \
    && ! grep -q 'LEGACY_ROLE_UNAVAILABLE' <<<"$out" \
    && ! grep -qE '^(respawn-pane|send-keys)' "$TMUX_LOG"; } \
    && ok "T-RELAUNCH-QUALIFIED pane 0 with provider=$prov refuses before the asset lookup" || bad "T-RELAUNCH-QUALIFIED $prov rc=$rc out=$out"
done
rlogs rel0self
out=$(TMUX_PANE=%fake-0 relaunch --session relsess --pane 0 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'is the pane this command runs in' && ! grep -qE '^(respawn-pane|send-keys)' "$TMUX_LOG" \
  && ! grep -q 'LEGACY_ROLE_UNAVAILABLE' <<<"$out"; } \
  && ok "T-RELAUNCH pane-0 self-pane refusal precedes the asset lookup" || bad "T-RELAUNCH pane-0 self rc=$rc out=$out"
rlogs rel0busy
out=$(FAKE_STATE_0=busy relaunch --session relsess --pane 0 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'is busy' && ! grep -qE '^(respawn-pane|send-keys)' "$TMUX_LOG" \
  && ! grep -q 'LEGACY_ROLE_UNAVAILABLE' <<<"$out"; } \
  && ok "T-RELAUNCH pane-0 in-flight refusal precedes the asset lookup" || bad "T-RELAUNCH pane-0 busy rc=$rc out=$out"
printf '# Older workflow\n' > "$FHOME/.claude/skills/forge-orchestrator/SKILL.md"
rlogs rel0markerless
out=$(relaunch --session relsess --pane 0 2>"$legacy_err"); rc=$?
{ [ "$rc" = 0 ] && [ "$(grep -c 'LEGACY_ROLE_UNAVAILABLE: relaunch:' "$legacy_err")" = 1 ] \
  && grep -qF "$FHOME/.claude/skills/forge-orchestrator/SKILL.md: role block missing" "$legacy_err" \
  && [ "$(grep '^respawn-pane ' "$TMUX_LOG")" = "respawn-pane -k -t relsess:0.0 -c $R" ] \
  && [ "$(grep '^send-keys ' "$TMUX_LOG")" = 'send-keys -t relsess:0.0 claude --model claude-opus-5-5 Enter' ] \
  && grep -q '^PANES-READY' <<<"$out"; } \
  && ok "T-RELAUNCH-LEGACY-FALLBACK pane 0 warns once and relaunches with the exact pre-fix line" \
  || bad "T-RELAUNCH-LEGACY-FALLBACK rc=$rc out=$out stderr=$(cat "$legacy_err")"
mv "$WORK/fhome-skill.md" "$FHOME/.claude/skills/forge-orchestrator/SKILL.md"
rlogs rel0ok
out=$(relaunch --session relsess --pane 0 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && grep -qx "send-keys -t relsess:0.0 '$ROOT/bin/forge' __legacy-pane0 --skill '$FHOME/.claude/skills/forge-orchestrator/SKILL.md' Enter" "$TMUX_LOG"; } \
  && ok "T-RELAUNCH an idle pane 0 relaunches with the legacy role line" || bad "T-RELAUNCH pane-0 ok rc=$rc out=$out tmux=$(grep send-keys "$TMUX_LOG")"
rlogs rel-absent
out=$(FAKE_ROSTER=claude-opus,claude-sonnet FAKE_ABSENT=1 FAKE_CMD_3=bash relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && grep -qx 'send-keys -t relsess:0.3 forge seat-absent codex-a Enter' "$TMUX_LOG" \
  && grep -qx 'set-option -p -t relsess:0.3 @forge-absent 1' "$TMUX_LOG" && ! grep -q '^pane-state ' "$BRIDGE_LOG"; } \
  && ok "T-RELAUNCH-ABSENT relaunches a placeholder without probing its screen" || bad "T-RELAUNCH-ABSENT rc=$rc out=$out"
rlogs rel-bad-roster
out=$(FAKE_ROSTER=claude-opus,claude-opus relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -eq 3 ] && grep -q '^ROSTER_INVALID relsess' <<<"$out" && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH-ROSTER-INVALID refuses before respawn" || bad "T-RELAUNCH-ROSTER-INVALID rc=$rc out=$out"
rlogs ready-absent
out=$(FAKE_ABSENT=1 FAKE_STATE_3=prompting FAKE_STATE_4=busy TMUX_LOG="$TMUX_LOG" BRIDGE_LOG="$BRIDGE_LOG" \
  FORGE_TMUX_BIN="$RFAKE" FORGE_BRIDGE_BIN="$RBR" "$FORGE" panes-ready --session relsess --root "$R" 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && grep -q '^PANES-READY @relsess 0:claude:idle 1:claude-opus:idle 2:claude-sonnet:idle$' <<<"$out" \
  && ! grep -qE ' --pane [34] ' "$BRIDGE_LOG"; } \
  && ok "T-PANES-READY-ABSENT skips placeholder screens" || bad "T-PANES-READY-ABSENT rc=$rc out=$out"

rlogs rel7
rm -f "$(rec_of "$R" relsess)"
out=$(FAKE_STATE_1=busy relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && echo "$out" | grep -q '^PANES-READY @relsess 3:codex-a:idle' \
  && [ ! -e "$(rec_of "$R" relsess)" ] && ! grep -q -- '--pane 1 ' "$BRIDGE_LOG"; } \
  && ok "T-RELAUNCH re-checks only the relaunched pane: a busy sibling raises no record" \
  || bad "T-RELAUNCH sibling rc=$rc out=$out"
rlogs rel8
mkdir -p "$R/.dev/attention"
printf '{"schema":"cc-spawn/1","state":"panes-not-ready","session":"relsess","route":"legacy","panes":[{"idx":3,"worker":"codex-a","state":"unrecognised"},{"idx":4,"worker":"codex-b","state":"exited"}]}\n' > "$(rec_of "$R" relsess)"
out=$(relaunch --session relsess --pane 3 2>&1); rc=$?
python3 - "$(rec_of "$R" relsess)" <<'PY' && ok "T-RELAUNCH merges the record: the relaunched pane is dropped, pane 4 kept" || bad "T-RELAUNCH merge rc=$rc out=$out"
import json, sys
r = json.load(open(sys.argv[1]))
assert [p["idx"] for p in r["panes"]] == [4], r["panes"]
PY
rlogs rel9
out=$(FAKE_PROVIDER_FAIL=1 relaunch --session relsess --pane 3 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'could not read the route of relsess' && ! grep -q 'respawn-pane' "$TMUX_LOG"; } \
  && ok "T-RELAUNCH refuses when pane 0's route cannot be read (fail closed)" || bad "T-RELAUNCH unreadable pane 0 rc=$rc out=$out"
mkdir -p "$R/sub"; printf 'relsub\t%s\n' "$R/sub" > "$WORK/relsub.tsv"
out=$(TMUX_LOG="$WORK/rel.sub.log" FORGE_TMUX_BIN="$RFAKE" FORGE_TMUX_LIST="$WORK/relsub.tsv" "$FORGE" pane-relaunch --session relsub --pane 3 --print 2>&1)
[ "$out" = "forge codex-launch --root '$R' --session 'relsub' --pane 3 --effort high" ] \
  && ok "T-RELAUNCH a session started in a subdirectory relaunches Codex with the physical Git root" || bad "T-RELAUNCH subdir root: $out"
nou=$(cat "$WORK"/tmux.*.log "$WORK"/rel.*.log 2>/dev/null | grep '^NO-U ' | head -3)
[ -z "$nou" ] && ok "every tab-format list-panes reader passes tmux -u (lib/forge_panes.py)" || bad "list-panes without -u: $nou"

echo
echo "═══════════════════════════════════════"
printf 'PASS: %d\nFAIL: %d\n' "$PASS" "$FAIL"
echo "═══════════════════════════════════════"
[ "$FAIL" -eq 0 ]
