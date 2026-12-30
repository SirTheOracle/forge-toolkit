#!/bin/bash
# tests/forge-bridge/run.sh — identity core for bin/forge-bridge (session-pin hardening).
# Harness modeled on tests/forge-infra-lock/run.sh: hermetic mkR roots, real tmux for
# the identity-sensitive core (skips the tmux section cleanly when tmux is absent),
# PASS/FAIL counters, EXIT-trap cleanup. bash-3.2-safe.
#
# HERMETIC GUARANTEES:
#   * All project state lives under $WORK; sessions are uniquely-named fbid*-$$ and
#     killed in the EXIT trap. Real forge sessions are never touched.
#   * FORGE_WATCH_TRIGGER=0 everywhere so _emit_event never pokes the real board.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
# D3 (command-center-project-inbox): every real-server tmux session this suite starts names the
# checkout and tmux session that launched it, so the Command Center files it under its project.
FORGE_PARENT_ENV=(-e "FORGE_PARENT_ROOT=$ROOT" -e "FORGE_PARENT_SESSION=$( [ -n "${TMUX:-}" ] && tmux display-message -p '#S' 2>/dev/null )")
BRIDGE="$ROOT/bin/forge-bridge"
PASS=0; FAIL=0; NOT_RUN=0
ok(){ PASS=$((PASS+1)); printf '  ok: %s\n' "$1"; }
bad(){ FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$1"; }
not_run(){ NOT_RUN=$((NOT_RUN+1)); printf '  NOT RUN: %s\n' "$1"; }

export FORGE_WATCH_TRIGGER=0
# cc-initiative-progress-bar S18 (Round 4, F9): the suite runs under the bridge default (enforce) and is
# NOT pinned to observe. An inherited FORGE_INITIATIVE_MODE is removed so the default decides; only the
# initiative sections set it, explicitly, per case.
unset FORGE_INITIATIVE_MODE
# Execute the C1 contract family before any native pane setup can fail or time out.
python3 "$ROOT/tests/forge-bridge/p0-tests.py" WebBridgeContractTests WebInventoryContractTests WebNativeBridgeTests \
  && ok "C1 web routing/lifecycle/provenance/inventory contract" \
  || bad "C1 web routing/lifecycle/provenance/inventory contract"
python3 "$ROOT/tests/forge-bridge/test_pane_probe.py" \
  && ok "T-PANE-PROBE lib/forge_pane_probe.py + forge cli-drift (headless-start-update-prompts steps 15, 20)" \
  || bad "T-PANE-PROBE lib/forge_pane_probe.py + forge cli-drift"
python3 "$ROOT/tests/forge-bridge/test_initiative.py" \
  && ok "T-INIT-LIB lib/forge_initiative.py: shared corpus, predicates, templates, commands, lock, scaffold (cc-initiative-progress-bar CG1)" \
  || bad "T-INIT-LIB lib/forge_initiative.py unit tests"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/fbid.XXXXXX")"; WORK="$(cd "$WORK" && pwd -P)"
P0_HELPER="$ROOT/tests/forge-bridge/p0-harness.py"
# cc-initiative-progress-bar S18 (Round 4, F9): the pre-existing fixtures that write `--stage adhoc` rows
# (other subsystems' tests, ~70 slugs) call the bridge through this writer. Like the orchestrator under
# Hard Rule 25, it writes the plan first — `initiative start --kind adhoc` with a step claiming `adhoc`,
# from the same pane, so the plan's owner pair is the row's — and then runs the real bridge unchanged
# under enforce. A slug whose record exists (a re-dispatch, a rewritten log) gets a new run. Previews
# (--dry-run), the shared `adhoc` slug and every other stage pass straight through.
PBRIDGE="$WORK/planned-bridge"
cat > "$PBRIDGE" <<PBEOF
#!/usr/bin/env bash
case "\${1:-}" in
  log|dispatch)
    slug=""; stage=""; dry=0; prev=""
    for a in "\$@"; do
      case "\$prev" in --slug) slug="\$a" ;; --stage) stage="\$a" ;; esac
      [ "\$a" = --dry-run ] && dry=1
      prev="\$a"
    done
    if [ "\$stage" = adhoc ] && [ -n "\$slug" ] && [ "\$slug" != adhoc ] && [ "\$dry" = 0 ]; then
      plan=(--slug "\$slug" --kind adhoc --title "fixture \$slug" --end-result "fixture row" --step "f1=fixture row:adhoc")
      "$BRIDGE" initiative start "\${plan[@]}" >/dev/null 2>&1 \\
        || "$BRIDGE" initiative start "\${plan[@]}" --new-run >/dev/null 2>&1 || true
    fi ;;
esac
exec "$BRIDGE" "\$@"
PBEOF
chmod +x "$PBRIDGE"
P0_EVIDENCE="${FORGE_BRIDGE_EVIDENCE_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/forge-bridge-evidence.XXXXXX")}"
mkdir -p "$P0_EVIDENCE" || exit 2
P0_EVIDENCE="$(cd "$P0_EVIDENCE" && pwd -P)" || exit 2
case "$P0_EVIDENCE/" in "$WORK/"*) echo 'Evidence must survive WORK cleanup' >&2; exit 2 ;; esac
printf 'bridge evidence: %s\n' "$P0_EVIDENCE"
P0_REAL_TMUX="$(command -v tmux || true)"
export P0_REAL_TMUX
BROKER_STUB="$WORK/forge-broker-stub"
cat > "$BROKER_STUB" <<'SH'
#!/bin/bash
if [ "$1" != control ]; then exit 0; fi
payload="$(cat)"
[ -n "${FORGE_BROKER_CAPTURE:-}" ] && printf '%s\n' "$payload" >> "$FORGE_BROKER_CAPTURE"
action="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("action",""))' "$payload")"
case "$action" in
  register-delivery)
    # FORGE_BROKER_CLOSED_MARKER (optional) models the real broker's post-close state:
    # once the blocking delivery has been closed -- by reap-delivery OR by
    # reconcile-delivery -- registration is no longer refused. Absent the marker this
    # branch behaves exactly as before, so every pre-existing test is unaffected.
    if [ "${FORGE_BROKER_REGISTER_ACTIVE:-0}" = 1 ] \
       && { [ -z "${FORGE_BROKER_CLOSED_MARKER:-}" ] || [ ! -f "${FORGE_BROKER_CLOSED_MARKER}" ]; }; then
      printf '{"schema":"forge-broker-result/1","status":"error","code":"DELIVERY_ALREADY_ACTIVE","detail":"delivery-test"}\n'
      exit 6
    fi
    printf '{"delivery_id":"delivery-test","session_incarnation":"test-incarnation"}\n' ;;
  active-delivery) printf '{"delivery_id":"delivery-test","state":"open","capability_class":"workspace"}\n' ;;
  delivery-result) printf '{"delivery_id":"delivery-test","status":"ok"}\n' ;;
  reconcile-delivery)
    [ "${FORGE_BROKER_RECONCILE_RC:-0}" -eq 0 ] || exit "$FORGE_BROKER_RECONCILE_RC"
    [ -n "${FORGE_BROKER_CLOSED_MARKER:-}" ] && : > "$FORGE_BROKER_CLOSED_MARKER"
    printf '{"delivery_id":"delivery-test","state":"completed"}\n' ;;
  reap-delivery)
    # FORGE_BROKER_REAP_REFUSE names a refusal code (e.g. DELIVERY_NOT_EXPIRED). The real
    # broker prints the refusal to stderr and exits 3 for anything outside its explicit
    # exit map (bin/forge-broker:1612-1615); mirror both.
    if [ -n "${FORGE_BROKER_REAP_REFUSE:-}" ]; then
      printf '{"schema":"forge-broker-result/1","status":"error","code":"%s","detail":"delivery-test"}\n' "$FORGE_BROKER_REAP_REFUSE" >&2
      exit 3
    fi
    [ -n "${FORGE_BROKER_CLOSED_MARKER:-}" ] && : > "$FORGE_BROKER_CLOSED_MARKER"
    printf '{"delivery_id":"delivery-test","state":"cancelled"}\n' ;;
  *) printf '{"status":"ok"}\n' ;;
esac
SH
chmod +x "$BROKER_STUB"
export FORGE_BROKER_BIN="$BROKER_STUB"
export FORGE_BROKER_CAPTURE="$WORK/broker-actions.jsonl"; : > "$FORGE_BROKER_CAPTURE"
S1="fbid1-$$"; S2="fbid2-$$"; S3="fbid3-$$"; S4="fbid4-$$"; GS="fbguard-$$"
HS=""; DS=""; VS=""; FS=""; US=""; SW=""; RS=""; HH=""; SMS=""; RPS=""; GV9S=""; UNKBAD=""; DS2=""; DSA=""; DSB=""
p0_cleanup(){
    # Every fixture session construction variable is declared here; no global sweep.
    local p0_session
    for p0_session in "${S1:-}" "${S2:-}" "${S3:-}" "${S4:-}" "${GS:-}" \
        "${HS:-}" "${DS:-}" "${VS:-}" "${FS:-}" "${US:-}" "${SW:-}" \
        "${RS:-}" "${HH:-}" "${SMS:-}" "${RPS:-}" "${GV9S:-}" "${UNKBAD:-}" "${DS2:-}" "${DSA:-}" "${DSB:-}"; do
        [ -n "$p0_session" ] || continue
        tmux kill-session -t "=$p0_session" 2>/dev/null || true
    done
    rm -rf "$WORK"
}
trap p0_cleanup EXIT

# ---- Pure-helper extraction (no main dispatch) ----
FNS="$WORK/fns.sh"
{
  grep -m1 '^_valid_session_name()' "$BRIDGE"
  sed -n '/^ownership_root()/,/^}$/p; /^expected_root_for()/,/^}$/p; /^root_identity()/,/^}$/p; /^_same_root_sessions()/,/^}$/p' "$BRIDGE"
} > "$FNS"
# shellcheck disable=SC1090
. "$FNS"

# mkR <name> — hermetic project root with forge-project.yml + expected_root pin.
mkR(){ local d="$WORK/$1"; mkdir -p "$d/.claude" "$d/.dev/proposals" "$d/.dev/forge-tmp/callbacks"; git -C "$d" init -q; printf 'name: %s\nforge:\n  expected_root: %s\n' "$1" "$d" > "$d/.claude/forge-project.yml"; printf '%s' "$d"; }

echo "== ownership_root / _same_root_sessions (pure helpers) =="

rootA="$(mkR rootA)"; rootB="$(mkR rootB)"; rootC="$(mkR rootC)"; rootD="$(mkR rootD)"
mkdir -p "$rootA/sub/dir"

# T-OWN-1: subdir-created path resolves to the same ownership root as the root itself.
if [ "$(ownership_root "$rootA/sub/dir")" = "$(ownership_root "$rootA")" ] \
   && [ "$(ownership_root "$rootA")" = "$rootA" ]; then
    ok "T-OWN-1 subdir collapses to project root"
else
    bad "T-OWN-1 subdir collapses to project root (got: $(ownership_root "$rootA/sub/dir") vs $(ownership_root "$rootA"))"
fi

# T-OWN-2: symlink alias canonicalizes to the same root as the real path.
ln -s "$rootA" "$WORK/aliasA"
if [ "$(ownership_root "$WORK/aliasA")" = "$(ownership_root "$rootA")" ]; then
    ok "T-OWN-2 symlink alias collapses"
else
    bad "T-OWN-2 symlink alias collapses (got: $(ownership_root "$WORK/aliasA"))"
fi

# T-SRS-1 / T-SRS-2 via the FORGE_TMUX_LIST seam.
LIST="$WORK/tmuxlist"
printf 'sessA\t%s\nsessB\t%s/sub/dir\nother\t%s\n' "$rootA" "$rootA" "$rootB" > "$LIST"
srs_out="$(FORGE_TMUX_LIST="$LIST" _same_root_sessions "$rootA")"
if printf '%s\n' "$srs_out" | grep -qx 'sessA' && printf '%s\n' "$srs_out" | grep -qx 'sessB'; then
    ok "T-SRS-1 lists BOTH custom-named same-root sessions"
else
    bad "T-SRS-1 lists BOTH custom-named same-root sessions (got: $(printf '%s' "$srs_out" | tr '\n' ' '))"
fi
if printf '%s\n' "$srs_out" | grep -qx 'other'; then
    bad "T-SRS-2 unrelated-root session excluded"
else
    ok "T-SRS-2 unrelated-root session excluded"
fi

# ---- Sourced-gate test (hermetic, no tmux needed): fail-closed class ----
echo "== require_identity fail-closed (sourced) =="
GFNS="$WORK/gatefns.sh"
{
  echo '_emit_event(){ :; }'
  echo 'require_pane_count(){ return 0; }'
  echo 'SESSION=""'
  echo 'FORGE_REQUIRED_PANES=5'
  grep -m1 '^_valid_session_name()' "$BRIDGE"
  sed -n '/^ownership_root()/,/^}$/p; /^_same_root_sessions()/,/^}$/p; /^session_path_of()/,/^}$/p; /^_forge_identity()/,/^}$/p; /^_print_identity_block()/,/^}$/p; /^_identity_refuse()/,/^}$/p; /^require_identity()/,/^}$/p' "$BRIDGE"
} > "$GFNS"
gout="$(cd "$rootD" && bash -c ". '$GFNS'; require_identity bogus-cmd bogusclass" 2>&1)"; grc=$?
if [ "$grc" -ne 0 ] && printf '%s' "$gout" | grep -q "no identity class"; then
    ok "T-CLASS-FAILCLOSED unknown class refuses (fail-closed)"
else
    bad "T-CLASS-FAILCLOSED unknown class refuses (rc=$grc out=$gout)"
fi

# ---- Flag-parser usage errors (headless, real bridge) ----
echo "== global flag parser =="
"$BRIDGE" --target-session x read 0 >/dev/null 2>&1; [ $? -eq 2 ] \
    && ok "T-CLASS-USAGE-1 --target-session without --cross-session → exit 2" \
    || bad "T-CLASS-USAGE-1 --target-session without --cross-session → exit 2"
"$BRIDGE" --cross-session read 0 >/dev/null 2>&1; [ $? -eq 2 ] \
    && ok "T-CLASS-USAGE-2 --cross-session on non-send/callback → exit 2" \
    || bad "T-CLASS-USAGE-2 --cross-session on non-send/callback → exit 2"

# ---- Headless (no-tmux) resolution states ----
echo "== headless resolution =="
hout="$(cd "$rootD" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION "$BRIDGE" identity 2>&1)"; hrc=$?
if [ "$hrc" -eq 3 ] && printf '%s' "$hout" | grep -q 'identity_state=UNAVAILABLE'; then
    ok "T-ID-NOTMUX-0 zero same-root live → UNAVAILABLE, exit 3"
else
    bad "T-ID-NOTMUX-0 zero same-root live → UNAVAILABLE, exit 3 (rc=$hrc out=$hout)"
fi

# T-LEGACY-HEADER: headered advisory file → diagnostics read the first non-comment
# line; bare legacy files keep working; the value never routes (diagnostics-only).
mkdir -p "$rootD/.dev"
printf '# advisory only — identity is the host pane\nheadered-name\n' > "$rootD/.dev/.forge-session"
lh="$(cd "$rootD" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION "$BRIDGE" identity 2>&1)"
if printf '%s' "$lh" | grep -q 'legacy_file_session=headered-name' \
   && printf '%s' "$lh" | grep -q 'identity_state=UNAVAILABLE'; then
    ok "T-LEGACY-HEADER headered file read as diagnostics, never routes"
else
    bad "T-LEGACY-HEADER headered file read as diagnostics (out=$lh)"
fi
printf 'bare-name\n' > "$rootD/.dev/.forge-session"
lb="$(cd "$rootD" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION "$BRIDGE" identity 2>&1)"
printf '%s' "$lb" | grep -q 'legacy_file_session=bare-name' \
    && ok "T-LEGACY-HEADER bare legacy file still readable (migration no-op)" \
    || bad "T-LEGACY-HEADER bare legacy file still readable (out=$lb)"
rm -f "$rootD/.dev/.forge-session"

# ---- D1 · T-SESSION-LOCKSTEP: reader/binder lockstep (source scan, no tmux) ----
# TWO CLASSES, ONE FIELD, OPPOSITE RULES. That is the whole point of this assertion.
#
#   LEGACY-PERMISSIVE READERS (11).  cmd_log stamps the literal string `unknown` into a
#   pending row's `session:` when no session resolves. Every reader that means
#   "skip a CONFIRMED different session, never skip a legacy/unscoped row" must
#   therefore treat `unknown` exactly as it treats empty. Each of the eleven carries the
#   marker `# LEGACY-SENTINEL` on its normalisation line. #27 residual A WAS this
#   predicate being written many times and normalised zero times — and two of them were
#   added AFTER a review of the identical predicate, which is the recurrence mechanism
#   this assertion exists to stop. R2 added four more (QA finding A-2): the activation
#   preflight, `_worker_open_pending_ts` (which feeds the FAIL-CLOSED reset scan AND the
#   worker-scoped dispatch guard), `_parked_pending_select`, and `_sup_pendings`.
#
#   R3 (fix-plan §R3-1/§R3-2) MOVED ONE, it did not remove one — the count is still 11.
#   `_sup_pendings` is no longer a reader of this class: its normalisation was REVERTED
#   because it repaired no shape the producer can mint (`:418` stamps the incarnation
#   unconditionally while `:417` charset-gates the session, so a live `unknown` row always
#   carries a NON-empty incarnation and was never selected either way) and because it made
#   `--supersede` hard-refuse whenever a legacy row merely COEXISTED with a pending the
#   actor owned — one poisoning row aborting the whole selection through the selector's
#   GLOBAL `mixed` flag (QA MAJ-1). It is now class (d) below. The eleventh marker moved to
#   the R3-2 legacy-pending diagnostic in cmd_dispatch, which reads the same field, treats
#   `unknown` as empty in the same way, and is the surface that now tells the operator
#   which rows `--supersede` is leaving open.
#
#   CALLBACK BINDERS (5).  Strict equality with NO truthiness short-circuit. They tie
#   ONE callback to ONE specific pending. They are NOT legacy filters and MUST NOT be
#   normalised: doing so alters callback-admission semantics. A change that greps for
#   `session` and "fixes them all" breaks the binders, and this half of the count is
#   what catches it.
#
#   R2 (fix-plan §R2-3): COUNTING ALONE COULD NOT DELIVER GUARANTEE 1. An EIGHTH reader
#   added with no marker changed NEITHER count, so the copy-forward mechanism the
#   diagnosis names as the actual recurrence path went undetected — four such readers
#   shipped while this test stayed green. D1 now ENUMERATES: every line that reads a log
#   ROW's `session` field must be one of
#     (a) NORMALISED — `# LEGACY-SENTINEL` on the read line or within the two lines below
#         it (the normalisation always sits directly under the read);
#     (b) a strict callback BINDER — the `str(...) ==` / `!=` form above; or
#     (c) the ONE deliberate truthiness exclusion, in
#         `_callback_selected_pending_superseded`: `str(e.get('session') or '') and …`,
#         which carries no equality operator and is neither reader nor binder; or
#     (d) the ONE deliberate NON-normalisation, `_sup_pendings` (fix-plan §R3-1). Keyed on
#         a literal unique to that heredoc — `supersede is restricted to one owned open
#         pending` — and NOT on the read line's shape, because `_parked_pending_select`
#         carries a byte-identical read line and MUST keep failing if its own marker is
#         ever removed. Check (a) runs first, so a marked site can never fall through here.
#     (e) the cmd_supersede_dead ownership test (command-center-end-session). It decides
#         which open rows a PROVEN-DEAD incarnation owns. A row whose session is empty or the
#         `unknown` sentinel is never owned there (it is reported `LEFT owner-unknown`), so it
#         is strict by design and must not be normalised. Keyed on the literal
#         `supersede-dead ownership is strict equality` within six lines of the read.
#   Anything else FAILS, naming the bin/forge-bridge line. A row is bound to `e` or
#   `entry` at every site; `hdr.get` / `cb.get` / `doc.get` / `d.get` / `h.get` / `r.get`
#   read callback headers, journal docs and lock holders — not rows — and are out of
#   scope by construction. `\b` is deliberately avoided (BSD grep).
_sl_norm=$(grep -c '# LEGACY-SENTINEL' "$BRIDGE")
_sl_bind=$(grep -cE "str\((e|cb)\.get\('session'\) or ''\) *[!=]=" "$BRIDGE")
_sl_unclassified=""
for _sl_n in $(grep -nE "(^|[^A-Za-z0-9_])(e|entry)\.get\([\"']session[\"']" "$BRIDGE" | cut -d: -f1); do
    _sl_src="$(sed -n "${_sl_n}p" "$BRIDGE")"
    printf '%s\n' "$_sl_src" | grep -qE "str\((e|cb)\.get\('session'\) or ''\) *[!=]=" && continue   # (b) binder
    printf '%s\n' "$_sl_src" | grep -qF "str(e.get('session') or '') and " && continue               # (c) listed exclusion
    sed -n "${_sl_n},$((_sl_n+2))p" "$BRIDGE" | grep -q '# LEGACY-SENTINEL' && continue              # (a) normalised
    sed -n "${_sl_n},$((_sl_n+10))p" "$BRIDGE" | grep -qF 'supersede is restricted to one owned open pending' && continue  # (d) _sup_pendings
    sed -n "${_sl_n},$((_sl_n+6))p" "$BRIDGE" | grep -qF 'supersede-dead ownership is strict equality' && continue  # (e) cmd_supersede_dead
    _sl_unclassified="$_sl_unclassified $_sl_n"
done
if [ "$_sl_norm" = 11 ] && [ "$_sl_bind" = 5 ] && [ -z "$_sl_unclassified" ]; then
    ok "T-SESSION-LOCKSTEP every row-session reader is normalised, a binder, or one of the three listed exclusions (11 markers / 5 binders)"
else
    bad "T-SESSION-LOCKSTEP normalisers=$_sl_norm (want 11) binders=$_sl_bind (want 5) UNCLASSIFIED readers at bin/forge-bridge lines:${_sl_unclassified:- none}. The classes are NOT interchangeable: legacy-permissive READERS must treat 'unknown' as empty (cmd_log stamps it); the 5 callback BINDERS bind one callback to one pending by strict equality and must NEVER be normalised. Added a reader? Mark its normalisation '# LEGACY-SENTINEL' and bump 11. Added a binder? Bump 5. Deliberately excluding a site? Add it to class (c)/(d)/(e) above WITH a comment saying why. Do not 'fix them all'."
fi

# ---- C2 · T-CWD-DOC: the withdrawn cwd-independence promise (source + help scan) ----
# #27 residual B was a LIVE PROMISE with no enforcement behind it: two surfaces said the
# no-tmux commands "work from any directory" while `.dev` resolved against the current
# one. C2 withdraws the promise; C3 makes the replacement contract executable. This test
# pins BOTH halves of the surface, plus the R23-LOCKSTEP coupling — sites 6-7 of that
# assertion require every LOCKED stage name to appear in the bridge file AND in the help
# output, so a future edit to these two lines must not drop one.
"$BRIDGE" help > "$WORK/cwd-help.txt" 2>&1
_cwd_hdr="$(sed -n '30,52p' "$BRIDGE")"
_cwd_help="$(cat "$WORK/cwd-help.txt")"
_cwd_err=""
printf '%s' "$_cwd_hdr"  | grep -qi 'work from any directory' && _cwd_err="$_cwd_err header-still-promises-any-directory"
printf '%s' "$_cwd_help" | grep -qi 'work from any directory' && _cwd_err="$_cwd_err help-still-promises-any-directory"
printf '%s' "$_cwd_hdr"  | grep -qi 'project root'            || _cwd_err="$_cwd_err header-omits-project-root"
printf '%s' "$_cwd_help" | grep -qi 'PROJECT ROOT'            || _cwd_err="$_cwd_err help-omits-project-root"
# The signal trio is governed by the same two surfaces (header :35-47, help block), so
# withdrawing the promise there covers them — but all three names must SURVIVE the edit.
for _sg in signal check-signals clear-signals; do
  printf '%s' "$_cwd_hdr"  | grep -q -- "$_sg" || _cwd_err="$_cwd_err header-lost-$_sg"
  printf '%s' "$_cwd_help" | grep -q -- "$_sg" || _cwd_err="$_cwd_err help-lost-$_sg"
done
# R23-LOCKSTEP sites 6-7 coupling: every locked stage name still present in both.
_cwd_locked="$(python3 -c "
import json,sys
caps=json.load(open('$ROOT/config/codex-forge-runtime.json'))['stage_capabilities']
print(' '.join(sorted(s for s,c in caps.items() if c in ('commit','live-qa'))))")"
for _ls in $_cwd_locked; do
  grep -q -- "$_ls" "$BRIDGE"            || _cwd_err="$_cwd_err bridge-lost-locked-$_ls"
  grep -q -- "$_ls" "$WORK/cwd-help.txt" || _cwd_err="$_cwd_err help-lost-locked-$_ls"
done
[ -z "$_cwd_err" ] \
  && ok "T-CWD-DOC both surfaces withdraw the any-directory promise, state the project-root rule, and keep every stage name" \
  || bad "T-CWD-DOC$_cwd_err"

# ---- D6 · T-CWD-LOCKSTEP: guard-insertion lockstep (source scan) ----
# Match the count to the guarded command inventory and trace each guard to its own body.
python3 - "$BRIDGE" <<'PY' && ok "T-CWD-LOCKSTEP the containment guard is defined once and called in each guarded command" || bad "T-CWD-LOCKSTEP (see above)"
import re, sys
src = open(sys.argv[1]).read()
lines = src.splitlines()
errs = []

defs = [i for i, l in enumerate(lines) if l.startswith('_require_root_cwd() {')]
if len(defs) != 1:
    errs.append("_require_root_cwd must be DEFINED exactly once, found %d" % len(defs))

calls = [i for i, l in enumerate(lines) if '_require_root_cwd' in l and not l.startswith('_require_root_cwd() {')]
# Comment lines that merely NAME the helper are not call sites.
calls = [i for i in calls if re.match(r'\s*_require_root_cwd\s', lines[i])]
# Per-command containment: match each function through its top-level closing brace or subshell.
COMMANDS = ["cmd_send", "cmd_log", "cmd_log_response", "cmd_context", "cmd_set_context",
            "cmd_dispatch", "cmd_handoff", "cmd_park", "cmd_park_resolve", "cmd_add_note",
            "cmd_signal", "cmd_clear_signals"]
if len(calls) != len(COMMANDS):
    errs.append("expected %d _require_root_cwd calls, found %d at lines %s"
                % (len(COMMANDS), len(calls), [i + 1 for i in calls]))

for name in COMMANDS:
    start = None
    for i, l in enumerate(lines):
        if l.startswith(name + "() {"):
            start = i
            break
    if start is None:
        errs.append("%s: function definition not found" % name)
        continue
    end = None
    for j in range(start + 1, len(lines)):
        if lines[j] in ("}", "); }"):
            end = j
            break
    if end is None:
        errs.append("%s: no terminating }" % name)
        continue
    body = "\n".join(lines[start:end])
    if not re.search(r'^\s*_require_root_cwd\s', body, re.M):
        errs.append("%s: no _require_root_cwd call in its body" % name)

# cmd_log_response is a substring-prefix hazard: cmd_log's own scan must not credit it.
for e in errs:
    print("  T-CWD-LOCKSTEP: " + e, file=sys.stderr)
sys.exit(1 if errs else 0)
PY

# ---- T-SKILL-SCRUB: standing gate for the entire publication tree ----
python3 "$ROOT/lib/forge_scrub.py" --publication  \
    && ok "T-SKILL-SCRUB publication inventory has no detected leaks"  \
    || bad "T-SKILL-SCRUB publication inventory has a path or private-name hit"
python3 "$ROOT/tests/forge-bridge/test_fresh_publication.py"  \
    && ok "T-SKILL-SCRUB scanner and issue-sync fixture checks"  \
    || bad "T-SKILL-SCRUB scanner or issue-sync fixture check failed"

# ---- #77b · the operator's answer joins the question it answered (T-ANS-*) ----
_ans_err=""
_ans_fwd="$(sed -n '/answer lifecycle (Phase B/,/^    fi$/p' "$ROOT/bin/forge")"
printf '%s' "$_ans_fwd" | grep -q 'FORGE_ANS_TEXT' || _ans_err="$_ans_err answer-text-not-passed-in"
printf '%s' "$_ans_fwd" | grep -q 'rec\["answer"\]' || _ans_err="$_ans_err no-answer-field"
printf '%s' "$_ans_fwd" | grep -q 'rec\["answer_sha256"\]' || _ans_err="$_ans_err no-answer_sha256"
printf '%s' "$_ans_fwd" | grep -q 'rec\["answered_at"\]' || _ans_err="$_ans_err no-answered_at"
printf '%s' "$_ans_fwd" | grep -q '0o600' || _ans_err="$_ans_err archive-not-0600"
# The enrichment must come AFTER the atomic claim, never instead of it: os.replace(src,arch)
# IS the exactly-once gate, and reordering would reopen the double-answer race.
_ans_ci="$(printf '%s' "$_ans_fwd" | grep -n 'os.replace(src, arch)' | head -1 | cut -d: -f1)"
_ans_ai="$(printf '%s' "$_ans_fwd" | grep -n 'rec\["answer"\]' | head -1 | cut -d: -f1)"
{ [ -n "$_ans_ci" ] && [ -n "$_ans_ai" ] && [ "$_ans_ai" -gt "$_ans_ci" ]; } \
  || _ans_err="$_ans_err enrichment-not-after-claim"
# The sha256 must be over the RAW text, so it stays comparable with instruction_sha256,
# which is also over raw.
printf '%s' "$_ans_fwd" | grep -q 'hashlib.sha256(_ans.encode' || _ans_err="$_ans_err sha-not-over-raw"
[ -z "$_ans_err" ] \
  && ok "T-ANS-PERSIST the --answers claim block records answer / answer_sha256 / answered_at at 0600, after the atomic claim" \
  || bad "T-ANS-PERSIST:$_ans_err"

# T-D1-NO-PHANTOM-ANSWER  NEGATIVE, and deliberately so. forge-bridge log-response archives
# asks via _archive_resolved_asks — a DIFFERENT binary and a different path. An ask archived
# there closed because the STAGE ENDED, not because the operator answered, so writing an
# `answer` field there would fabricate a ruling that never happened. Written to hold whether
# or not T-D1-ARCHIVE-ON-CLOSE itself passes.
_d1p="$(sed -n '/_archive_resolved_asks/,/^}$/p' "$ROOT/bin/forge-bridge")"
if printf '%s' "$_d1p" | grep -qE '"answer"|answer_sha256|answered_at'; then
  bad "T-D1-NO-PHANTOM-ANSWER the log-response archive path writes an answer field — an ask closed because its STAGE ended was never answered by anyone"
else
  ok "T-D1-NO-PHANTOM-ANSWER the log-response archive path records no answer (only the --answers path does)"
fi

# T-ANS-NO-FOURTH-REDACT  Step 90 stores the answer UNREDACTED, and one of its three reasons
# is that a fourth copy of the SECRETS/KV pair would break a live three-copy lockstep
# (bin/forge x2, bin/forge-cc-hook x1). A justification that rests on a count is only a
# justification while something counts it. If a shared redaction helper is ever introduced —
# which is the right long-term fix, because it would protect the raw payload file too — this
# assertion is what tells you to revisit Step 90's decision rather than silently keep it.
_red_n="$(python3 "$P0_HELPER" inventory "$ROOT" 2>&1)"; _red_rc=$?
[ "$_red_rc" = 0 ] && [ "$_red_n" = 3 ] \
  && ok "T-ANS-NO-FOURTH-REDACT tracked executable inventory has exactly 3 copies" \
  || bad "T-ANS-NO-FOURTH-REDACT $_red_n"

# ---- C9 · T-DRIFT-INVENTORY: --check-drift answers BOTH inventory questions ----
# The old drift loop globbed skills/*/ and was therefore blind to a missing skill BY
# CONSTRUCTION. This is the GENERIC re-expression of the archived "real-home
# reconciliation" rule the runner addendum requires: it asserts against a SYNTHETIC HOME
# and contains no machine-specific absolute path, because this repo is public.
_di="$WORK/driftinv"; mkdir -p "$_di"
_di_out="$(cd "$ROOT" && HOME="$_di" FORGE_CONFIG_DIR="$_di/.config/forge" ./install.sh --check-drift 2>&1 || true)"
_di_err=""
for _n in fix-reproducer adversarial-investigate adversarial-fix-plan fix-plan-reviewer adversarial-fix-qa; do
  printf '%s' "$_di_out" | grep -q "skills/$_n — not installed" || _di_err="$_di_err missing-not-installed-line-for-$_n"
done
# Reverse half: a skills/<x>/ absent from SKILL_NAMES must be REPORTED. It installs (that
# loop is still a glob) but never uninstalls, because both uninstall loops walk
# SKILL_NAMES — a silent one-way door.
# NOT a dot-name: `skills/*/` is a plain glob and bash leaves dotglob OFF, so a
# `.driftprobe` directory would be invisible to the very loop under test and the probe
# would pass vacuously.
mkdir -p "$ROOT/skills/driftprobe-tmp"
printf 'probe\n' > "$ROOT/skills/driftprobe-tmp/SKILL.md"
_di_rev="$(cd "$ROOT" && HOME="$_di" FORGE_CONFIG_DIR="$_di/.config/forge" ./install.sh --check-drift 2>&1 || true)"
rm -rf "$ROOT/skills/driftprobe-tmp"
printf '%s' "$_di_rev" | grep -q 'NOT declared in SKILL_NAMES' || _di_err="$_di_err reverse-check-silent"
# --check-drift is a READ-ONLY report. It must mutate nothing under the synthetic HOME.
[ -z "$(find "$_di" -mindepth 1 2>/dev/null)" ] || _di_err="$_di_err check-drift-mutated-HOME"
[ -z "$_di_err" ] \
  && ok "T-DRIFT-INVENTORY --check-drift reports declared-but-absent AND present-but-undeclared, and mutates nothing" \
  || bad "T-DRIFT-INVENTORY:$_di_err"

# ---- 77a · stage-prompt vendoring: inventory, drift, synthetic preamble, render ----
# All 29 stage prompts used to live ONLY in an untracked, machine-local, installer-
# unmanaged directory: `git ls-files` returned 0 and install.sh managed none of them, so
# a prompt edit could not be reviewed in a PR, reach a second machine, or be drift-
# checked. 27 are now vendored under prompts/. `env-fix` and `qa-live-retry` are
# deliberately NOT vendored (they embed another project's fixtures and a plaintext
# credential — #79) and `_preamble` never can be (it is synthetic). Both exclusions are
# pinned below so neither can be quietly undone.

# T-PROMPT-INVENTORY · the three static inventory directions, plus both exclusions.
python3 - "$ROOT" <<'PY' && ok "T-PROMPT-INVENTORY every stage prompt and include ships, the declared inventory agrees both ways, and both exclusions hold" || bad "T-PROMPT-INVENTORY (see above)"
import pathlib, re, sys
root = pathlib.Path(sys.argv[1])
errs = []

def bash_array(text, name):
    # `[^)]*`, not a `^\)` range: two of the three arrays are single-line, so anchoring
    # the closing paren to a line start silently matches nothing and every downstream
    # check degrades to a vacuous pass. None of these arrays contains a paren.
    m = re.search(r'^%s=\(([^)]*)\)' % re.escape(name), text, re.S | re.M)
    if not m:
        return None
    body = re.sub(r'#.*', '', m.group(1))
    return set(re.findall(r'[A-Za-z_][A-Za-z0-9_-]*', body))

inst = (root / "install.sh").read_text()
declared    = bash_array(inst, "PROMPT_NAMES")
synthetic   = bash_array(inst, "SYNTHETIC_PROMPTS")
quarantined = bash_array(inst, "UNVENDORABLE_PROMPTS")
for nm, val in (("PROMPT_NAMES", declared), ("SYNTHETIC_PROMPTS", synthetic),
                ("UNVENDORABLE_PROMPTS", quarantined)):
    if not val:
        errs.append("install.sh: %s array not found or empty" % nm)
declared, synthetic, quarantined = declared or set(), synthetic or set(), quarantined or set()

pdir = root / "prompts"
shipped = {p.stem for p in pdir.glob("*.txt")} if pdir.is_dir() else set()
if not shipped:
    errs.append("prompts/ ships no .txt files at all")

# 1 — every stage bin/forge-watch can dispatch has a prompt, except the quarantined ones.
watch = (root / "bin/forge-watch").read_text()
m = re.search(r'^STAGE_SKILL = \{(.*?)^\}', watch, re.S | re.M)
if not m:
    errs.append("bin/forge-watch: STAGE_SKILL map not found")
else:
    stages = set(re.findall(r"'([a-z][a-z0-9-]*)'\s*:", m.group(1)))
    if not stages:
        errs.append("bin/forge-watch: STAGE_SKILL parsed empty")
    for s in sorted(stages - quarantined):
        if not (pdir / (s + ".txt")).is_file():
            errs.append("STAGE_SKILL names stage '%s' but prompts/%s.txt does not exist "
                        "(bin/forge-bridge renders that path on every dispatch)" % (s, s))

# 2 — every include a vendored prompt asks for resolves inside prompts/. `_preamble` is
# exempt BY NAME: resolve_include returns it before touching disk.
INC = re.compile(r'<<<INCLUDE\s+(\S+?)\s*>>>')
for p in sorted(pdir.glob("*.txt")):
    for name in INC.findall(p.read_text()):
        if name in synthetic:
            continue
        if not (pdir / (name + ".txt")).is_file():
            errs.append("prompts/%s includes '%s' but prompts/%s.txt does not exist "
                        "(the render would exit 2)" % (p.name, name, name))

# 3 — declared inventory agrees with what ships, both ways.
for s in sorted(shipped - declared):
    errs.append("prompts/%s.txt ships but is absent from install.sh PROMPT_NAMES "
                "(it would never install and never uninstall)" % s)
for s in sorted(declared - shipped):
    errs.append("install.sh PROMPT_NAMES declares '%s' but prompts/%s.txt does not exist" % (s, s))

# 4 — both exclusions hold. A synthetic or quarantined prompt must never be vendored;
# vendoring _preamble.txt would shadow the synthetic value and silently change every
# prompt that includes it, and vendoring the other two would publish a credential to a
# PUBLIC repo, which a `git revert` does not undo.
for s in sorted((synthetic | quarantined) & shipped):
    errs.append("prompts/%s.txt exists but %s is excluded by name in install.sh — "
                "it must NOT be vendored" % (s, s))
for s in sorted((synthetic | quarantined) & declared):
    errs.append("install.sh PROMPT_NAMES declares '%s', which is on an exclusion list" % s)
if not (synthetic & {"_preamble"}):
    errs.append("install.sh SYNTHETIC_PROMPTS no longer excludes _preamble")
if not (synthetic & {"_operator_constraints"}):
    errs.append("install.sh SYNTHETIC_PROMPTS no longer excludes _operator_constraints — "
                "it is rendered PER SLUG from .dev/proposals/<slug>/constraints.yml, so a "
                "real _operator_constraints.txt would not merely shadow a synthetic, it "
                "would substitute STALE, SLUG-BLIND text for live operator constraints in "
                "every carrier prompt. Every carrier's render would also stop resolving it")
if quarantined != {"env-fix", "qa-live-retry"}:
    errs.append("install.sh UNVENDORABLE_PROMPTS changed from {env-fix, qa-live-retry} "
                "to %s — if #79 is fixed, vendor them and update this test together"
                % sorted(quarantined))

for e in errs:
    print("  T-PROMPT-INVENTORY: " + e, file=sys.stderr)
sys.exit(1 if errs else 0)
PY

# T-PROMPT-DRIFT · both live directions under a SYNTHETIC HOME, mutating nothing real.
_dp="$WORK/promptdrift"; mkdir -p "$_dp/.config/forge/prompts"
_dp_env() { HOME="$_dp" FORGE_CONFIG_DIR="$_dp/.config/forge" ./install.sh --check-drift 2>&1; }
_dp_err=""
# Forward · declared-but-absent: nothing installed, so every declared prompt is reported.
_dp_out="$(cd "$ROOT" && _dp_env || true)"
_dp_declared="$(printf '%s' "$_dp_out" | grep -c 'prompts/.*— not installed' || true)"
# 28 since #77b added prompts/_constraint_check.txt to PROMPT_NAMES. The bound is `-ge`, so
# a stale floor still passes — which is exactly why it must be raised with the inventory
# rather than left behind it.
[ "$_dp_declared" -ge 28 ] || _dp_err="$_dp_err declared-but-absent-reported-only-$_dp_declared"
# Files shadowing synthetic includes must be reported, never loaded.
printf 'x\n' > "$_dp/.config/forge/prompts/_preamble.txt"
printf 'x\n' > "$_dp/.config/forge/prompts/_operator_constraints.txt"
_dp_out="$(cd "$ROOT" && _dp_env || true)"
for _synthetic in _preamble _operator_constraints; do
  printf '%s' "$_dp_out" | grep -q "prompts/$_synthetic.txt .*shadows a synthetic include" \
    || _dp_err="$_dp_err synthetic-shadow-silent:$_synthetic"
done
rm -f "$_dp/.config/forge/prompts/_preamble.txt" "$_dp/.config/forge/prompts/_operator_constraints.txt"
# Reverse · present-but-undeclared: an untracked live .txt MUST be reported.
printf 'probe\n' > "$_dp/.config/forge/prompts/driftprobe-tmp.txt"
_dp_out="$(cd "$ROOT" && _dp_env || true)"
printf '%s' "$_dp_out" | grep -q 'prompts/driftprobe-tmp.txt — present in the live prompts directory but NOT tracked' \
  || _dp_err="$_dp_err live-undeclared-silent"
# The exclusion (#79): both quarantined files, planted live, must NOT be reported at all.
# Without this the drift report names them on every run forever, which is why they are
# excluded BY NAME rather than by a glob.
printf 'x\n' > "$_dp/.config/forge/prompts/env-fix.txt"
printf 'x\n' > "$_dp/.config/forge/prompts/qa-live-retry.txt"
_dp_out="$(cd "$ROOT" && _dp_env || true)"
printf '%s' "$_dp_out" | grep -qE 'prompts/(env-fix|qa-live-retry)\.txt' \
  && _dp_err="$_dp_err quarantined-pair-reported"
# And they must not have been vendored in the first place.
for _q in env-fix qa-live-retry; do
  [ -f "$ROOT/prompts/$_q.txt" ] && _dp_err="$_dp_err vendored-$_q"
done
[ -f "$ROOT/prompts/_preamble.txt" ] && _dp_err="$_dp_err vendored-_preamble"
# Reverse (repo) · a prompts/*.txt absent from PROMPT_NAMES MUST be reported: a new
# unmanaged prompt cannot be allowed to pass silently. NOT a dot-name — `prompts/*.txt`
# is a plain glob and bash leaves dotglob OFF, so a dot-file would be invisible to the
# very loop under test and the probe would pass vacuously.
printf 'probe\n' > "$ROOT/prompts/driftprobe-tmp.txt"
_dp_out="$(cd "$ROOT" && _dp_env || true)"
rm -f "$ROOT/prompts/driftprobe-tmp.txt"
printf '%s' "$_dp_out" | grep -q 'prompts/driftprobe-tmp.txt — present in the repo but NOT declared in PROMPT_NAMES' \
  || _dp_err="$_dp_err repo-undeclared-silent"
# --check-drift is READ-ONLY: it must not add, remove or alter anything under the
# synthetic HOME. Compare a full manifest, not just emptiness — files were planted above.
_dp_before="$WORK/promptdrift-before.txt"; _dp_after="$WORK/promptdrift-after.txt"
( cd "$_dp" && find . -type f -exec cksum {} \; | sort ) > "$_dp_before"
_dp_out="$(cd "$ROOT" && _dp_env || true)"
( cd "$_dp" && find . -type f -exec cksum {} \; | sort ) > "$_dp_after"
cmp -s "$_dp_before" "$_dp_after" || _dp_err="$_dp_err check-drift-mutated-HOME"
[ -z "$_dp_err" ] \
  && ok "T-PROMPT-DRIFT --check-drift reports declared-but-absent, live-undeclared and repo-undeclared, stays silent on the #79 pair, and mutates nothing" \
  || bad "T-PROMPT-DRIFT:$_dp_err"

# The two renderer tests below drive the REAL renderer out of bin/forge-bridge via the
# FNS extraction idiom, so they cannot drift from the shipped code. dispatch --dry-run is
# not usable here: it refuses on session identity outside a forge pane.
PFNS="$WORK/prompt-fns.sh"
# _render_operator_constraints is extracted TOO: _render_template calls it, and an
# extraction that omits it yields rc 127 and a `render-failed:` for every carrier prompt
# with a diagnostic that points nowhere near the cause. That function deliberately uses a
# literal '.dev' rather than $DEV_DIR precisely so it survives this isolation.
sed -n '/^_render_preamble()/,/^}$/p; /^_render_operator_constraints()/,/^}$/p; /^_render_template()/,/^}$/p; /^_stage_assets()/,/^}$/p' "$BRIDGE" > "$PFNS"
bash -n "$PFNS" && ok "T-PROMPT-EXTRACT renderer extraction parses" || bad "T-PROMPT-EXTRACT renderer extraction does not parse"
# shellcheck disable=SC1090
. "$PFNS"
_forge_sibling_bin() { printf '%s/bin/forge\n' "$ROOT"; }
export FORGE_CLAUDE_SKILLS_DIR="$ROOT/skills"
export FORGE_CODEX_SKILLS_DIR="$ROOT/codex-skills"
export FORGE_DIGESTS_DIR="$ROOT/digests"
_pr_root="$WORK/prompt-root"; mkdir -p "$_pr_root/.claude"
cat > "$_pr_root/.claude/forge-project.yml" <<'YML'
project:
  name: promptprobe
services:
  backend:
    working_dir: "."
    port: 8123
YML
# 77b: every non-`_` prompt now carries <<<INCLUDE _operator_constraints>>>, which is a
# SYNTHETIC rendered per slug from .dev/proposals/<slug>/constraints.yml and which FAILS
# CLOSED (exit 2) when that ledger is missing, unparseable or schema-invalid. Without a
# real ledger here every carrier prompt reports `render-failed:` — so the fixture plants
# one, and the render test therefore EXERCISES the synthetic rather than routing around
# it. Slug `rslug` matches the slug the loop below renders with.
mkdir -p "$_pr_root/.dev/proposals/rslug"
cat > "$_pr_root/.dev/proposals/rslug/constraints.yml" <<'YML'
schema: forge-constraints/1
constraints:
  - id: C1
    source: operator
    verbatim: "nothing is filtered out on the tool's own initiative"
    source_ref: "chat"
    asked_about: "the detail view"
    principle: "the tool advises, the operator decides"
    binds: "every list and render path, not only the one the question named"
    scope: user-visible
    check: "reach the surface through every entry path and assert no row is withheld"
    status: OPEN
  - id: C2
    source: derived
    verbatim: null
    source_ref: "measurement, round 2"
    rederive: "printf 'probe\\n'"
    principle: "the live row shape is the one the producer mints unconditionally"
    scope: internal
    check: "run rederive and compare before citing this row"
    status: OPEN
YML

# T-PROMPT-PREAMBLE · _preamble stays synthetic, and an ordinary miss still fails closed.
_pp_err=""
FORGE_PROMPTS_DIR="$ROOT/prompts"
_pp_tmpl="$WORK/pp-tmpl.txt"; printf '<<<INCLUDE _preamble>>>\nBODY {slug}\n' > "$_pp_tmpl"
_pp_out="$(_render_template "$_pp_tmpl" pp-slug coding claude-opus 1 "$_pr_root" 2>&1)"; _pp_rc=$?
[ "$_pp_rc" -eq 0 ] || _pp_err="$_pp_err preamble-render-rc=$_pp_rc"
# The preamble is GENERATED from forge-project.yml, so its content proves the synthetic
# path ran — no _preamble.txt exists anywhere for it to have been read from.
printf '%s' "$_pp_out" | grep -Fq "Environment: use the project's environment as its README describes." \
  || _pp_err="$_pp_err preamble-text-missing"
printf '%s' "$_pp_out" | grep -q "Working directory: $_pr_root" || _pp_err="$_pp_err preamble-not-project-specific"
printf '%s' "$_pp_out" | grep -q 'Backend port: 8123' || _pp_err="$_pp_err preamble-not-from-yml"
[ -f "$ROOT/prompts/_preamble.txt" ] && _pp_err="$_pp_err _preamble.txt-exists"
# An ORDINARY missing include must still fail closed: stderr message + exit 2. This is the
# behaviour C4 forbids vendoring from changing.
_pp_miss="$WORK/pp-miss.txt"; printf '<<<INCLUDE _no_such_include>>>\n' > "$_pp_miss"
_pp_mout="$(_render_template "$_pp_miss" pp-slug coding claude-opus 1 "$_pr_root" 2>&1)"; _pp_mrc=$?
[ "$_pp_mrc" -eq 2 ] || _pp_err="$_pp_err missing-include-rc=$_pp_mrc-not-2"
printf '%s' "$_pp_mout" | grep -q 'ERROR: include not found: _no_such_include' \
  || _pp_err="$_pp_err missing-include-message-changed"
[ -z "$_pp_err" ] \
  && ok "T-PROMPT-PREAMBLE _preamble still resolves synthetically from forge-project.yml, and an ordinary missing include still exits 2" \
  || bad "T-PROMPT-PREAMBLE:$_pp_err"

# T-PROMPT-RENDER · all declared provider routes render deterministically.
_prr_err=""; _prr_n=0
for _t in "$ROOT"/prompts/*.txt; do
  [ -f "$_t" ] || continue
  _prr_n=$((_prr_n+1))
  FORGE_PROMPTS_DIR="$ROOT/prompts"
  _prr_stage="$(basename "$_t" .txt)"
  _prr_providers="$(python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1]))["stages"].get(sys.argv[2], {}).get("providers", ["claude"])))' "$ROOT/config/orchestrator-assets.json" "$_prr_stage")"
  for _prr_provider in $_prr_providers; do
    _prr_roster=claude-opus,claude-sonnet,codex-a,codex-b
    if [ "$_prr_stage:$_prr_provider" = review:claude ]; then
      _prr_roster=claude-opus,claude-sonnet
    fi
    _prr_a="$(dispatch_roster="$_prr_roster" _render_template "$_t" rslug "$_prr_stage" "$_prr_provider" 1 "$_pr_root" 2>/dev/null)" \
      || { _prr_err="$_prr_err render-failed:$_prr_stage:$_prr_provider"; continue; }
    _prr_b="$(dispatch_roster="$_prr_roster" _render_template "$_t" rslug "$_prr_stage" "$_prr_provider" 1 "$_pr_root" 2>/dev/null)"
    [ "$_prr_a" = "$_prr_b" ] || _prr_err="$_prr_err nondeterministic:$_prr_stage:$_prr_provider"
  done
done
[ "$_prr_n" -ge 27 ] || _prr_err="$_prr_err rendered-only-$_prr_n-prompts"
[ -z "$_prr_err" ] \
  && ok "T-PROMPT-RENDER all $_prr_n vendored prompts render deterministically for every declared provider" \
  || bad "T-PROMPT-RENDER:$_prr_err"

# ---- #77b · the _operator_constraints synthetic (T-OC-SYNTHETIC) ----
# Drives the REAL _render_operator_constraints out of $PFNS, so it cannot drift from the
# shipped code. The synthetic's ONLY job is to fail CLOSED: _preamble returns empty on a
# miss because a project without forge-project.yml is a legitimate state, but a stage about
# to run WITHOUT the operator's words is #77's failure verbatim. Each shape below is a
# different way a ledger can be wrong, and every one must exit 2.
_oc_root="$WORK/oc-root"; mkdir -p "$_oc_root/.dev/proposals/ocslug"
_oc_led="$_oc_root/.dev/proposals/ocslug/constraints.yml"
_oc_err=""
_oc_case(){  # <label> <expect-rc>  — ledger content already written
  local _l="$1" _want="$2" _out _rc
  _out="$(_render_operator_constraints "$_oc_root" ocslug 2>&1)"; _rc=$?
  [ "$_rc" = "$_want" ] || _oc_err="$_oc_err $_l:rc=$_rc-want-$_want"
  printf '%s' "$_out"
}
# 1 · missing file
rm -f "$_oc_led"
_oc_out="$(_oc_case missing 2)"
printf '%s' "$_oc_out" | grep -q 'constraint ledger not found' || _oc_err="$_oc_err missing-msg"
printf '%s' "$_oc_out" | grep -q 'constraints init --slug ocslug' || _oc_err="$_oc_err missing-remedy"
# 2 · unparseable YAML
printf 'schema: forge-constraints/1\nconstraints:\n  - id: [unclosed\n' > "$_oc_led"
_oc_case unparseable 2 >/dev/null
# 3 · wrong schema key
printf 'schema: nope/1\nconstraints: []\nnone_recorded_reason: r\n' > "$_oc_led"
_oc_case wrong-schema 2 >/dev/null
# 4 · a row missing a required field (no `check:`)
printf 'schema: forge-constraints/1\nconstraints:\n  - id: C1\n    source: inferred\n    principle: p\n    scope: internal\n' > "$_oc_led"
_oc_case missing-field 2 >/dev/null
# 5 · source: operator with no verbatim
printf 'schema: forge-constraints/1\nconstraints:\n  - id: C1\n    source: operator\n    principle: p\n    scope: internal\n    check: c\n' > "$_oc_led"
_oc_out="$(_oc_case operator-no-verbatim 2)"
printf '%s' "$_oc_out" | grep -q "requires a non-empty 'verbatim'" || _oc_err="$_oc_err operator-msg"
# 6 · source: derived with no rederive
printf 'schema: forge-constraints/1\nconstraints:\n  - id: C1\n    source: derived\n    principle: p\n    scope: internal\n    check: c\n' > "$_oc_led"
_oc_out="$(_oc_case derived-no-rederive 2)"
printf '%s' "$_oc_out" | grep -q "requires a non-empty 'rederive'" || _oc_err="$_oc_err derived-msg"
# 7 · empty ledger with no none_recorded_reason — silence is NOT a pass
printf 'schema: forge-constraints/1\nconstraints: []\n' > "$_oc_led"
_oc_out="$(_oc_case empty-no-reason 2)"
printf '%s' "$_oc_out" | grep -q 'none_recorded_reason' || _oc_err="$_oc_err empty-msg"
# 8 · over the 6000-byte cap
{ printf 'schema: forge-constraints/1\nconstraints:\n'
  i=1; while [ "$i" -le 40 ]; do
    printf '  - id: C%d\n    source: inferred\n    principle: "%s"\n    scope: internal\n    check: "%s"\n' \
      "$i" "$(printf 'p%.0s' $(seq 1 120))" "$(printf 'c%.0s' $(seq 1 120))"
    i=$((i+1)); done; } > "$_oc_led"
_oc_out="$(_oc_case over-cap 2)"
printf '%s' "$_oc_out" | grep -q 'over the 6000-byte cap' || _oc_err="$_oc_err cap-msg"
# 9 · POSITIVE: a valid ledger renders, and carries a NAMED, greppable ledger_hash.
cat > "$_oc_led" <<'YML'
schema: forge-constraints/1
constraints:
  - id: C1
    source: operator
    verbatim: "nothing is filtered out on the tool's own initiative"
    source_ref: "chat"
    asked_about: "the detail view"
    principle: "the tool advises, the operator decides"
    binds: "every list and render path"
    scope: user-visible
    check: "reach the surface through every entry path"
    status: OPEN
YML
_oc_out="$(_oc_case valid 0)"
printf '%s' "$_oc_out" | grep -q 'OPERATOR CONSTRAINTS' || _oc_err="$_oc_err valid-header"
printf '%s' "$_oc_out" | grep -q "nothing is filtered out on the tool's own initiative" \
  || _oc_err="$_oc_err valid-verbatim-missing"
# THE VERSION ANCHOR IS SINGLE-SOURCE (P6). cmd_dispatch reads this token back out of this
# block rather than recomputing it, which is what makes the digest a stage is SHOWN and the
# constraints_sha256 the LOG RECORDS the same number. A second canonicalisation anywhere
# would diverge silently with no oracle, so pin the token's shape here.
printf '%s' "$_oc_out" | grep -Eq 'ledger_hash: [0-9a-f]{16}' || _oc_err="$_oc_err no-ledger_hash-token"
_oc_h1="$(printf '%s' "$_oc_out" | sed -n 's/.*ledger_hash: \([0-9a-f]\{16\}\).*/\1/p' | head -1)"
# A COMMENT MUST NOT MOVE THE HASH; a VALUE MUST. That is the difference between hashing the
# canonicalised rows and hashing the file, and it is the whole reason the plan specifies rows.
printf '# a comment that changes nothing\n' >> "$_oc_led"
_oc_h2="$(_render_operator_constraints "$_oc_root" ocslug 2>&1 | sed -n 's/.*ledger_hash: \([0-9a-f]\{16\}\).*/\1/p' | head -1)"
[ "$_oc_h1" = "$_oc_h2" ] || _oc_err="$_oc_err hash-moved-on-comment"
sed -i.bak 's/the tool advises, the operator decides/the tool decides/' "$_oc_led"; rm -f "$_oc_led.bak"
_oc_h3="$(_render_operator_constraints "$_oc_root" ocslug 2>&1 | sed -n 's/.*ledger_hash: \([0-9a-f]\{16\}\).*/\1/p' | head -1)"
[ "$_oc_h1" != "$_oc_h3" ] || _oc_err="$_oc_err hash-did-not-move-on-value-change"
# 10 · THE ROLLBACK LEVER, at the render site. This is the case a guard-only lever cannot
# reach: rendering happens BEFORE cmd_dispatch's --dry-run return and before every guard, so
# a lever that existed only at the guard would be advertised in help text and be inoperative
# for exactly the situation it exists for. Do not delete this to "simplify" the renderer.
rm -f "$_oc_led"
_oc_obs="$(FORGE_CONSTRAINTS_MODE=observe _render_operator_constraints "$_oc_root" ocslug 2>&1)"; _oc_orc=$?
[ "$_oc_orc" = 0 ] || _oc_err="$_oc_err observe-rc=$_oc_orc-not-0"
printf '%s' "$_oc_obs" | grep -q 'OPERATOR CONSTRAINTS — UNAVAILABLE' || _oc_err="$_oc_err observe-no-placeholder"
_oc_bad="$(FORGE_CONSTRAINTS_MODE=enfroce _render_operator_constraints "$_oc_root" ocslug 2>&1)"; _oc_brc=$?
[ "$_oc_brc" = 2 ] || _oc_err="$_oc_err badmode-rc=$_oc_brc-not-2"
printf '%s' "$_oc_bad" | grep -q 'must be enforce|observe' || _oc_err="$_oc_err badmode-msg"
[ -z "$_oc_err" ] \
  && ok "T-OC-SYNTHETIC the ledger renderer fails closed on all eight bad shapes, renders a valid ledger with a single-source ledger_hash, and honours the observe lever at the RENDER site" \
  || bad "T-OC-SYNTHETIC:$_oc_err"

# ---- #77b · constraint-check, the closing gate (T-CCK-*) ----
# Structure, not semantics — the check_packets ambition level. It never judges whether a
# constraint is SATISFIED; it asserts that a place to record the answer exists for every
# obligation, in both directions, and that an ask-sourced quote is really a quote.
_cck_root="$WORK/cck-root"; mkdir -p "$_cck_root/.claude" "$_cck_root/.dev/proposals/cck"
cat > "$_cck_root/.claude/forge-project.yml" <<'YML'
project:
  name: cckprobe
YML
cat > "$_cck_root/.dev/proposals/cck/constraints.yml" <<'YML'
schema: forge-constraints/1
constraints:
  - id: C1
    source: operator
    verbatim: "nothing is filtered out on the tool's own initiative"
    source_ref: "ask-20990101T000000Z-abcdef"
    asked_about: "the detail view"
    principle: "the tool advises, the operator decides"
    binds: "every list and render path"
    scope: user-visible
    check: "reach the surface through every entry path"
    status: OPEN
  - id: C2
    source: inferred
    principle: "the log format does not change"
    scope: internal
    check: "diff a rendered log line before and after"
    status: OPEN
YML
# C1 cites this ask from the moment the ledger is written, so the archived record must
# exist from the start too — otherwise every report-side case below (2-6) spuriously
# trips check 5's "no archived ask record exists" before case 7 ever gets to it.
mkdir -p "$_cck_root/.dev/attention/archive"
printf '{"ask_id":"ask-20990101T000000Z-abcdef","answer":"nothing is filtered out on the tool%ss own initiative, anywhere"}\n' "'" \
  > "$_cck_root/.dev/attention/archive/ask-20990101T000000Z-abcdef.json"
_cck(){ ( cd "$_cck_root" && "$BRIDGE" constraint-check "$@" 2>&1 ); }
_cck_err=""
# 1 · checks 1-2 alone: the ledger is structurally sound.
_cck --slug cck >/dev/null 2>&1 || _cck_err="$_cck_err sound-ledger-refused"
# 2 · check 3, direction 1 — a ledger id with NO row in the report is BLOCKING. This is the
#     check_packets property: an obligation with nowhere to record the answer could never
#     have been confirmed, so the stage cannot have validated against it.
printf 'CONSTRAINT CHECK\n- C1: PASS — entry path /detail, observed all rows rendered\n' \
  > "$_cck_root/.dev/proposals/cck/report-a.md"
_cck_o="$(_cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-a.md")"
{ printf '%s' "$_cck_o" | grep -q 'C2 is in the ledger but has NO row'; } \
  || _cck_err="$_cck_err seteq-dir1-missed"
# 3 · check 3, direction 2 — an ID-SHAPED token the ledger does not have is BLOCKING…
printf 'CONSTRAINT CHECK\n- C1: PASS — entry path /detail, observed all rows rendered\n- C2: NOT-APPLICABLE — internal\n- C9: PASS\n' \
  > "$_cck_root/.dev/proposals/cck/report-b.md"
_cck_o="$(_cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-b.md")"
{ printf '%s' "$_cck_o" | grep -q "grades 'C9'"; } || _cck_err="$_cck_err seteq-dir2-missed"
# 4 · …but a PROSE token is NOT. A loose regex that blocks is a refusal waiting to fire on a
#     sentence, and a rule that fires on good writing gets routed around within a week.
printf 'CONSTRAINT CHECK\n- C1: PASS — entry path /detail, observed all rows rendered\n- C2: NOT-APPLICABLE — internal\nNote: every row above reads PASS or NOT-APPLICABLE.\n' \
  > "$_cck_root/.dev/proposals/cck/report-c.md"
_cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-c.md" >/dev/null 2>&1 \
  || _cck_err="$_cck_err prose-token-blocked"
# 5 · check 4 — a scope: user-visible PASS that names no entry path and no observed result
#     grades NOT-EXERCISED. Unit and integration evidence alone is not a walk of the product.
printf 'CONSTRAINT CHECK\n- C1: PASS — unit tests green\n- C2: NOT-APPLICABLE — internal\n' \
  > "$_cck_root/.dev/proposals/cck/report-d.md"
_cck_o="$(_cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-d.md")"
{ printf '%s' "$_cck_o" | grep -q 'names no entry path'; } || _cck_err="$_cck_err uservisible-pass-accepted"
# 6 · the executor never-PASS clause: coding/coding-fix/fix-code/qa-fix may record VIOLATED
#     or NOT-APPLICABLE only. A mechanical executor asserting a constraint HOLDS is
#     self-certification, which the bridge's evidence rule exists to prevent.
_cck_o="$(_cck --slug cck --stage coding --report "$_cck_root/.dev/proposals/cck/report-b.md")"
{ printf '%s' "$_cck_o" | grep -q 'APPLIES a plan rather than judging one'; } \
  || _cck_err="$_cck_err executor-pass-accepted"
# 7 · check 5 — the ONLY check in this design that verifies a quote rather than trusting it.
# (Archive already seeded with the correct answer above, before case 2, so cases 2-6
# don't spuriously trip check 5; re-write it here so this case reads standalone too.)
mkdir -p "$_cck_root/.dev/attention/archive"
printf '{"ask_id":"ask-20990101T000000Z-abcdef","answer":"nothing is filtered out on the tool%ss own initiative, anywhere"}\n' "'" \
  > "$_cck_root/.dev/attention/archive/ask-20990101T000000Z-abcdef.json"
printf 'CONSTRAINT CHECK\n- C1: PASS — entry path /detail, observed all rows rendered\n- C2: NOT-APPLICABLE — internal\n' \
  > "$_cck_root/.dev/proposals/cck/report-e.md"
_cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-e.md" >/dev/null 2>&1 \
  || _cck_err="$_cck_err quote-substring-refused"
printf '{"ask_id":"ask-20990101T000000Z-abcdef","answer":"do whatever seems best"}\n' \
  > "$_cck_root/.dev/attention/archive/ask-20990101T000000Z-abcdef.json"
_cck_o="$(_cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-e.md")"
{ printf '%s' "$_cck_o" | grep -q 'NOT a substring of the recorded answer'; } \
  || _cck_err="$_cck_err bad-quote-accepted"
# 8 · MIGRATION: a record archived BEFORE answer persistence shipped carries no `answer`
#     field, by construction. That is UNKNOWN, not a lie, and UNKNOWN NEVER REFUSES — the
#     same invariant every other selector in the bridge uses. Blocking here would refuse the
#     next dispatch of any slug citing an ask answered before this change landed, which is
#     the day-one cliff the separate-commit ordering exists to avoid.
printf '{"ask_id":"ask-20990101T000000Z-abcdef"}\n' \
  > "$_cck_root/.dev/attention/archive/ask-20990101T000000Z-abcdef.json"
_cck_o="$(_cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-e.md")"
if _cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-e.md" >/dev/null 2>&1 \
   && printf '%s' "$_cck_o" | grep -q 'predates answer persistence'; then :
else _cck_err="$_cck_err pre-migration-record-blocked"; fi
# 9 · …but a CITED ask that does not exist at all stays BLOCKING. Citing an ask id that was
#     never asked IS a fabrication, and it is distinguishable from case 8.
rm -f "$_cck_root/.dev/attention/archive/ask-20990101T000000Z-abcdef.json"
_cck_o="$(_cck --slug cck --stage review --report "$_cck_root/.dev/proposals/cck/report-e.md")"
{ printf '%s' "$_cck_o" | grep -q 'no archived ask record exists'; } \
  || _cck_err="$_cck_err missing-ask-accepted"
# 10 · UNKNOWN never refuses: no --stage and no --report means checks 1-2 are the whole
#      answer, and an unlocatable report is not graded rather than blocking.
_cck --slug cck >/dev/null 2>&1 || _cck_err="$_cck_err bare-check-refused"
_cck_o="$(_cck --slug cck --stage neverdispatched)"
_cck --slug cck --stage neverdispatched >/dev/null 2>&1 || _cck_err="$_cck_err unknown-refused"
[ -z "$_cck_err" ] \
  && ok "T-CCK constraint-check: set equality both ways, prose tolerated, user-visible PASS gated on a real observation, executor never-PASS, quotes verified, and UNKNOWN never refuses" \
  || bad "T-CCK:$_cck_err"

# T-CI-SCAFFOLD  `constraints init` answers the day-one cliff (R4) together with the
# separate-commit ordering. Every scaffolded row must be source: inferred / status: OPEN —
# deliberately NOT `operator`, so a scaffolded ledger is VISIBLY UNVERIFIED. A scaffold that
# minted `operator` rows would manufacture the exact false authority the mechanism prevents.
_ci_root="$WORK/ci-root"; mkdir -p "$_ci_root/.claude" "$_ci_root/.dev/proposals/cislug"
cat > "$_ci_root/.claude/forge-project.yml" <<'YML'
project:
  name: ciprobe
YML
cat > "$_ci_root/.dev/proposals/cislug/problem-statement.md" <<'MD'
# Probe
The tool must never withhold a row on its own initiative.
Rendering shall not change for pre-existing data.
MD
_ci_err=""
( cd "$_ci_root" && "$BRIDGE" constraints init --slug cislug >/dev/null 2>&1 ) || _ci_err="$_ci_err init-failed"
_ci_led="$_ci_root/.dev/proposals/cislug/constraints.yml"
[ -f "$_ci_led" ] || _ci_err="$_ci_err no-ledger-written"
grep -q '^schema: forge-constraints/1$' "$_ci_led" 2>/dev/null || _ci_err="$_ci_err no-schema"
grep -q 'source: operator' "$_ci_led" 2>/dev/null && _ci_err="$_ci_err scaffold-minted-an-operator-row"
grep -q 'source: inferred' "$_ci_led" 2>/dev/null || _ci_err="$_ci_err no-inferred-row"
grep -q 'status: OPEN' "$_ci_led" 2>/dev/null || _ci_err="$_ci_err no-open-status"
# It must be STRUCTURALLY VALID immediately: a scaffold that cannot pass constraint-check is
# not a migration path, it is a second failure.
( cd "$_ci_root" && "$BRIDGE" constraint-check --slug cislug >/dev/null 2>&1 ) || _ci_err="$_ci_err scaffold-not-valid"
# And it must refuse to overwrite: an operator-authored ledger is the artifact this whole
# change exists to protect.
( cd "$_ci_root" && "$BRIDGE" constraints init --slug cislug >/dev/null 2>&1 ) && _ci_err="$_ci_err overwrote-existing"
[ -z "$_ci_err" ] \
  && ok "T-CI-SCAFFOLD constraints init writes a structurally-valid, visibly-unverified ledger and refuses to overwrite one" \
  || bad "T-CI-SCAFFOLD:$_ci_err"

if bash "$ROOT/tests/forge-bridge/context-notes.sh"; then
    ok "T-CTX-NOTE-ROUNDTRIP special characters survive both context writers"
else
    bad "T-CTX-NOTE-ROUNDTRIP special characters survive both context writers"
fi

python3 - "$BRIDGE" <<'PY' && ok "T-D1-CALLSITE-LOCKSTEP and recorded-close wording" || bad "T-D1-CALLSITE-LOCKSTEP"
import pathlib,re,sys
t=pathlib.Path(sys.argv[1]).read_text()
assert '_archive_resolved_asks "$project_root" "$slug" "$stage" callback' in t
assert '_archive_resolved_asks "$project_root" "$slug" "$stage" park_resolve' in t
assert t.count('verify verify_decision')==2
assert 'closed via %s without an operator answer bound to it' in t
wrapper=t[t.index('_archive_resolved_asks()'):t.index('# Legacy ask carve-out')]
assert 'reconcile --root "$pr"' in wrapper and 'os.replace' not in wrapper
callback=t[t.index('cmd_callback()'):t.index('_scan_callback_candidates()')]
assert '_lifecycle_unlock\n    case "$status" in DONE|ERROR) _archive_resolved_asks "$project_root" "$slug" "$stage" callback' in callback
park=t[t.index('cmd_park_resolve()'):t.index('cmd_constraints()')]
assert '_lifecycle_unlock\n    _archive_resolved_asks "$project_root" "$slug" "$stage" park_resolve' in park
sup=t[t.index('cmd_dispatch()'):t.index('cmd_callback()')]
assert '_lifecycle_unlock\n            _archive_resolved_asks "$project_root" "$slug" "$_sup_stage" supersede' in sup
log=t[t.index('cmd_log_response()'):t.index('cmd_context()')]
assert '_archive_resolved_asks "$_ar_root" "$slug" "$target_stage_resolved" log_response' in log
for name,body in [('cmd_dispatch',sup),('cmd_callback',callback)]:
    assert '_patch_response_by_ts' in body and '_archive_resolved_asks' in body,name
assert 'response: null' in log and '_archive_resolved_asks' in log
assert 'orphan migration' in t
PY
# ---- Real-tmux section ----
if ! command -v tmux >/dev/null 2>&1; then
    not_run "tmux unavailable: real-tmux identity and mandatory ACM cells"
    echo
    printf 'forge-bridge: %d passed, %d failed, %d not run\n' "$PASS" "$FAIL" "$NOT_RUN"
    exit 1
fi

echo "== real-tmux identity core =="
# These sessions are tiled, not forge-shaped. `FORGE_LAYOUT` and the per-pane
# `@forge-worker` options are set deliberately — they are receipts for a geometry proof
# `forge-start` performs; these tests exercise identity resolution, not pane routing. Do
# NOT "fix" this by rebuilding them with the real split sequence. The only tests that
# need an unstamped session are the layout-refusal tests, which require a session
# **without** the stamps.
mk_session() {
  local s="$1" x="$2" y="$3" root="$4"
  tmux new-session -d -s "$s" -x "$x" -y "$y" -c "$root" -e FORGE_LAYOUT=2 "${FORGE_PARENT_ENV[@]}"
  local i=0
  while [ "$i" -lt 4 ]; do
    tmux split-window -d -t "$s:0" -c "$root"
    tmux select-layout -t "$s:0" tiled >/dev/null 2>&1
    i=$((i+1))
  done
  tmux set-option -p -t "$s:.0" @forge-worker claude
  tmux set-option -p -t "$s:.1" @forge-worker claude-opus
  tmux set-option -p -t "$s:.2" @forge-worker claude-sonnet
  tmux set-option -p -t "$s:.3" @forge-worker codex-a
  tmux set-option -p -t "$s:.4" @forge-worker codex-b
}
mk_session "$S1" 200 50 "$rootA"
# S1 already has five tiled panes from mk_session.
mk_session "$S2" 220 50 "$rootA"
S1P0="$(tmux display-message -p -t "$S1:0.0" '#{pane_id}')"
S2P0="$(tmux display-message -p -t "$S2:0.0" '#{pane_id}')"
sleep 1

# run_in_pane <pane-target> <name> <command string>  (command may not contain unescaped ")
run_in_pane(){
    local pane="$1" name="$2" rc; shift 2
    python3 "$P0_HELPER" run "$WORK" "$P0_EVIDENCE" "$pane" "$name" "$*"; rc=$?
    if [ "$rc" -ne 0 ]; then
        # Stop the whole bridge gate conservatively. There is no later direct tmux
        # injection, assertion or setup that can use invalid output from this pane.
        # The helper completes retained D1 before returning 124; EXIT cleanup is later.
        bad "P0 pane gate stopped: $name (harness rc=$rc); evidence=$P0_EVIDENCE"
        if [ "$name" = acmfloor-seed ]; then
            for _dependent in floor boundary force unknown family callback-stdout generation; do
                not_run "T-ACM-SEND $_dependent: floor seed has no valid marker"
            done
        fi
        not_run "remaining bridge suite: pane gate stopped at $name"
        printf 'forge-bridge: %d passed, %d failed, %d not run\n' "$PASS" "$FAIL" "$NOT_RUN"
        exit 1
    fi
}
rc_of(){ sed -n 's/^DONE_//p' "$WORK/out.$1" | tail -1; }
out_of(){ cat "$WORK/out.$1"; }
# row_state <pipeline-log> <stage> -> `open` | `closed:<response>` | `rows=<n>` | `parse-error`
# R3: every --supersede assertion below re-reads forge-log.yml and asserts on the ROW, never
# on rc alone — R2's own charge against round 1. rc is not enough post-R3 for a second reason:
# a --supersede over a legacy row is now a legitimate rc-0 dispatch that ADDS a replacement
# pending, so a bare `grep 'response: null'` would match the wrong row.
row_state(){ python3 - "$1" "$2" <<'RSPY'
import sys,yaml
try: entries=(yaml.safe_load(open(sys.argv[1])) or {}).get('entries') or []
except Exception: print('parse-error'); sys.exit(0)
rows=[e for e in entries if isinstance(e,dict) and str(e.get('stage') or '')==sys.argv[2]]
if len(rows)!=1: print('rows=%d' % len(rows)); sys.exit(0)
print('open' if rows[0].get('response') is None else 'closed:%s' % rows[0].get('response'))
RSPY
}

# T-ID-INPANE
run_in_pane "$S1:0.0" inpane "FORGE_WATCH_TRIGGER=0 $BRIDGE identity"
if [ "$(rc_of inpane)" = "0" ] && out_of inpane | grep -q "identity_state=MATCH" \
   && out_of inpane | grep -q "host_session=$S1" && out_of inpane | grep -q "target_source=host"; then
    ok "T-ID-INPANE in-pane MATCH via host probe"
else
    bad "T-ID-INPANE in-pane MATCH via host probe ($(out_of inpane | tr '\n' ' '))"
fi

# T-ID-CMD-NOEVAL (reuses inpane output)
if out_of inpane | grep -q 'host_session=' && ! out_of inpane | grep -q 'export ' && ! out_of inpane | grep -q 'eval '; then
    ok "T-ID-CMD-NOEVAL descriptor only — no export/eval in output"
else
    bad "T-ID-CMD-NOEVAL descriptor only — no export/eval in output"
fi

# T-ID-ENVMATCH
run_in_pane "$S1:0.0" envmatch "TMUX_SESSION=$S1 FORGE_WATCH_TRIGGER=0 $BRIDGE identity"
[ "$(rc_of envmatch)" = "0" ] && out_of envmatch | grep -q "identity_state=MATCH" \
    && ok "T-ID-ENVMATCH stamp==host → MATCH" \
    || bad "T-ID-ENVMATCH stamp==host → MATCH ($(out_of envmatch | tr '\n' ' '))"

# T-ID-ENVMISMATCH (the incident replay: stale env stamp ≠ live host)
run_in_pane "$S1:0.0" envmis "TMUX_SESSION=$S2 FORGE_WATCH_TRIGGER=0 $BRIDGE identity"
if [ "$(rc_of envmis)" = "3" ] && out_of envmis | grep -q "identity_state=MISMATCH" \
   && out_of envmis | grep -q "target_session=$S1"; then
    ok "T-ID-ENVMISMATCH stale stamp → MISMATCH, target stays host"
else
    bad "T-ID-ENVMISMATCH stale stamp → MISMATCH, target stays host ($(out_of envmis | tr '\n' ' '))"
fi

# T-ID-LIVESTALE (MINOR-1: TMUX_PANE pointing at a live same-root OTHER session)
run_in_pane "$S1:0.0" livestale "TMUX_SESSION=$S1 TMUX_PANE=$S2P0 FORGE_WATCH_TRIGGER=0 $BRIDGE identity"
if [ "$(rc_of livestale)" = "3" ] && out_of livestale | grep -q "identity_state=MISMATCH" \
   && out_of livestale | grep -q "host_session=$S2"; then
    ok "T-ID-LIVESTALE live-stale TMUX_PANE + stamp → MISMATCH (env corroborator)"
else
    bad "T-ID-LIVESTALE live-stale TMUX_PANE + stamp → MISMATCH ($(out_of livestale | tr '\n' ' '))"
fi

# T-ID-WRONGCHECKOUT (host rooted rootA, cwd rootB)
run_in_pane "$S1:0.0" wrongco "( cd $rootB && FORGE_WATCH_TRIGGER=0 $BRIDGE identity )"
out_of wrongco | grep -q "identity_state=MISMATCH" \
    && ok "T-ID-WRONGCHECKOUT host-root ≠ cwd-root → MISMATCH" \
    || bad "T-ID-WRONGCHECKOUT host-root ≠ cwd-root → MISMATCH ($(out_of wrongco | tr '\n' ' '))"

# T-ID-UNAVAIL (dead/invalid TMUX_PANE)
run_in_pane "$S1:0.0" unavail "TMUX_PANE=%9999 FORGE_WATCH_TRIGGER=0 $BRIDGE identity"
[ "$(rc_of unavail)" = "3" ] && out_of unavail | grep -q "identity_state=UNAVAILABLE" \
    && ok "T-ID-UNAVAIL dead TMUX_PANE → UNAVAILABLE" \
    || bad "T-ID-UNAVAIL dead TMUX_PANE → UNAVAILABLE ($(out_of unavail | tr '\n' ' '))"

# T-ID-PROBE-TARGETED (active pane ≠ caller pane; probe must resolve the CALLER)
tmux select-pane -t "$S1:0.1"
run_in_pane "$S1:0.0" probetgt "FORGE_WATCH_TRIGGER=0 $BRIDGE identity"
tmux select-pane -t "$S1:0.0"
out_of probetgt | grep -q "host_pane=$S1P0" \
    && ok "T-ID-PROBE-TARGETED resolves the CALLER's pane, not the active pane" \
    || bad "T-ID-PROBE-TARGETED resolves the CALLER's pane ($(out_of probetgt | tr '\n' ' '))"

# T-ID-NOTMUX-1 (exactly one same-root live session)
mk_session "$S3" 120 30 "$rootC"
sleep 0.5
n1out="$(cd "$rootC" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION "$BRIDGE" identity 2>&1)"; n1rc=$?
if [ "$n1rc" -eq 0 ] && printf '%s' "$n1out" | grep -q "target_source=unique-root-candidate" \
   && printf '%s' "$n1out" | grep -q "target_session=$S3"; then
    ok "T-ID-NOTMUX-1 single same-root candidate → MATCH"
else
    bad "T-ID-NOTMUX-1 single same-root candidate → MATCH (rc=$n1rc out=$n1out)"
fi

# T-CTX-SINGLE (headless, 1 same-root, real context file → renders, not the degrade)
printf 'pipeline: ctx-single-test\nnotes: []\n' > "$rootC/.dev/forge-context.$S3.yml"
ctx1="$(cd "$rootC" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION "$BRIDGE" context 2>&1)"; ctx1rc=$?
if [ "$ctx1rc" -eq 0 ] && ! printf '%s' "$ctx1" | grep -q "no active pipeline"; then
    ok "T-CTX-SINGLE headless single-session context renders"
else
    bad "T-CTX-SINGLE headless single-session context renders (rc=$ctx1rc out=$ctx1)"
fi

# Second same-root session → ambiguity cases
mk_session "$S4" 120 30 "$rootC"
sleep 0.5

# T-ID-NOTMUX-2
n2out="$(cd "$rootC" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION "$BRIDGE" identity 2>&1)"; n2rc=$?
[ "$n2rc" -eq 3 ] && printf '%s' "$n2out" | grep -q "identity_state=AMBIGUOUS" \
    && ok "T-ID-NOTMUX-2 two same-root candidates → AMBIGUOUS, exit 3" \
    || bad "T-ID-NOTMUX-2 two same-root candidates → AMBIGUOUS (rc=$n2rc out=$n2out)"

# T-CTX-DEGRADE (headless, >1 same-root → degrades, exit 0)
ctx2="$(cd "$rootC" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION FORGE_IDENTITY_ENFORCE=1 "$BRIDGE" context 2>&1)"; ctx2rc=$?
if [ "$ctx2rc" -eq 0 ] && printf '%s' "$ctx2" | grep -q "no active pipeline"; then
    ok "T-CTX-DEGRADE headless ambiguous context degrades (no refuse, enforce on)"
else
    bad "T-CTX-DEGRADE headless ambiguous context degrades (rc=$ctx2rc out=$ctx2)"
fi

# T-BG-DETACHED (no TMUX_PANE, 2 same-root, enforce → host-session refuses)
bgd="$(cd "$rootC" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION FORGE_IDENTITY_ENFORCE=1 "$BRIDGE" add-note detached-note 2>&1)"; bgdrc=$?
[ "$bgdrc" -ne 0 ] && printf '%s' "$bgd" | grep -q "identity AMBIGUOUS" \
    && ok "T-BG-DETACHED detached ambiguous mutator refused under enforce" \
    || bad "T-BG-DETACHED detached ambiguous mutator refused under enforce (rc=$bgdrc out=$bgd)"

# ---- Mutator gating (report-only vs enforce) ----
echo "== mutator gating =="

# T-ENFORCE-OFF: in-pane MISMATCH (wrong checkout) + report-only → records, proceeds
run_in_pane "$S1:0.0" enfoff "( cd $rootB && FORGE_WATCH_TRIGGER=0 FORGE_IDENTITY_ENFORCE=0 $BRIDGE log --slug mm --stage coding --from claude --to codex-a --prompt p )"
if [ "$(rc_of enfoff)" = "0" ] && [ -f "$rootB/.dev/proposals/mm/forge-log.yml" ] \
   && grep -q "state=MISMATCH" "$rootB/.dev/forge-tmp/orchestrator-events.log" 2>/dev/null; then
    ok "T-ENFORCE-OFF report-only MISMATCH mutator proceeds + IDENTITY event recorded"
else
    bad "T-ENFORCE-OFF report-only MISMATCH mutator proceeds (rc=$(rc_of enfoff))"
fi

# T-MUT-LOG / T-ENFORCE-ON: same but enforce=1 → refused + identity-mismatch event
run_in_pane "$S1:0.0" enfon "( cd $rootB && FORGE_WATCH_TRIGGER=0 FORGE_IDENTITY_ENFORCE=1 $BRIDGE log --slug mm2 --stage coding --from claude --to codex-a --prompt p )"
if [ "$(rc_of enfon)" != "0" ] && [ ! -f "$rootB/.dev/proposals/mm2/forge-log.yml" ] \
   && out_of enfon | grep -q "identity MISMATCH" \
   && grep -q "identity-mismatch:" "$rootB/.dev/forge-tmp/orchestrator-events.log" 2>/dev/null; then
    ok "T-MUT-LOG/T-ENFORCE-ON enforce MISMATCH mutator refused + identity-mismatch event"
else
    bad "T-MUT-LOG/T-ENFORCE-ON enforce MISMATCH mutator refused (rc=$(rc_of enfon) out=$(out_of enfon | tr '\n' ' '))"
fi

# T-MUT-OK: in-pane MATCH log writes the pending with the host session stamped
run_in_pane "$S1:0.0" mutok "FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug mutok --stage coding --from claude --to codex-a --prompt p"
if [ "$(rc_of mutok)" = "0" ] && grep -q "session: $S1" "$rootA/.dev/proposals/mutok/forge-log.yml" 2>/dev/null; then
    ok "T-MUT-OK in-pane MATCH log writes pending stamped with host session"
else
    bad "T-MUT-OK in-pane MATCH log writes pending (rc=$(rc_of mutok))"
fi

# T-BG-AGENT: a CHILD process of the pane (inherited TMUX_PANE) resolves the same host
printf 'pipeline: bg-agent-test\nnotes: []\n' > "$rootA/.dev/forge-context.$S1.yml"
run_in_pane "$S1:0.0" bgagent "bash -c 'FORGE_WATCH_TRIGGER=0 $BRIDGE add-note bg-agent-note-xyz'"
if [ "$(rc_of bgagent)" = "0" ] && grep -q "bg-agent-note-xyz" "$rootA/.dev/forge-context.$S1.yml" 2>/dev/null; then
    ok "T-BG-AGENT child process inherits TMUX_PANE → correct session context"
else
    bad "T-BG-AGENT child process inherits TMUX_PANE (rc=$(rc_of bgagent))"
fi

# ---- Dual-mode + cross-session validation ----
echo "== dual-mode / cross-session =="

# T-CLASS-DUAL-DEFAULT: no flags, headless, enforce → host-pane class refuses (UNAVAILABLE)
dd="$(cd "$rootD" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION FORGE_IDENTITY_ENFORCE=1 FORGE_WORKER_HYGIENE_MODE=observe "$BRIDGE" send claude x 2>&1)"; ddrc=$?
[ "$ddrc" -ne 0 ] && printf '%s' "$dd" | grep -q "identity UNAVAILABLE" \
    && ok "T-CLASS-DUAL-DEFAULT flagless send stays host-pane (refused headless)" \
    || bad "T-CLASS-DUAL-DEFAULT flagless send stays host-pane (rc=$ddrc out=$dd)"

# T-CLASS-DUAL-SEND: flags upgrade to target-scoped — headless caller proceeds under enforce
ds="$(cd "$rootA" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION FORGE_WATCH_TRIGGER=0 FORGE_IDENTITY_ENFORCE=1 FORGE_WORKER_HYGIENE_MODE=observe "$BRIDGE" send --target-session "$S2" --cross-session claude dual-ok-marker 2>&1)"; dsrc=$?
[ "$dsrc" -eq 0 ] \
    && ok "T-CLASS-DUAL-SEND validated flags upgrade send to target-scoped (proceeds)" \
    || bad "T-CLASS-DUAL-SEND validated flags upgrade send to target-scoped (rc=$dsrc out=$ds)"

# T-ID-CROSS / T-CROSS-VALID: in-pane declared cross-session send to a correctly-rooted target
run_in_pane "$S1:0.0" crossval "FORGE_WATCH_TRIGGER=0 FORGE_IDENTITY_ENFORCE=1 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --target-session $S2 --cross-session claude cross-ok-marker"
sleep 1
if [ "$(rc_of crossval)" = "0" ] && tmux capture-pane -p -t "$S2:0.0" | grep -q "cross-ok-marker"; then
    ok "T-CROSS-VALID declared cross-session send lands in the target's pane 0"
else
    bad "T-CROSS-VALID declared cross-session send lands in target (rc=$(rc_of crossval))"
fi

# T-CROSS-WRONGROOT: FORGE_TMUX_LIST claims S2 is rooted elsewhere → root validation refuses
LISTW="$WORK/tmuxlist-wrong"; printf '%s\t%s\n' "$S2" "$rootB" > "$LISTW"
run_in_pane "$S1:0.0" crosswrong "FORGE_WATCH_TRIGGER=0 FORGE_IDENTITY_ENFORCE=1 FORGE_TMUX_LIST=$LISTW FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --target-session $S2 --cross-session claude nope"
if [ "$(rc_of crosswrong)" != "0" ] && out_of crosswrong | grep -q "rooted at"; then
    ok "T-CROSS-WRONGROOT target rooted elsewhere → refused (class-3 root validation)"
else
    bad "T-CROSS-WRONGROOT target rooted elsewhere → refused (rc=$(rc_of crosswrong) out=$(out_of crosswrong | tr '\n' ' '))"
fi

# ---- Callback / terminal-close isolation ----
echo "== callback / terminal-close =="

# pending_entry <root> <slug> <stage> <to> <ts> [session] [incarnation]
pending_entry(){
    local d="$1/.dev/proposals/$2"; mkdir -p "$d"
    {
        echo "pipeline: $2"
        echo "entries:"
        echo "  - timestamp: \"$5\""
        echo "    stage: $3"
        echo "    to: $4"
        [ -n "${6:-}" ] && echo "    session: $6"
        [ -n "${7:-}" ] && echo "    incarnation: $7"
        echo "    response: null"
    } > "$d/forge-log.yml"
}

# T-CB-HEADLESS-DONE: publication requires both target session and incarnation.
pending_entry "$rootD" hdl coding codex-a "2026-07-11T00:00:00Z"
hdl_before=$(shasum -a 256 "$rootD/.dev/proposals/hdl/forge-log.yml" | awk '{print $1}')
cbh="$(cd "$rootD" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION FORGE_IDENTITY_ENFORCE=1 "$BRIDGE" callback --slug hdl --stage coding --status DONE --worker codex-a --quiet 2>&1)"; cbhrc=$?
hdl_after=$(shasum -a 256 "$rootD/.dev/proposals/hdl/forge-log.yml" | awk '{print $1}')
if [ "$cbhrc" -ne 0 ] && [ "$hdl_before" = "$hdl_after" ] \
   && [ -z "$(find "$rootD/.dev/forge-tmp/callbacks" -type f -name 'hdl-coding*.callback' -print -quit 2>/dev/null)" ]; then
    ok "T-CB-HEADLESS-DONE missing incarnation fails before callback/log mutation"
else
    bad "T-CB-HEADLESS-DONE missing incarnation fail-closed (rc=$cbhrc out=$cbh)"
fi

# T-CLOSE-ISOLATION: two same-slug/stage/to pendings for S1 and S2; close from S1 pane
d="$rootA/.dev/proposals/xiso"; mkdir -p "$d"
S1_CALLBACK_INC="$(tmux display-message -p -t "$S1:0.0" '#{session_created}')"
S2_CALLBACK_INC="$(tmux display-message -p -t "$S2:0.0" '#{session_created}')"
cat > "$d/forge-log.yml" <<EOF
pipeline: xiso
entries:
  - timestamp: "2026-07-11T00:00:01Z"
    stage: coding
    to: codex-a
    session: $S1
    incarnation: $S1_CALLBACK_INC
    response: null
  - timestamp: "2026-07-11T00:00:02Z"
    stage: coding
    to: codex-a
    session: $S2
    incarnation: $S2_CALLBACK_INC
    response: null
EOF
run_in_pane "$S1:0.0" closeiso "FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug xiso --stage coding --status DONE --worker codex-a --quiet"
nulls=$(grep -c "response: null" "$d/forge-log.yml" 2>/dev/null)
if [ "$(rc_of closeiso)" = "0" ] && [ "$nulls" = "1" ] \
   && python3 -c "
import yaml,sys
d=yaml.safe_load(open('$d/forge-log.yml'))
e=[x for x in d['entries'] if x.get('session')=='$S2']
sys.exit(0 if e and e[0]['response'] is None else 1)
"; then
    ok "T-CLOSE-ISOLATION close from S1 leaves S2's coincident pending open"
else
    bad "T-CLOSE-ISOLATION close from S1 leaves S2's pending open (rc=$(rc_of closeiso) nulls=$nulls)"
fi

# T-CLOSE-HEADLESS-XSESSION-REFUSED: empty-caller close over pendings spanning 2 sessions
d2="$rootA/.dev/proposals/xhdl"; mkdir -p "$d2"
cat > "$d2/forge-log.yml" <<EOF
pipeline: xhdl
entries:
  - timestamp: "2026-07-11T00:00:03Z"
    stage: coding
    to: codex-a
    session: $S1
    response: null
  - timestamp: "2026-07-11T00:00:04Z"
    stage: coding
    to: codex-a
    session: $S2
    response: null
EOF
xh="$(cd "$rootA" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION FORGE_IDENTITY_ENFORCE=1 "$BRIDGE" callback --slug xhdl --stage coding --status DONE --worker codex-a --quiet 2>&1)"; xhrc=$?
xnulls=$(grep -c "response: null" "$d2/forge-log.yml" 2>/dev/null)
if [ "$xhrc" -ne 0 ] && [ "$xnulls" = "2" ]; then
    ok "T-CLOSE-HEADLESS-XSESSION-REFUSED multi-session close refused, nothing closed"
else
    bad "T-CLOSE-HEADLESS-XSESSION-REFUSED (rc=$xhrc nulls=$xnulls out=$xh)"
fi

# T-CB-NOTIFY-HOST: non-quiet self-callback notifies the HOST's pane 1 (target==host)
pending_entry "$rootA" ntfy coding codex-a "2026-07-11T00:00:05Z" "$S1" "$S1_CALLBACK_INC"
run_in_pane "$S1:0.0" notify "FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug ntfy --stage coding --status DONE --worker codex-a --message notify-marker-xyz"
sleep 1
if [ "$(rc_of notify)" = "0" ] && tmux capture-pane -p -t "$S1:0.0" | grep -q "notify-marker-xyz"; then
    ok "T-CB-NOTIFY-HOST non-quiet callback notify lands in the host's pane 1"
else
    bad "T-CB-NOTIFY-HOST non-quiet callback notify lands in host pane 0 (rc=$(rc_of notify))"
fi

# ---- Diagnostics under bad identity (R7) ----
echo "== diagnostics (R7) =="

# T-PREFLIGHT-ID: preflight under MISMATCH still runs, prints descriptor + yaml field, exit 0
run_in_pane "$S1:0.0" pfid "TMUX_SESSION=$S2 FORGE_WATCH_TRIGGER=0 $BRIDGE preflight"
if [ "$(rc_of pfid)" = "0" ] && out_of pfid | grep -q "identity_state=MISMATCH" \
   && out_of pfid | grep -q "identity_state:     MISMATCH"; then
    ok "T-PREFLIGHT-ID preflight runs + carries identity under MISMATCH (exit 0)"
else
    bad "T-PREFLIGHT-ID preflight carries identity under MISMATCH (rc=$(rc_of pfid))"
fi

# T-HEALTH-MISMATCH: health under MISMATCH + enforce STILL RUNS and prints SUMMARY
run_in_pane "$S1:0.0" hlth "TMUX_SESSION=$S2 FORGE_WATCH_TRIGGER=0 FORGE_IDENTITY_ENFORCE=1 $BRIDGE health"
if out_of hlth | grep -q "^SUMMARY " && out_of hlth | grep -q "identity_state=MISMATCH"; then
    ok "T-HEALTH-MISMATCH health runs-and-prints under enforce MISMATCH (R7)"
else
    bad "T-HEALTH-MISMATCH health runs-and-prints under enforce MISMATCH ($(out_of hlth | tail -2 | tr '\n' ' '))"
fi

# T-CANON-PREFLIGHT: symlinked cwd → directory_state OK (symmetric canonicalization)
cp="$(cd "$WORK/aliasA" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION "$BRIDGE" preflight 2>&1)"
printf '%s' "$cp" | grep -q "directory_state:    OK" \
    && ok "T-CANON-PREFLIGHT symlinked checkout → directory_state OK" \
    || bad "T-CANON-PREFLIGHT symlinked checkout → directory_state OK ($(printf '%s' "$cp" | grep directory_state))"

# ---- Blocked-item all-boundary guard / supersede (P0 live debt) ----
echo "== blocked-item live guard / supersede (P0) =="
GROOT="$(mkR guard-root)"
GLOCKS="$GROOT/.dev/forge-tmp/guard-infra-locks"; mkdir -p "$GLOCKS"
mk_session "$GS" 220 50 "$GROOT"
GINC="$(tmux display-message -p -t "$GS:0.0" '#{session_created}')"
GPROMPTS="$WORK/guard-prompts"; mkdir -p "$GPROMPTS"
printf 'P0 live guard prompt for {{slug}} at {{stage}} to {{worker}}\n' > "$GPROMPTS/adhoc.txt"
# S1/V3: the infra-lock ownership guard is exercised on real infra-class stages. The
# guard sits AFTER _render_template, so every stage it tests needs a template or the
# dispatch fails at render for the wrong reason.
for _s in fix-code qa qa-fix coding; do
  printf 'P0 infra guard prompt for {{slug}} at {{stage}} to {{worker}}\n' > "$GPROMPTS/$_s.txt"
done
ILGLOCKS="$GROOT/.dev/forge-tmp/ilg-infra-locks"; mkdir -p "$ILGLOCKS"

guard_wait_pane_ready(){
    local pane="$1" ready="$GROOT/.dev/forge-tmp/guard-pane-$1.ready" attempt=0 poll
    rm -f "$ready"
    while [ "$attempt" -lt 15 ]; do
        tmux send-keys -t "$GS:0.$pane" -l ": > \"$ready\"" 2>/dev/null || true
        tmux send-keys -t "$GS:0.$pane" Enter 2>/dev/null || true
        poll=0
        while [ "$poll" -lt 10 ]; do
            [ -f "$ready" ] && return 0
            sleep 0.1
            poll=$((poll+1))
        done
        attempt=$((attempt+1))
    done
    return 1
}
guard_pane=0
while [ "$guard_pane" -lt 5 ]; do
    guard_wait_pane_ready "$guard_pane" \
        || { bad "T-GUARD-PANE-READY-$guard_pane"; exit 1; }
    guard_pane=$((guard_pane+1))
done
rm -f "$GROOT"/.dev/forge-tmp/guard-pane-*.ready

guard_log(){
    local slug="$1" stage="$2" worker="$3" tag="$4"
    run_in_pane "$GS:0.0" "$tag-log" "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug $slug --stage $stage --from claude --to $worker --prompt p0-$tag )"
    [ "$(rc_of "$tag-log")" = 0 ]
}
guard_block(){
    local slug="$1" stage="$2" worker="$3" pane="$4" tag="$5" origin="${6:-worker}"
    guard_log "$slug" "$stage" "$worker" "$tag" || return 1
    if [ "$origin" = ask ]; then
        run_in_pane "$GS:0.$pane" "$tag-cb" "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_INTERNAL_ASK_ORIGIN=1 $BRIDGE callback --slug $slug --stage $stage --status BLOCKED --origin ask --worker $worker --message p0-$tag --quiet )"
    else
        run_in_pane "$GS:0.$pane" "$tag-cb" "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $slug --stage $stage --status BLOCKED --worker $worker --message p0-$tag --quiet )"
    fi
    [ "$(rc_of "$tag-cb")" = 0 ]
}
guard_done(){
    local slug="$1" stage="$2" worker="$3" pane="$4" tag="$5"
    tmux send-keys -t "$GS:0.$pane" C-c 2>/dev/null || return 1
    sleep 0.2
    run_in_pane "$GS:0.$pane" "$tag-done" "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $slug --stage $stage --status DONE --worker $worker --message p0-done --quiet )"
    [ "$(rc_of "$tag-done")" = 0 ]
}
guard_capture_has(){
    local pane="$1" needle="$2" captured
    captured="$(tmux capture-pane -p -S - -t "$GS:0.$pane" 2>/dev/null | tr -d '\n')" || return 1
    case "$captured" in *"$needle"*) return 0 ;; *) return 1 ;; esac
}
guard_assert_clean(){
    python3 - "$GROOT" <<'PY'
import pathlib, sys, yaml
root = pathlib.Path(sys.argv[1]); residue = []
for path in (root / '.dev/proposals').glob('*/forge-log.yml'):
    try: entries = (yaml.safe_load(path.read_text()) or {}).get('entries') or []
    except Exception as exc: residue.append('%s parse=%s' % (path, exc)); continue
    for entry in entries:
        if entry.get('response') is None: residue.append('%s pending=%s/%s' % (path, entry.get('stage'), entry.get('to')))
for path in (root / '.dev/forge-tmp/callbacks').glob('*.callback'):
    try: status = str((yaml.safe_load(path.read_text()) or {}).get('status') or '')
    except Exception as exc: residue.append('%s parse=%s' % (path, exc)); continue
    if status in ('BLOCKED', 'PARKED'): residue.append('%s status=%s' % (path, status))
if residue:
    print('GUARD FIXTURE RESIDUE: ' + ' | '.join(residue)); sys.exit(1)
PY
}
guard_require_clean(){
    local id="$1"
    if guard_assert_clean; then ok "$id"; else bad "$id"; return 1; fi
}

guard_block b12-block coding codex-a 3 b12-block || bad "T-GUARD-B12 setup"
run_in_pane "$GS:0.0" b12-refuse "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b12-next --stage adhoc --worker codex-b )"
if [ "$(rc_of b12-refuse)" != 0 ] && out_of b12-refuse | grep -q 'HOOK BLOCKED: dispatch refused' \
   && [ ! -e "$GROOT/.dev/proposals/b12-next/forge-log.yml" ] \
   && ! guard_capture_has 4 'codex-b-adhoc-b12-next.txt' \
   && grep -q 'reason=unresolved-blocked-item' "$GROOT/.dev/forge-tmp/orchestrator-events.log"; then
    ok "T-GUARD-B12-CROSS-SLUG"
else bad "T-GUARD-B12-CROSS-SLUG"; fi
run_in_pane "$GS:0.0" b12-park "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_INFRA_LOCK_DIR=$GLOCKS $BRIDGE park --slug b12-block --stage coding --reason p0-b12 )"
run_in_pane "$GS:0.0" b12-after-park "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b12-next --stage adhoc --worker codex-b )"
if [ "$(rc_of b12-park)" = 0 ] && [ "$(rc_of b12-after-park)" = 0 ] \
   && grep -q 'parked_at:' "$GROOT/.dev/proposals/b12-block/forge-log.yml" \
   && grep -q 'response: null' "$GROOT/.dev/proposals/b12-next/forge-log.yml" \
   && guard_capture_has 4 'codex-b-adhoc-b12-next.txt'; then
    ok "T-GUARD-B12-AFTER-PARK"
else bad "T-GUARD-B12-AFTER-PARK (park=$(rc_of b12-park): $(out_of b12-park | tr '\n' ' ') dispatch=$(rc_of b12-after-park): $(out_of b12-after-park | tr '\n' ' '))"; fi
guard_done b12-next adhoc codex-b 4 b12-next-clean || bad "B12 close replacement"
run_in_pane "$GS:0.0" b12-resolve "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE park --resolve --slug b12-block --stage coding --note p0-clean )"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B12-A" || exit 1

guard_block b12-ask coding codex-a 3 b12-ask ask || bad "B12 ask setup"
run_in_pane "$GS:0.0" b12-ask-pass "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b12-ask-next --stage adhoc --worker codex-b )"
if [ "$(rc_of b12-ask-pass)" = 0 ] && guard_capture_has 4 'codex-b-adhoc-b12-ask-next.txt'; then
    ok "T-GUARD-B12-ASK-CONTROL"
else bad "T-GUARD-B12-ASK-CONTROL"; fi
guard_done b12-ask-next adhoc codex-b 4 b12-ask-next-clean || bad "B12 close ask dispatch"
guard_done b12-ask coding codex-a 3 b12-ask-clean || bad "B12 close ask"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B12-ASK" || exit 1

guard_log b12-flight coding codex-a b12-flight || bad "B12 in-flight setup"
run_in_pane "$GS:0.0" b12-flight-pass "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b12-flight-next --stage adhoc --worker codex-b )"
if [ "$(rc_of b12-flight-pass)" = 0 ] && guard_capture_has 4 'codex-b-adhoc-b12-flight-next.txt'; then
    ok "T-GUARD-B12-INFLIGHT-CONTROL"
else bad "T-GUARD-B12-INFLIGHT-CONTROL"; fi
guard_done b12-flight-next adhoc codex-b 4 b12-flight-next-clean || bad "B12 close in-flight dispatch"
guard_done b12-flight coding codex-a 3 b12-flight-clean || bad "B12 close in-flight"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B12-FLIGHT" || exit 1

guard_block b12-parked coding codex-a 3 b12-parked || bad "B12 parked setup"
run_in_pane "$GS:0.0" b12-parked-do "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_INFRA_LOCK_DIR=$GLOCKS $BRIDGE park --slug b12-parked --stage coding --reason p0-parked )"
run_in_pane "$GS:0.0" b12-parked-advance "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b12-parked --stage adhoc --worker codex-b )"
if [ "$(rc_of b12-parked-do)" = 0 ] && [ "$(rc_of b12-parked-advance)" != 0 ] \
   && out_of b12-parked-advance | grep -q 'open pending' && ! guard_capture_has 4 'codex-b-adhoc-b12-parked.txt'; then
    ok "T-GUARD-B12-PARKED-ADVANCE"
else bad "T-GUARD-B12-PARKED-ADVANCE"; fi
run_in_pane "$GS:0.0" b12-parked-clean "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE park --resolve --slug b12-parked --stage coding --note p0-clean )"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B12-PARKED" || exit 1

guard_block b13-hold coding codex-a 3 b13-hold || bad "B13 setup holder"
guard_log b13-send adhoc codex-b b13-send || bad "B13 setup logged send"
run_in_pane "$GS:0.0" b13-normal "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send codex-b B13_NORMAL )"
run_in_pane "$GS:0.0" b13-own "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a B13_OWN )"
run_in_pane "$GS:0.0" b13-other "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-b B13_OTHER )"
if [ "$(rc_of b13-normal)" != 0 ] && out_of b13-normal | grep -q 'HOOK BLOCKED: send refused' \
   && ! guard_capture_has 4 B13_NORMAL \
   && [ "$(rc_of b13-own)" = 0 ] && guard_capture_has 3 B13_OWN \
   && [ "$(rc_of b13-other)" != 0 ] && out_of b13-other | grep -q 'HOOK BLOCKED: send refused' \
   && ! guard_capture_has 4 B13_OTHER; then
    ok "T-GUARD-B13-FORCE-MATRIX"
else bad "T-GUARD-B13-FORCE-MATRIX"; fi
run_in_pane "$GS:0.0" b13-bypass "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --allow-blocked p0-b13 codex-b B13_BYPASS )"
run_in_pane "$GS:0.0" b13-again "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send codex-b B13_AGAIN )"
if [ "$(rc_of b13-bypass)" = 0 ] && guard_capture_has 4 B13_BYPASS \
   && grep -Eq 'GUARD_BLOCK: pipeline=multi stage=\? boundary=send reason=allow-blocked-bypass n=1 .*bypassed=b13-hold.*allow_reason=p0-b13' "$GROOT/.dev/forge-tmp/orchestrator-events.log" \
   && [ "$(rc_of b13-again)" != 0 ] && out_of b13-again | grep -q 'HOOK BLOCKED: send refused' \
   && ! guard_capture_has 4 B13_AGAIN; then
    ok "T-GUARD-B13-BYPASS-ONE-SHOT"
else bad "T-GUARD-B13-BYPASS-ONE-SHOT"; fi
guard_done b13-hold coding codex-a 3 b13-hold-clean || bad "B13 close holder"
guard_done b13-send adhoc codex-b 4 b13-send-clean || bad "B13 close logged send"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B13" || exit 1

guard_block b15-ok coding codex-a 3 b15-ok || bad "B15 success setup"
B15_OK_CB="$GROOT/.dev/forge-tmp/callbacks/b15-ok-coding.$GS.$GINC.callback"
B15_OK_ID="$(sed -n 's/^callback_id: //p' "$B15_OK_CB")"
run_in_pane "$GS:0.0" b15-ok-dispatch "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b15-ok --stage adhoc --worker codex-b --supersede )"
if [ "$(rc_of b15-ok-dispatch)" = 0 ] && [ ! -f "$B15_OK_CB" ] \
   && grep -q 'FORGE_SUPERSEDED' "$GROOT/.dev/proposals/b15-ok/forge-log.yml" \
   && grep -Eq "SUPERSEDE_AUDIT: pipeline=b15-ok stage=coding prior_callback_id=$B15_OK_ID prior_status=BLOCKED .*actor=$GS" "$GROOT/.dev/forge-tmp/orchestrator-events.log" \
   && guard_capture_has 4 'codex-b-adhoc-b15-ok.txt'; then
    ok "T-GUARD-B15-SUPERSEDE-SUCCESS"
else bad "T-GUARD-B15-SUPERSEDE-SUCCESS"; fi
guard_done b15-ok adhoc codex-b 4 b15-ok-clean || bad "B15 close success replacement"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B15-SUCCESS" || exit 1

# stale-alert-lifecycle D1: the --supersede (FORGE_SUPERSEDED) close archives a
# resolved operator ask for the superseded (slug, stage) — the Round-3 supersede gap.
mkdir -p "$GROOT/.dev/attention/archive"
guard_block d1sup coding codex-a 3 d1sup || bad "D1-SUP setup"
cat > "$GROOT/.dev/attention/ask-d1sup.json" <<JSON
{"schema":"cc-attention/1","event":"ask","variant":"ask","session":"$GS","root":"$GROOT","emitted_at":"$(date -u +"%Y-%m-%dT%H:%M:%SZ")","ask_id":"ask-d1sup","mode":"stage","slug":"d1sup","stage":"coding","worker":"codex-a","question_snippet":"drop or keep?"}
JSON
run_in_pane "$GS:0.0" d1sup-dispatch "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug d1sup --stage adhoc --worker codex-b --supersede )"
if [ "$(rc_of d1sup-dispatch)" = 0 ] \
   && grep -q 'FORGE_SUPERSEDED' "$GROOT/.dev/proposals/d1sup/forge-log.yml" \
   && [ ! -f "$GROOT/.dev/attention/ask-d1sup.json" ] \
   && [ -f "$GROOT/.dev/attention/archive/ask-d1sup.json" ]; then
    ok "T-D1-SUPERSEDE-ARCHIVE ask archived on the FORGE_SUPERSEDED close"
else bad "T-D1-SUPERSEDE-ARCHIVE (ask not archived on supersede)"; fi
guard_done d1sup adhoc codex-b 4 d1sup-clean || bad "D1-SUP close replacement"
guard_require_clean "T-GUARD-HYGIENE-D1SUP" || exit 1

# ---- headless-start-update-prompts step 18: the stale-binary dispatch guard ----
SBX="$WORK/stale-exe"; mkdir -p "$SBX/0.175.0"; : > "$SBX/0.175.0/codex"
cat > "$WORK/guard-stale.json" <<JSON
{"panes": {"4": 93000}, "procs": [{"pid": 93000, "ppid": 1, "comm": "/bin/zsh"},
 {"pid": 93001, "ppid": 93000, "comm": "/opt/homebrew/bin/codex", "args": "codex", "exe": "$SBX/0.173.0/codex"}]}
JSON
printf '{"error": true}\n' > "$WORK/guard-probe-error.json"
SBG="FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_PANE_EXE_FIXTURE=$WORK/guard-stale.json"
run_in_pane "$GS:0.0" sbg-report "( cd $GROOT && $SBG FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug sbg-report --stage adhoc --worker codex-b )"
if [ "$(rc_of sbg-report)" = 0 ] && out_of sbg-report | grep -q 'WARN: codex-b is running a Codex binary that was replaced on disk' \
   && grep -q 'GUARD_WARN: pipeline=sbg-report stage=adhoc reason=worker-binary-stale worker=codex-b' "$GROOT/.dev/forge-tmp/orchestrator-events.log" \
   && guard_capture_has 4 'codex-b-adhoc-sbg-report.txt'; then
    ok "T-STALE-GUARD-REPORT report (default) warns, emits GUARD_WARN, and dispatches"
else bad "T-STALE-GUARD-REPORT ($(out_of sbg-report | tail -3 | tr '\n' ' '))"; fi
guard_done sbg-report adhoc codex-b 4 sbg-report-clean || bad "T-STALE-GUARD-REPORT close"
for _m in observe enforce; do
  run_in_pane "$GS:0.0" "sbg-refuse-$_m" "( cd $GROOT && $SBG FORGE_STALE_BINARY_GUARD=refuse FORGE_WORKER_HYGIENE_MODE=$_m $PBRIDGE dispatch --slug sbg-refuse-$_m --stage adhoc --worker codex-b )"
  if [ "$(rc_of "sbg-refuse-$_m")" != 0 ] \
     && out_of "sbg-refuse-$_m" | grep -q "HOOK BLOCKED: codex-b is running a Codex binary that was replaced on disk — relaunch: forge pane-relaunch --session $GS --pane 4" \
     && [ ! -e "$GROOT/.dev/proposals/sbg-refuse-$_m/forge-log.yml" ]; then
      ok "T-STALE-GUARD-REFUSE-$_m refuse blocks before any log row (FORGE_WORKER_HYGIENE_MODE=$_m)"
  else bad "T-STALE-GUARD-REFUSE-$_m ($(out_of "sbg-refuse-$_m" | tail -3 | tr '\n' ' '))"; fi
done
run_in_pane "$GS:0.0" sbg-sup "( cd $GROOT && $SBG FORGE_STALE_BINARY_GUARD=refuse FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug sbg-sup --stage adhoc --worker codex-b --supersede )"
if [ "$(rc_of sbg-sup)" != 0 ] && out_of sbg-sup | grep -q 'HOOK BLOCKED: codex-b is running a Codex binary that was replaced on disk' \
   && [ ! -e "$GROOT/.dev/proposals/sbg-sup/forge-log.yml" ]; then
    ok "T-STALE-GUARD-SUPERSEDE --supersede is not an exemption"
else bad "T-STALE-GUARD-SUPERSEDE ($(out_of sbg-sup | tail -3 | tr '\n' ' '))"; fi
run_in_pane "$GS:0.0" sbg-typo "( cd $GROOT && $SBG FORGE_STALE_BINARY_GUARD=refsue FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug sbg-typo --stage adhoc --worker codex-b )"
if [ "$(rc_of sbg-typo)" != 0 ] && out_of sbg-typo | grep -q 'FORGE_STALE_BINARY_GUARD must be report|refuse' \
   && [ ! -e "$GROOT/.dev/proposals/sbg-typo/forge-log.yml" ]; then
    ok "T-STALE-GUARD-MODE a typo'd mode is a hard error, never a silent report"
else bad "T-STALE-GUARD-MODE ($(out_of sbg-typo | tail -3 | tr '\n' ' '))"; fi
run_in_pane "$GS:0.0" sbg-perr "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_PANE_EXE_FIXTURE=$WORK/guard-probe-error.json FORGE_STALE_BINARY_GUARD=refuse FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug sbg-perr --stage adhoc --worker codex-b )"
if [ "$(rc_of sbg-perr)" = 0 ] && ! out_of sbg-perr | grep -q 'running a Codex binary that was replaced' \
   && guard_capture_has 4 'codex-b-adhoc-sbg-perr.txt'; then
    ok "T-STALE-GUARD-PROBE-ERROR a probe error never blocks, even in refuse"
else bad "T-STALE-GUARD-PROBE-ERROR ($(out_of sbg-perr | tail -3 | tr '\n' ' '))"; fi
guard_done sbg-perr adhoc codex-b 4 sbg-perr-clean || bad "T-STALE-GUARD-PROBE-ERROR close"
# The hint names no command that would refuse: the guard is driven directly with a stub tmux
# (pane 0 carries @forge-provider ⇒ qualified; empty ⇒ legacy) and the stale fixture, in refuse.
sed -n '/^_pane_binary_probe()/,/^}$/p; /^_stale_binary_guard()/,/^}$/p' "$BRIDGE" > "$WORK/sbg-funcs.sh"
sbg_hint(){ ( WINDOW=0; SESSION="$GS"; export FORGE_PANE_EXE_FIXTURE="$WORK/guard-stale.json" FORGE_STALE_BINARY_GUARD=refuse
  _emit_event(){ :; }; _forge_sibling_bin(){ printf '%s/bin/forge' "$ROOT"; }
  . "$WORK/sbg-funcs.sh"; _sbg_p="$1"; tmux(){ case "$*" in *@forge-provider*) printf '%s\n' "$_sbg_p" ;; *pane_pid*) echo 93000 ;; esac; }
  _stale_binary_guard sbg-qual adhoc codex-b 4 "$GROOT"; echo "rc=$?" ) 2>&1; }
_q="$(sbg_hint codex)"; _l="$(sbg_hint "")"
if printf '%s\n' "$_q" | grep -q "relaunch: stop session $GS and start it again" && ! printf '%s\n' "$_q" | grep -q 'relaunch: forge pane-relaunch' \
   && printf '%s\n' "$_q" | grep -qx 'rc=1' && printf '%s\n' "$_l" | grep -q "relaunch: forge pane-relaunch --session $GS --pane 4"; then
    ok "T-STALE-GUARD-QUALIFIED a qualified session is never offered pane-relaunch (it would refuse); a legacy one is"
else bad "T-STALE-GUARD-QUALIFIED (q=$(printf '%s' "$_q" | tr '\n' ' ') l=$(printf '%s' "$_l" | tr '\n' ' '))"; fi
guard_require_clean "T-STALE-GUARD-FIXTURE-HYGIENE" || exit 1

# T-UNK-SUPERSEDE-COEXIST (fix-plan §R3-4 bullet 2) — the MAJ-1 case NO test covered.
# R2 normalised `unknown` -> '' inside _sup_pendings. With actor_i non-empty that made a
# legacy row satisfy `elif not ei and (not es or es==actor_s)` -> mixed=True -> exit 2. The
# `mixed` flag is GLOBAL and is tested BEFORE `owned` is ever consulted, so ONE poisoning
# row aborted the ENTIRE selection — including the pending the actor genuinely owned. A
# documented terminal action (skills/forge-orchestrator/SKILL.md:722/:731/:1503,
# docs/forge-operator-guide.md:714) began refusing on the exact log shape this fix targets,
# naming no row, no stage, no timestamp and no recovery. §R3-1 reverted that normalisation
# and §R3-2 put the naming in an ADDITIVE per-row diagnostic instead. This test pins the
# restored contract in all four parts at once, so "fix them all" cannot re-break it:
#   owned row CLOSED · legacy row NOT closed · the warning NAMES the legacy row · rc 0.
# The legacy row carries an EMPTY incarnation on purpose (QA MIN-3): that column is still
# live — the no-tmux unique-root-candidate arm mints it — and it is the exact shape MAJ-1
# affected. The producer-realistic non-empty column is T-UNK-SUPERSEDE-REFUSES's job.
COEXLOG="$GROOT/.dev/proposals/coexist/forge-log.yml"
guard_block coexist coding codex-a 3 coexist || bad "COEXIST setup"
cat >> "$COEXLOG" <<'EOF'

  - timestamp: "2026-07-01T00:00:00Z"
    stage: fix-code
    from: claude
    to: claude-opus
    session: unknown
    incarnation:
    prompt: "legacy"
    response: null
    files: []
EOF
run_in_pane "$GS:0.0" coexist-dispatch "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug coexist --stage adhoc --worker codex-b --supersede )"
COEX_OWNED="$(row_state "$COEXLOG" coding)"; COEX_LEGACY="$(row_state "$COEXLOG" fix-code)"
if [ "$(rc_of coexist-dispatch)" = 0 ] \
   && case "$COEX_OWNED" in closed:FORGE_SUPERSEDED*) true ;; *) false ;; esac \
   && [ "$COEX_LEGACY" = open ] \
   && out_of coexist-dispatch | grep -q 'WARN: --supersede does NOT close the legacy-identity pending coexist/fix-code' \
   && out_of coexist-dispatch | grep -q 'log-response --slug coexist --to claude-opus --stage fix-code'; then
    ok "T-UNK-SUPERSEDE-COEXIST the owned pending IS closed, the coexisting legacy 'unknown' row is NOT, the warning names it, rc 0"
else bad "T-UNK-SUPERSEDE-COEXIST rc=$(rc_of coexist-dispatch) owned=[$COEX_OWNED] legacy=[$COEX_LEGACY] $(out_of coexist-dispatch | tr '\n' ' ')"; fi
run_in_pane "$GS:0.0" coexist-recover "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE log-response --slug coexist --to claude-opus --stage fix-code --response done )"
[ "$(rc_of coexist-recover)" = 0 ] && [ "$(row_state "$COEXLOG" fix-code)" = "closed:done" ] \
    && ok "T-UNK-SUPERSEDE-COEXIST the named recovery works: log-response closes the legacy row --supersede left open" \
    || bad "T-UNK-SUPERSEDE-COEXIST recovery rc=$(rc_of coexist-recover) legacy=$(row_state "$COEXLOG" fix-code)"
guard_done coexist adhoc codex-b 4 coexist-clean || bad "COEXIST close replacement"
guard_require_clean "T-GUARD-HYGIENE-COEXIST" || exit 1

mkdir -p "$GROOT/.dev/proposals/b15-fail"
cat > "$GROOT/.dev/proposals/b15-fail/forge-log.yml" <<EOF
pipeline: b15-fail
entries:
  - timestamp: 2026-07-13T00:00:00Z
    stage: coding
    to: codex-a
    session: $GS
    incarnation: $GINC
    response: null
EOF
B15_FAIL_CB="$GROOT/.dev/forge-tmp/callbacks/b15-fail-coding.$GS.$GINC.callback"
cat > "$B15_FAIL_CB" <<EOF
slug: b15-fail
stage: coding
status: BLOCKED
worker: codex-a
session: $GS
incarnation: $GINC
origin:
callback_id: b15-fail-callback
timestamp: 2026-07-13T00:00:01Z
selected_pending_timestamp: "2026-07-13T00:00:00Z"
message: deterministic close failure
EOF
before_audit=$(grep -c 'SUPERSEDE_AUDIT.*b15-fail' "$GROOT/.dev/forge-tmp/orchestrator-events.log" 2>/dev/null || true)
before_audit=${before_audit:-0}
before_log=$(shasum -a 256 "$GROOT/.dev/proposals/b15-fail/forge-log.yml" | awk '{print $1}')
before_cb=$(shasum -a 256 "$B15_FAIL_CB" | awk '{print $1}')
run_in_pane "$GS:0.0" b15-fail-dispatch "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b15-fail --stage adhoc --worker codex-b --supersede )"
after_audit=$(grep -c 'SUPERSEDE_AUDIT.*b15-fail' "$GROOT/.dev/forge-tmp/orchestrator-events.log" 2>/dev/null || true)
after_audit=${after_audit:-0}
after_log=$(shasum -a 256 "$GROOT/.dev/proposals/b15-fail/forge-log.yml" | awk '{print $1}')
after_cb=$(shasum -a 256 "$B15_FAIL_CB" | awk '{print $1}')
if [ "$(rc_of b15-fail-dispatch)" != 0 ] && [ "$before_log" = "$after_log" ] \
   && [ "$before_cb" = "$after_cb" ] && [ "$before_audit" = "$after_audit" ] \
   && ! guard_capture_has 4 'codex-b-adhoc-b15-fail.txt' \
   && [ -z "$(find "$GROOT/.dev/forge-tmp/callbacks/archive" -type f -name 'b15-fail-*' -print -quit 2>/dev/null)" ]; then
    ok "T-GUARD-B15-SUPERSEDE-CLOSE-FAILURE"
else bad "T-GUARD-B15-SUPERSEDE-CLOSE-FAILURE"; fi
sed -i '' 's/^  - timestamp: 2026-07-13T00:00:00Z$/  - timestamp: "2026-07-13T00:00:00Z"/' "$GROOT/.dev/proposals/b15-fail/forge-log.yml"
run_in_pane "$GS:0.0" b15-fail-repair "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b15-fail --stage adhoc --worker codex-b --supersede )"
[ "$(rc_of b15-fail-repair)" = 0 ] && [ ! -f "$B15_FAIL_CB" ] || bad "B15 repair supersede"
guard_done b15-fail adhoc codex-b 4 b15-fail-repair-clean || bad "B15 close repair replacement"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B15-FAILURE" || exit 1

guard_block b17-hold coding codex-a 3 b17-hold || bad "B17 setup"
run_in_pane "$GS:0.0" b17-dispatch "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug b17-next --stage adhoc --worker codex-b --allow-blocked p0-b17 )"

# ---- S1/V3: infra-lock ownership guard on the dispatch path ----
# Hard Rule 23 said "acquire before dispatch" and nothing checked. These cases are the
# enforcement half. They MUST run in a real pane: cmd_dispatch's first act is
# `require_identity dispatch host-pane`, which shells to `tmux has-session` and
# `require_pane_count 5` — no env seam satisfies it. Both the dispatch's identity and
# the guard's lock identity therefore come from this live $GS session, which is what
# makes the positive case a genuine ownership match.
ILGENV="FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_INFRA_LOCK_DIR=$ILGLOCKS FORGE_WORKER_HYGIENE_MODE=observe"

# T-ILG-1  commit-class, lock FREE -> refuse, exit 5, no STATE mutation.
run_in_pane "$GS:0.0" ilg1 "( cd $GROOT && $ILGENV $BRIDGE dispatch --slug ilg-neg --stage fix-code --worker claude-opus --allow-blocked p0-ilg )"
if [ "$(rc_of ilg1)" = 5 ] && out_of ilg1 | grep -q 'INFRA_LOCK_REQUIRED' \
   && out_of ilg1 | grep -q 'infra-lock acquire --slug ilg-neg --stage fix-code' \
   && [ ! -f "$GROOT/.dev/proposals/ilg-neg/forge-log.yml" ]; then
    ok "T-ILG-1 commit-class dispatch without the lock refuses (exit 5, no pending, remedy printed)"
else bad "T-ILG-1 rc=$(rc_of ilg1) $(out_of ilg1 | tr '\n' ' ')"; fi

# T-ILG-2  live-qa class is guarded too, not just commit.
run_in_pane "$GS:0.0" ilg2 "( cd $GROOT && $ILGENV $BRIDGE dispatch --slug ilg-neg2 --stage qa --worker codex-b --allow-blocked p0-ilg )"
{ [ "$(rc_of ilg2)" = 5 ] && out_of ilg2 | grep -q 'INFRA_LOCK_REQUIRED'; } \
  && ok "T-ILG-2 live-qa-class dispatch without the lock refuses" \
  || bad "T-ILG-2 rc=$(rc_of ilg2) $(out_of ilg2 | tr '\n' ' ')"

# T-ILG-3  a lock held for a DIFFERENT STAGE does not authorize this one.
run_in_pane "$GS:0.0" ilg-acq-qa "( cd $GROOT && FORGE_INFRA_LOCK_DIR=$ILGLOCKS $BRIDGE infra-lock acquire --slug ilg-pos --stage qa )"
run_in_pane "$GS:0.0" ilg3 "( cd $GROOT && $ILGENV $BRIDGE dispatch --slug ilg-pos --stage fix-code --worker claude-opus --allow-blocked p0-ilg )"
{ [ "$(rc_of ilg-acq-qa)" = 0 ] && [ "$(rc_of ilg3)" = 5 ]; } \
  && ok "T-ILG-3 a lock on another stage does not authorize" \
  || bad "T-ILG-3 acq=$(rc_of ilg-acq-qa) rc=$(rc_of ilg3)"

# T-ILG-4  a lock held for a DIFFERENT SLUG does not authorize, and names the holder.
run_in_pane "$GS:0.0" ilg-rel-qa "( cd $GROOT && FORGE_INFRA_LOCK_DIR=$ILGLOCKS $BRIDGE infra-lock release --slug ilg-pos --stage qa --force )"
run_in_pane "$GS:0.0" ilg-acq-oth "( cd $GROOT && FORGE_INFRA_LOCK_DIR=$ILGLOCKS $BRIDGE infra-lock acquire --slug ilg-other --stage fix-code )"
run_in_pane "$GS:0.0" ilg4 "( cd $GROOT && $ILGENV $BRIDGE dispatch --slug ilg-pos --stage fix-code --worker claude-opus --allow-blocked p0-ilg )"
{ [ "$(rc_of ilg4)" = 5 ] && out_of ilg4 | grep -q 'held_by=ilg-other'; } \
  && ok "T-ILG-4 a lock on another slug does not authorize; the holder is named" \
  || bad "T-ILG-4 rc=$(rc_of ilg4) $(out_of ilg4 | tr '\n' ' ')"
run_in_pane "$GS:0.0" ilg-rel-oth "( cd $GROOT && FORGE_INFRA_LOCK_DIR=$ILGLOCKS $BRIDGE infra-lock release --slug ilg-other --stage fix-code --force )"

# T-ILG-5  POSITIVE: the correct (slug,stage) held by THIS live session passes the
# guard AND the dispatch proceeds all the way to cmd_log (a pending appears).
run_in_pane "$GS:0.0" ilg-acq-pos "( cd $GROOT && FORGE_INFRA_LOCK_DIR=$ILGLOCKS $BRIDGE infra-lock acquire --slug ilg-pos --stage fix-code )"
run_in_pane "$GS:0.0" ilg5 "( cd $GROOT && $ILGENV $BRIDGE dispatch --slug ilg-pos --stage fix-code --worker claude-opus --allow-blocked p0-ilg )"
if [ "$(rc_of ilg-acq-pos)" = 0 ] && ! out_of ilg5 | grep -q 'INFRA_LOCK_REQUIRED' \
   && [ -f "$GROOT/.dev/proposals/ilg-pos/forge-log.yml" ]; then
    ok "T-ILG-5 a correctly-held lock lets the infra stage past the guard and open a pending"
else bad "T-ILG-5 acq=$(rc_of ilg-acq-pos) rc=$(rc_of ilg5) $(out_of ilg5 | tr '\n' ' ')"; fi
run_in_pane "$GS:0.0" ilg-rel-pos "( cd $GROOT && FORGE_INFRA_LOCK_DIR=$ILGLOCKS $BRIDGE infra-lock release --slug ilg-pos --stage fix-code --force )"

# T-ILG-6  NON-REGRESSION: a workspace-class stage is never guarded.
run_in_pane "$GS:0.0" ilg6 "( cd $GROOT && $ILGENV $PBRIDGE dispatch --slug ilg-ws --stage adhoc --worker codex-b --allow-blocked p0-ilg )"
! out_of ilg6 | grep -q 'INFRA_LOCK_REQUIRED' \
  && ok "T-ILG-6 a workspace stage (adhoc) is not guarded" \
  || bad "T-ILG-6 guarded a workspace stage: $(out_of ilg6 | tr '\n' ' ')"

# T-ILG-DRYRUN  PLACEMENT PIN: --dry-run of an infra stage renders and needs no lock.
# This is what makes the "after the dry-run return" decision mechanical rather than a
# comment. Do NOT delete it to "tighten" the guard.
# NOTE the trailing `; echo`: --dry-run ends with `printf '%s' "$rendered"` and emits
# NO trailing newline, so the pane's DONE_<rc> completion marker would be glued onto
# the last line of the rendered prompt and rc_of could not parse it. The newline is a
# harness requirement, not a behaviour change.
run_in_pane "$GS:0.0" ilgdry "( cd $GROOT && $ILGENV $BRIDGE dispatch --slug ilg-dry --stage fix-code --worker claude-opus --dry-run; echo )"
# The `{?…}?` is deliberate: this suite's fixture templates use {{slug}} (see the
# $GPROMPTS writers above), and the renderer substitutes the INNER {slug}, so the
# rendered text is literally `{ilg-dry}`. The assertion still proves the prompt
# rendered with the correct slug.
if [ "$(rc_of ilgdry)" = 0 ] && out_of ilgdry | grep -qE 'infra guard prompt for \{?ilg-dry\}?' \
   && ! out_of ilgdry | grep -q 'INFRA_LOCK_REQUIRED'; then
    ok "T-ILG-DRYRUN --dry-run of an infra stage renders and needs no lock"
else bad "T-ILG-DRYRUN rc=$(rc_of ilgdry) $(out_of ilgdry | tr '\n' ' ')"; fi

# T-ILG-OBS  KILL SWITCH: observe warns and proceeds; enforce is the default.
run_in_pane "$GS:0.0" ilgobs "( cd $GROOT && $ILGENV FORGE_INFRA_GUARD_MODE=observe $BRIDGE dispatch --slug ilg-obs --stage fix-code --worker claude-opus --allow-blocked p0-ilg )"
{ [ "$(rc_of ilgobs)" != 5 ] && out_of ilgobs | grep -q 'observe mode'; } \
  && ok "T-ILG-OBS FORGE_INFRA_GUARD_MODE=observe warns and proceeds" \
  || bad "T-ILG-OBS rc=$(rc_of ilgobs) $(out_of ilgobs | tr '\n' ' ')"

# T-ILG-MODE  a typo'd mode is a HARD ERROR, never a silent fall-through to observe.
# NOTE rc 1 is also the identity-failure code, so the message assertions are what
# distinguish this from a harness fault — including the explicit negative.
run_in_pane "$GS:0.0" ilgmode "( cd $GROOT && $ILGENV FORGE_INFRA_GUARD_MODE=enfroce $BRIDGE dispatch --slug ilg-mode --stage fix-code --worker claude-opus --allow-blocked p0-ilg )"
if [ "$(rc_of ilgmode)" = 1 ] && out_of ilgmode | grep -q 'must be enforce|observe' \
   && ! out_of ilgmode | grep -q 'no such tmux session exists'; then
    ok "T-ILG-MODE an invalid FORGE_INFRA_GUARD_MODE is a hard error"
else bad "T-ILG-MODE rc=$(rc_of ilgmode) $(out_of ilgmode | tr '\n' ' ')"; fi

# T-ILG-CFG  FAIL-CLOSED: a capability lookup that FAILS (as opposed to
# capability-unknown) must refuse. `forge` is shadowed by a failing stub; $BRIDGE is
# an absolute path, so only the lookup is affected. The stub must precede ~/bin.
mkdir -p "$WORK/ilgbadbin"; printf '#!/bin/sh\necho boom >&2\nexit 1\n' > "$WORK/ilgbadbin/forge"
chmod +x "$WORK/ilgbadbin/forge"
# RETARGETED (C8): the stub is injected through FORGE_FORGE_BIN, not PATH. C8 resolves
# `forge` by absolute path precisely so a PATH shadow cannot answer a capability lookup,
# which defeats a PATH-based stub BY DESIGN. The assertion below is unchanged.
run_in_pane "$GS:0.0" ilgcfg "( cd $GROOT && FORGE_FORGE_BIN=$WORK/ilgbadbin/forge $ILGENV $BRIDGE dispatch --slug ilg-cfg --stage fix-code --worker claude-opus --allow-blocked p0-ilg )"
if [ "$(rc_of ilgcfg)" = 1 ] && out_of ilgcfg | grep -q 'capability class' \
   && ! out_of ilgcfg | grep -q 'no such tmux session exists'; then
    ok "T-ILG-CFG a failed capability lookup refuses (fail-closed), never falls through"
else bad "T-ILG-CFG rc=$(rc_of ilgcfg) $(out_of ilgcfg | tr '\n' ' ')"; fi

# T-ILG cleanup. The three cases that legitimately PASS the guard (ilg-pos with the
# lock held, ilg-ws as a workspace stage, ilg-obs under the kill switch) open REAL
# pendings — that is precisely what T-ILG-5 asserts. guard_assert_clean scans every
# proposal for `response: null`, so these must be closed before the B17 fixture
# checkpoint below, which this block is interleaved with. Closing them here keeps the
# T-ILG cases where they are (they need this live 5-pane session) without leaking
# residue into an unrelated fixture's hygiene assertion.
guard_done ilg-pos fix-code claude-opus 1 ilg-pos-clean || bad "T-ILG cleanup: close ilg-pos"
guard_done ilg-ws  adhoc    codex-b     4 ilg-ws-clean  || bad "T-ILG cleanup: close ilg-ws"
guard_done ilg-obs fix-code claude-opus 1 ilg-obs-clean || bad "T-ILG cleanup: close ilg-obs"

# ---- #77b constraint-ledger dispatch guard (T-CG-*) ----
# CGENV deliberately does NOT set FORGE_CONSTRAINTS_MODE: these cases exercise the DEFAULT,
# which is `enforce` (plan F6 — an `observe` default is what made the evidence framework a
# monument). The guard sits BEFORE the render, so unlike T-ILG these cases never reach
# _render_template at all on the refusal path.
CGENV="FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_INFRA_LOCK_DIR=$ILGLOCKS FORGE_WORKER_HYGIENE_MODE=observe"
mkdir -p "$GPROMPTS"
# CARRIER fixture — carries the include, so _constraint_carrier_stage is TRUE for `review`.
printf '<<<INCLUDE _operator_constraints>>>\nP0 constraint guard prompt for {{slug}} at {{stage}}\n' > "$GPROMPTS/review.txt"
# NON-CARRIER fixture for a stage name that IS a carrier in prompts/ — the predicate must
# follow the TEMPLATE, not the name.
printf 'P0 non-carrier prompt for {{slug}} at {{stage}}\n' > "$GPROMPTS/incorporate.txt"

# T-CG-DERIVED  THE PREDICATE IS TEMPLATE-DERIVED. This is the assertion the whole design
# rests on: ten T-ILG dispatches run real carrier stage NAMES (fix-code, qa, qa-fix, coding)
# against one-line fixtures with no <<<INCLUDE>>> at all, and they must stay unguarded. A
# stage-name list would refuse all ten. Without this test that inertness is an accident
# nobody would notice breaking.
run_in_pane "$GS:0.0" cgd "( cd $GROOT && $CGENV $BRIDGE dispatch --slug cg-derived --stage incorporate --worker codex-a --allow-blocked p0-cg )"
! out_of cgd | grep -q 'CONSTRAINT_LEDGER_REQUIRED' \
  && ok "T-CG-DERIVED a carrier-NAMED stage whose live template lacks the include is not guarded (the predicate follows the template)" \
  || bad "T-CG-DERIVED guarded a template with no include: $(out_of cgd | tr '\n' ' ')"

# T-CG-1  NEGATIVE: a carrier template with NO ledger refuses — exit 6, remedy printed, and
# NO pending row written. The refusal must precede every state mutation.
run_in_pane "$GS:0.0" cg1 "( cd $GROOT && $CGENV $BRIDGE dispatch --slug cg-neg --stage review --worker codex-a --allow-blocked p0-cg )"
if [ "$(rc_of cg1)" = 6 ] && out_of cg1 | grep -q 'CONSTRAINT_LEDGER_REQUIRED' \
   && out_of cg1 | grep -q 'constraints init --slug cg-neg' \
   && [ ! -f "$GROOT/.dev/proposals/cg-neg/forge-log.yml" ]; then
    ok "T-CG-1 a carrier stage with no ledger refuses (exit 6, no pending, remedy printed)"
else bad "T-CG-1 rc=$(rc_of cg1) $(out_of cg1 | tr '\n' ' ')"; fi

# T-CG-2  NEGATIVE: a schema-invalid ledger refuses too. PARSING IS NOT VALIDATING — a
# ledger that loads as YAML but whose operator row carries no verbatim is a row whose quote
# does not exist, which is the false authority this whole mechanism exists to prevent.
mkdir -p "$GROOT/.dev/proposals/cg-bad"
printf 'schema: forge-constraints/1\nconstraints:\n  - id: C1\n    source: operator\n    principle: p\n    scope: internal\n    check: c\n' > "$GROOT/.dev/proposals/cg-bad/constraints.yml"
run_in_pane "$GS:0.0" cg2 "( cd $GROOT && $CGENV $BRIDGE dispatch --slug cg-bad --stage review --worker codex-a --allow-blocked p0-cg )"
{ [ "$(rc_of cg2)" = 6 ] && out_of cg2 | grep -q "requires a non-empty 'verbatim'"; } \
  && ok "T-CG-2 source: operator without a verbatim is refused (schema, not just parse)" \
  || bad "T-CG-2 rc=$(rc_of cg2) $(out_of cg2 | tr '\n' ' ')"

# T-CG-3  POSITIVE: a valid ledger passes, the dispatch reaches cmd_log, and the ledger's
# content hash is recorded ON THE ENTRY. This is P6's only mechanical oracle, and P6 is the
# change's riskiest line — it must not be the one asserted by a checklist box.
mkdir -p "$GROOT/.dev/proposals/cg-pos"
printf 'schema: forge-constraints/1\nconstraints:\n  - id: C1\n    source: operator\n    verbatim: "no filtering at all"\n    source_ref: chat\n    asked_about: "the detail view"\n    principle: "the tool advises, the operator decides"\n    binds: "every render path"\n    scope: internal\n    check: "assert no row is withheld"\n    status: OPEN\n' > "$GROOT/.dev/proposals/cg-pos/constraints.yml"
run_in_pane "$GS:0.0" cg3 "( cd $GROOT && $CGENV $BRIDGE dispatch --slug cg-pos --stage review --worker codex-a --allow-blocked p0-cg )"
if ! out_of cg3 | grep -q 'CONSTRAINT_LEDGER_REQUIRED' \
   && [ -f "$GROOT/.dev/proposals/cg-pos/forge-log.yml" ] \
   && grep -Eq '^    constraints_sha256: [0-9a-f]{16}$' "$GROOT/.dev/proposals/cg-pos/forge-log.yml"; then
    ok "T-CG-3 a valid ledger passes the guard and its content hash lands on the dispatch entry"
else bad "T-CG-3 rc=$(rc_of cg3) $(out_of cg3 | tr '\n' ' ')"; fi

# T-CG-4  NON-REGRESSION: an ad-hoc stage is never guarded. Its template has no include and
# `adhoc` is not a prompt in the repo either, so both halves of the predicate say no.
run_in_pane "$GS:0.0" cg4 "( cd $GROOT && $CGENV $PBRIDGE dispatch --slug cg-ws --stage adhoc --worker codex-b --allow-blocked p0-cg )"
! out_of cg4 | grep -q 'CONSTRAINT_LEDGER_REQUIRED' \
  && ok "T-CG-4 a non-carrier stage (adhoc) is not guarded" \
  || bad "T-CG-4 guarded a non-carrier stage: $(out_of cg4 | tr '\n' ' ')"

# T-CG-DRYRUN  PLACEMENT PIN, and it deliberately asserts the OPPOSITE of T-ILG-DRYRUN.
# The ledger is an INPUT THE RENDER CONSUMES, so its guard sits BEFORE the --dry-run return:
# a dry run of a ledger-less carrier could not have produced a valid prompt anyway, and
# refusing it with the remedy text beats dying at render with a bare include error. The
# infra LOCK is a resource precondition and stays after the return. Do not "restore
# symmetry" by moving either one.
# A bare trailing `; echo` (T-ILG-DRYRUN's idiom) would clobber $? with echo's own rc=0,
# which is invisible there (0 is also T-ILG-DRYRUN's expected rc) but not here, where
# cgdry2 expects 6. Capture $? before the newline and re-exit it from the subshell.
run_in_pane "$GS:0.0" cgdry "( cd $GROOT && $CGENV $BRIDGE dispatch --slug cg-pos --stage review --worker codex-a --dry-run; _cgdry_rc=\$?; echo; exit \$_cgdry_rc )"
if [ "$(rc_of cgdry)" = 0 ] && out_of cgdry | grep -q 'OPERATOR CONSTRAINTS' \
   && ! out_of cgdry | grep -q 'CONSTRAINT_LEDGER_REQUIRED'; then
    ok "T-CG-DRYRUN --dry-run with a valid ledger renders the constraint block and is not refused"
else bad "T-CG-DRYRUN(valid) rc=$(rc_of cgdry) $(out_of cgdry | tr '\n' ' ')"; fi
run_in_pane "$GS:0.0" cgdry2 "( cd $GROOT && $CGENV $BRIDGE dispatch --slug cg-neg --stage review --worker codex-a --dry-run; _cgdry_rc=\$?; echo; exit \$_cgdry_rc )"
if [ "$(rc_of cgdry2)" = 6 ] && out_of cgdry2 | grep -q 'CONSTRAINT_LEDGER_REQUIRED'; then
    ok "T-CG-DRYRUN --dry-run of a ledger-less carrier is refused by the guard, not by a bare render error"
else bad "T-CG-DRYRUN(missing) rc=$(rc_of cgdry2) $(out_of cgdry2 | tr '\n' ' ')"; fi

# T-CG-OBS  KILL SWITCH, at the GUARD. Its render-site twin is T-OC-SYNTHETIC case 10; both
# are needed, because the render runs first and a lever at only one site is inoperative for
# half the cases.
run_in_pane "$GS:0.0" cgobs "( cd $GROOT && $CGENV FORGE_CONSTRAINTS_MODE=observe $BRIDGE dispatch --slug cg-obs --stage review --worker codex-a --allow-blocked p0-cg )"
{ [ "$(rc_of cgobs)" = 0 ] && out_of cgobs | grep -q 'WARN: CONSTRAINT_LEDGER_REQUIRED (observe mode)' \
  && grep -q 'GUARD_BLOCK:.*cg-obs.*reason=constraints-ledger-invalid mode=observe' "$GROOT/.dev/forge-tmp/orchestrator-events.log" \
  && grep -q 'OPERATOR CONSTRAINTS — UNAVAILABLE' "$GROOT/.dev/forge-tmp/codex-a-review-cg-obs.txt"; } \
  && ok "T-CG-OBS FORGE_CONSTRAINTS_MODE=observe warns, audits and delivers the placeholder" \
  || bad "T-CG-OBS rc=$(rc_of cgobs) $(out_of cgobs | tr '\n' ' ')"

# T-CG-MODE  a typo'd mode is a HARD ERROR, never a silent fall-through to observe. Same
# discipline as FORGE_INFRA_GUARD_MODE; the whole value of a rollback lever is that you
# cannot enable it by accident.
run_in_pane "$GS:0.0" cgmode "( cd $GROOT && $CGENV FORGE_CONSTRAINTS_MODE=enfroce $BRIDGE dispatch --slug cg-pos --stage review --worker codex-a --allow-blocked p0-cg )"
{ [ "$(rc_of cgmode)" = 1 ] && out_of cgmode | grep -q 'FORGE_CONSTRAINTS_MODE must be enforce|observe'; } \
  && ok "T-CG-MODE an invalid FORGE_CONSTRAINTS_MODE is a hard error" \
  || bad "T-CG-MODE rc=$(rc_of cgmode) $(out_of cgmode | tr '\n' ' ')"

# T-CG-SRC  --source-prompt resolves NO include (F14), so it is refused for a carrier stage
# even with a perfectly valid ledger. Refused BEFORE the render, so --dry-run cannot slip a
# constraint-free prompt through either.
mkdir -p "$GROOT/.dev/forge-tmp"; printf 'raw bytes\n' > "$GROOT/.dev/forge-tmp/cg-src.txt"
run_in_pane "$GS:0.0" cgsrc "( cd $GROOT && $CGENV $BRIDGE dispatch --slug cg-pos --stage review --worker codex-a --source-prompt $GROOT/.dev/forge-tmp/cg-src.txt --dry-run )"
{ [ "$(rc_of cgsrc)" = 6 ] && out_of cgsrc | grep -q 'source-prompt is not available'; } \
  && ok "T-CG-SRC --source-prompt is refused for a carrier stage, even with --dry-run" \
  || bad "T-CG-SRC rc=$(rc_of cgsrc) $(out_of cgsrc | tr '\n' ' ')"

# T-CG cleanup, in the T-ILG idiom: the cases that legitimately PASS the guard open REAL
# pendings, and guard_require_clean below scans every proposal for `response: null`.
guard_done cg-derived incorporate codex-a 3 cg-derived-clean || bad "T-CG cleanup: close cg-derived"
guard_done cg-pos     review      codex-a 3 cg-pos-clean     || bad "T-CG cleanup: close cg-pos"
guard_done cg-ws      adhoc       codex-b 4 cg-ws-clean      || bad "T-CG cleanup: close cg-ws"
guard_done cg-obs     review      codex-a 3 cg-obs-clean     || bad "T-CG cleanup: close cg-obs"

if [ "$(rc_of b17-dispatch)" = 0 ] && guard_capture_has 4 'codex-b-adhoc-b17-next.txt' \
   && grep -Eq 'GUARD_BLOCK: pipeline=multi stage=\? boundary=dispatch reason=allow-blocked-bypass n=1 .*bypassed=b17-hold.*allow_reason=p0-b17' "$GROOT/.dev/forge-tmp/orchestrator-events.log" \
   && ! out_of b17-dispatch | grep -q 'HOOK BLOCKED: send refused'; then
    ok "T-GUARD-B17-INTERNAL-DELIVERY"
else bad "T-GUARD-B17-INTERNAL-DELIVERY"; fi
guard_done b17-next adhoc codex-b 4 b17-next-clean || bad "B17 close dispatch"
guard_done b17-hold coding codex-a 3 b17-hold-clean || bad "B17 close holder"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B17" || exit 1

guard_block z-b18-a coding codex-a 3 b18-a || bad "B18 setup A"
guard_block a-b18-b coding codex-b 4 b18-b || bad "B18 setup B"
run_in_pane "$GS:0.0" b18-force-a "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a B18_FORCE_A )"
run_in_pane "$GS:0.0" b18-force-b "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-b B18_FORCE_B )"
b18_a_out="$(out_of b18-force-a)"; b18_b_out="$(out_of b18-force-b)"
if [ "$(rc_of b18-force-a)" != 0 ] && [ "$(rc_of b18-force-b)" != 0 ] \
   && printf '%s' "$b18_a_out" | grep -q 'a-b18-b/coding' && ! printf '%s' "$b18_a_out" | grep -q 'z-b18-a/coding' \
   && printf '%s' "$b18_b_out" | grep -q 'z-b18-a/coding' && ! printf '%s' "$b18_b_out" | grep -q 'a-b18-b/coding' \
   && ! guard_capture_has 3 B18_FORCE_A && ! guard_capture_has 4 B18_FORCE_B; then
    ok "T-GUARD-B18-FORCE-FILTER"
else bad "T-GUARD-B18-FORCE-FILTER"; fi
guard_done a-b18-b coding codex-b 4 b18-b-clean || bad "B18 close B"
run_in_pane "$GS:0.0" b18-own "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a B18_AFTER_B )"
if [ "$(rc_of b18-own)" = 0 ] && guard_capture_has 3 B18_AFTER_B; then
    ok "T-GUARD-B18-OWN-CONTINUE"
else bad "T-GUARD-B18-OWN-CONTINUE"; fi
guard_done z-b18-a coding codex-a 3 b18-a-clean || bad "B18 close A"
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-B18" || exit 1

# Duplicate-send guard (live trial 2026-12-02: a Codex host misread slow sends as failed and
# re-sent the same prompt twice with --force). Identical message to the same worker is refused
# within the window, even with --force; a different message, or a lapsed window, goes through.
guard_count(){ tmux capture-pane -p -S - -t "$GS:0.$1" 2>/dev/null | tr -d '\n' | grep -o "$2" | wc -l | tr -d ' '; }
run_in_pane "$GS:0.0" dup-1 "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a DUP_PROBE_ONE )"
run_in_pane "$GS:0.0" dup-2 "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a DUP_PROBE_ONE )"
run_in_pane "$GS:0.0" dup-3 "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a DUP_PROBE_TWO )"
run_in_pane "$GS:0.0" dup-4 "( cd $GROOT && FORGE_WATCH_TRIGGER=0 FORGE_SEND_DUPLICATE_WINDOW_S=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a DUP_PROBE_TWO )"
if [ "$(rc_of dup-1)" = 0 ] && [ "$(rc_of dup-2)" != 0 ] && out_of dup-2 | grep -q 'DUPLICATE_SEND' \
   && [ "$(rc_of dup-3)" = 0 ] && [ "$(rc_of dup-4)" = 0 ] \
   && [ "$(guard_count 3 DUP_PROBE_ONE)" -gt 0 ] \
   && [ "$(guard_count 3 DUP_PROBE_TWO)" = $(( 2 * $(guard_count 3 DUP_PROBE_ONE) )) ] \
   && grep -q 'SEND_DUPLICATE: pipeline=adhoc worker=codex-a' "$GROOT/.dev/forge-tmp/orchestrator-events.log"; then
    ok "T-SEND-DUPLICATE-REFUSED"
else bad "T-SEND-DUPLICATE-REFUSED (rc $(rc_of dup-1)/$(rc_of dup-2)/$(rc_of dup-3)/$(rc_of dup-4) one=$(guard_count 3 DUP_PROBE_ONE) two=$(guard_count 3 DUP_PROBE_TWO))"; fi
tmux send-keys -t "$GS:0.3" C-c 2>/dev/null; sleep 0.2

guard_require_clean "T-GUARD-FIXTURE-HYGIENE-PRE-ASK-CLOSE" || exit 1
mkdir -p "$GROOT/.dev/attention/archive"
for d1_status in DONE ERROR; do
    d1_tag="d1-$(printf '%s' "$d1_status" | tr '[:upper:]' '[:lower:]')"
    guard_log "$d1_tag" coding codex-a "$d1_tag" || { bad "T-D1-CALLBACK-$d1_status setup"; continue; }
    d1_ts=$(python3 - "$GROOT/.dev/proposals/$d1_tag/forge-log.yml" <<'PY'
import sys,yaml
rows=(yaml.safe_load(open(sys.argv[1])) or {}).get('entries') or []
print(rows[-1]['timestamp'])
PY
)
    d1_ask="ask-20260101T000000Z-$d1_tag"
    python3 - "$GROOT" "$d1_ask" "$d1_tag" "$d1_ts" "$GS" <<'PY'
import json,pathlib,sys
root,ask_id,slug,ts,session=sys.argv[1:]
record={'schema':'cc-attention/1','event':'ask','variant':'ask','ask_id':ask_id,
 'root':root,'session':session,'role':'worker','pane_index':'3','emitted_at':'2026-01-01T00:01:00Z',
 'mode':'stage','slug':slug,'stage':'coding','worker':'codex-a',
 'stage_binding':{'binding':'unique','pending_timestamp':ts}}
path=pathlib.Path(root)/'.dev/attention'/(ask_id+'.json'); path.write_text(json.dumps(record))
PY
    tmux send-keys -t "$GS:0.3" C-c 2>/dev/null || true
    sleep 0.2
    run_in_pane "$GS:0.3" "$d1_tag-callback" "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $d1_tag --stage coding --status $d1_status --worker codex-a --message d1-$d1_status --quiet )"
    python3 - "$GROOT/.dev/attention/archive/$d1_ask.json" "$d1_ts" <<'PY' \
      && ok "T-D1-CALLBACK-$d1_status" || bad "T-D1-CALLBACK-$d1_status"
import json,sys
record=json.load(open(sys.argv[1])); evidence=record['closed']['stage_evidence']
assert record['closed']['via']=='stage_reconcile'
assert evidence['trigger']=='callback' and evidence['pending_timestamp']==sys.argv[2]
PY
done

echo "== T-ASK-STAGE-BINDING-XSESSION real callback order =="
XSB="fbxsession-$$"; mk_session "$XSB" 220 50 "$GROOT"
XAINC="$(tmux display-message -p -t "$GS:0.0" '#{session_created}')"
XBINC="$(tmux display-message -p -t "$XSB:0.0" '#{session_created}')"
mkdir -p "$GROOT/.dev/proposals/xsession" "$GROOT/.dev/attention/archive"
cat > "$GROOT/.dev/proposals/xsession/forge-log.yml" <<YML
entries:
  - timestamp: "2026-01-01T00:00:00Z"
    stage: coding
    session: "$GS"
    incarnation: "$XAINC"
    to: codex-a
    response: null
  - timestamp: "2026-01-01T00:01:00Z"
    stage: coding
    session: "$XSB"
    incarnation: "$XBINC"
    to: codex-a
    response: null
YML
python3 - "$GROOT" "$GS" "$XSB" <<'PY'
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]); a=root/'.dev/attention'; session_a,session_b=sys.argv[2:]
base={'schema':'cc-attention/1','event':'ask','variant':'ask','root':str(root),'role':'worker',
 'pane_index':'3','emitted_at':'2026-01-01T00:02:00Z','mode':'stage','slug':'xsession',
 'stage':'coding','worker':'codex-a'}
rows=[
 ('ask-20260101T000000Z-xs-a',{**base,'session':session_a,
   'stage_binding':{'binding':'unique','pending_timestamp':'2026-01-01T00:00:00Z','session':session_a,'to':'codex-a'}}),
 ('ask-20260101T000000Z-xs-amb',{**base,'session':None,
   'stage_binding':{'binding':'ambiguous','candidates':['2026-01-01T00:00:00Z','2026-01-01T00:01:00Z']}})]
for aid,record in rows: (a/(aid+'.json')).write_text(json.dumps({**record,'ask_id':aid}))
PY
run_in_pane "$XSB:0.3" xs-b-callback "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug xsession --stage coding --status DONE --worker codex-a --message B-done --quiet )"
{ test -f "$GROOT/.dev/attention/ask-20260101T000000Z-xs-a.json" \
  && test -f "$GROOT/.dev/attention/ask-20260101T000000Z-xs-amb.json"; } \
  && ok "T-ASK-STAGE-BINDING-XSESSION B leaves A and ambiguous open" \
  || bad "T-ASK-STAGE-BINDING-XSESSION closed too early"
run_in_pane "$GS:0.3" xs-a-callback "( cd $GROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug xsession --stage coding --status DONE --worker codex-a --message A-done --quiet )"
python3 - "$GROOT" <<'PY' && ok "T-ASK-STAGE-BINDING-XSESSION A then ambiguous close" || bad "T-ASK-STAGE-BINDING-XSESSION final"
import json,pathlib,sys
a=pathlib.Path(sys.argv[1])/'.dev/attention/archive'
unique=json.loads((a/'ask-20260101T000000Z-xs-a.json').read_text())['closed']['stage_evidence']
amb=json.loads((a/'ask-20260101T000000Z-xs-amb.json').read_text())['closed']['stage_evidence']
assert unique['pending_timestamp']=='2026-01-01T00:00:00Z'
assert amb['candidate_timestamps']==['2026-01-01T00:00:00Z','2026-01-01T00:01:00Z']
assert set(amb['response_prefixes'])==set(amb['candidate_timestamps'])
assert all(amb['response_prefixes'].values())
PY
tmux kill-session -t "$XSB" 2>/dev/null || true
guard_require_clean "T-GUARD-FIXTURE-HYGIENE-FINAL" || exit 1
tmux kill-session -t "$GS" 2>/dev/null

# ---- stale-alert-lifecycle D1/D2 (headless log-response close) ----
echo "== stale-alert D1 ask-archival / D2 orphan-audit =="
mkS(){ local d="$WORK/$1"; mkdir -p "$d/.claude" "$d/.dev/proposals/$2" "$d/.dev/forge-tmp/callbacks" "$d/.dev/attention/archive"; printf 'name: %s\nforge:\n  expected_root: %s\n' "$1" "$d" > "$d/.claude/forge-project.yml"; printf '%s' "$d"; }
seed_ask(){ printf '{"schema":"cc-attention/1","event":"ask","variant":"ask","session":null,"root":"%s","emitted_at":"2026-07-20T00:00:00Z","ask_id":"%s","mode":"stage","slug":"%s","stage":"%s","worker":"codex-a","question_snippet":"q"}\n' "$1" "$2" "$3" "$4" > "$1/.dev/attention/$2.json"; }

# These closes are headless by design. Run from inside an operator's tmux pane, the
# inherited TMUX/TMUX_PANE made the bridge refuse them (identity MISMATCH against the
# fixture root): D1 and D2 failed, and the gate-negative "passed" only because nothing ran.
HEADLESS="env -u TMUX -u TMUX_PANE -u TMUX_SESSION"

# D1: a terminal DONE close archives a resolved ask (no other open pending).
SD1="$(mkS sd1 s1)"
printf 'pipeline: s1\nentries:\n  - timestamp: "2026-07-20T00:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$SD1/.dev/proposals/s1/forge-log.yml"
seed_ask "$SD1" ask-d1 s1 coding
( cd "$SD1" && FORGE_WATCH_TRIGGER=0 $HEADLESS "$BRIDGE" log-response --slug s1 --response "FORGE_DONE: coding" --to codex-a --stage coding ) >"$WORK/sd1.out" 2>&1
if [ ! -f "$SD1/.dev/attention/ask-d1.json" ] && [ -f "$SD1/.dev/attention/archive/ask-d1.json" ]; then
    ok "T-D1-ARCHIVE-ON-CLOSE resolved ask archived on terminal close"
else bad "T-D1-ARCHIVE-ON-CLOSE"; fi

# D1 gate-negative: a second open pending on the stage → ask NOT archived.
SD1N="$(mkS sd1n s1)"
printf 'pipeline: s1\nentries:\n  - timestamp: "2026-07-20T00:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n  - timestamp: "2026-07-20T00:05:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$SD1N/.dev/proposals/s1/forge-log.yml"
seed_ask "$SD1N" ask-d1n s1 coding
( cd "$SD1N" && FORGE_WATCH_TRIGGER=0 $HEADLESS "$BRIDGE" log-response --slug s1 --response "FORGE_DONE: coding" --to codex-a --stage coding ) >"$WORK/sd1n.out" 2>&1
if grep -q '^Updated: s1 ' "$WORK/sd1n.out" && ! grep -q 'command not found' "$WORK/sd1.out" \
   && [ -f "$SD1N/.dev/attention/ask-d1n.json" ] && [ ! -f "$SD1N/.dev/attention/archive/ask-d1n.json" ]; then
    ok "T-D1-GATE-NEGATIVE ask NOT archived while an open pending remains"
else bad "T-D1-GATE-NEGATIVE (ask archived despite open pending)"; fi

# D2: closing a twin with a DIFFERENT `to` emits WARN_ORPHAN_PENDING and leaves the
# cross-identity orphan OPEN (never auto-closed, P1-WC).
SD2="$(mkS sd2 s2)"
printf 'pipeline: s2\nentries:\n  - timestamp: "2026-07-19T16:17:29Z"\n    stage: fix-code\n    to: claude\n    response: null\n  - timestamp: "2026-07-19T16:19:50Z"\n    stage: fix-code\n    to: claude-sonnet\n    response: null\n' > "$SD2/.dev/proposals/s2/forge-log.yml"
: > "$SD2/.dev/forge-tmp/orchestrator-events.log"
( cd "$SD2" && FORGE_WATCH_TRIGGER=0 $HEADLESS "$BRIDGE" log-response --slug s2 --response "FORGE_DONE: fix-code" --to claude-sonnet --stage fix-code ) >"$WORK/sd2.out" 2>&1
n_orphan_open=$(grep -c 'response: null' "$SD2/.dev/proposals/s2/forge-log.yml")
if grep -q 'WARN_ORPHAN_PENDING: pipeline=s2 stage=fix-code .*orphan_ts=2026-07-19T16:17:29Z' "$SD2/.dev/forge-tmp/orchestrator-events.log" \
   && [ "$n_orphan_open" = 1 ]; then
    ok "T-D2-ORPHAN-AUDIT WARN_ORPHAN_PENDING emitted; cross-identity orphan left OPEN"
else bad "T-D2-ORPHAN-AUDIT (audit=$(grep -c WARN_ORPHAN_PENDING "$SD2/.dev/forge-tmp/orchestrator-events.log") open=$n_orphan_open)"; fi

# ---- Name-reuse / incarnation (R10, CG-6) ----
echo "== name-reuse / incarnation (R10) =="

# Hermetic stage-prompt template (dispatch resolves FORGE_PROMPTS_DIR/<stage>.txt).
PDIR="$WORK/prompts"; mkdir -p "$PDIR"
printf 'adhoc test prompt for {{slug}}\n' > "$PDIR/adhoc.txt"

# T-REUSE-BLOCK: a dead predecessor's orphan (same name, DIFFERENT incarnation) must
# not block a reborn session's dispatch.
drb="$rootA/.dev/proposals/rb1"; mkdir -p "$drb"
cat > "$drb/forge-log.yml" <<EOF
pipeline: rb1
entries:
  - timestamp: "2026-07-11T00:01:00Z"
    stage: adhoc
    to: codex-a
    session: $S2
    incarnation: 1111111
    prompt: old
    response: null
    files: []
EOF
run_in_pane "$S2:0.0" reuseblock "FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$PDIR FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug rb1 --stage adhoc --worker codex-a"
if [ "$(rc_of reuseblock)" = "0" ] && ! out_of reuseblock | grep -q "HOOK BLOCKED"; then
    ok "T-REUSE-BLOCK reborn session not blocked by dead incarnation's orphan"
else
    bad "T-REUSE-BLOCK reborn session not blocked (rc=$(rc_of reuseblock) out=$(out_of reuseblock | head -3 | tr '\n' ' '))"
fi

# T-REUSE-LEGACY: a legacy pending (no incarnation field) still blocks by name.
drl="$rootA/.dev/proposals/rl1"; mkdir -p "$drl"
cat > "$drl/forge-log.yml" <<EOF
pipeline: rl1
entries:
  - timestamp: "2026-07-11T00:02:00Z"
    stage: adhoc
    to: codex-a
    session: $S2
    prompt: legacy
    response: null
    files: []
EOF
run_in_pane "$S2:0.0" reuselegacy "FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$PDIR FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug rl1 --stage adhoc --worker codex-a"
if [ "$(rc_of reuselegacy)" != "0" ] && out_of reuselegacy | grep -q "open pending"; then
    ok "T-REUSE-LEGACY legacy no-incarnation pending still blocks by name"
else
    bad "T-REUSE-LEGACY legacy pending still blocks (rc=$(rc_of reuselegacy))"
fi

# T-REUSE-SUPERSEDE: a reborn name cannot supersede its predecessor incarnation
# and never reaches a different-named session's pending.
drs="$rootA/.dev/proposals/rs1"; mkdir -p "$drs"
cat > "$drs/forge-log.yml" <<EOF
pipeline: rs1
entries:
  - timestamp: "2026-07-11T00:03:00Z"
    stage: adhoc
    to: codex-a
    session: $S2
    incarnation: 2222222
    prompt: orphan
    response: null
    files: []
  - timestamp: "2026-07-11T00:03:01Z"
    stage: adhoc
    to: codex-a
    session: $S1
    prompt: other-session
    response: null
    files: []
EOF
REUSE_CB="$rootA/.dev/forge-tmp/callbacks/rs1-adhoc.$S2.2222222.callback"
cat > "$REUSE_CB" <<EOF
slug: rs1
stage: adhoc
status: BLOCKED
worker: codex-a
session: $S2
incarnation: 2222222
callback_id: reuse-predecessor
timestamp: 2026-07-11T00:03:02Z
selected_pending_timestamp: "2026-07-11T00:03:00Z"
message: predecessor
EOF
REUSE_CB_BEFORE="$(shasum -a 256 "$REUSE_CB" | awk '{print $1}')"
run_in_pane "$S2:0.0" reusesup "FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$PDIR FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug rs1 --stage adhoc --worker codex-a --supersede"
reuse_inc="$(tmux display-message -p -t "$S2:0.0" '#{session_created}')"
supok=$(python3 - "$drs/forge-log.yml" "$S1" "$S2" "$reuse_inc" <<'PY'
import sys,yaml
d=yaml.safe_load(open(sys.argv[1])); s1,s2,cur=sys.argv[2:5]
orphan=[e for e in d['entries'] if e.get('session')==s2 and str(e.get('incarnation',''))=='2222222']
other=[e for e in d['entries'] if e.get('session')==s1]
current=[e for e in d['entries'] if e.get('session')==s2 and str(e.get('incarnation',''))==cur]
print('OK' if orphan and orphan[0]['response'] is None and other and other[0]['response'] is None and len(current)==1 and current[0]['response'] is None else 'NO')
PY
)
if [ "$(rc_of reusesup)" = "0" ] && [ "$supok" = "OK" ] \
   && [ "$REUSE_CB_BEFORE" = "$(shasum -a 256 "$REUSE_CB" | awk '{print $1}')" ] \
   && [ -z "$(find "$rootA/.dev/forge-tmp/callbacks/archive" -name 'rs1-*' -print -quit 2>/dev/null)" ]; then
    ok "T-REUSE-SUPERSEDE predecessor and other session remain immutable"
else
    bad "T-REUSE-SUPERSEDE (rc=$(rc_of reusesup) supok=$supok)"
fi

# T-REUSE-ROUNDTRIP: to:claude local entries carry incarnation; YAML + renderer tolerate it.
run_in_pane "$S2:0.0" reusert "FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug rt1 --stage adhoc --from claude --to claude --prompt p"
rtinc=$(grep -A2 "to: claude" "$rootA/.dev/proposals/rt1/forge-log.yml" 2>/dev/null | sed -n 's/^ *incarnation: //p' | head -1)
if [ "$(rc_of reusert)" = "0" ] && [ -n "$rtinc" ] \
   && python3 -c "import yaml,sys; yaml.safe_load(open('$rootA/.dev/proposals/rt1/forge-log.yml')); yaml.safe_load(open('$rootA/.dev/forge-log.yml'))" 2>/dev/null; then
    ok "T-REUSE-ROUNDTRIP to:claude entry carries incarnation; logs round-trip as YAML"
else
    bad "T-REUSE-ROUNDTRIP (rc=$(rc_of reusert) inc='$rtinc')"
fi
run_in_pane "$S2:0.0" reusestatus "FORGE_WATCH_TRIGGER=0 $BRIDGE status"
[ "$(rc_of reusestatus)" = "0" ] \
    && ok "T-REUSE-ROUNDTRIP status renderer tolerates the incarnation field" \
    || bad "T-REUSE-ROUNDTRIP status renderer (rc=$(rc_of reusestatus))"

# ---- #41 broker lost-callback deadlock: callback-free reap fallback (C1-C4, D1-D3) ----
# The wedge: a worker's callback file never lands, the broker delivery stays open, and
# every later dispatch dies at DELIVERY_ALREADY_ACTIVE because the ONLY recovery path was
# gated on the very artifact whose loss caused the wedge. These cases drive cmd_dispatch's
# registration_rc==6 block through the stub's FORGE_BROKER_REGISTER_ACTIVE seam.
# They need a REAL pane: cmd_dispatch's first act is `require_identity dispatch host-pane`.
echo "== broker lost-callback deadlock (#41) =="
RPROOT="$(mkR rpreap)"; RPS="fbreap-$$"
mk_session "$RPS" 200 50 "$RPROOT"
sleep 1
RPCB="$RPROOT/.dev/forge-tmp/callbacks"; mkdir -p "$RPCB"
RPEV="$RPROOT/.dev/forge-tmp/orchestrator-events.log"
RPCAP="$WORK/reap-capture.jsonl"
RPMARK="$WORK/reap-closed-marker"
RPENV="FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$PDIR FORGE_WORKER_HYGIENE_MODE=observe FORGE_BROKER_REGISTER_ACTIVE=1 FORGE_BROKER_CAPTURE=$RPCAP FORGE_BROKER_CLOSED_MARKER=$RPMARK"

reap_reset(){ rm -f "$RPCB"/*.callback "$RPMARK" 2>/dev/null; : > "$RPCAP"; : > "$RPEV"; }
reap_cb(){ printf 'slug: %s\nstage: adhoc\nstatus: DONE\nworker: codex-a\ndelivery_id: delivery-test\ncallback_id: %s\ntimestamp: 2026-09-03T00:00:00Z\nmessage: fixture\n' "$1" "$2" > "$RPCB/$2.callback"; }
reap_actions(){ python3 - "$RPCAP" <<'PY'
import json,sys
for line in open(sys.argv[1]):
    line=line.strip()
    if not line: continue
    try: print(json.loads(line).get('action',''))
    except ValueError: pass
PY
}
# A successful dispatch leaves an open pending; the worker-lock guard refuses the next
# dispatch until it is closed. Mirrors guard_done.
reap_close(){ tmux send-keys -t "$RPS:0.3" C-c 2>/dev/null; sleep 0.3
    run_in_pane "$RPS:0.3" "$1-close" "( cd $RPROOT && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $1 --stage adhoc --status DONE --worker codex-a --message reap-fixture-done --quiet )"; }

# T1 (C1/C2): no callback carries the blocking delivery id -> auto reap + ONE retry -> DISPATCHED.
reap_reset
run_in_pane "$RPS:0.0" reap-t1 "( cd $RPROOT && $RPENV $PBRIDGE dispatch --slug reapt1 --stage adhoc --worker codex-a )"
if [ "$(rc_of reap-t1)" = 0 ] && out_of reap-t1 | grep -q 'DISPATCHED' \
   && reap_actions | grep -qx 'reap-delivery' \
   && grep -q 'LIFECYCLE_AUTO_REAPED' "$RPEV" \
   && ! grep -q 'BROKER_REGISTRATION_FAILED' "$RPEV"; then
    ok "T-REAP-1 missing callback recovers via broker-side reap + one retry (C1,C2)"
else bad "T-REAP-1 (rc=$(rc_of reap-t1) actions=$(reap_actions | tr '\n' ' ') out=$(out_of reap-t1 | tail -6 | tr '\n' ' '))"; fi

# T3 (D1): the emitted reap intent must NOT carry `force`. reap-delivery reads
# `request.get("force") is True`; adding the key would reap a LIVE delivery and re-open
# regression N-7. This assertion exists to fail if anyone adds it to make a test pass.
t3="$(python3 - "$RPCAP" <<'PY'
import json,sys
found=[]
for line in open(sys.argv[1]):
    line=line.strip()
    if not line: continue
    try: d=json.loads(line)
    except ValueError: continue
    if d.get('action')=='reap-delivery': found.append(d)
if len(found)!=1: print('BAD n=%d'%len(found)); raise SystemExit
d=found[0]
if 'force' in d: print('BAD force-key-present'); raise SystemExit
if set(d)!={'action','session','pane','operator_command'}: print('BAD keys=%s'%sorted(d)); raise SystemExit
if d['pane']!='3': print('BAD pane=%s'%d['pane']); raise SystemExit
if not d['session']: print('BAD empty-session'); raise SystemExit
print('OK')
PY
)"
[ "$t3" = OK ] \
    && ok "T-REAP-3 reap intent omits 'force' entirely; expired-only precondition intact (D1)" \
    || bad "T-REAP-3 ($t3)"
reap_close reapt1

# T2 (C3): an AMBIGUOUS callback set (two files, same delivery_id) is not evidence of a
# terminal state -> it takes the same reap path, not the old silent dead end.
reap_reset
reap_cb reapt2 reapt2-a
reap_cb reapt2 reapt2-b
run_in_pane "$RPS:0.0" reap-t2 "( cd $RPROOT && $RPENV $PBRIDGE dispatch --slug reapt2 --stage adhoc --worker codex-a )"
if [ "$(rc_of reap-t2)" = 0 ] && out_of reap-t2 | grep -q 'DISPATCHED' \
   && reap_actions | grep -qx 'reap-delivery' \
   && ! reap_actions | grep -qx 'reconcile-delivery' \
   && grep -q 'LIFECYCLE_AUTO_REAPED' "$RPEV" \
   && ! grep -q 'BROKER_REGISTRATION_FAILED' "$RPEV"; then
    ok "T-REAP-2 ambiguous callback match takes the reap path, never reconcile (C3)"
else bad "T-REAP-2 (rc=$(rc_of reap-t2) actions=$(reap_actions | tr '\n' ' ') out=$(out_of reap-t2 | tail -6 | tr '\n' ' '))"; fi
reap_close reapt2

# T6 (must-not-break): exactly ONE matching callback with status DONE still takes the
# pre-existing reconcile-delivery path and still emits LIFECYCLE_RECONCILED. No reap.
reap_reset
reap_cb reapt6 reapt6-only
run_in_pane "$RPS:0.0" reap-t6 "( cd $RPROOT && $RPENV $PBRIDGE dispatch --slug reapt6 --stage adhoc --worker codex-a )"
if [ "$(rc_of reap-t6)" = 0 ] && out_of reap-t6 | grep -q 'DISPATCHED' \
   && reap_actions | grep -qx 'reconcile-delivery' \
   && ! reap_actions | grep -qx 'reap-delivery' \
   && grep -q 'LIFECYCLE_RECONCILED' "$RPEV" \
   && ! grep -q 'LIFECYCLE_RECONCILE_REFUSED' "$RPEV"; then
    ok "T-REAP-6 single-match reconcile path unchanged (must-not-break)"
else bad "T-REAP-6 (rc=$(rc_of reap-t6) actions=$(reap_actions | tr '\n' ' ') out=$(out_of reap-t6 | tail -6 | tr '\n' ' '))"; fi
reap_close reapt6

# T4 (D2): the broker refuses DELIVERY_NOT_EXPIRED -> dispatch still FAILS. The fix must
# never convert a refusal into a success by any other route.
# T5 (C4): that refusal names the blocking delivery and the literal remedy on stderr.
# T7 (C4/MINOR-1): and the BROKER_REGISTRATION_FAILED event record names it too.
reap_reset
run_in_pane "$RPS:0.0" reap-t4 "( cd $RPROOT && $RPENV FORGE_BROKER_REAP_REFUSE=DELIVERY_NOT_EXPIRED $PBRIDGE dispatch --slug reapt4 --stage adhoc --worker codex-a )"
if [ "$(rc_of reap-t4)" != 0 ] && ! out_of reap-t4 | grep -q 'DISPATCHED' \
   && reap_actions | grep -qx 'reap-delivery' \
   && [ ! -e "$RPROOT/.dev/proposals/reapt4/forge-log.yml" ]; then
    ok "T-REAP-4 an unexpired delivery still refuses; no dispatch, no pending (D2)"
else bad "T-REAP-4 (rc=$(rc_of reap-t4) actions=$(reap_actions | tr '\n' ' ') out=$(out_of reap-t4 | tail -6 | tr '\n' ' '))"; fi

if out_of reap-t4 | grep -q 'delivery-test' \
   && out_of reap-t4 | grep -q 'forge codex-broker reap' \
   && out_of reap-t4 | grep -q -- '--force'; then
    ok "T-REAP-5 the surviving refusal is actionable on stderr: delivery id + remedy (C4)"
else bad "T-REAP-5 ($(out_of reap-t4 | tail -8 | tr '\n' ' '))"; fi

if grep 'BROKER_REGISTRATION_FAILED' "$RPEV" | grep -q 'delivery_id=delivery-test'; then
    ok "T-REAP-7 BROKER_REGISTRATION_FAILED names the blocking delivery id (C4, MINOR-1)"
else bad "T-REAP-7 ($(grep 'BROKER_REGISTRATION_FAILED' "$RPEV" | tr '\n' ' '))"; fi

tmux kill-session -t "$RPS" 2>/dev/null

# P1-E read-only audit matrix (fixture bytes must not change).
ED="$rootA/.dev/forge-tmp/callbacks"; mkdir -p "$ED"; ES="p1e-audit"; EST="coding"
S2INC="$(tmux display-message -p -t "$S2:0.0" '#{session_created}')"
write_ecb(){ local f="$1" sess="$2" inc="$3" extra="$4"; cat > "$ED/$f" <<EOF
slug: $ES
stage: $EST
status: BLOCKED
worker: codex-a
${sess:+session: $sess}
${inc:+incarnation: $inc}
origin:
callback_id: $f-id
timestamp: 2026-07-14T00:00:00Z
$extra
message: audit
EOF
}
write_ecb "$ES-$EST.$S2.$S2INC.callback" "$S2" "$S2INC" ""
dev_fingerprint(){ python3 - "$rootA/.dev" <<'PY'
import hashlib,os,sys
root=sys.argv[1]; h=hashlib.sha256()
for base,dirs,files in os.walk(root):
    dirs.sort(); files.sort()
    for name in dirs:
        h.update(b'D\0'+os.path.relpath(os.path.join(base,name),root).encode()+b'\0')
    for name in files:
        p=os.path.join(base,name); h.update(b'F\0'+os.path.relpath(p,root).encode()+b'\0')
        with open(p,'rb') as f:
            for chunk in iter(lambda:f.read(65536),b''): h.update(chunk)
print(h.hexdigest())
PY
}
before=$(dev_fingerprint)
run_in_pane "$S2:0.0" e-audit-exact "FORGE_WATCH_TRIGGER=0 $BRIDGE blocked-audit --root $rootA --json"
run_in_pane "$S2:0.0" e-audit-human "FORGE_WATCH_TRIGGER=0 $BRIDGE blocked-audit --root $rootA"
after=$(dev_fingerprint)
if [ "$(rc_of e-audit-exact)" = 0 ] && [ "$(rc_of e-audit-human)" = 0 ] \
  && out_of e-audit-exact | grep -q '"classification": "exact-current"' \
  && out_of e-audit-exact | grep -q '"zero_ambiguity": true' \
  && out_of e-audit-human | grep -q 'classification=exact-current.*suggest=manual identity disposition; do not use legacy mutators' \
  && out_of e-audit-human | grep -q 'MUTATES NOTHING' && [ "$before" = "$after" ]; then
  ok "T-P1E-AUDIT-BOTH-MODES-WHOLE-DEV-NOMUTATION"
else bad "T-P1E-AUDIT-BOTH-MODES-WHOLE-DEV-NOMUTATION"; fi
S1INC="$(tmux display-message -p -t "$S1:0.0" '#{session_created}')"
cat > "$ED/p1e-concurrent-coding.$S1.$S1INC.callback" <<EOF
slug: p1e-concurrent
stage: coding
status: BLOCKED
worker: codex-a
session: $S1
incarnation: $S1INC
callback_id: concurrent-other
timestamp: 2026-07-14T00:00:00Z
message: other live same-root owner
EOF
printf '%s\t%s\t$1\t%s\n%s\t%s\t$2\t%s\n' \
  "$S1" "$rootA" "$S1INC" "$S2" "$rootA" "$S2INC" > "$WORK/p1e-concurrent-live.tsv"
run_in_pane "$S2:0.0" e-audit-concurrent "FORGE_BLOCKED_AUDIT_TMUX_LIST=$WORK/p1e-concurrent-live.tsv FORGE_WATCH_TRIGGER=0 $BRIDGE blocked-audit --root $rootA --json"
out_of e-audit-concurrent | sed '/^DONE_/d' | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["summary"]["ambiguous"]==0; assert any(r.get("file","").startswith("p1e-concurrent-coding.") and r.get("classification")=="exact-current" for r in d["items"])' \
  && ok "T-P1E-AUDIT-CONCURRENT-SAME-ROOT" || bad "T-P1E-AUDIT-CONCURRENT-SAME-ROOT"
rm -f "$ED/p1e-concurrent-coding.$S1.$S1INC.callback"
write_ecb "$ES-$EST.$S2.callback" "$S2" "" ""
run_in_pane "$S2:0.0" e-audit-amb "FORGE_WATCH_TRIGGER=0 $BRIDGE blocked-audit --root $rootA --json"
out_of e-audit-amb | grep -q '"ambiguous": 2' && ok "T-P1E-AUDIT-CARDINALITY" || bad "T-P1E-AUDIT-CARDINALITY"
rm -f "$ED/$ES-$EST.$S2.callback" "$ED/$ES-$EST.$S2.$S2INC.callback"
write_ecb "$ES-$EST.$S2.111.callback" "$S2" 111 ""
write_ecb "$ES-$EST.$S2.222.callback" "$S2" 222 ""
write_ecb "$ES-$EST.dead-session.333.callback" "dead-session" 333 ""
S3INC="$(tmux display-message -p -t "$S3:0.0" '#{session_created}')"
write_ecb "$ES-$EST.$S3.$S3INC.callback" "$S3" "$S3INC" ""
printf '%s\t%s\t$2\t%s\n%s\t%s\t$3\t%s\n' "$S2" "$rootA" 222 "$S3" "$rootC" "$S3INC" > "$WORK/p1e-live.tsv"
FORGE_BLOCKED_AUDIT_TMUX_LIST="$WORK/p1e-live.tsv" run_in_pane "$S2:0.0" e-audit-rebirth "FORGE_BLOCKED_AUDIT_TMUX_LIST=$WORK/p1e-live.tsv FORGE_WATCH_TRIGGER=0 $BRIDGE blocked-audit --root $rootA --json"
out_of e-audit-rebirth | grep -q 'foreign-incarnation' && out_of e-audit-rebirth | grep -q 'dead-incarnation' \
  && ok "T-P1E-AUDIT-REBIRTH-FOREIGN-DEAD" || bad "T-P1E-AUDIT-REBIRTH-FOREIGN-DEAD"
rm -f "$ED/$ES-$EST."*.callback
write_ecb "$ES-$EST.wrong.callback" "$S2" "" ""
printf 'slug: %s\nstage: %s\nstatus: BLOCKED\nunknown_future: x\nmessage: x\n' "$ES" "$EST" > "$ED/$ES-$EST.callback"
printf 'slug: p1e-required\nstage: coding\nstatus: BLOCKED\nworker: codex-a\ntimestamp: 2026-07-14T00:00:00Z\nmessage: missing callback id\n' > "$ED/p1e-required-coding.callback"
printf 'slug: p1e-inc-only\nstage: coding\nstatus: BLOCKED\nworker: codex-a\nincarnation: 404\ncallback_id: inc-only\ntimestamp: 2026-07-14T00:00:00Z\nmessage: invalid shape\n' > "$ED/p1e-inc-only-coding.callback"
printf '[unterminated\n' > "$ED/p1e-malformed-coding.callback"
run_in_pane "$S2:0.0" e-audit-invalid "FORGE_WATCH_TRIGGER=0 $BRIDGE blocked-audit --root $rootA --json"
out_of e-audit-invalid | grep -q 'header-filename-mismatch' && out_of e-audit-invalid | grep -q 'unknown-header' \
  && out_of e-audit-invalid | grep -q 'malformed-header' \
  && out_of e-audit-invalid | grep -q 'incarnation-without-session' \
  && out_of e-audit-invalid | grep -q '"p1_wc_ready": false' \
  && ok "T-P1E-AUDIT-HEADER-NEGATIVES" || bad "T-P1E-AUDIT-HEADER-NEGATIVES"
rm -f "$ED/$ES-$EST"*.callback
rm -f "$ED/p1e-required-coding.callback" "$ED/p1e-inc-only-coding.callback" "$ED/p1e-malformed-coding.callback"

# Human guidance remains actionable only for shapes today's mutators can see.
write_ecb "$ES-$EST.$S2.callback" "$S2" "" ""
run_in_pane "$S2:0.0" e-audit-legacy-human "FORGE_WATCH_TRIGGER=0 $BRIDGE blocked-audit --root $rootA"
out_of e-audit-legacy-human | grep -q 'classification=session-only-legacy.*suggest=legacy-compatible: inspect; park / consume / supersede' \
  && ok "T-P1E-AUDIT-LEGACY-GUIDANCE" || bad "T-P1E-AUDIT-LEGACY-GUIDANCE"
rm -f "$ED/$ES-$EST.$S2.callback"
CLEANROOT="$WORK/p1e-clean-root"; mkdir -p "$CLEANROOT/.dev/forge-tmp/callbacks"
mkdir -p "$WORK/p1e-clean-home"
out=$(HOME="$WORK/p1e-clean-home" FORGE_WATCH_TRIGGER=0 "$BRIDGE" blocked-audit --root "$CLEANROOT" 2>&1); rc=$?
[ "$rc" -eq 0 ] && printf '%s' "$out" | grep -q 'blocked-audit: clean (no residue)' \
  && ok "T-P1E-AUDIT-HUMAN-CLEAN" || bad "T-P1E-AUDIT-HUMAN-CLEAN"

# The active wait reader, not only the audit, rejects a constructed-path file
# missing one of worker/callback_id/timestamp/message before any status projection.
cat > "$ED/$ES-$EST.$S2.$S2INC.callback" <<EOF
slug: $ES
stage: $EST
status: BLOCKED
session: $S2
incarnation: $S2INC
callback_id: scan-required
timestamp: 2026-07-14T00:00:00Z
message: missing worker
EOF
run_in_pane "$S2:0.0" e-scan-required "FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $ES --stage $EST --worker codex-a --timeout 1 --interval 0.1"
[ "$(rc_of e-scan-required)" = 1 ] && out_of e-scan-required | grep -q 'CALLBACK_HEADER_INVALID' \
  && ok "T-P1E-SCAN-REQUIRED-HEADERS" || bad "T-P1E-SCAN-REQUIRED-HEADERS"
rm -f "$ED/$ES-$EST.$S2.$S2INC.callback"

# The production wait path selects one valid exact candidate.
write_ecb "$ES-$EST.$S2.$S2INC.callback" "$S2" "$S2INC" ""
run_in_pane "$S2:0.0" e-scan-exact "FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $ES --stage $EST --worker codex-a --timeout 3 --interval 0.1"
[ "$(rc_of e-scan-exact)" = 0 ] && out_of e-scan-exact | grep -q 'STATUS: BLOCKED' \
  && ok "T-P1E-WAIT-EXACT" || bad "T-P1E-WAIT-EXACT"

# #56 D4: a callback carrying no delivery metadata cannot be proven stale, so a NEWER
# delivery-bound pending for the same identity must not stop it from emitting. Uses its own
# slug and fixtures so the $ES-$EST exact callback the contention cases below reuse is untouched.
B56L=b56legacy
mkdir -p "$rootA/.dev/proposals/$B56L"
cat > "$rootA/.dev/proposals/$B56L/forge-log.yml" <<EOF2
pipeline: $B56L
entries:
  - timestamp: "2026-07-16T01:00:00Z"
    stage: $EST
    to: codex-a
    session: $S2
    incarnation: $S2INC
    delivery_id: delivery-test
    response: null
EOF2
cat > "$ED/$B56L-$EST.$S2.$S2INC.callback" <<EOF2
slug: $B56L
stage: $EST
status: BLOCKED
worker: codex-a
session: $S2
incarnation: $S2INC
origin:
callback_id: b56-legacy-id
timestamp: 2026-07-14T00:00:00Z
message: legacy
EOF2
run_in_pane "$S2:0.0" b56-legacy "FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $B56L --stage $EST --worker codex-a --timeout 3 --interval 0.1"
if [ "$(rc_of b56-legacy)" = 0 ] && out_of b56-legacy | grep -q 'STATUS: BLOCKED' \
   && out_of b56-legacy | grep -q 'CALLBACK_ID: b56-legacy-id'; then
    ok "T-B56-WAIT-LEGACY-CALLBACK-STILL-EMITS"
else bad "T-B56-WAIT-LEGACY-CALLBACK-STILL-EMITS (rc=$(rc_of b56-legacy) out=$(out_of b56-legacy | tr '\n' ' '))"; fi
rm -f "$ED/$B56L-$EST.$S2.$S2INC.callback"; rm -rf "$rootA/.dev/proposals/$B56L"

# A lock miss is a poll miss: release after one short acquisition ceiling and
# the same wait proceeds to select the exact callback.
LOCK="$rootA/.dev/forge-tmp/locks/lifecycle-${ES}--${EST}.lock"; mkdir -p "$(dirname "$LOCK")"
READY="$WORK/p1e-busy-release-ready"
python3 - "$LOCK" "$READY" <<'PY' &
import fcntl,sys,time
fd=open(sys.argv[1],'w'); fcntl.flock(fd,fcntl.LOCK_EX); open(sys.argv[2],'w').close(); time.sleep(.6)
PY
holder=$!; i=0; while [ ! -f "$READY" ] && [ "$i" -lt 40 ]; do sleep .05; i=$((i+1)); done
run_in_pane "$S2:0.0" e-wait-busy-release "FORGE_LIFECYCLE_LOCK_WAIT_S=0.1 FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $ES --stage $EST --worker codex-a --timeout 3 --interval 0.1"
wait "$holder"; rm -f "$READY"
[ "$(rc_of e-wait-busy-release)" = 0 ] && out_of e-wait-busy-release | grep -q 'STATUS: BLOCKED' \
  && ! out_of e-wait-busy-release | grep -q 'LIFECYCLE_LOCK: busy' \
  && ok "T-P1E-WAIT-BUSY-THEN-RELEASE" || bad "T-P1E-WAIT-BUSY-THEN-RELEASE"

# If contention outlives the stage timeout, the existing timeout path still
# emits its structured block instead of returning an unstructured rc 1.
READY="$WORK/p1e-busy-timeout-ready"
python3 - "$LOCK" "$READY" <<'PY' &
import fcntl,sys,time
fd=open(sys.argv[1],'w'); fcntl.flock(fd,fcntl.LOCK_EX); open(sys.argv[2],'w').close(); time.sleep(2)
PY
holder=$!; i=0; while [ ! -f "$READY" ] && [ "$i" -lt 40 ]; do sleep .05; i=$((i+1)); done
run_in_pane "$S2:0.0" e-wait-busy-timeout "FORGE_LIFECYCLE_LOCK_WAIT_S=0.1 FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $ES --stage $EST --worker codex-a --timeout 1 --interval 0.1"
wait "$holder"; rm -f "$READY"
[ "$(rc_of e-wait-busy-timeout)" = 0 ] && out_of e-wait-busy-timeout | grep -q 'STATUS: TIMEOUT' \
  && ! out_of e-wait-busy-timeout | grep -q 'LIFECYCLE_LOCK: busy' \
  && ok "T-P1E-WAIT-BUSY-STAGE-TIMEOUT" || bad "T-P1E-WAIT-BUSY-STAGE-TIMEOUT"

# Hold the physical lifecycle mutex, create a second plausible shape inside the
# transition, and release. wait must never observe the earlier sole-exact state;
# after release it deterministically reports ambiguity within a hard ceiling.
LOCK="$rootA/.dev/forge-tmp/locks/lifecycle-${ES}--${EST}.lock"; READY="$WORK/p1e-lock-ready"
mkdir -p "$(dirname "$LOCK")"
python3 - "$LOCK" "$READY" "$ED/$ES-$EST.$S2.$S2INC.callback" "$ED/$ES-$EST.$S2.callback" <<'PY' &
import fcntl,os,shutil,sys,time
fd=open(sys.argv[1],'w'); fcntl.flock(fd,fcntl.LOCK_EX); open(sys.argv[2],'w').close()
time.sleep(.5); shutil.copyfile(sys.argv[3],sys.argv[4])
raw=open(sys.argv[4]).read().replace('incarnation: '+os.environ.get('UNUSED','__never__')+'\n','')
# Remove the actual incarnation without knowing its value and preserve all other headers.
raw='\n'.join(x for x in raw.splitlines() if not x.startswith('incarnation:'))+'\n'
open(sys.argv[4],'w').write(raw); time.sleep(.5)
PY
holder=$!; i=0; while [ ! -f "$READY" ] && [ "$i" -lt 40 ]; do sleep .05; i=$((i+1)); done
run_in_pane "$S2:0.0" e-scan-transition "FORGE_LIFECYCLE_LOCK_WAIT_S=3 FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $ES --stage $EST --worker codex-a --timeout 3 --interval 0.1"
wait "$holder"; rm -f "$READY"
[ "$(rc_of e-scan-transition)" = 1 ] && out_of e-scan-transition | grep -q 'CALLBACK_IDENTITY_AMBIGUOUS' \
  && ok "T-P1E-WAIT-LOCKED-TRANSITION" || bad "T-P1E-WAIT-LOCKED-TRANSITION"
rm -f "$ED/$ES-$EST.$S2.$S2INC.callback" "$ED/$ES-$EST.$S2.callback"

# Syntax, not scalar presence, is part of the wire contract.
write_ecb "$ES-$EST.$S2.$S2INC.callback" "$S2" "$S2INC" ""
sed -i '' 's/timestamp: 2026-07-14T00:00:00Z/timestamp: 2026-99-99T00:00:00Z/' "$ED/$ES-$EST.$S2.$S2INC.callback"
run_in_pane "$S2:0.0" e-scan-bad-time "FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $ES --stage $EST --worker codex-a --timeout 1 --interval 0.1"
[ "$(rc_of e-scan-bad-time)" = 1 ] && out_of e-scan-bad-time | grep -q 'CALLBACK_HEADER_INVALID' \
  && ok "T-P1E-WAIT-TIMESTAMP-SYNTAX" || bad "T-P1E-WAIT-TIMESTAMP-SYNTAX"
rm -f "$ED/$ES-$EST.$S2.$S2INC.callback"

# Dependency failure is not mislabeled as corrupt callback data.
mkdir -p "$WORK/p1e-no-yaml"; printf 'raise ImportError("shadowed for test")\n' > "$WORK/p1e-no-yaml/yaml.py"
run_in_pane "$S2:0.0" e-scan-dependency "PYTHONPATH=$WORK/p1e-no-yaml FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $ES --stage $EST --worker codex-a --timeout 1 --interval 0.1"
[ "$(rc_of e-scan-dependency)" = 1 ] && out_of e-scan-dependency | grep -q 'CALLBACK_SCANNER_DEPENDENCY: PyYAML missing' \
  && out_of e-scan-dependency | grep -q 'DETAIL: CALLBACK_SCANNER_DEPENDENCY' \
  && ok "T-P1E-SCAN-DEPENDENCY" || bad "T-P1E-SCAN-DEPENDENCY"

# P1-WC production writer: exact name, exact headers, and selected pending anchor.
WC_SLUG=p1wc-writer; WC_STAGE=coding
pending_entry "$rootA" "$WC_SLUG" "$WC_STAGE" codex-a "2026-07-15T00:00:00Z" "$S2" "$S2INC"
run_in_pane "$S2:0.0" p1wc-writer "FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $WC_SLUG --stage $WC_STAGE --status BLOCKED --worker codex-a --message exact --quiet"
WC_CB="$rootA/.dev/forge-tmp/callbacks/$WC_SLUG-$WC_STAGE.$S2.$S2INC.callback"
if [ "$(rc_of p1wc-writer)" = 0 ] && [ -f "$WC_CB" ] \
   && grep -q "^session: $S2$" "$WC_CB" && grep -q "^incarnation: $S2INC$" "$WC_CB" \
   && grep -q '^selected_pending_timestamp: "2026-07-15T00:00:00Z"$' "$WC_CB"; then
    ok "T-P1WC-WRITER-EXACT"
else bad "T-P1WC-WRITER-EXACT"; fi

# A known actor cannot mutate a coincident legacy shape; both files remain byte-identical.
cp "$WC_CB" "$rootA/.dev/forge-tmp/callbacks/$WC_SLUG-$WC_STAGE.$S2.callback"
sed -i '' '/^incarnation:/d;/^selected_pending_timestamp:/d' "$rootA/.dev/forge-tmp/callbacks/$WC_SLUG-$WC_STAGE.$S2.callback"
wc_before=$(find "$rootA/.dev/forge-tmp/callbacks" -maxdepth 1 -name "$WC_SLUG-$WC_STAGE*.callback" -print0 | LC_ALL=C sort -z | xargs -0 shasum -a 256 | shasum -a 256)
run_in_pane "$S2:0.0" p1wc-amb "FORGE_WATCH_TRIGGER=0 $BRIDGE callback-consume --slug $WC_SLUG --stage $WC_STAGE --status BLOCKED"
wc_after=$(find "$rootA/.dev/forge-tmp/callbacks" -maxdepth 1 -name "$WC_SLUG-$WC_STAGE*.callback" -print0 | LC_ALL=C sort -z | xargs -0 shasum -a 256 | shasum -a 256)
[ "$(rc_of p1wc-amb)" != 0 ] && out_of p1wc-amb | grep -q 'CALLBACK_IDENTITY_AMBIGUOUS' && [ "$wc_before" = "$wc_after" ] \
  && ok "T-P1WC-MUTATION-AMBIGUOUS" || bad "T-P1WC-MUTATION-AMBIGUOUS"
rm -f "$rootA/.dev/forge-tmp/callbacks/$WC_SLUG-$WC_STAGE.$S2.callback"

# Exact current consume is a byte-preserving move.
wc_hash=$(shasum -a 256 "$WC_CB" | awk '{print $1}'); wc_id=$(sed -n 's/^callback_id: //p' "$WC_CB")
run_in_pane "$S2:0.0" p1wc-consume "FORGE_WATCH_TRIGGER=0 $BRIDGE callback-consume --slug $WC_SLUG --stage $WC_STAGE --status BLOCKED"
WC_ARCH="$rootA/.dev/forge-tmp/callbacks/archive/$WC_SLUG-$WC_STAGE.$wc_id.callback"
[ "$(rc_of p1wc-consume)" = 0 ] && [ "$wc_hash" = "$(shasum -a 256 "$WC_ARCH" | awk '{print $1}')" ] \
  && grep -q "^incarnation: $S2INC$" "$WC_ARCH" && ok "T-P1WC-CONSUME-BYTE-PRESERVE" || bad "T-P1WC-CONSUME-BYTE-PRESERVE"

# ---- #56 repeated-stage callback replay ----
# A repeated dispatch of the same slug/stage appends a NEWER delivery-bound pending while the
# previous terminal callback still sits in the canonical path. `wait` must treat that file as
# residue (a poll miss, not a result), terminal `callback-consume` must be able to archive it,
# and a FRESH terminal callback must still emit and still refuse cleanup.
echo "== #56 repeated-stage callback replay =="
B56_STAGE=adhoc
b56_round1(){  # b56_round1 <slug> <ts> — one OPEN delivery-bound pending for the live S2 identity
    local d="$rootA/.dev/proposals/$1"; mkdir -p "$d"
    { echo "pipeline: $1"; echo "entries:"; b56_entry "$2"; } > "$d/forge-log.yml"
}
b56_append(){  # b56_append <slug> <ts> — a LATER delivery-bound generation, same identity
    b56_entry "$2" >> "$rootA/.dev/proposals/$1/forge-log.yml"
}
b56_entry(){
    echo "  - timestamp: \"$1\""
    echo "    stage: $B56_STAGE"
    echo "    to: codex-a"
    echo "    session: $S2"
    echo "    incarnation: $S2INC"
    echo "    delivery_id: delivery-test"
    echo "    response: null"
}
b56_cb(){ echo "$rootA/.dev/forge-tmp/callbacks/$1-$B56_STAGE.$S2.$S2INC.callback"; }
b56_arch(){ echo "$rootA/.dev/forge-tmp/callbacks/archive/$1-$B56_STAGE.$2.callback"; }
b56_id(){ sed -n 's/^callback_id:[[:space:]]*//p' "$1" | head -1; }
b56_sha(){ shasum -a 256 "$1" 2>/dev/null | awk '{print $1}'; }

# T-B56-WAIT-IGNORES-STALE-TERMINAL-REPLAY: round 1's terminal callback must NOT be replayed
# to the wait that is waiting on round 2 (the diagnosed cause).
B56R=b56replay
b56_round1 "$B56R" "2026-07-16T00:00:00Z"
run_in_pane "$S2:0.0" b56r-cb1 "FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $B56R --stage $B56_STAGE --status DONE --worker codex-a --message b56-round-1 --quiet"
B56R_CB="$(b56_cb "$B56R")"; b56r_id1="$(b56_id "$B56R_CB")"
b56_append "$B56R" "2026-07-16T00:01:00Z"
run_in_pane "$S2:0.0" b56r-wait1 "FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $B56R --stage $B56_STAGE --worker codex-a --timeout 1 --interval 0.1"
if [ "$(rc_of b56r-cb1)" = 0 ] && [ -n "$b56r_id1" ] && [ "$(rc_of b56r-wait1)" = 0 ] \
   && out_of b56r-wait1 | grep -q 'STATUS: TIMEOUT' \
   && ! out_of b56r-wait1 | grep -q "CALLBACK_ID: $b56r_id1" \
   && ! out_of b56r-wait1 | grep -q 'PENDING_TIMESTAMP: 2026-07-16T00:00:00Z'; then
    ok "T-B56-WAIT-IGNORES-STALE-TERMINAL-REPLAY"
else bad "T-B56-WAIT-IGNORES-STALE-TERMINAL-REPLAY (cb1=$(rc_of b56r-cb1) id1=$b56r_id1 wait=$(rc_of b56r-wait1) out=$(out_of b56r-wait1 | tr '\n' ' '))"; fi

# Round 2 half of the same case: the fresh terminal callback still emits, with the NEW callback
# id and the NEW pending timestamp.
run_in_pane "$S2:0.0" b56r-cb2 "FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $B56R --stage $B56_STAGE --status DONE --worker codex-a --message b56-round-2 --quiet"
b56r_id2="$(b56_id "$B56R_CB")"
run_in_pane "$S2:0.0" b56r-wait2 "FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug $B56R --stage $B56_STAGE --worker codex-a --timeout 3 --interval 0.1"
if [ "$(rc_of b56r-cb2)" = 0 ] && [ -n "$b56r_id2" ] && [ "$b56r_id2" != "$b56r_id1" ] \
   && [ "$(rc_of b56r-wait2)" = 0 ] \
   && out_of b56r-wait2 | grep -q 'STATUS: DONE' \
   && out_of b56r-wait2 | grep -q "CALLBACK_ID: $b56r_id2" \
   && out_of b56r-wait2 | grep -q 'PENDING_TIMESTAMP: 2026-07-16T00:01:00Z'; then
    ok "T-B56-WAIT-IGNORES-STALE-TERMINAL-REPLAY round 2 emits the fresh terminal callback"
else bad "T-B56-WAIT-IGNORES-STALE-TERMINAL-REPLAY round 2 (cb2=$(rc_of b56r-cb2) id2=$b56r_id2 wait=$(rc_of b56r-wait2) out=$(out_of b56r-wait2 | tr '\n' ' '))"; fi

# T-B56-CONSUME-DONE-ARCHIVES-SUPERSEDED-TERMINAL (D2): the supported cleanup route for
# already-existing stale terminal residue, byte-preserving.
B56C=b56consume
b56_round1 "$B56C" "2026-07-16T00:00:00Z"
run_in_pane "$S2:0.0" b56c-cb "FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $B56C --stage $B56_STAGE --status DONE --worker codex-a --message b56-stale --quiet"
B56C_CB="$(b56_cb "$B56C")"; b56c_id="$(b56_id "$B56C_CB")"; b56c_sha="$(b56_sha "$B56C_CB")"
b56_append "$B56C" "2026-07-16T00:01:00Z"
run_in_pane "$S2:0.0" b56c-consume "FORGE_WATCH_TRIGGER=0 $BRIDGE callback-consume --slug $B56C --stage $B56_STAGE --status DONE"
B56C_ARCH="$(b56_arch "$B56C" "$b56c_id")"
if [ "$(rc_of b56c-cb)" = 0 ] && [ -n "$b56c_id" ] && [ "$(rc_of b56c-consume)" = 0 ] \
   && out_of b56c-consume | grep -q "CALLBACK_CONSUME ARCHIVED stage=$B56_STAGE slug=$B56C status=DONE" \
   && [ -f "$B56C_ARCH" ] && [ "$b56c_sha" = "$(b56_sha "$B56C_ARCH")" ] && [ ! -e "$B56C_CB" ]; then
    ok "T-B56-CONSUME-DONE-ARCHIVES-SUPERSEDED-TERMINAL"
else bad "T-B56-CONSUME-DONE-ARCHIVES-SUPERSEDED-TERMINAL (cb=$(rc_of b56c-cb) consume=$(rc_of b56c-consume) out=$(out_of b56c-consume | tr '\n' ' '))"; fi

# T-B56-CONSUME-DONE-REFUSES-FRESH-TERMINAL (D2): cleanup must never eat a result no wait has
# read yet. Nothing supersedes this callback, so it is refused with actionable guidance.
B56F=b56fresh
b56_round1 "$B56F" "2026-07-16T00:00:00Z"
run_in_pane "$S2:0.0" b56f-cb "FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $B56F --stage $B56_STAGE --status DONE --worker codex-a --message b56-fresh --quiet"
B56F_CB="$(b56_cb "$B56F")"; b56f_id="$(b56_id "$B56F_CB")"; b56f_sha="$(b56_sha "$B56F_CB")"
run_in_pane "$S2:0.0" b56f-consume "FORGE_WATCH_TRIGGER=0 $BRIDGE callback-consume --slug $B56F --stage $B56_STAGE --status DONE"
B56F_ARCH="$(b56_arch "$B56F" "$b56f_id")"
if [ "$(rc_of b56f-cb)" = 0 ] && [ -n "$b56f_id" ] && [ "$(rc_of b56f-consume)" != 0 ] \
   && out_of b56f-consume | grep -q 'CALLBACK_TERMINAL_NOT_SUPERSEDED' \
   && out_of b56f-consume | grep -Eq "forge-bridge wait|supersede" \
   && [ -f "$B56F_CB" ] && [ "$b56f_sha" = "$(b56_sha "$B56F_CB")" ] && [ ! -e "$B56F_ARCH" ]; then
    ok "T-B56-CONSUME-DONE-REFUSES-FRESH-TERMINAL"
else bad "T-B56-CONSUME-DONE-REFUSES-FRESH-TERMINAL (cb=$(rc_of b56f-cb) consume=$(rc_of b56f-consume) out=$(out_of b56f-consume | tr '\n' ' '))"; fi
rm -f "$rootA/.dev/forge-tmp/callbacks/b56"*.callback
rm -rf "$rootA/.dev/proposals/$B56R" "$rootA/.dev/proposals/$B56C" "$rootA/.dev/proposals/$B56F"

# ---- Per-callback usage observation (Codex parity V2) ----
echo "== per-callback usage observation (Codex parity V2) =="
UFILE="$rootA/.dev/forge-usage.$S2.yml"
UINC="$(tmux display-message -p -t "$S2:0.0" '#{session_created}')"
UFIX="$WORK/usage-fixtures"; mkdir -p "$UFIX"
printf 'gpt-5.5 xhigh fast · Context 73%% left · ~/repo\n' > "$UFIX/codex-73.txt"
printf '\033[36mgpt-5.5 medium fast · Context 64%% left · ~/repo\033[0m\n' > "$UFIX/codex-ansi.txt"
printf 'gpt-5.5 xhigh fast · Context 88%% left · ~/old\ngpt-5.5 xhigh fast · Context 41%% left · ~/new\n' > "$UFIX/codex-last.txt"
printf 'gpt-5.5 xhigh fast · ~/repo · main\n' > "$UFIX/codex-missing.txt"
printf 'gpt-5.5 xhigh fast · Context 140%% left · ~/repo\n' > "$UFIX/codex-bad.txt"
printf 'Claude Opus ctx: 42k (81%%)\n' > "$UFIX/claude-opus.txt"
printf '\033[35mClaude Sonnet ctx: 7k (5%%)\033[0m\n' > "$UFIX/claude-sonnet.txt"
: > "$UFIX/empty.txt"

usage_callback(){
  local slug="$1" worker="$2" fixture="$3" status="${4:-BLOCKED}"
  pending_entry "$rootA" "$slug" coding "$worker" "2026-07-20T00:00:${5:-00}Z" "$S2" "$UINC"
  run_in_pane "$S2:0.0" "$slug" "FORGE_USAGE_FIXTURE=$fixture FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $slug --stage coding --status $status --worker $worker --message usage-test --quiet"
}

# A real terminal callback survives a forced snapshot write failure. The usage
# path is a directory, so the observer's atomic replace fails inside its fail-open
# boundary while callback publication, log closure, status rendering, and rc stay healthy.
# Earlier callback tests may have created a snapshot through the existing observer;
# reset only this hermetic test root immediately before forcing the failure.
# NOTE (G6): a codex callback now samples the usage boundary instead of recording
# unconditionally. A sample only emits a USAGE event when it crosses the alert
# threshold (none of this fixture's readings do, by design), so this test no
# longer asserts a USAGE event — only that the callback/log/status contract
# that is independent of the usage sample survives the forced write failure.
rm -f "$UFILE" "$UFILE.lock" "$UFILE.tmp"
rm -f "$rootA/.dev/forge-status.$S2.md"
mkdir "$UFILE"
usage_callback usage-observer-failure codex-a "$UFIX/codex-73.txt" DONE 01
uclose=$(python3 - "$rootA/.dev/proposals/usage-observer-failure/forge-log.yml" <<'PY'
import sys,yaml
entry=(yaml.safe_load(open(sys.argv[1])) or {})['entries'][0]
print('closed' if entry.get('response') is not None else 'open')
PY
)
if [ "$(rc_of usage-observer-failure)" = 0 ] \
   && [ -f "$rootA/.dev/forge-tmp/callbacks/usage-observer-failure-coding.$S2.$UINC.callback" ] \
   && [ "$uclose" = closed ] && [ -f "$rootA/.dev/forge-status.$S2.md" ] \
   && grep -q 'CALLBACK: pipeline=usage-observer-failure ' "$rootA/.dev/forge-tmp/orchestrator-events.log"; then
  ok "T-USAGE-OBSERVER-FAILURE callback contract remains successful"
else
  bad "T-USAGE-OBSERVER-FAILURE callback contract changed (rc=$(rc_of usage-observer-failure) close=$uclose)"
fi
rmdir "$UFILE"
rm -f "$UFILE.tmp"

usage_callback usage-codex-success codex-a "$UFIX/codex-73.txt" BLOCKED 02
python3 - "$UFILE" <<'PY' \
  && ok "T-USAGE-CODEX-SUCCESS snapshot fields" || bad "T-USAGE-CODEX-SUCCESS snapshot fields"
import sys,yaml
r=(yaml.safe_load(open(sys.argv[1])) or {})['workers']['codex-a']
assert r['family']=='codex' and r['headroom']==73 and r['pct']==27
assert r['tokens'] is None and r['source']=='pane-footer' and r['confidence']=='high'
assert r['reason'] is None and r['raw'].endswith('Context 73% left · ~/repo')
PY
# G6: a codex callback samples, not records — the common per-call USAGE event is
# emitted ONLY on an alert-threshold crossing (T-USAGE-CODEX-SAMPLE-CROSSING,
# below, proves the emitting half). 73% headroom never crosses the default 25%
# alert, so a plain callback at this headroom must emit NO USAGE event at all.
usage_event_count=$(grep -Ec 'USAGE: pipeline=usage-codex-success .*worker=codex-a family=codex' "$rootA/.dev/forge-tmp/orchestrator-events.log")
[ "$usage_event_count" = 0 ] \
  && ok "T-USAGE-CODEX-SUCCESS a non-crossing sample emits no USAGE event" \
  || bad "T-USAGE-CODEX-SUCCESS expected zero USAGE events (got $usage_event_count)"
run_in_pane "$S2:0.0" usage-codex-read "FORGE_WATCH_TRIGGER=0 $BRIDGE usage codex-a"
out_of usage-codex-read | grep -q 'codex-a.*headroom=73.*confidence=high.*pct=27 tokens=None' \
  && ok "T-USAGE-CODEX-SUCCESS public reader uses existing numeric branch" \
  || bad "T-USAGE-CODEX-SUCCESS public reader did not show numeric record"

usage_callback usage-codex-ansi codex-b "$UFIX/codex-ansi.txt" BLOCKED 03
python3 - "$UFILE" <<'PY' \
  && ok "T-USAGE-CODEX-ANSI normalized footer parses" || bad "T-USAGE-CODEX-ANSI normalized footer parses"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['codex-b']
assert r['headroom']==64 and r['pct']==36 and r['confidence']=='high' and '\x1b' not in r['raw']
PY

usage_callback usage-codex-last codex-a "$UFIX/codex-last.txt" BLOCKED 04
python3 - "$UFILE" <<'PY' \
  && ok "T-USAGE-CODEX-LAST newest anchor wins" || bad "T-USAGE-CODEX-LAST newest anchor wins"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['codex-a']
assert r['headroom']==41 and r['pct']==59 and r['raw'].endswith('~/new')
PY

# G6: sample mode is non-destructive — a read that does not reach confidence:high
# leaves an EXISTING record byte-identical rather than degrading it, so the
# hygiene oracle never regresses on a flaky or absent capture. codex-b's last
# known-good record is the codex-ansi write above; snapshot it to a file here and
# assert every subsequent low-confidence sample preserves it exactly. (File-based,
# not a shell variable, so the YAML payload is never re-quoted through the shell.)
python3 - "$UFILE" "$WORK/codex-b-last-good.yml" <<'PY'
import sys,yaml
rec=yaml.safe_load(open(sys.argv[1]))['workers']['codex-b']
yaml.safe_dump(rec, open(sys.argv[2],'w'), sort_keys=True)
PY

usage_callback usage-codex-capture-failed codex-b "$UFIX/empty.txt" BLOCKED 10
python3 - "$UFILE" "$WORK/codex-b-last-good.yml" <<'PY' \
  && ok "T-USAGE-CODEX-CAPTURE-FAILED empty capture preserves the last known-good snapshot" \
  || bad "T-USAGE-CODEX-CAPTURE-FAILED empty capture did not preserve the last known-good snapshot"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['codex-b']
prior=yaml.safe_load(open(sys.argv[2]))
assert r==prior, (r, prior)
PY
[ "$(rc_of usage-codex-capture-failed)" = 0 ] || bad "T-USAGE-CODEX-CAPTURE-FAILED callback returned nonzero"

usage_callback usage-codex-missing codex-b "$UFIX/codex-missing.txt" BLOCKED 05
python3 - "$UFILE" "$WORK/codex-b-last-good.yml" <<'PY' \
  && ok "T-USAGE-CODEX-MISSING a missing anchor preserves the last known-good snapshot" \
  || bad "T-USAGE-CODEX-MISSING a missing anchor did not preserve the last known-good snapshot"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['codex-b']
prior=yaml.safe_load(open(sys.argv[2]))
assert r==prior, (r, prior)
PY
[ "$(rc_of usage-codex-missing)" = 0 ] || bad "T-USAGE-CODEX-MISSING callback returned nonzero"

python3 - "$UFILE" "$WORK/codex-a-last-good.yml" <<'PY'
import sys,yaml
rec=yaml.safe_load(open(sys.argv[1]))['workers']['codex-a']
yaml.safe_dump(rec, open(sys.argv[2],'w'), sort_keys=True)
PY
usage_callback usage-codex-bad codex-a "$UFIX/codex-bad.txt" BLOCKED 06
python3 - "$UFILE" "$WORK/codex-a-last-good.yml" <<'PY' \
  && ok "T-USAGE-CODEX-BAD invalid percent cannot overwrite the last known-good snapshot" \
  || bad "T-USAGE-CODEX-BAD invalid percent overwrote the last known-good snapshot"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['codex-a']
prior=yaml.safe_load(open(sys.argv[2]))
assert r==prior, (r, prior)
PY
run_in_pane "$S2:0.0" usage-bad-read "FORGE_WATCH_TRIGGER=0 $BRIDGE usage codex-a"
out_of usage-bad-read | grep -q 'codex-a.*headroom=41.*confidence=high' \
  && ok "T-USAGE-CODEX-BAD public read still shows the preserved known-good record" \
  || bad "T-USAGE-CODEX-BAD public read did not show the preserved known-good record"

usage_callback usage-claude-opus claude-opus "$UFIX/claude-opus.txt" BLOCKED 07
usage_callback usage-claude-sonnet claude-sonnet "$UFIX/claude-sonnet.txt" BLOCKED 08
python3 - "$UFILE" <<'PY' \
  && ok "T-USAGE-CLAUDE-NONREG Opus and Sonnet semantics pinned" || bad "T-USAGE-CLAUDE-NONREG Opus and Sonnet semantics pinned"
import sys,yaml
w=yaml.safe_load(open(sys.argv[1]))['workers']
o=w['claude-opus']; s=w['claude-sonnet']
assert (o['pct'],o['tokens'],o['headroom'],o['source'],o['confidence'])==(81,'42k',19,'pane-footer','high')
assert (s['pct'],s['tokens'],s['headroom'],s['source'],s['confidence'])==(5,'7k',95,'pane-footer','high')
PY

# A final Codex keyed upsert must preserve both Claude records and the other
# Codex worker's PRESERVED last-known-good record (G6: codex-b's two low-confidence
# samples above were both no-ops) in the same session snapshot.
usage_callback usage-codex-merge codex-a "$UFIX/codex-73.txt" BLOCKED 09
python3 - "$UFILE" "$WORK/codex-b-last-good.yml" <<'PY' \
  && ok "T-USAGE-MULTI-WORKER keyed upsert preserves all workers" || bad "T-USAGE-MULTI-WORKER keyed upsert preserves all workers"
import sys,yaml
w=yaml.safe_load(open(sys.argv[1]))['workers']
codex_b_expected=yaml.safe_load(open(sys.argv[2]))
assert set(('codex-a','codex-b','claude-opus','claude-sonnet')).issubset(w)
assert w['codex-a']['headroom']==73 and w['codex-b']==codex_b_expected
assert w['claude-opus']['headroom']==19 and w['claude-sonnet']['headroom']==95
PY

# G6: the emitting half of sampling — a sample that DOES cross the alert
# threshold (default 25% headroom) must still raise exactly one USAGE event,
# tagged sampled=1, over the full `callback` CLI path (not just the unit-level
# `_observe_usage` call the Python suite already covers).
printf 'gpt-5.5 xhigh fast · Context 10%% left · ~/repo\n' > "$UFIX/codex-low.txt"
usage_callback usage-codex-sample-crossing codex-a "$UFIX/codex-low.txt" BLOCKED 11
python3 - "$UFILE" <<'PY' \
  && ok "T-USAGE-CODEX-SAMPLE-CROSSING ledger reflects the crossing read" \
  || bad "T-USAGE-CODEX-SAMPLE-CROSSING ledger reflects the crossing read"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['codex-a']
assert r['headroom']==10 and r['confidence']=='high'
PY
usage_event_count=$(grep -Ec 'USAGE: pipeline=usage-codex-sample-crossing .*worker=codex-a family=codex pct=90 tokens=null headroom=10 source=pane-footer confidence=high sampled=1' "$rootA/.dev/forge-tmp/orchestrator-events.log")
[ "$usage_event_count" = 1 ] \
  && ok "T-USAGE-CODEX-SAMPLE-CROSSING exactly one sampled=1 USAGE event on a genuine crossing" \
  || bad "T-USAGE-CODEX-SAMPLE-CROSSING expected one sampled=1 USAGE event (got $usage_event_count)"

observer_body=$(sed -n '/^_observe_usage()/,/^}/p' "$BRIDGE" | sed '/^[[:space:]]*#/d')
if printf '%s\n' "$observer_body" | grep -Eq 'tmux[[:space:]]+send-keys|/clear|/new|/compact'; then
  bad "T-USAGE-READ-ONLY observer contains worker-facing mutation"
else
  ok "T-USAGE-READ-ONLY observer contains no worker-facing mutation"
fi

ACTIVE_USAGE_DOCS="$ROOT/docs/forge-operator-guide.md $ROOT/docs/forge-technical-reference.md $ROOT/skills/forge-orchestrator/SKILL.md $ROOT/agents/forge-orchestrator.md"
if grep -Eiq 'Codex is always unknown|Codex.*always.*unknown|codex-no-pane-usage|CLI exposes no usage in pane text|no pane-text usage signal' $ACTIVE_USAGE_DOCS; then
  bad "T-USAGE-DOC-OBSOLETE active docs retain obsolete Codex contract"
else
  ok "T-USAGE-DOC-OBSOLETE obsolete Codex contract removed"
fi
sed -n '/^4\. \*\*Usage awareness\*\*/,/^5\. \*\*If no one is available\*\*/p' "$ROOT/skills/forge-orchestrator/SKILL.md" > "$WORK/usage-skill.txt"
_agent_loads_protocol(){
  grep -Fq '**Step 0 — load the protocol.** Read' "$ROOT/agents/forge-orchestrator.md" \
    && grep -Fq '`~/.claude/skills/forge-orchestrator/SKILL.md` in full and follow it exactly.' "$ROOT/agents/forge-orchestrator.md"
}
if [ -s "$WORK/usage-skill.txt" ] && _agent_loads_protocol \
   && grep -Fq 'observed but never reset' "$WORK/usage-skill.txt" \
   && ! grep -q '^4\. \*\*Usage awareness' "$ROOT/agents/forge-orchestrator.md"; then
  ok "T-USAGE-DOC-LOCKSTEP canonical Usage Awareness is present and the agent loads it"
else
  bad "T-USAGE-DOC-LOCKSTEP canonical Usage Awareness or agent loader contract missing"
fi
# Rule 24's text ends at the `---` that closes the Hard Rules OR at the next numbered rule: Hard Rule 25
# (cc-initiative-progress-bar) lives in the skill only; the agent stub restates Rule 24 alone. BSD sed
# has no alternation, hence awk. Output = Rule 24's lines without the terminator, in both copies.
awk '/^24\. \*\*Evidence is bridge-owned/{p=1} p&&(/^---$/||/^25\. \*\*/){exit} p' "$ROOT/skills/forge-orchestrator/SKILL.md" > "$WORK/ev-skill.txt"
awk '/^24\. \*\*Evidence is bridge-owned/{p=1} p&&(/^---$/||/^25\. \*\*/){exit} p' "$ROOT/agents/forge-orchestrator.md"        > "$WORK/ev-agent.txt"
if [ -s "$WORK/ev-skill.txt" ] && diff -q "$WORK/ev-skill.txt" "$WORK/ev-agent.txt" >/dev/null; then
  ok "T-EV-DOC-LOCKSTEP Hard Rule 24 agrees across the skill and agent copies"
else
  bad "T-EV-DOC-LOCKSTEP Hard Rule 24 drifted"
fi
grep -F 'Fallback to the other HIGH pane is an availability decision (Hard Rule 9), not a usage-threshold decision; the bridge owns context hygiene' "$ROOT/skills/forge-orchestrator/SKILL.md" > "$WORK/usage-route-skill.txt"
if [ -s "$WORK/usage-route-skill.txt" ] && _agent_loads_protocol \
   && ! grep -Fq 'Fallback to the other HIGH pane is an availability decision' "$ROOT/agents/forge-orchestrator.md"; then
  ok "T-USAGE-DOC-ROUTE-LOCKSTEP canonical route is present and the agent loads it"
else
  bad "T-USAGE-DOC-ROUTE-LOCKSTEP canonical route or agent loader contract missing"
fi

# ═════════ Worker-context-hygiene (worker-context-hygiene proposal) ═════════
# §0 harness: pure-helper extraction (FNS idiom), fixture seams, env defaults.
echo "── HYG §0: pure-helper extraction ──"
HFNS="$WORK/hfns.sh"
sed -n '/^_worker_family()/,/^}$/p; /^_hygiene_worker_ok()/,/^}$/p; /^_hygiene_valid_pct()/,/^}$/p; /^_hygiene_mode()/,/^}$/p; /^_hygiene_enforcing()/,/^}$/p; /^_hygiene_crash_at()/,/^}$/p; /^_worker_min_headroom()/,/^}$/p; /^_reset_proof_timeout()/,/^}$/p; /^_reset_automation_enabled()/,/^}$/p; /^_reset_baseline()/,/^}$/p; /^_reset_proof_probe()/,/^}$/p; /^_hygiene_file()/,/^}$/p; /^_hygiene_write()/,/^}$/p; /^_hygiene_decide()/,/^}$/p; /^_hygiene_current_gen()/,/^}$/p; /^_terminal_state()/,/^}$/p; /^_hygiene_journal_preflight()/,/^}$/p; /^_hygiene_finalization_field()/,/^}$/p; /^_hygiene_activation_blockers()/,/^}$/p; /^cmd_hygiene_gc()/,/^}$/p; /^_worker_lock_fd()/,/^}$/p; /^_worker_lock()/,/^}$/p; /^_worker_unlock()/,/^}$/p; /^_terminal_lock()/,/^}$/p; /^_terminal_unlock()/,/^}$/p; /^_hygiene_release_all()/,/^}$/p; /^_reset_worker_locked()/,/^}$/p; /^_worker_open_pending_ts()/,/^}$/p; /^_worker_health()/,/^}$/p; /^pane_index()/,/^}$/p; /^_completion_id()/,/^}$/p; /^_event_has_completion()/,/^}$/p; /^_usage_file()/p; /^_session_or_sentinel()/,/^}$/p; /^timestamp()/,/^}$/p; /^_context_alert_headroom()/,/^}$/p; /^_orchestrator_alert_headroom()/,/^}$/p; /^_usage_max_age_s()/,/^}$/p; /^_usage_parse_capture()/,/^}$/p; /^_usage_upsert()/,/^}$/p; /^_usage_mark_post_reset()/,/^}$/p; /^_usage_record_hash()/,/^}$/p; /^_usage_record_headroom()/,/^}$/p; /^_usage_record_age_s()/,/^}$/p; /^_hygiene_reset_proof_kind()/,/^}$/p; /^_hygiene_notified_gen()/,/^}$/p; /^_hygiene_live_override()/,/^}$/p; /^_observe_usage()/,/^}$/p; /^_observe_pane1()/,/^}$/p; /^_acm_sample_tick()/,/^}$/p' "$BRIDGE" > "$HFNS"
grep -q '_reset_proof_probe' "$HFNS" && ok "HYG helper extraction non-empty" || bad "HYG helper extraction empty"
# T-ACM-EXTRACT — a sed RANGE over a one-line function over-runs to the next `^}$` and drags
# neighbouring code in. The over-run is VALID BASH, so `bash -n` alone cannot see it; the
# function inventory is what catches it. Both guards ship.
bash -n "$HFNS" \
  && ok "T-ACM-EXTRACT extracted helpers parse" || bad "T-ACM-EXTRACT extracted helpers do not parse"
sed -n 's/^\([a-z_][a-z0-9_]*\)() *{.*/\1/p; s/^\([a-z_][a-z0-9_]*\)()$/\1/p' "$HFNS" | sort -u > "$WORK/hfns-got.txt"
grep -o '/\^[a-z_][a-z0-9_]*()' "$0" | sed 's|/\^||; s|()||' | sort -u > "$WORK/hfns-want.txt"
if comm -23 "$WORK/hfns-got.txt" "$WORK/hfns-want.txt" | grep -q .; then
  bad "T-ACM-EXTRACT extraction pulled in unrequested functions: $(comm -23 "$WORK/hfns-got.txt" "$WORK/hfns-want.txt" | tr '\n' ' ')"
else
  ok "T-ACM-EXTRACT extraction contains only requested functions"
fi
grep -q 'FORGE_IDENTITY_ENFORCE=' "$HFNS" \
  && bad "T-ACM-EXTRACT a stray FORGE_IDENTITY_ENFORCE assignment leaked into the sourced helpers" \
  || ok "T-ACM-EXTRACT no stray identity assignment in the sourced helpers"
HFIX="$ROOT/tests/forge-bridge/fixtures"
# Shared env for every hygiene subshell: hermetic defaults + capability fixture.
hyg_env() {
  export FORGE_WORKER_HYGIENE_MODE="${1:-observe}"
  export FORGE_WORKER_AUTO_RESET_CLAUDE=1 FORGE_WORKER_AUTO_RESET_CODEX=1
  export FORGE_WORKER_HYGIENE_DEGRADED_CLAUDE=0 FORGE_WORKER_HYGIENE_DEGRADED_CODEX=0
  export FORGE_WORKER_RESET_PROOF_TIMEOUT_S=1 FORGE_WORKER_LOCK_WAIT_S=2
  export FORGE_HYGIENE_LOCK_WAIT_S=2 FORGE_WORKER_MIN_HEADROOM=75
  export FORGE_RESET_CAPABILITY_FILE="$HFIX/reset-capability.yml"
}

echo "── HYG §D: threshold/mode config errors + capability gate ──"
# Source into the MAIN shell (FNS idiom) so ok/bad counters propagate to the tally.
# shellcheck disable=SC1090
. "$HFNS"
hyg_env
  [ "$(FORGE_WORKER_MIN_HEADROOM=75 _worker_min_headroom claude-opus)" = 75 ] \
    && ok "T-HYG-CFG shared 75 resolves" || bad "T-HYG-CFG shared 75 wrong"
  [ "$(FORGE_WORKER_MIN_HEADROOM=75 FORGE_WORKER_MIN_HEADROOM_CODEX=60 _worker_min_headroom codex-a)" = 60 ] \
    && ok "T-HYG-CFG family override wins" || bad "T-HYG-CFG family override lost"
  [ "$(FORGE_WORKER_MIN_HEADROOM=75 _worker_min_headroom codex-b)" = 75 ] \
    && ok "T-HYG-CFG unset family inherits shared" || bad "T-HYG-CFG inherit broken"
  [ "$(FORGE_WORKER_MIN_HEADROOM=0 _worker_min_headroom claude-opus)" = 0 ] \
    && [ "$(FORGE_WORKER_MIN_HEADROOM=100 _worker_min_headroom claude-opus)" = 100 ] \
    && ok "T-HYG-CFG 0/100 boundary valid" || bad "T-HYG-CFG boundary rejected"
  o=$(FORGE_WORKER_MIN_HEADROOM=abc _worker_min_headroom claude-opus 2>&1); rc=$?
  [ "$rc" = 1 ] && echo "$o" | grep -q CONFIG_ERROR \
    && ok "T-HYG-CFG shared=abc CONFIG_ERROR rc1" || bad "T-HYG-CFG abc accepted: rc=$rc $o"
  o=$(FORGE_WORKER_MIN_HEADROOM=150 _worker_min_headroom claude-opus 2>&1); rc=$?
  [ "$rc" = 1 ] && ok "T-HYG-CFG shared=150 rejected" || bad "T-HYG-CFG 150 accepted"
  o=$(FORGE_WORKER_MIN_HEADROOM=75 FORGE_WORKER_MIN_HEADROOM_CLAUDE=xyz _worker_min_headroom claude-sonnet 2>&1); rc=$?
  [ "$rc" = 1 ] && echo "$o" | grep -q 'CONFIG_ERROR: FORGE_WORKER_MIN_HEADROOM_CLAUDE' \
    && ok "T-HYG-CFG family=xyz CONFIG_ERROR rc1" || bad "T-HYG-CFG family xyz accepted: $o"
  o=$(FORGE_WORKER_HYGIENE_MODE=enforc _hygiene_mode 2>&1); rc=$?
  [ "$rc" = 1 ] && echo "$o" | grep -q CONFIG_ERROR \
    && ok "T-HYG-MODE typo is a hard error (never silent observe)" || bad "T-HYG-MODE typo fell through: rc=$rc"
  [ "$(FORGE_WORKER_HYGIENE_MODE=enforce _hygiene_mode)" = enforce ] \
    && [ "$(FORGE_WORKER_HYGIENE_MODE=observe _hygiene_mode)" = observe ] \
    && ok "T-HYG-MODE valid modes echo" || bad "T-HYG-MODE valid mode broken"
  FORGE_WORKER_HYGIENE_MODE=enforc _hygiene_enforcing 2>/dev/null; rc=$?
  [ "$rc" = 2 ] && ok "T-HYG-MODE _hygiene_enforcing rc2 on invalid" || bad "T-HYG-MODE enforcing rc=$rc on invalid"
  # Capability gate (P4): fixture-driven, fail-closed.
  o=$(_reset_automation_enabled claude); rc=$?
  [ "$rc" = 0 ] && [ "$o" = enabled ] && ok "T-HYG-CAP claude proven+on => enabled" || bad "T-HYG-CAP claude: rc=$rc $o"
  o=$(_reset_automation_enabled codex); rc=$?
  [ "$rc" = 1 ] && echo "$o" | grep -q 'disabled:unproven' && ok "T-HYG-CAP codex unproven => disabled (family-disabled)" || bad "T-HYG-CAP codex: rc=$rc $o"
  o=$(FORGE_WORKER_AUTO_RESET_CLAUDE=0 _reset_automation_enabled claude); rc=$?
  [ "$rc" = 1 ] && [ "$o" = "disabled:operator-off" ] && ok "T-HYG-CAP operator-off wins" || bad "T-HYG-CAP operator-off: $o"
  o=$(FORGE_RESET_CAPABILITY_FILE=/nonexistent-cap.yml _reset_automation_enabled claude); rc=$?
  [ "$rc" = 1 ] && echo "$o" | grep -q 'no-fixture' && ok "T-HYG-CAP missing fixture fail-closed" || bad "T-HYG-CAP missing fixture: $o"

echo "── HYG §R: reset-proof probe (before/after fixture pairs) ──"
# Visible-only pin: neither capture in baseline/probe may use scrollback (-S).
sed -n '/^_reset_baseline()/,/^}$/p; /^_reset_proof_probe()/,/^}$/p' "$BRIDGE" | grep 'capture-pane' | grep -q -- '-S' \
  && bad "T-HYG-RESET-SCROLLBACK-ONLY capture uses -S (scrollback leaks into proof)" \
  || ok "T-HYG-RESET-SCROLLBACK-ONLY captures are visible-screen only (no -S)"
  probe_pair() {  # <name> <family> <before> <after> <expect-grep>
    local name="$1" fam="$2" b="$3" a="$4" want="$5" bl bfp bpres bsid bh o rc
    bl="$(FORGE_RESET_BASELINE_FIXTURE="$b" _reset_baseline s 0 "$fam")" || { bad "$name baseline failed"; return; }
    IFS=$'\t' read -r bfp bpres bsid bh <<< "$bl"
    o=$(FORGE_RESET_PROOF_FIXTURE="$a" _reset_proof_probe s 0 "$fam" "$bfp" "$bpres" "$bsid"); rc=$?
    if echo "$o" | grep -q "$want"; then ok "$name → $o"; else bad "$name wanted '$want' got rc=$rc '$o'"; fi
  }
  probe_pair "T-HYG-RESET-PAIR-PROVEN claude-opus" claude \
    "$HFIX/claude-opus-clear-before.txt" "$HFIX/claude-opus-clear-after.txt" '^PROVEN kind=post-baseline-anchor'
  probe_pair "T-HYG-RESET-PAIR-PROVEN claude-sonnet" claude \
    "$HFIX/claude-sonnet-clear-before.txt" "$HFIX/claude-sonnet-clear-after.txt" '^PROVEN kind=post-baseline-anchor'
  probe_pair "T-HYG-RESET-PAIR-PROVEN codex-a" codex \
    "$HFIX/codex-a-clear-before.txt" "$HFIX/codex-a-clear-after.txt" '^PROVEN kind=session-id-change'
  probe_pair "T-HYG-RESET-PAIR-PROVEN codex-b" codex \
    "$HFIX/codex-b-clear-before.txt" "$HFIX/codex-b-clear-after.txt" '^PROVEN kind=session-id-change'
  probe_pair "T-HYG-RESET-DEEP-BASELINE >120-line baseline" claude \
    "$HFIX/deep-conversation-before.txt" "$HFIX/claude-opus-clear-after.txt" '^PROVEN kind=post-baseline-anchor'
  # A pane that IGNORED the clear still reports its real context ('ctx: 98k (49%)'), so it can
  # never match pristine_state_anchor — the state proof must not rescue it.
  probe_pair "T-HYG-RESET-IDLE-FAIL ignored clear (idle==idle)" claude \
    "$HFIX/ignored-clear-idle.txt" "$HFIX/ignored-clear-idle.txt" '^UNPROVEN:no-redraw'
  # Stale EVENT anchor with a live conversation still on screen must not prove a reset: banner
  # visible before AND after, but context is non-zero so the state proof cannot fire either.
  printf 'Claude Code v2.1.218\n/release-notes for more\n* still mid-conversation\n> \n  [Opus 4.8] ctx: 45k (5%%)\n' > "$WORK/stale-banner-live-ctx.txt"
  probe_pair "T-HYG-RESET-HISTORICAL-FAIL banner already visible, context non-zero" claude \
    "$WORK/stale-banner-live-ctx.txt" "$WORK/stale-banner-live-ctx.txt" 'anchor-was-present-pre-clear'
  # REGRESSION (catch-22, 2026-07-23): an ALREADY-CLEAN pane — pristine at baseline and after
  # the clear — must be PROVABLE. While 'ctx: 0k (0%)' lived in new_conversation_anchor this
  # returned anchor-was-present-pre-clear, refusing every dispatch to a fresh or idle pane.
  probe_pair "T-HYG-RESET-PRISTINE already-clean pane is provable" claude \
    "$HFIX/claude-opus-clear-after.txt" "$HFIX/claude-opus-clear-after.txt" '^PROVEN kind=pristine-state'
  # Ordering pin: when BOTH an observed redraw and zero context hold, the event proof wins so
  # the stronger kind= label is reported (pristine must not shadow post-baseline-anchor).
  probe_pair "T-HYG-RESET-PRISTINE-ORDER redraw outranks state proof" claude \
    "$HFIX/claude-opus-clear-before.txt" "$HFIX/claude-opus-clear-after.txt" '^PROVEN kind=post-baseline-anchor'
  # A family with no pristine anchor configured falls through to the event rules unchanged.
  cat > "$WORK/cap-no-pristine.yml" <<'YML'
version: 1
families:
  claude:
    proven: true
    new_conversation_anchor: '(?m)Claude Code v[0-9]+\.[0-9]'
    pristine_state_anchor: ''
    session_id_capture: ''
YML
  ( FORGE_RESET_CAPABILITY_FILE="$WORK/cap-no-pristine.yml"
    probe_pair "T-HYG-RESET-PRISTINE-EMPTY falls through to event rules" claude \
      "$HFIX/claude-opus-clear-after.txt" "$HFIX/claude-opus-clear-after.txt" 'anchor-was-present-pre-clear' )
  # Scrollback-only anchor: the visible proof screen has NO banner (banner lives only in
  # scrollback, which the probe never captures) — redraw alone must not prove.
  printf '● cleared? screen redrew but no banner visible\n> \n' > "$WORK/scrollback-visible.txt"
  probe_pair "T-HYG-RESET-SCROLLBACK-ONLY visible-no-banner" claude \
    "$HFIX/claude-opus-clear-before.txt" "$WORK/scrollback-visible.txt" '^UNPROVEN:no-new-anchor'
  # Session-id change proof path.
  cat > "$WORK/cap-sid.yml" <<'YML'
version: 1
families:
  claude:
    proven: true
    new_conversation_anchor: ''
    session_id_capture: 'session: ([a-f0-9]+)'
YML
  printf 'working…\nsession: abc123\n> \n' > "$WORK/sid-before.txt"
  printf 'fresh…\nsession: def456\n> \n'   > "$WORK/sid-after.txt"
  FORGE_RESET_CAPABILITY_FILE="$WORK/cap-sid.yml" \
    probe_pair "T-HYG-RESET-SIDCHANGE" claude "$WORK/sid-before.txt" "$WORK/sid-after.txt" '^PROVEN kind=session-id-change'

echo "── HYG §D: decision precedence (hermetic journal fixtures) ──"
export DEV_DIR=".dev"
export ID_target_session="hygS" ID_target_incarnation="42"
HJF=".dev/forge-hygiene.hygS.42.yml"
hj() {  # hj <root> — write journal from stdin
  mkdir -p "$1/.dev"; cat > "$1/$HJF"
}
hj_obs() {  # hj_obs <root> <worker> <latest> <covers> <headroom> <confidence>
  hj "$1" <<EOF
version: 1
session: hygS
incarnation: 42
next_generation: 9
workers:
  $2:
    latest_generation: $3
    observation:
      state: known
      covers_generation: $4
      callback_id: cb1
      pending_timestamp: "2026-07-23T00:00:00Z"
      usage_record_hash: aaaa
      headroom: $5
      confidence: $6
      measured_at: "2020-01-01T00:00:00Z"
EOF
}
D="$WORK/hygD"; mkdir -p "$D/.dev"
hj_obs "$D" claude-opus 4 4 76 high
[ "$(_hygiene_decide "$D" claude-opus '' '' | awk '{print $1}')" = KEEP_OBSERVED ] \
  && ok "T-HYG-DEC 76 > 75 → KEEP_OBSERVED" || bad "T-HYG-DEC 76 wrong: $(_hygiene_decide "$D" claude-opus '' '')"
hj_obs "$D" claude-opus 4 4 75 high
[ "$(_hygiene_decide "$D" claude-opus '' '' | awk '{print $1}')" = RESET_THRESHOLD ] \
  && ok "T-HYG-DEC 75 <= 75 → RESET_THRESHOLD (inclusive)" || bad "T-HYG-DEC 75 wrong"
hj_obs "$D" claude-opus 4 4 74 high
[ "$(_hygiene_decide "$D" claude-opus '' '' | awk '{print $1}')" = RESET_THRESHOLD ] \
  && ok "T-HYG-DEC 74 → RESET_THRESHOLD" || bad "T-HYG-DEC 74 wrong"
hj_obs "$D" claude-opus 4 4 1 high
[ "$(FORGE_WORKER_MIN_HEADROOM=0 _hygiene_decide "$D" claude-opus '' '' | awk '{print $1}')" = KEEP_OBSERVED ] \
  && ok "T-HYG-DEC min=0 keeps headroom 1" || bad "T-HYG-DEC min=0 wrong"
hj_obs "$D" claude-opus 4 4 100 high
[ "$(FORGE_WORKER_MIN_HEADROOM=100 _hygiene_decide "$D" claude-opus '' '' | awk '{print $1}')" = RESET_THRESHOLD ] \
  && ok "T-HYG-DEC min=100 resets headroom 100" || bad "T-HYG-DEC min=100 wrong"
o=$(FORGE_WORKER_MIN_HEADROOM=abc _hygiene_decide "$D" claude-opus '' '' 2>/dev/null); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'config-error' \
  && ok "T-HYG-DEC invalid threshold → rc1 config-error (mutates nothing)" || bad "T-HYG-DEC config-error wrong: rc=$rc $o"
# Identical decision logic for all four workers.
for hw in claude-opus codex-a codex-b claude-sonnet; do
  hj_obs "$D" "$hw" 4 4 76 high
  [ "$(_hygiene_decide "$D" "$hw" '' '' | awk '{print $1}')" = KEEP_OBSERVED ] \
    && ok "T-HYG-DEC identical policy for $hw" || bad "T-HYG-DEC $hw diverged"
done
rm -f "$D/$HJF"
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN no-journal" ] \
  && ok "T-HYG-DEC missing journal → RESET_UNPROVEN no-journal" || bad "T-HYG-DEC missing journal wrong"
printf '{unclosed: [\n' > "$D/$HJF"
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN malformed-journal" ] \
  && ok "T-HYG-DEC malformed journal → RESET_UNPROVEN" || bad "T-HYG-DEC malformed wrong"
hj_obs "$D" claude-opus 4 4 90 low
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN no-matching-coverage" ] \
  && ok "T-HYG-DEC confidence=low → RESET_UNPROVEN" || bad "T-HYG-DEC low confidence wrong"
hj_obs "$D" claude-opus 4 3 90 high
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN no-matching-coverage" ] \
  && ok "T-HYG-DEC stale generation coverage → RESET_UNPROVEN" || bad "T-HYG-DEC stale-gen wrong"
hj_obs "$D" claude-opus 4 4 90 high   # measured_at pinned to 2020 in hj_obs
[ "$(_hygiene_decide "$D" claude-opus '' '' | awk '{print $1}')" = KEEP_OBSERVED ] \
  && ok "T-HYG-DEC no age-only invalidation (2020 reading still valid)" || bad "T-HYG-DEC age TTL crept in"
hj "$D" <<'EOF'
version: 1
session: hygS
incarnation: 43
next_generation: 9
workers:
  claude-opus:
    latest_generation: 4
EOF
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN identity-mismatch" ] \
  && ok "T-HYG-DEC same-name rebirth (incarnation changed) → identity-mismatch" || bad "T-HYG-DEC rebirth wrong"
hj "$D" <<'EOF'
version: 1
session: otherS
incarnation: 42
next_generation: 9
workers:
  claude-opus:
    latest_generation: 4
EOF
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN identity-mismatch" ] \
  && ok "T-HYG-DEC foreign session → identity-mismatch" || bad "T-HYG-DEC foreign session wrong"
hj "$D" <<'EOF'
version: 1
session: hygS
incarnation: 42
next_generation: 9
workers:
  claude-opus:
    latest_generation: 4
    reset:
      id: reset-x
      covers_generation: 4
      proof_hash: beef
    observation:
      state: known
      covers_generation: 3
      headroom: 10
      confidence: high
EOF
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "KEEP_RESET_PROVEN reset-covers-latest" ] \
  && ok "T-HYG-DEC reset beats older low observation (reset-wins)" || bad "T-HYG-DEC reset-wins wrong"
hj "$D" <<'EOF'
version: 1
session: hygS
incarnation: 42
next_generation: 9
workers:
  claude-opus:
    latest_generation: 5
    delivery:
      state: attempting
    reset:
      covers_generation: 4
      proof_hash: beef
EOF
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN attempting" ] \
  && ok "T-HYG-DEC attempting delivery → RESET_UNPROVEN" || bad "T-HYG-DEC attempting wrong"
hj "$D" <<'EOF'
version: 1
session: hygS
incarnation: 42
next_generation: 9
workers:
  claude-opus:
    latest_generation: 5
    reset:
      covers_generation: 4
      proof_hash: beef
    observation:
      state: known
      covers_generation: 4
      headroom: 90
      confidence: high
EOF
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN no-matching-coverage" ] \
  && ok "T-HYG-DEC later activity invalidates reset AND observation" || bad "T-HYG-DEC later-activity wrong"
hj "$D" <<'EOF'
version: 1
session: hygS
incarnation: 42
next_generation: 9
workers: {}
EOF
[ "$(_hygiene_decide "$D" claude-opus '' '')" = "RESET_UNPROVEN no-record" ] \
  && ok "T-HYG-DEC unknown worker → RESET_UNPROVEN no-record" || bad "T-HYG-DEC no-record wrong"

echo "── HYG §J: journal writer (atomic, identity, no-clobber) ──"
J="$WORK/hygJ"; mkdir -p "$J/.dev"
g=$(_hygiene_write "$J" next-gen ""); rc=$?
[ "$rc" = 0 ] && [ "$g" = 1 ] && ok "T-HYG-JOURNAL next-gen allocates 1" || bad "T-HYG-JOURNAL first alloc: rc=$rc g=$g"
g=$(_hygiene_write "$J" next-gen "")
[ "$g" = 2 ] && ok "T-HYG-JOURNAL next-gen advances high-water" || bad "T-HYG-JOURNAL second alloc: $g"
( _hygiene_write "$J" next-gen "" > "$WORK/g1.out" 2>/dev/null ) &
( _hygiene_write "$J" next-gen "" > "$WORK/g2.out" 2>/dev/null ) &
wait
g1=$(cat "$WORK/g1.out"); g2=$(cat "$WORK/g2.out")
[ -n "$g1" ] && [ -n "$g2" ] && [ "$g1" != "$g2" ] \
  && ok "T-HYG-JOURNAL concurrent next-gen → distinct generations ($g1/$g2)" \
  || bad "T-HYG-JOURNAL concurrent alloc collided: '$g1' '$g2'"
_hygiene_write "$J" delivery claude-opus "id=d1" "generation=3" "kind=dispatch" "slug=s" "stage=coding" "pending_timestamp=T1" \
  && grep -q 'state: attempting' "$J/$HJF" && ok "T-HYG-JOURNAL delivery persists attempting" || bad "T-HYG-JOURNAL delivery write failed"
_hygiene_write "$J" delivered claude-opus \
  && grep -q 'state: delivered' "$J/$HJF" && ok "T-HYG-JOURNAL delivered flips state" || bad "T-HYG-JOURNAL delivered failed"
_hygiene_write "$J" promote claude-opus "pending_timestamp=T1" \
  && grep -q 'state: callback-confirmed' "$J/$HJF" && ok "T-HYG-JOURNAL exact promote → callback-confirmed" || bad "T-HYG-JOURNAL promote failed"
_hygiene_write "$J" delivery claude-opus "id=d2" "generation=4" "kind=dispatch" "pending_timestamp=T2" >/dev/null
_hygiene_write "$J" promote claude-opus "pending_timestamp=WRONG"
grep -q 'state: attempting' "$J/$HJF" \
  && ok "T-HYG-JOURNAL mismatched promote does NOT confirm" || bad "T-HYG-JOURNAL mismatched promote confirmed"
JF2="$WORK/hygJ2"; mkdir -p "$JF2/.dev"
hj "$JF2" <<'EOF'
version: 1
session: foreignS
incarnation: 7
next_generation: 3
workers: {}
EOF
sha_before=$(shasum -a 256 "$JF2/$HJF" | awk '{print $1}')
_hygiene_write "$JF2" next-gen "" >/dev/null 2>&1; rc=$?
sha_after=$(shasum -a 256 "$JF2/$HJF" | awk '{print $1}')
[ "$rc" = 4 ] && [ "$sha_before" = "$sha_after" ] \
  && ok "T-HYG-JOURNAL foreign identity → rc4, no write" || bad "T-HYG-JOURNAL foreign identity: rc=$rc"
printf 'version: 1\nsession: hygS\n  bad-indent: {{{\n' > "$JF2/$HJF"
sha_before=$(shasum -a 256 "$JF2/$HJF" | awk '{print $1}')
_hygiene_write "$JF2" next-gen "" >/dev/null 2>&1; rc=$?
sha_after=$(shasum -a 256 "$JF2/$HJF" | awk '{print $1}')
[ "$rc" = 5 ] && [ "$sha_before" = "$sha_after" ] \
  && ok "T-HYG-JOURNAL-MALFORMED-NOCLOBBER parse-error → rc5 byte-identical" || bad "T-HYG-JOURNAL malformed clobbered: rc=$rc"
printf -- '- a\n- b\n' > "$JF2/$HJF"
sha_before=$(shasum -a 256 "$JF2/$HJF" | awk '{print $1}')
_hygiene_write "$JF2" next-gen "" >/dev/null 2>&1; rc=$?
sha_after=$(shasum -a 256 "$JF2/$HJF" | awk '{print $1}')
[ "$rc" = 5 ] && [ "$sha_before" = "$sha_after" ] \
  && ok "T-HYG-JOURNAL-MALFORMED-NOCLOBBER non-mapping → rc5 byte-identical" || bad "T-HYG-JOURNAL non-mapping clobbered: rc=$rc"
JF3="$WORK/hygJ3"; mkdir -p "$JF3/.dev/forge-tmp/hygiene-locks"
chmod u-w "$JF3/.dev"
_hygiene_write "$JF3" next-gen "" >/dev/null 2>&1; rc=$?
chmod u+w "$JF3/.dev"
[ "$rc" = 6 ] && [ -z "$(ls "$JF3/.dev"/forge-hygiene.*.tmp.* 2>/dev/null)" ] \
  && ok "T-HYG-JOURNAL-WRITE-FAIL unwritable dir → rc6, no partial tmp" || bad "T-HYG-JOURNAL write-fail: rc=$rc"
# Journal preflight (P0-3): side-effect-free, foreign/rebirth/malformed refuse.
_hygiene_journal_preflight "$J" && ok "T-HYG-PREFLIGHT own journal OK" || bad "T-HYG-PREFLIGHT own journal refused"
_hygiene_journal_preflight "$JF2" 2>/dev/null; rc=$?
[ "$rc" = 1 ] && ok "T-HYG-PREFLIGHT non-mapping journal refused" || bad "T-HYG-PREFLIGHT non-mapping accepted"
rm -f "$JF2/$HJF"
_hygiene_journal_preflight "$JF2" && ok "T-HYG-PREFLIGHT missing journal OK (unproven downstream)" || bad "T-HYG-PREFLIGHT missing refused"
hj "$JF2" <<'EOF'
version: 1
session: hygS
incarnation: 43
next_generation: 3
EOF
_hygiene_journal_preflight "$JF2" 2>/dev/null; rc=$?
[ "$rc" = 1 ] && ok "T-HYG-PREFLIGHT same-name rebirth refused" || bad "T-HYG-PREFLIGHT rebirth accepted"

echo "── HYG §G: hygiene-gc (conservative, dead-incarnation only) ──"
GCROOT="$WORK/hygGC"; mkdir -p "$GCROOT/.dev/forge-tmp/hygiene-locks"
require_identity(){ return 0; }
_resolve_project_root(){ printf '%s' "$GCROOT"; }
_same_root_sessions(){ printf 'live-sess\n'; }
cat > "$GCROOT/.dev/forge-hygiene.ghost.7.yml" <<'EOF'
version: 1
session: ghost
incarnation: 7
terminal:
  state: complete
EOF
touch -t 202001010000 "$GCROOT/.dev/forge-hygiene.ghost.7.yml"
touch "$GCROOT/.dev/forge-tmp/hygiene-locks/ghost.7.journal.lock"
cat > "$GCROOT/.dev/forge-hygiene.live-sess.1.yml" <<'EOF'
version: 1
session: live-sess
incarnation: 1
terminal:
  state: complete
EOF
touch -t 202001010000 "$GCROOT/.dev/forge-hygiene.live-sess.1.yml"
cat > "$GCROOT/.dev/forge-hygiene.ghost2.1.yml" <<'EOF'
version: 1
session: ghost2
incarnation: 1
terminal:
  state: terminal-cleanup
EOF
touch -t 202001010000 "$GCROOT/.dev/forge-hygiene.ghost2.1.yml"
printf '{bad yaml\n' > "$GCROOT/.dev/forge-hygiene.ghost3.1.yml"
touch -t 202001010000 "$GCROOT/.dev/forge-hygiene.ghost3.1.yml"
printf -- '- listy\n' > "$GCROOT/.dev/forge-hygiene.ghost4.1.yml"
touch -t 202001010000 "$GCROOT/.dev/forge-hygiene.ghost4.1.yml"
o=$(cmd_hygiene_gc --days xx 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'non-negative integer' \
  && ok "T-HYG-GC invalid --days rejected before deletion" || bad "T-HYG-GC bad days: rc=$rc"
o=$(cmd_hygiene_gc --days 30 --dry-run 2>&1)
echo "$o" | grep -q 'WOULD-REMOVE .*ghost\.7' && [ -f "$GCROOT/.dev/forge-hygiene.ghost.7.yml" ] \
  && ok "T-HYG-GC dry-run marks dead terminal journal, removes nothing" || bad "T-HYG-GC dry-run wrong: $o"
o=$(cmd_hygiene_gc --days 30 2>&1)
[ ! -f "$GCROOT/.dev/forge-hygiene.ghost.7.yml" ] && [ ! -f "$GCROOT/.dev/forge-tmp/hygiene-locks/ghost.7.journal.lock" ] \
  && ok "T-HYG-GC live run removes dead terminal journal + its locks" || bad "T-HYG-GC live removal failed: $o"
[ -f "$GCROOT/.dev/forge-hygiene.live-sess.1.yml" ] && echo "$o" | grep -q 'RETAIN(live=True.*live-sess' \
  && ok "T-HYG-GC live session RETAINED" || bad "T-HYG-GC live session removed"
[ -f "$GCROOT/.dev/forge-hygiene.ghost2.1.yml" ] \
  && ok "T-HYG-GC non-terminal (terminal-cleanup) RETAINED" || bad "T-HYG-GC terminal-cleanup removed"
[ -f "$GCROOT/.dev/forge-hygiene.ghost3.1.yml" ] && echo "$o" | grep -q 'RETAIN(malformed)' \
  && ok "T-HYG-GC malformed RETAINED" || bad "T-HYG-GC malformed removed"
[ -f "$GCROOT/.dev/forge-hygiene.ghost4.1.yml" ] && echo "$o" | grep -q 'RETAIN(non-mapping)' \
  && ok "T-HYG-GC non-mapping RETAINED" || bad "T-HYG-GC non-mapping removed"

echo "── HYG §L: worker boundary locks (fds 10-13) + terminal mutex (fd 7) ──"
HYGROOT="$WORK/hygL"; mkdir -p "$HYGROOT/.dev/forge-tmp/hygiene-locks"
_resolve_project_root(){ printf '%s' "$HYGROOT"; }
# Pane 1 / non-worker is unlockable.
[ -z "$(_worker_lock_fd claude)" ] && _worker_lock claude 2>/dev/null; rc=$?
[ "$rc" = 2 ] && ok "T-HYG-RESET-PANE1 non-worker lock → rc2" || bad "T-HYG-RESET-PANE1 rc=$rc"
# Acquire + release + immediate re-acquire (fd release within one process).
_worker_lock claude-opus && _worker_unlock claude-opus && _worker_lock claude-opus \
  && ok "T-HYG-LOCK-FD-RELEASE unlock frees the fd for immediate re-acquire" \
  || bad "T-HYG-LOCK-FD-RELEASE re-acquire failed"
_worker_unlock claude-opus
# Same-worker contention serializes: a foreign holder makes _worker_lock time out busy.
LOCKF="$HYGROOT/.dev/forge-tmp/hygiene-locks/hygS.42.claude-opus.lock"
python3 - "$LOCKF" <<'PY' &
import fcntl,sys,time
f=open(sys.argv[1],'w'); fcntl.flock(f,fcntl.LOCK_EX); time.sleep(4)
PY
HOLDPID=$!
sleep 0.7
FORGE_WORKER_LOCK_WAIT_S=1 _worker_lock claude-opus 2>/dev/null; rc=$?
[ "$rc" = 1 ] && ok "T-HYG-LOCK-SERIALIZE same worker busy → rc1 within wait" || { bad "T-HYG-LOCK-SERIALIZE rc=$rc (expected busy)"; _worker_unlock claude-opus; }
# Different workers are independent while claude-opus is held externally.
FORGE_WORKER_LOCK_WAIT_S=1 _worker_lock codex-a \
  && ok "T-HYG-LOCK-INDEPENDENT different worker acquires concurrently" \
  || bad "T-HYG-LOCK-INDEPENDENT codex-a blocked by claude-opus holder"
_worker_unlock codex-a
kill "$HOLDPID" 2>/dev/null; wait "$HOLDPID" 2>/dev/null
# Held lock survives a python heredoc child (fd inheritance is load-bearing).
_worker_lock codex-b
python3 - <<'PY'
print("heredoc child ran")
PY
FORGE_WL_PROBE="$HYGROOT/.dev/forge-tmp/hygiene-locks/hygS.42.codex-b.lock" python3 - <<'PY'
import fcntl,os,sys
f=open(os.environ["FORGE_WL_PROBE"],'w')
try:
    fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB); sys.exit(1)   # acquired => lock was dropped
except OSError:
    sys.exit(0)                                               # busy => still held
PY
rc=$?
[ "$rc" = 0 ] && ok "T-HYG-LOCK held lock survives heredoc child (fd inheritance)" || bad "T-HYG-LOCK dropped across heredoc"
_worker_unlock codex-b
# _worker_send_locked never re-acquires a worker lock (no-self-deadlock, source pin).
sed -n '/^_worker_send_locked()/,/^}$/p' "$BRIDGE" | grep -q '_worker_lock' \
  && bad "T-HYG-LOCK-NO-SELF-DEADLOCK _worker_send_locked acquires a lock" \
  || ok "T-HYG-LOCK-NO-SELF-DEADLOCK _worker_send_locked is lock-free (caller owns it)"
# Terminal mutex: acquire/release + busy under a foreign holder.
_terminal_lock && _terminal_unlock && ok "T-HYG-TERMINAL-MUTEX acquire/release" || bad "T-HYG-TERMINAL-MUTEX basic acquire failed"
TLOCKF="$HYGROOT/.dev/forge-tmp/hygiene-locks/hygS.42.terminal.lock"
python3 - "$TLOCKF" <<'PY' &
import fcntl,sys,time
f=open(sys.argv[1],'w'); fcntl.flock(f,fcntl.LOCK_EX); time.sleep(3)
PY
THOLD=$!
sleep 0.5
FORGE_TERMINAL_LOCK_WAIT_S=1 _terminal_lock 2>/dev/null; rc=$?
[ "$rc" = 1 ] && ok "T-HYG-TERMINAL-MUTEX busy under a concurrent holder" || { bad "T-HYG-TERMINAL-MUTEX rc=$rc"; _terminal_unlock; }
kill "$THOLD" 2>/dev/null; wait "$THOLD" 2>/dev/null
# _hygiene_release_all is idempotent and frees everything (safe on unheld fds).
_worker_lock claude-opus; _worker_lock codex-a; _terminal_lock
_hygiene_release_all; _hygiene_release_all
_worker_lock claude-opus && _worker_lock codex-a && _terminal_lock \
  && ok "T-HYG-RELEASE-ALL releases terminal + worker locks idempotently" \
  || bad "T-HYG-RELEASE-ALL left a lock held"
_hygiene_release_all

echo "── HYG §C: crash-conservative delivery seams (real tmux, fresh root) ──"
if command -v tmux >/dev/null 2>&1; then
  HS="fbhygc-$$"
  HC="$(mkR hygc-root)"
mk_session "$HS" 220 50 "$HC"
  HINC="$(tmux display-message -p -t "$HS:0.0" '#{session_created}')"
  hyg_pane_ready(){
    local pane="$1" ready="$HC/.dev/forge-tmp/hyg-pane-$1.ready" attempt=0 poll
    rm -f "$ready"
    while [ "$attempt" -lt 15 ]; do
      tmux send-keys -t "$HS:0.$pane" -l ": > \"$ready\"" 2>/dev/null || true
      tmux send-keys -t "$HS:0.$pane" Enter 2>/dev/null || true
      poll=0
      while [ "$poll" -lt 10 ]; do
        [ -f "$ready" ] && return 0
        sleep 0.1; poll=$((poll+1))
      done
      attempt=$((attempt+1))
    done
    return 1
  }
  hp=0; hyg_ready_ok=1
  while [ "$hp" -lt 5 ]; do
    hyg_pane_ready "$hp" || { bad "T-HYG-PANE-READY-$hp"; hyg_ready_ok=0; }
    hp=$((hp+1))
  done
  rm -f "$HC"/.dev/forge-tmp/hyg-pane-*.ready
  hyg_cap_has(){
    local pane="$1" needle="$2" captured
    captured="$(tmux capture-pane -p -S - -t "$HS:0.$pane" 2>/dev/null | tr -d '\n')" || return 1
    case "$captured" in *"$needle"*) return 0 ;; *) return 1 ;; esac
  }
  JHC="$HC/.dev/forge-hygiene.$HS.$HINC.yml"
  jdel(){  # jdel <worker> <field> — delivery field from the §C journal
    python3 - "$JHC" "$1" "$2" <<'PY'
import sys,yaml,os
try: d=(yaml.safe_load(open(sys.argv[1])) or {}) if os.path.exists(sys.argv[1]) else {}
except Exception: d={}
w=(d.get("workers") or {}).get(sys.argv[2]) or {}
print((w.get("delivery") or {}).get(sys.argv[3]) or "")
PY
  }
  hdec(){ ID_target_session="$HS" ID_target_incarnation="$HINC" _hygiene_decide "$HC" "$1" '' ''; }
  # Seed: a clean dispatch to codex-b proves the un-crashed path and creates the journal.
  run_in_pane "$HS:0.0" hygc-seed "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygc0 --stage adhoc --worker codex-b )"
  [ "$(rc_of hygc-seed)" = 0 ] && [ "$(jdel codex-b state)" = delivered ] \
    && ok "T-HYG-CRASH seed dispatch delivers + journal records delivered" \
    || bad "T-HYG-CRASH seed: rc=$(rc_of hygc-seed) state=$(jdel codex-b state)"
  tmux send-keys -t "$HS:0.4" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.4" hygc-seed-done "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc0 --stage adhoc --status DONE --worker codex-b --message d --quiet )"
  [ "$(rc_of hygc-seed-done)" = 0 ] || bad "T-HYG-CRASH seed close failed"
  # pending seam: crash after the pending log, before any journal delivery record.
  run_in_pane "$HS:0.0" hygc-pending "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=pending FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygc1 --stage adhoc --worker codex-a )"
  if [ "$(rc_of hygc-pending)" = 99 ] \
     && grep -q 'response: null' "$HC/.dev/proposals/hygc1/forge-log.yml" \
     && [ -z "$(jdel codex-a state)" ] \
     && [ "$(hdec codex-a)" = "RESET_UNPROVEN no-record" ] \
     && ! hyg_cap_has 3 'adhoc-hygc1.txt'; then
    ok "T-HYG-CRASH-PENDING open pending + no record + no keystroke → RESET_UNPROVEN no-record"
  else
    bad "T-HYG-CRASH-PENDING rc=$(rc_of hygc-pending) state='$(jdel codex-a state)' dec='$(hdec codex-a)'"
  fi
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygc1-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc1 --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  [ "$(rc_of hygc1-close)" = 0 ] || bad "T-HYG-CRASH hygc1 close failed"
  # activity seam: attempting persisted, crash BEFORE any keystroke.
  run_in_pane "$HS:0.0" hygc-act "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=activity FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygc2 --stage adhoc --worker codex-a )"
  if [ "$(rc_of hygc-act)" = 99 ] \
     && [ "$(jdel codex-a state)" = attempting ] && [ "$(jdel codex-a kind)" = dispatch ] \
     && [ "$(hdec codex-a)" = "RESET_UNPROVEN attempting" ] \
     && ! hyg_cap_has 3 'adhoc-hygc2.txt'; then
    ok "T-HYG-CRASH-ACTIVITY attempting persisted, NO keystroke → RESET_UNPROVEN attempting"
  else
    bad "T-HYG-CRASH-ACTIVITY rc=$(rc_of hygc-act) state='$(jdel codex-a state)' dec='$(hdec codex-a)'"
  fi
  # Convergence: close the crashed pending, re-dispatch clean → delivered.
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygc2-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc2 --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  run_in_pane "$HS:0.0" hygc2-retry "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygc2b --stage adhoc --worker codex-a )"
  [ "$(rc_of hygc2-retry)" = 0 ] && [ "$(jdel codex-a state)" = delivered ] \
    && ok "T-HYG-CRASH-ACTIVITY retry converges to delivered" \
    || bad "T-HYG-CRASH-ACTIVITY retry rc=$(rc_of hygc2-retry) state=$(jdel codex-a state)"
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygc2b-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc2b --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  # send-text seam: text typed, Enter never sent → stays attempting.
  run_in_pane "$HS:0.0" hygc-text "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=send-text FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygc3 --stage adhoc --worker codex-b )"
  if [ "$(rc_of hygc-text)" = 99 ] && [ "$(jdel codex-b state)" = attempting ] \
     && hyg_cap_has 4 'adhoc-hygc3.txt'; then
    ok "T-HYG-CRASH-SEND-TEXT text typed, no Enter → stays attempting"
  else
    bad "T-HYG-CRASH-SEND-TEXT rc=$(rc_of hygc-text) state='$(jdel codex-b state)'"
  fi
  tmux send-keys -t "$HS:0.4" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.4" hygc3-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc3 --stage adhoc --status DONE --worker codex-b --message d --quiet )"
  # send-enter seam: Enter delivered but crash before the delivered write → attempting.
  run_in_pane "$HS:0.0" hygc-enter "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=send-enter FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygc4 --stage adhoc --worker codex-b )"
  [ "$(rc_of hygc-enter)" = 99 ] && [ "$(jdel codex-b state)" = attempting ] \
    && ok "T-HYG-CRASH-SEND-ENTER post-Enter pre-delivered → stays attempting (callback must confirm)" \
    || bad "T-HYG-CRASH-SEND-ENTER rc=$(rc_of hygc-enter) state='$(jdel codex-b state)'"
  tmux send-keys -t "$HS:0.4" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.4" hygc4-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc4 --stage adhoc --status DONE --worker codex-b --message d --quiet )"
  # delivered seam: crash AFTER the delivered write — benign.
  run_in_pane "$HS:0.0" hygc-del "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=delivered FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygc5 --stage adhoc --worker codex-a )"
  [ "$(rc_of hygc-del)" = 99 ] && [ "$(jdel codex-a state)" = delivered ] \
    && ok "T-HYG-CRASH-DELIVERED post-delivered crash is benign" \
    || bad "T-HYG-CRASH-DELIVERED rc=$(rc_of hygc-del) state='$(jdel codex-a state)'"
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygc5-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc5 --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  # Ordinary (logged, non-force) public send: activity seam → attempting kind=send, no keystroke.
  run_in_pane "$HS:0.0" hygc-slog "( cd $HC && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug hygc6 --stage adhoc --from claude --to codex-a --prompt p )"
  run_in_pane "$HS:0.0" hygc-send "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=activity FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send codex-a HYGC6_SEND_MARKER )"
  if [ "$(rc_of hygc-send)" = 99 ] && [ "$(jdel codex-a state)" = attempting ] \
     && [ "$(jdel codex-a kind)" = send ] && ! hyg_cap_has 3 HYGC6_SEND_MARKER; then
    ok "T-HYG-CRASH ordinary send activity seam → attempting kind=send, no keystroke"
  else
    bad "T-HYG-CRASH ordinary send: rc=$(rc_of hygc-send) state='$(jdel codex-a state)' kind='$(jdel codex-a kind)'"
  fi
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygc6-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc6 --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  # send --force continuation: crash at send-enter → attempting kind=send-force, generation advanced.
  run_in_pane "$HS:0.0" hygc-flog "( cd $HC && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug hygc7 --stage adhoc --from claude --to codex-a --prompt p )"
  run_in_pane "$HS:0.3" hygc-fblk "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc7 --stage adhoc --status BLOCKED --worker codex-a --message stuck --quiet )"
  gen_before="$(ID_target_session=$HS ID_target_incarnation=$HINC _hygiene_current_gen "$HC" codex-a)"
  run_in_pane "$HS:0.0" hygc-force "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=send-enter FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a HYGC7_FORCE_CONTINUATION )"
  gen_after="$(ID_target_session=$HS ID_target_incarnation=$HINC _hygiene_current_gen "$HC" codex-a)"
  if [ "$(rc_of hygc-force)" = 99 ] && [ "$(jdel codex-a kind)" = send-force ] \
     && [ "$(jdel codex-a state)" = attempting ] && [ "$gen_after" != "$gen_before" ]; then
    ok "T-HYG-CRASH send --force advances generation, stays attempting at send-enter seam"
  else
    bad "T-HYG-CRASH send --force: rc=$(rc_of hygc-force) kind='$(jdel codex-a kind)' gen $gen_before→$gen_after"
  fi
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygc7-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygc7 --stage adhoc --status DONE --worker codex-a --message d --quiet )"

  echo "── HYG §K: callback race close / fail-open observation ──"
  hwrite(){ ID_target_session="$HS" ID_target_incarnation="$HINC" _hygiene_write "$HC" "$@"; }
  hgen(){ ID_target_session="$HS" ID_target_incarnation="$HINC" _hygiene_current_gen "$HC" "$1"; }
  jobs_state(){  # jobs_state <worker> — observation.state from the journal
    python3 - "$JHC" "$1" <<'PY'
import sys,yaml
d=yaml.safe_load(open(sys.argv[1])) or {}
print((((d.get("workers") or {}).get(sys.argv[2]) or {}).get("observation") or {}).get("state") or "")
PY
  }
  # T-HYG-CB-INVALIDATE: pause the callback after observe-pending (prelock barrier);
  # a concurrent decision must read pending/unknown — never the old safe reading.
  run_in_pane "$HS:0.0" hygk1-disp "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygk1 --stage adhoc --worker codex-a )"
  [ "$(rc_of hygk1-disp)" = 0 ] || bad "T-HYG-CB-INVALIDATE setup dispatch failed"
  hwrite observe-known codex-a "generation=$(hgen codex-a)" "callback_id=seed" "pending_timestamp=seed" \
    "usage_record_hash=seedhash" "headroom=90" "confidence=high" >/dev/null
  [ "$(hdec codex-a | awk '{print $1}')" = KEEP_OBSERVED ] || bad "T-HYG-CB-INVALIDATE seed not old-safe: $(hdec codex-a)"
  KREADY="$HC/.dev/forge-tmp/hygk1.ready"; KREL="$HC/.dev/forge-tmp/hygk1.release"
  rm -f "$KREADY" "$KREL"; : > "$WORK/out.hygk1cb"
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  tmux send-keys -t "$HS:0.4" "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_CALLBACK_PRELOCK_READY=$KREADY FORGE_CALLBACK_PRELOCK_RELEASE=$KREL $BRIDGE callback --slug hygk1 --stage adhoc --status DONE --worker codex-a --message d --quiet ) > $WORK/out.hygk1cb 2>&1; echo DONE_\$? >> $WORK/out.hygk1cb" Enter
  kp=0; while [ "$kp" -lt 100 ] && [ ! -f "$KREADY" ]; do sleep 0.1; kp=$((kp+1)); done
  if [ -f "$KREADY" ]; then
    mid="$(hdec codex-a)"
    case "$mid" in RESET_UNPROVEN*) ok "T-HYG-CB-INVALIDATE mid-callback decision is unproven ($mid)" ;;
      *) bad "T-HYG-CB-INVALIDATE mid-callback read old-safe: $mid" ;; esac
  else
    bad "T-HYG-CB-INVALIDATE barrier never reached"
  fi
  : > "$KREL"
  kp=0; while [ "$kp" -lt 120 ] && ! grep -q '^DONE_' "$WORK/out.hygk1cb" 2>/dev/null; do sleep 0.25; kp=$((kp+1)); done
  [ "$(rc_of hygk1cb)" = 0 ] || bad "T-HYG-CB-INVALIDATE callback DONE failed: $(out_of hygk1cb | tail -2)"
  [ "$(jdel codex-a state)" = callback-confirmed ] \
    && ok "T-HYG-CB exact callback promotes delivery → callback-confirmed" \
    || bad "T-HYG-CB promote missing: state=$(jdel codex-a state)"
  # T-HYG-CB-UNKNOWN-ON-FAILURE: usage path is a directory → DONE still closes, unknown recorded.
  run_in_pane "$HS:0.0" hygk2-disp "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygk2 --stage adhoc --worker codex-b )"
  UFILE="$HC/.dev/forge-usage.$HS.yml"
  rm -f "$UFILE"; mkdir -p "$UFILE"
  tmux send-keys -t "$HS:0.4" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.4" hygk2-cb "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygk2 --stage adhoc --status DONE --worker codex-b --message d --quiet )"
  [ "$(rc_of hygk2-cb)" = 0 ] && [ "$(jobs_state codex-b)" = unknown ] \
    && ok "T-HYG-CB-UNKNOWN-ON-FAILURE DONE closes, observation unknown" \
    || bad "T-HYG-CB-UNKNOWN-ON-FAILURE rc=$(rc_of hygk2-cb) obs='$(jobs_state codex-b)'"
  rmdir "$UFILE" 2>/dev/null
  # T-HYG-CB-LOCK-TIMEOUT: foreign holder on the worker lock → DONE fail-open, unknown, reset-next.
  run_in_pane "$HS:0.0" hygk3-disp "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygk3 --stage adhoc --worker codex-a )"
  hwrite observe-known codex-a "generation=$(hgen codex-a)" "callback_id=k3" "pending_timestamp=k3" \
    "usage_record_hash=k3hash" "headroom=95" "confidence=high" >/dev/null
  KLOCK="$HC/.dev/forge-tmp/hygiene-locks/$HS.$HINC.codex-a.lock"
  python3 - "$KLOCK" <<'PY' &
import fcntl,sys,time
f=open(sys.argv[1],'w'); fcntl.flock(f,fcntl.LOCK_EX); time.sleep(8)
PY
  KHOLD=$!
  sleep 0.5
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygk3-cb "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_LOCK_WAIT_S=1 $BRIDGE callback --slug hygk3 --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  if [ "$(rc_of hygk3-cb)" = 0 ] && [ "$(jobs_state codex-a)" = unknown ]; then
    case "$(hdec codex-a)" in RESET_UNPROVEN*) ok "T-HYG-CB-LOCK-TIMEOUT DONE fail-open, unknown, next boundary resets" ;;
      *) bad "T-HYG-CB-LOCK-TIMEOUT decision not unproven: $(hdec codex-a)" ;; esac
  else
    bad "T-HYG-CB-LOCK-TIMEOUT rc=$(rc_of hygk3-cb) obs='$(jobs_state codex-a)'"
  fi
  kill "$KHOLD" 2>/dev/null; wait "$KHOLD" 2>/dev/null
  # Mismatched pending_timestamp does NOT promote (real path).
  run_in_pane "$HS:0.0" hygk4-disp "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygk4 --stage adhoc --worker codex-b )"
  python3 - "$JHC" <<'PY'
import sys,yaml
jf=sys.argv[1]; d=yaml.safe_load(open(jf)) or {}
d["workers"]["codex-b"]["delivery"]["pending_timestamp"]="1999-01-01T00:00:00Z"
yaml.safe_dump(d,open(jf,"w"),default_flow_style=False,sort_keys=True)
PY
  tmux send-keys -t "$HS:0.4" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.4" hygk4-cb "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygk4 --stage adhoc --status DONE --worker codex-b --message d --quiet )"
  [ "$(rc_of hygk4-cb)" = 0 ] && [ "$(jdel codex-b state)" != callback-confirmed ] \
    && ok "T-HYG-CB mismatched pending timestamp does NOT promote" \
    || bad "T-HYG-CB mismatched promote: state=$(jdel codex-b state)"
  # T-HYG-CB-BLOCKED-INVALIDATED: BLOCKED invalidates old-safe; send --force advances generation.
  run_in_pane "$HS:0.0" hygk5-disp "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$GPROMPTS FORGE_WORKER_HYGIENE_MODE=observe $PBRIDGE dispatch --slug hygk5 --stage adhoc --worker codex-a )"
  hwrite observe-known codex-a "generation=$(hgen codex-a)" "callback_id=k5" "pending_timestamp=k5" \
    "usage_record_hash=k5hash" "headroom=99" "confidence=high" >/dev/null
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygk5-blk "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygk5 --stage adhoc --status BLOCKED --worker codex-a --message stuck --quiet )"
  case "$(hdec codex-a)" in
    RESET_UNPROVEN*) ok "T-HYG-CB-BLOCKED-INVALIDATED BLOCKED invalidates prior safe observation" ;;
    *) bad "T-HYG-CB-BLOCKED-INVALIDATED still safe: $(hdec codex-a)" ;;
  esac
  kgen_before="$(hgen codex-a)"
  run_in_pane "$HS:0.0" hygk5-force "( cd $HC && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE send --force codex-a HYGK5_CONTINUE )"
  kgen_after="$(hgen codex-a)"
  [ "$(rc_of hygk5-force)" = 0 ] && [ "$kgen_after" != "$kgen_before" ] && [ "$(jdel codex-a kind)" = send-force ] \
    && ok "T-HYG-CB-BLOCKED-INVALIDATED send --force continuation advances generation" \
    || bad "T-HYG-CB-BLOCKED-INVALIDATED force: rc=$(rc_of hygk5-force) gen $kgen_before→$kgen_after"
  tmux send-keys -t "$HS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$HS:0.3" hygk5-close "( cd $HC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug hygk5 --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  tmux kill-session -t "$HS" 2>/dev/null
else
  echo "  (skip HYG §C/§K: tmux unavailable)"
fi

echo "── HYG §R6: confirmed reset primitive (stubbed tmux spy) ──"
RROOT="$WORK/hygR"; mkdir -p "$RROOT/.dev/proposals" "$RROOT/.dev/forge-tmp/hygiene-locks"
RCACHE="$WORK/hygR-cache"; mkdir -p "$RCACHE"
RSPY="$WORK/hygR-tmux.spy"; : > "$RSPY"
_resolve_project_root(){ printf '%s' "$RROOT"; }
_resolve_session(){ printf 'hygS'; }
session_incarnation_of(){ printf '%s' "${SIO_VAL:-42}"; }
_cancel_copy_mode(){ :; }
_emit_event(){ printf '%s: pipeline=%s %s\n' "$1" "$2" "$3" >> "$RROOT/events.log"; }
tmux(){
  echo "tmux $*" >> "$RSPY"
  case "${TMUX_SPY_FAIL:-}" in
    text)  case "$*" in *send-keys*" -l "*) return 1 ;; esac ;;
    enter) case "$*" in *send-keys*Enter*)  return 1 ;; esac ;;
  esac
  return 0
}
clear_count(){ grep -c -- '-l /clear' "$RSPY" 2>/dev/null | tr -d ' '; }
export WINDOW=0 FORGE_CACHE_DIR="$RCACHE" FORGE_SEND_COMMIT_WAIT_S=0.01
cat > "$WORK/hyg-idle-prompts.yml" <<'YML'
claude-opus:
  idle_prompt_anchor: '❯'
  active_work_marker: 'ESC to interrupt'
  approval_prompt: 'Do you want'
claude-sonnet:
  idle_prompt_anchor: '❯'
  active_work_marker: 'ESC to interrupt'
  approval_prompt: 'Do you want'
codex-a:
  idle_prompt_anchor: '›'
  active_work_marker: 'Working…'
  approval_prompt: 'Approve'
codex-b:
  idle_prompt_anchor: '›'
  active_work_marker: 'Working…'
  approval_prompt: 'Approve'
YML
export FORGE_IDLE_PROMPTS_FILE="$WORK/hyg-idle-prompts.yml"
printf '● thinking hard\nESC to interrupt\n' > "$WORK/hyg-busy.txt"
printf 'Do you want to proceed?\n' > "$WORK/hyg-prompting.txt"
printf 'no anchors here at all\n' > "$WORK/hyg-unknown.txt"
# Happy path: idle + proven pair → RESET_OK, coverage recorded, stall cache cleared, one /clear.
# Seed a delivered generation first so reset coverage binds to latest_generation (P0-1 contract).
_hygiene_write "$RROOT" delivery claude-opus "id=seed" "generation=1" "kind=dispatch" >/dev/null
_hygiene_write "$RROOT" delivered claude-opus >/dev/null
touch "$RCACHE/hygS-pane1.snapshot" "$RCACHE/hygS-pane1.last-stall-check"
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_PROOF_FIXTURE="$HFIX/claude-opus-clear-after.txt" \
    _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
if [ "$rc" = 0 ] && echo "$o" | grep -q '^RESET_OK worker=claude-opus' \
   && [ "$(clear_count)" = 1 ] \
   && [ ! -f "$RCACHE/hygS-pane1.snapshot" ] \
   && grep -q 'RESET: pipeline=rslug worker=claude-opus' "$RROOT/events.log" \
   && grep -q 'proof_hash:' "$RROOT/.dev/forge-hygiene.hygS.42.yml"; then
  ok "T-HYG-RESET happy path → RESET_OK + coverage + stallcache cleared + RESET event"
else
  bad "T-HYG-RESET happy path rc=$rc: $o (clears=$(clear_count))"
fi
[ "$(hdec2(){ _hygiene_decide "$RROOT" claude-opus '' ''; }; hdec2)" = "KEEP_RESET_PROVEN reset-covers-latest" ] \
  && ok "T-HYG-RESET coverage reads back KEEP_RESET_PROVEN" || bad "T-HYG-RESET coverage decision wrong"
# Index mismatch (P2-5).
o=$(FORGE_HEALTH_FIXTURE="$HFIX/codex-a-clear-before.txt" _reset_worker_locked hygS 1 codex-a threshold rslug 2>&1); rc=$?
[ "$rc" = 2 ] && echo "$o" | grep -q 'worker-index-mismatch' \
  && ok "T-HYG-RESET-INDEX-MISMATCH wrong pane refused rc2" || bad "T-HYG-RESET-INDEX-MISMATCH rc=$rc $o"
# Preconditions: busy / prompting / unknown each refuse BEFORE /clear.
cc0="$(clear_count)"
for hf in hyg-busy.txt hyg-prompting.txt hyg-unknown.txt; do
  o=$(FORGE_HEALTH_FIXTURE="$WORK/$hf" _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
  [ "$rc" = 1 ] && echo "$o" | grep -q 'not-idle' || bad "T-HYG-RESET-REFUSE-PRECOND $hf rc=$rc $o"
done
[ "$(clear_count)" = "$cc0" ] && ok "T-HYG-RESET-REFUSE-PRECOND busy/prompting/unknown refuse with NO /clear" \
  || bad "T-HYG-RESET-REFUSE-PRECOND a /clear leaked"
# Open pending refuses; ignoring the exact owned pending proceeds.
mkdir -p "$RROOT/.dev/proposals/rp"
printf 'pipeline: rp\nentries:\n  - timestamp: "2026-07-23T01:00:00Z"\n    stage: coding\n    to: claude-opus\n    response: null\n' > "$RROOT/.dev/proposals/rp/forge-log.yml"
cc0="$(clear_count)"
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'open-pending' && [ "$(clear_count)" = "$cc0" ] \
  && ok "T-HYG-RESET open pending refused before /clear" || bad "T-HYG-RESET open pending: rc=$rc $o"
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_PROOF_FIXTURE="$HFIX/claude-opus-clear-after.txt" \
    _reset_worker_locked hygS 1 claude-opus supersede rslug "2026-07-23T01:00:00Z" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "T-HYG-RESET ignore_pt skips ONLY the owned pending (supersede path)" \
  || bad "T-HYG-RESET ignore_pt rc=$rc $o"
# Unreadable log → fail-closed pending scan.
printf 'entries:\n  - {{{bad\n' > "$RROOT/.dev/proposals/rp/forge-log.yml"
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'pending-scan-failed' \
  && ok "T-HYG-RESET unreadable log → pending-scan-failed (fail-closed)" || bad "T-HYG-RESET scan-fail rc=$rc $o"
rm -rf "$RROOT/.dev/proposals/rp"
# Incarnation changed refuses.
o=$(SIO_VAL=99 FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'incarnation-changed' \
  && ok "T-HYG-RESET incarnation change refused" || bad "T-HYG-RESET incarnation rc=$rc $o"
# Foreign / rebirth / malformed journal refuse BEFORE any keystroke (P0-3).
cc0="$(clear_count)"
for jf_body in "session: other\nincarnation: 42" "session: hygS\nincarnation: 43" "{{{malformed"; do
  printf "version: 1\n$jf_body\n" > "$RROOT/.dev/forge-hygiene.hygS.42.yml"
  o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
  [ "$rc" = 1 ] && echo "$o" | grep -q 'journal-identity-foreign' || bad "T-HYG-RESET-FOREIGN-JOURNAL ($jf_body) rc=$rc $o"
done
[ "$(clear_count)" = "$cc0" ] && ok "T-HYG-RESET-FOREIGN-JOURNAL foreign/rebirth/malformed refuse with NO /clear" \
  || bad "T-HYG-RESET-FOREIGN-JOURNAL a /clear leaked"
rm -f "$RROOT/.dev/forge-hygiene.hygS.42.yml"
# Send failures never reach the proof poll (P2-6).
o=$(TMUX_SPY_FAIL=text FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'send-clear-failed' \
  && ok "T-HYG-RESET-SEND-FAIL swallowed /clear text refused" || bad "T-HYG-RESET-SEND-FAIL text rc=$rc $o"
o=$(TMUX_SPY_FAIL=enter FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'send-enter-failed' \
  && ok "T-HYG-RESET-SEND-FAIL swallowed Enter refused" || bad "T-HYG-RESET-SEND-FAIL enter rc=$rc $o"
# UNPROVEN (ignored clear): stall snapshots retained; PROVEN path already removed them.
touch "$RCACHE/hygS-pane1.snapshot"
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_PROOF_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'UNPROVEN' && [ -f "$RCACHE/hygS-pane1.snapshot" ] \
  && ok "T-HYG-RESET-STALLCACHE UNPROVEN keeps snapshots (no false cleanup)" \
  || bad "T-HYG-RESET-STALLCACHE rc=$rc $o"
rm -f "$RCACHE/hygS-pane1.snapshot"
# Coverage-write failure → RESET_UNPROVEN, retry converges (crash-retry semantics).
RJ3="$WORK/hygR-cw"; mkdir -p "$RJ3/.dev/forge-tmp/hygiene-locks"
_resolve_project_root(){ printf '%s' "$RJ3"; }
chmod u-w "$RJ3/.dev"
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_PROOF_FIXTURE="$HFIX/claude-opus-clear-after.txt" \
    _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
chmod u+w "$RJ3/.dev"
[ "$rc" = 1 ] && echo "$o" | grep -q 'coverage-write-failed' \
  && ok "T-HYG-RESET-CRASH-RETRY unpersisted coverage → UNPROVEN (no false proof)" \
  || bad "T-HYG-RESET-CRASH-RETRY rc=$rc $o"
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_PROOF_FIXTURE="$HFIX/claude-opus-clear-after.txt" \
    _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 0 ] && ok "T-HYG-RESET-CRASH-RETRY safe repeat succeeds" || bad "T-HYG-RESET-CRASH-RETRY retry rc=$rc $o"
_resolve_project_root(){ printf '%s' "$RROOT"; }
# Family capability gate: codex unproven → rc3 RESET_UNAVAILABLE unless reason=operator.
o=$(FORGE_HEALTH_FIXTURE="$HFIX/codex-a-clear-before.txt" _reset_worker_locked hygS 3 codex-a threshold rslug 2>&1); rc=$?
[ "$rc" = 3 ] && echo "$o" | grep -q 'RESET_UNAVAILABLE family=codex' \
  && ok "T-HYG-RESET codex unproven → RESET_UNAVAILABLE rc3" || bad "T-HYG-RESET codex gate rc=$rc $o"
o=$(FORGE_HEALTH_FIXTURE="$HFIX/codex-a-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/codex-a-clear-before.txt" \
    FORGE_RESET_PROOF_FIXTURE="$HFIX/codex-a-clear-after.txt" \
    _reset_worker_locked hygS 3 codex-a operator rslug 2>&1); rc=$?
[ "$rc" = 0 ] && ok "T-HYG-RESET operator reason bypasses the capability gate" \
  || bad "T-HYG-RESET operator bypass rc=$rc $o"
unset -f tmux
unset TMUX_SPY_FAIL SIO_VAL 2>/dev/null

echo "── HYG §Dispatch: enforcement at dispatch/send boundaries (real tmux, enforce) ──"
if command -v tmux >/dev/null 2>&1; then
  DS="fbhygd-$$"
  DCA="$(mkR hygd-a)"
  dclean(){ rm -rf "$DCA/.dev"; mkdir -p "$DCA/.dev/proposals" "$DCA/.dev/forge-tmp/callbacks"; }
mk_session "$DS" 220 50 "$DCA"
  DINC="$(tmux display-message -p -t "$DS:0.0" '#{session_created}')"
  sleep 1
  ENF="FORGE_WATCH_TRIGGER=0 FORGE_SEND_DUPLICATE_WINDOW_S=0 FORGE_WORKER_HYGIENE_MODE=enforce FORGE_RESET_CAPABILITY_FILE=$HFIX/reset-capability.yml FORGE_IDLE_PROMPTS_FILE=$WORK/hyg-idle-prompts.yml FORGE_WORKER_RESET_PROOF_TIMEOUT_S=1 FORGE_SEND_COMMIT_WAIT_S=0.05 FORGE_PROMPTS_DIR=$GPROMPTS"
  OBS="FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe FORGE_PROMPTS_DIR=$GPROMPTS"
  CLB="$HFIX/claude-opus-clear-before.txt"; CLA="$HFIX/claude-opus-clear-after.txt"
  CXB="$HFIX/codex-a-clear-before.txt"
  dwr(){ local r="$1"; shift; ID_target_session="$DS" ID_target_incarnation="$DINC" _hygiene_write "$r" "$@"; }
  dgen(){ ID_target_session="$DS" ID_target_incarnation="$DINC" _hygiene_current_gen "$1" "$2"; }
  devlog(){ cat "$1/.dev/forge-tmp/orchestrator-events.log" 2>/dev/null; }
  # T1: threshold/unproven reset PRECEDES prompt/log/send — a failed reset mutates nothing.
  run_in_pane "$DS:0.1" hygd1 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB FORGE_RESET_BASELINE_FIXTURE=$CLB FORGE_RESET_PROOF_FIXTURE=$CLB $PBRIDGE dispatch --slug d1 --stage adhoc --worker claude-opus )"
  if [ "$(rc_of hygd1)" != 0 ] && [ ! -f "$DCA/.dev/forge-tmp/claude-opus-adhoc-d1.txt" ] \
     && [ ! -f "$DCA/.dev/proposals/d1/forge-log.yml" ] \
     && devlog "$DCA" | grep -q 'reason=reset-failed'; then
    ok "T-HYG-DISPATCH reset-fail refuses dispatch: no prompt, no pending, nothing sent"
  else
    bad "T-HYG-DISPATCH reset-fail: rc=$(rc_of hygd1) $(out_of hygd1 | tail -1)"
  fi
  # T2: unproven → confirmed reset → dispatch proceeds.
  run_in_pane "$DS:0.1" hygd2 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB FORGE_RESET_BASELINE_FIXTURE=$CLB FORGE_RESET_PROOF_FIXTURE=$CLA $PBRIDGE dispatch --slug d2 --stage adhoc --worker claude-opus )"
  rn="$(devlog "$DCA" | grep -c '^RESET: ')"
  if [ "$(rc_of hygd2)" = 0 ] && [ "$rn" = 1 ] \
     && devlog "$DCA" | grep -q 'action=RESET_CONFIRMED' \
     && [ -f "$DCA/.dev/forge-tmp/claude-opus-adhoc-d2.txt" ]; then
    ok "T-HYG-DISPATCH unproven → one confirmed reset → DISPATCHED"
  else
    bad "T-HYG-DISPATCH confirmed reset: rc=$(rc_of hygd2) resets=$rn $(out_of hygd2 | tail -1)"
  fi
  tmux send-keys -t "$DS:0.0" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.0" hygd2-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug d2 --stage adhoc --status DONE --worker claude-opus --message d --quiet )"
  [ "$(rc_of hygd2-close)" = 0 ] || bad "T-HYG-DISPATCH d2 close failed"
  # T3: KEEP_RESET_PROVEN reuse → no new /clear, no new RESET event.
  dwr "$DCA" reset claude-opus "id=r-reuse" "generation=$(dgen "$DCA" claude-opus)" "reason=terminal" "proof_kind=post-baseline-anchor" "proof_hash=cafe" >/dev/null
  run_in_pane "$DS:0.1" hygd3 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $PBRIDGE dispatch --slug d3 --stage adhoc --worker claude-opus )"
  rn2="$(devlog "$DCA" | grep -c '^RESET: ')"
  if [ "$(rc_of hygd3)" = 0 ] && [ "$rn2" = "$rn" ] \
     && devlog "$DCA" | grep -q 'action=KEEP_RESET_PROVEN'; then
    ok "T-HYG-DISPATCH reset-proven reuse emits no redundant /clear"
  else
    bad "T-HYG-DISPATCH reuse: rc=$(rc_of hygd3) resets=$rn2 (was $rn)"
  fi
  tmux send-keys -t "$DS:0.0" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.0" hygd3-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug d3 --stage adhoc --status DONE --worker claude-opus --message d --quiet )"
  # T4: KEEP_OBSERVED reuse.
  dwr "$DCA" observe-known claude-opus "generation=$(dgen "$DCA" claude-opus)" "callback_id=x" "pending_timestamp=x" "usage_record_hash=h" "headroom=90" "confidence=high" >/dev/null
  run_in_pane "$DS:0.1" hygd4 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $PBRIDGE dispatch --slug d4 --stage adhoc --worker claude-opus )"
  rn3="$(devlog "$DCA" | grep -c '^RESET: ')"
  [ "$(rc_of hygd4)" = 0 ] && [ "$rn3" = "$rn" ] && devlog "$DCA" | grep -q 'action=KEEP_OBSERVED' \
    && ok "T-HYG-DISPATCH known-safe observation reuses without reset" \
    || bad "T-HYG-DISPATCH KEEP_OBSERVED: rc=$(rc_of hygd4) resets=$rn3"
  tmux send-keys -t "$DS:0.0" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.0" hygd4-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug d4 --stage adhoc --status DONE --worker claude-opus --message d --quiet )"
  # T5: explicit --clear coalesces with the automatic decision into ONE reset.
  dwr "$DCA" observe-known claude-opus "generation=$(dgen "$DCA" claude-opus)" "callback_id=x" "pending_timestamp=x" "usage_record_hash=h" "headroom=90" "confidence=high" >/dev/null
  run_in_pane "$DS:0.1" hygd5 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB FORGE_RESET_BASELINE_FIXTURE=$CLB FORGE_RESET_PROOF_FIXTURE=$CLA $PBRIDGE dispatch --slug d5 --stage adhoc --worker claude-opus --clear )"
  rn4="$(devlog "$DCA" | grep -c '^RESET: ')"
  [ "$(rc_of hygd5)" = 0 ] && [ "$rn4" = $((rn + 1)) ] && devlog "$DCA" | grep -q 'reason=explicit-clear' \
    && ok "T-HYG-DISPATCH --clear coalesces into ONE confirmed reset" \
    || bad "T-HYG-DISPATCH coalesce: rc=$(rc_of hygd5) resets=$rn4 (want $((rn + 1)))"
  tmux send-keys -t "$DS:0.0" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.0" hygd5-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug d5 --stage adhoc --status DONE --worker claude-opus --message d --quiet )"
  # T14: HYGIENE_DECISION audit fields, no raw footer text (P23).
  if devlog "$DCA" | grep '^HYGIENE_DECISION: ' | head -1 | grep -q 'action=' \
     && devlog "$DCA" | grep '^HYGIENE_DECISION: ' | head -1 | grep -q 'reason=' \
     && devlog "$DCA" | grep '^HYGIENE_DECISION: ' | head -1 | grep -q 'threshold=' \
     && devlog "$DCA" | grep '^HYGIENE_DECISION: ' | head -1 | grep -q 'generation=' \
     && ! devlog "$DCA" | grep '^HYGIENE_DECISION: ' | grep -q 'ctx:' \
     && ! devlog "$DCA" | grep '^HYGIENE_DECISION: ' | grep -q 'Context '; then
    ok "T-HYG-DISPATCH HYGIENE_DECISION carries action/reason/threshold/generation, no raw footer"
  else
    bad "T-HYG-DISPATCH decision-event-fields: $(devlog "$DCA" | grep '^HYGIENE_DECISION: ' | head -1)"
  fi
  dclean
  # T6: --dry-run mutates nothing (no journal, no prompt, no events).
  # NB: --dry-run prints the rendered prompt with NO trailing newline, so the DONE_ sentinel
  # lands on the same line — match it unanchored instead of via rc_of.
  run_in_pane "$DS:0.1" hygd6 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $PBRIDGE dispatch --slug d6 --stage adhoc --worker claude-opus --dry-run )" || true
  out_of hygd6 | grep -q 'DONE_0' && [ ! -f "$DCA/.dev/forge-hygiene.$DS.$DINC.yml" ] \
    && [ ! -f "$DCA/.dev/forge-tmp/claude-opus-adhoc-d6.txt" ] && [ ! -f "$DCA/.dev/proposals/d6/forge-log.yml" ] \
    && ok "T-HYG-DISPATCH --dry-run mutates nothing" \
    || bad "T-HYG-DISPATCH dry-run mutated: out=[$(out_of hygd6 | tail -3 | tr '\n' '|')]"
  # T7: tier violation refuses before any hygiene mutation.
  run_in_pane "$DS:0.1" hygd7 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $BRIDGE dispatch --slug d7 --stage implementation --worker codex-b )"
  [ "$(rc_of hygd7)" != 0 ] && [ ! -f "$DCA/.dev/forge-hygiene.$DS.$DINC.yml" ] \
    && ! devlog "$DCA" | grep -q HYGIENE_DECISION \
    && ok "T-HYG-DISPATCH tier violation refuses with no hygiene mutation" \
    || bad "T-HYG-DISPATCH tier: rc=$(rc_of hygd7)"
  dclean
  # T10: RESET_UNAVAILABLE three-way (codex unproven).
  run_in_pane "$DS:0.1" hygd10a "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CXB $PBRIDGE dispatch --slug d10 --stage adhoc --worker codex-a )"
  if [ "$(rc_of hygd10a)" != 0 ] && out_of hygd10a | grep -q RESET_UNAVAILABLE \
     && [ ! -f "$DCA/.dev/forge-tmp/codex-a-adhoc-d10.txt" ] && [ ! -f "$DCA/.dev/proposals/d10/forge-log.yml" ] \
     && devlog "$DCA" | grep -q 'RESET_UNAVAILABLE.*reason=auto-reset-disabled'; then
    ok "T-HYG-DISPATCH RESET_UNAVAILABLE (degraded off) refuses, nothing mutated"
  else
    bad "T-HYG-DISPATCH unavailable-block: rc=$(rc_of hygd10a) $(out_of hygd10a | tail -1)"
  fi
  run_in_pane "$DS:0.1" hygd10b "( cd $DCA && $ENF FORGE_WORKER_HYGIENE_DEGRADED_CODEX=1 FORGE_HEALTH_FIXTURE=$CXB $PBRIDGE dispatch --slug d10 --stage adhoc --worker codex-a )"
  if [ "$(rc_of hygd10b)" = 0 ] && devlog "$DCA" | grep -q 'reason=degraded-proceed' \
     && grep -q 'hygiene_disabled_codex' "$DCA/.dev/forge-hygiene.$DS.$DINC.yml"; then
    ok "T-HYG-DISPATCH degraded opt-in proceeds + records hygiene-disabled"
  else
    bad "T-HYG-DISPATCH degraded: rc=$(rc_of hygd10b)"
  fi
  tmux send-keys -t "$DS:0.2" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.3" hygd10-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug d10 --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  run_in_pane "$DS:0.1" hygd10c "( cd $DCA && $OBS $PBRIDGE dispatch --slug d10o --stage adhoc --worker codex-a )"
  [ "$(rc_of hygd10c)" = 0 ] && devlog "$DCA" | grep -q 'action=OBSERVE_ONLY' \
    && ok "T-HYG-DISPATCH observe mode → OBSERVE_ONLY audit, no block" \
    || bad "T-HYG-DISPATCH observe: rc=$(rc_of hygd10c)"
  tmux send-keys -t "$DS:0.2" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.3" hygd10o-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug d10o --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  dclean
  # T11: T-INFLIGHT-INVARIANT — attempting delivery + open pending rejected BEFORE decide.
  run_in_pane "$DS:0.1" hygd11-seed "( cd $DCA && $OBS FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=send-enter $PBRIDGE dispatch --slug d11 --stage adhoc --worker codex-a )"
  [ "$(rc_of hygd11-seed)" = 99 ] || bad "T-INFLIGHT-INVARIANT seed rc=$(rc_of hygd11-seed)"
  run_in_pane "$DS:0.1" hygd11 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CXB $PBRIDGE dispatch --slug d11b --stage adhoc --worker codex-a )"
  if [ "$(rc_of hygd11)" != 0 ] && out_of hygd11 | grep -q 'open pending' \
     && devlog "$DCA" | grep -q 'reason=worker-has-open-pending' \
     && ! devlog "$DCA" | grep 'HYGIENE_DECISION.*pipeline=d11b' >/dev/null; then
    ok "T-INFLIGHT-INVARIANT attempting+pending rejected by the guard BEFORE the decision"
  else
    bad "T-INFLIGHT-INVARIANT rc=$(rc_of hygd11) $(out_of hygd11 | tail -1)"
  fi
  # T12: busy/unknown health refused under the lock before deciding; --supersede exempt later.
  run_in_pane "$DS:0.1" hygd12 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$WORK/hyg-busy.txt $PBRIDGE dispatch --slug d12 --stage adhoc --worker claude-opus )"
  [ "$(rc_of hygd12)" != 0 ] && out_of hygd12 | grep -q 'not idle' \
    && devlog "$DCA" | grep -q 'reason=worker-not-idle' \
    && ok "T-HYG-DISPATCH-RELOCK-PENDING busy health refused before decision" \
    || bad "T-HYG-DISPATCH-RELOCK busy: rc=$(rc_of hygd12)"
  dclean
  # T8/T9: terminal states block dispatch AND send --force (incl. second slug).
  dwr "$DCA" terminal "" "state=awaiting-verify-decision" >/dev/null
  run_in_pane "$DS:0.1" hygd8a "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $PBRIDGE dispatch --slug d8 --stage adhoc --worker claude-opus )"
  [ "$(rc_of hygd8a)" != 0 ] && out_of hygd8a | grep -q "terminal state 'awaiting-verify-decision'" \
    && ok "T-HYG-DISPATCH-AWAITING-BLOCK dispatch blocked in awaiting-verify-decision" \
    || bad "T-HYG-DISPATCH-AWAITING-BLOCK dispatch: rc=$(rc_of hygd8a)"
  run_in_pane "$DS:0.1" hygd8b "( cd $DCA && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=enforce $BRIDGE send --force claude-opus D8_FORCE )"
  [ "$(rc_of hygd8b)" != 0 ] && out_of hygd8b | grep -q 'terminal state blocks all worker sends' \
    && ok "T-HYG-DISPATCH-AWAITING-BLOCK send --force blocked too" \
    || bad "T-HYG-DISPATCH-AWAITING-BLOCK force: rc=$(rc_of hygd8b) $(out_of hygd8b | tail -1)"
  dwr "$DCA" terminal "" "state=verified-incomplete" >/dev/null
  run_in_pane "$DS:0.1" hygd9 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $PBRIDGE dispatch --slug d9-second --stage adhoc --worker claude-opus )"
  [ "$(rc_of hygd9)" != 0 ] && out_of hygd9 | grep -q "terminal state 'verified-incomplete'" \
    && ok "T-HYG-DISPATCH second slug blocked while verified-incomplete" \
    || bad "T-HYG-DISPATCH second-slug: rc=$(rc_of hygd9)"
  dclean
  # Supersede: deferred audit + reset-before-close + three-way policy.
  run_in_pane "$DS:0.1" hygsup-seed "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB FORGE_RESET_BASELINE_FIXTURE=$CLB FORGE_RESET_PROOF_FIXTURE=$CLA $PBRIDGE dispatch --slug dsup --stage adhoc --worker claude-opus )"
  [ "$(rc_of hygsup-seed)" = 0 ] || bad "T-HYG-SUPERSEDE seed rc=$(rc_of hygsup-seed)"
  run_in_pane "$DS:0.1" hygsup "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB FORGE_RESET_BASELINE_FIXTURE=$CLB FORGE_RESET_PROOF_FIXTURE=$CLA $PBRIDGE dispatch --slug dsup --stage adhoc --worker claude-opus --supersede )"
  if [ "$(rc_of hygsup)" = 0 ] \
     && devlog "$DCA" | grep -q 'action=SUPERSEDE_RESET_DEFERRED' \
     && devlog "$DCA" | grep -q 'action=RESET_CONFIRMED reason=supersede-abandon' \
     && devlog "$DCA" | grep -q '^RESET: .*reason=supersede' \
     && grep -q 'FORGE_SUPERSEDED' "$DCA/.dev/proposals/dsup/forge-log.yml"; then
    ok "T-HYG-SUPERSEDE resets (ignoring only the owned pending) before the close, audited"
  else
    bad "T-HYG-SUPERSEDE rc=$(rc_of hygsup) $(out_of hygsup | tail -1)"
  fi
  tmux send-keys -t "$DS:0.0" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.0" hygsup-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug dsup --stage adhoc --status DONE --worker claude-opus --message d --quiet )"
  # PRESERVE: supersede with reset unavailable leaves pending/prompt byte-for-byte unchanged.
  run_in_pane "$DS:0.1" hygsp-seed "( cd $DCA && $OBS $PBRIDGE dispatch --slug dsp --stage adhoc --worker codex-a )"
  [ "$(rc_of hygsp-seed)" = 0 ] || bad "T-HYG-SUPERSEDE-PRESERVE seed rc=$(rc_of hygsp-seed)"
  sp_prompt="$DCA/.dev/forge-tmp/codex-a-adhoc-dsp.txt"
  sp_hash_before="$(shasum -a 256 "$sp_prompt" | awk '{print $1}')"
  run_in_pane "$DS:0.1" hygsp "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CXB $PBRIDGE dispatch --slug dsp --stage adhoc --worker codex-a --supersede )"
  sp_hash_after="$(shasum -a 256 "$sp_prompt" | awk '{print $1}')"
  if [ "$(rc_of hygsp)" != 0 ] && [ "$sp_hash_before" = "$sp_hash_after" ] \
     && grep -q 'response: null' "$DCA/.dev/proposals/dsp/forge-log.yml" \
     && devlog "$DCA" | grep -q 'reason=auto-reset-disabled-supersede'; then
    ok "T-HYG-SUPERSEDE-PRESERVE unavailable reset → pending + prompt byte-for-byte unchanged"
  else
    bad "T-HYG-SUPERSEDE-PRESERVE rc=$(rc_of hygsp)"
  fi
  # THREEWAY degraded-on: proceed qualified without reset.
  rnf="$(devlog "$DCA" | grep -c '^RESET: ')"
  run_in_pane "$DS:0.1" hygsp2 "( cd $DCA && $ENF FORGE_WORKER_HYGIENE_DEGRADED_CODEX=1 FORGE_HEALTH_FIXTURE=$CXB $PBRIDGE dispatch --slug dsp --stage adhoc --worker codex-a --supersede )"
  rnf2="$(devlog "$DCA" | grep -c '^RESET: ')"
  if [ "$(rc_of hygsp2)" = 0 ] && [ "$rnf2" = "$rnf" ] \
     && devlog "$DCA" | grep -q 'reason=degraded-supersede' \
     && grep -q 'FORGE_SUPERSEDED' "$DCA/.dev/proposals/dsp/forge-log.yml"; then
    ok "T-HYG-SUPERSEDE-THREEWAY degraded-on proceeds qualified without reset"
  else
    bad "T-HYG-SUPERSEDE-THREEWAY rc=$(rc_of hygsp2) resets=$rnf→$rnf2"
  fi
  tmux send-keys -t "$DS:0.2" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.3" hygsp-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug dsp --stage adhoc --status DONE --worker codex-a --message d --quiet )"
  dclean
  # T13: hygiene-status activation preflight — each blocker independently, then eligible.
  printf 'pipeline: pa\nentries:\n  - timestamp: "2026-07-23T02:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$DCA/.dev/proposals/pa-log-tmp" 
  mkdir -p "$DCA/.dev/proposals/pa"; mv "$DCA/.dev/proposals/pa-log-tmp" "$DCA/.dev/proposals/pa/forge-log.yml"
  run_in_pane "$DS:0.1" hygact-a "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE hygiene-status )"
  out_of hygact-a | grep -q 'ACTIVATION: REFUSE' && out_of hygact-a | grep -q 'open-pending:pa' \
    && ok "T-HYG-ACTIVATION-REFUSE open pending blocks enforce" \
    || bad "T-HYG-ACTIVATION-REFUSE pending: $(out_of hygact-a | grep ACTIVATION)"
  rm -rf "$DCA/.dev/proposals/pa"
  mkdir -p "$DCA/.dev/forge-tmp/callbacks"
  printf 'slug: vslug\nstage: verify\nstatus: DONE\nworker: codex-a\nmessage: done\n' > "$DCA/.dev/forge-tmp/callbacks/vslug-verify.callback"
  run_in_pane "$DS:0.1" hygact-b "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE hygiene-status )"
  out_of hygact-b | grep -q 'ACTIVATION: REFUSE' && out_of hygact-b | grep -q 'verify-callback-awaiting:vslug' \
    && ok "T-HYG-ACTIVATION-REFUSE awaiting verify/DONE callback blocks enforce" \
    || bad "T-HYG-ACTIVATION-REFUSE verify-cb: $(out_of hygact-b | grep -A2 ACTIVATION)"
  rm -f "$DCA/.dev/forge-tmp/callbacks/vslug-verify.callback"
  mkdir -p "$DCA/.dev/proposals/pk"
  printf 'pipeline: pk\nentries:\n  - timestamp: "2026-07-23T03:00:00Z"\n    stage: coding\n    to: codex-a\n    parked_at: 2026-07-23T03:01:00Z\n    parked_reason: "hold"\n    uncommitted: false\n    response: null\n' > "$DCA/.dev/proposals/pk/forge-log.yml"
  run_in_pane "$DS:0.1" hygact-c "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE hygiene-status )"
  out_of hygact-c | grep -q 'ACTIVATION: REFUSE' && out_of hygact-c | grep -q 'residue:parked=1' \
    && ok "T-HYG-ACTIVATION-REFUSE parked residue blocks enforce" \
    || bad "T-HYG-ACTIVATION-REFUSE residue: $(out_of hygact-c | grep -A3 ACTIVATION)"
  rm -rf "$DCA/.dev/proposals/pk"
  run_in_pane "$DS:0.1" hygact-d "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE hygiene-status )"
  out_of hygact-d | grep -q 'ACTIVATION: eligible' \
    && ok "T-HYG-ACTIVATION eligible when pending/callback/residue all clear" \
    || bad "T-HYG-ACTIVATION eligible: $(out_of hygact-d | grep ACTIVATION)"
  # T-HYG-LOCK-LEAK-ON-ERROR: after each refused/crashed path above, a fresh lock acquires
  # immediately in a new process (RETURN-trap cleanup released fds on every return).
  for lw in claude-opus codex-a; do
    ( . "$HFNS"
      _resolve_project_root(){ printf '%s' "$DCA"; }
      export ID_target_session="$DS" ID_target_incarnation="$DINC" FORGE_WORKER_LOCK_WAIT_S=1
      _worker_lock "$lw" && _worker_unlock "$lw" ) \
      && ok "T-HYG-LOCK-LEAK-ON-ERROR $lw lock free after error paths" \
      || bad "T-HYG-LOCK-LEAK-ON-ERROR $lw lock leaked"
  done
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip HYG §Dispatch: tmux unavailable)"
fi

echo "── HYG §V: verify-decision + terminal vocabulary (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  VS="fbhygv-$$"
  VC="$(mkR hygv)"
mk_session "$VS" 220 50 "$VC"
  VINC="$(tmux display-message -p -t "$VS:0.0" '#{session_created}')"
  sleep 1
  vclean(){ rm -rf "$VC/.dev"; mkdir -p "$VC/.dev/proposals" "$VC/.dev/forge-tmp/callbacks"; }
  vterm(){ ID_target_session="$VS" ID_target_incarnation="$VINC" _terminal_state "$VC"; }
  vwrite(){ ID_target_session="$VS" ID_target_incarnation="$VINC" _hygiene_write "$VC" "$@"; }
  VCTX="$VC/.dev/forge-context.$VS.yml"
  VEV="$VC/.dev/forge-tmp/orchestrator-events.log"
  VENF="FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=enforce"
  VOBS="FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe"
  # V2 — OBSERVE: verify/DONE keeps legacy completion + loud HYGIENE_BYPASSED.
  run_in_pane "$VS:0.1" hygv2-log "( cd $VC && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug v2 --stage verify --from claude --to codex-a --prompt p )"
  run_in_pane "$VS:0.3" hygv2-cb "( cd $VC && $VOBS $BRIDGE callback --slug v2 --stage verify --status DONE --worker codex-a --message ok --quiet )"
  if [ "$(rc_of hygv2-cb)" = 0 ] && grep -q 'next_stage: complete' "$VCTX" \
     && grep -q '^COMPLETE: pipeline=v2' "$VEV" && grep -q '^HYGIENE_BYPASSED: pipeline=v2' "$VEV"; then
    ok "T-HYG-V observe verify/DONE → legacy complete + COMPLETE + HYGIENE_BYPASSED"
  else
    bad "T-HYG-V observe legacy: rc=$(rc_of hygv2-cb) ctx=$(grep next_stage "$VCTX" 2>/dev/null)"
  fi
  # V1+V4 — ENFORCE: verify/DONE → awaiting-verify-decision, NO bare COMPLETE; then exact CLEAR.
  vclean
  run_in_pane "$VS:0.1" hygv1-log "( cd $VC && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug v1 --stage verify --from claude --to codex-a --prompt p )"
  tmux send-keys -t "$VS:0.2" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$VS:0.3" hygv1-cb "( cd $VC && $VENF $BRIDGE callback --slug v1 --stage verify --status DONE --worker codex-a --message ok --quiet )"
  if [ "$(rc_of hygv1-cb)" = 0 ] && grep -q 'next_stage: awaiting-verify-decision' "$VCTX" \
     && ! grep -q '^COMPLETE: ' "$VEV"; then
    ok "T-HYG-V enforce verify/DONE → awaiting-verify-decision, no bare COMPLETE"
  else
    bad "T-HYG-V vd-await: rc=$(rc_of hygv1-cb) ctx=$(grep next_stage "$VCTX" 2>/dev/null)"
  fi
  VCB="$VC/.dev/forge-tmp/callbacks/v1-verify.$VS.$VINC.callback"
  vcbid="$(grep '^callback_id:' "$VCB" | awk '{print $2}')"
  vpt="$(grep '^selected_pending_timestamp:' "$VCB" | sed 's/^selected_pending_timestamp:[[:space:]]*//; s/^\"//; s/\"$//')"
  [ -n "$vcbid" ] && [ -n "$vpt" ] || bad "T-HYG-V callback id/ts extraction failed ($VCB)"
  mkdir -p "$VC/.dev/qa/v1"
  printf 'verdict: CLEAR\nsummary: all good\n' > "$VC/.dev/qa/v1/verification-report.yaml"
  # Wrong id / wrong ts refused first.
  run_in_pane "$VS:0.1" hygv4-bad "( cd $VC && $VENF $BRIDGE verify-decision --slug v1 --callback-id WRONG --pending-timestamp $vpt )"
  [ "$(rc_of hygv4-bad)" != 0 ] && out_of hygv4-bad | grep -q 'mismatch' \
    && ok "T-HYG-V verify-decision refuses a mismatched callback id" \
    || bad "T-HYG-V vd mismatch: rc=$(rc_of hygv4-bad)"
  run_in_pane "$VS:0.1" hygv4 "( cd $VC && $VENF $BRIDGE verify-decision --slug v1 --callback-id $vcbid --pending-timestamp \"$vpt\" )"
  if [ "$(rc_of hygv4)" = 0 ] && out_of hygv4 | grep -q '^FINALIZE_READY slug=v1' \
     && [ "$(vterm)" = terminal-cleanup ]; then
    ok "T-HYG-V exact CLEAR + zero residue → terminal-cleanup + FINALIZE_READY"
  else
    bad "T-HYG-V vd-clear: rc=$(rc_of hygv4) state=$(vterm) $(out_of hygv4 | tail -1)"
  fi
  # V3 — wait output carries CALLBACK_ID + PENDING_TIMESTAMP.
  vclean
  run_in_pane "$VS:0.1" hygv3-log "( cd $VC && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug v3 --stage adhoc --from claude --to codex-a --prompt p )"
  tmux send-keys -t "$VS:0.2" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$VS:0.3" hygv3-cb "( cd $VC && $VOBS $BRIDGE callback --slug v3 --stage adhoc --status DONE --worker codex-a --message ok --quiet )"
  run_in_pane "$VS:0.1" hygv3-wait "( cd $VC && FORGE_WATCH_TRIGGER=0 $BRIDGE wait --slug v3 --stage adhoc --worker codex-a --timeout 10 )"
  out_of hygv3-wait | grep -q '^CALLBACK_ID: ..*' && out_of hygv3-wait | grep -q '^PENDING_TIMESTAMP: ..*' \
    && ok "T-HYG-V wait prints CALLBACK_ID + PENDING_TIMESTAMP" \
    || bad "T-HYG-V vd-wait-output: $(out_of hygv3-wait | grep -E 'CALLBACK_ID|PENDING_TIMESTAMP')"
  # V6 — refusals: observe-mode hard error; ISSUES_REMAIN; missing report; already-terminal.
  vclean
  run_in_pane "$VS:0.1" hygv6-log "( cd $VC && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug v6 --stage verify --from claude --to codex-a --prompt p )"
  tmux send-keys -t "$VS:0.2" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$VS:0.3" hygv6-cb "( cd $VC && $VENF $BRIDGE callback --slug v6 --stage verify --status DONE --worker codex-a --message ok --quiet )"
  VCB6="$VC/.dev/forge-tmp/callbacks/v6-verify.$VS.$VINC.callback"
  vcbid6="$(grep '^callback_id:' "$VCB6" | awk '{print $2}')"
  vpt6="$(grep '^selected_pending_timestamp:' "$VCB6" | sed 's/^selected_pending_timestamp:[[:space:]]*//; s/^\"//; s/\"$//')"
  run_in_pane "$VS:0.1" hygv6-obs "( cd $VC && $VOBS $BRIDGE verify-decision --slug v6 --callback-id $vcbid6 --pending-timestamp \"$vpt6\" )"
  [ "$(rc_of hygv6-obs)" != 0 ] && out_of hygv6-obs | grep -q 'enforce-mode command' \
    && ok "T-HYG-V verify-decision hard-refuses in observe" \
    || bad "T-HYG-V observe refusal: rc=$(rc_of hygv6-obs)"
  run_in_pane "$VS:0.1" hygv6-noreport "( cd $VC && $VENF $BRIDGE verify-decision --slug v6 --callback-id $vcbid6 --pending-timestamp \"$vpt6\" )"
  [ "$(rc_of hygv6-noreport)" != 0 ] && out_of hygv6-noreport | grep -q 'verification-report.yaml missing' \
    && ok "T-HYG-V missing report refused" || bad "T-HYG-V missing report: rc=$(rc_of hygv6-noreport)"
  mkdir -p "$VC/.dev/qa/v6"
  printf 'verdict: ISSUES_REMAIN\n' > "$VC/.dev/qa/v6/verification-report.yaml"
  run_in_pane "$VS:0.1" hygv6-issues "( cd $VC && $VENF $BRIDGE verify-decision --slug v6 --callback-id $vcbid6 --pending-timestamp \"$vpt6\" )"
  [ "$(rc_of hygv6-issues)" != 0 ] && out_of hygv6-issues | grep -q "verdict='ISSUES_REMAIN'" \
    && [ "$(vterm)" != terminal-cleanup ] \
    && ok "T-HYG-V ISSUES_REMAIN verdict → no cleanup transition" \
    || bad "T-HYG-V issues-remain: rc=$(rc_of hygv6-issues) state=$(vterm)"
  printf 'verdict: garbage\n' > "$VC/.dev/qa/v6/verification-report.yaml"
  run_in_pane "$VS:0.1" hygv6-mal "( cd $VC && $VENF $BRIDGE verify-decision --slug v6 --callback-id $vcbid6 --pending-timestamp \"$vpt6\" )"
  [ "$(rc_of hygv6-mal)" != 0 ] && out_of hygv6-mal | grep -q "verdict='MALFORMED'" \
    && ok "T-HYG-V malformed verdict refused" || bad "T-HYG-V malformed verdict: rc=$(rc_of hygv6-mal)"
  vwrite terminal "" "state=complete" >/dev/null
  run_in_pane "$VS:0.1" hygv6-term "( cd $VC && $VENF $BRIDGE verify-decision --slug v6 --callback-id $vcbid6 --pending-timestamp \"$vpt6\" )"
  [ "$(rc_of hygv6-term)" != 0 ] && out_of hygv6-term | grep -q 'already terminal' \
    && ok "T-HYG-V re-deciding a published slug refused" || bad "T-HYG-V already-terminal: rc=$(rc_of hygv6-term)"
  # V5 — CLEAR + parked residue → verified-incomplete; park-resolve hands off to FINALIZE_READY.
  vclean
  run_in_pane "$VS:0.1" hygv5-plog "( cd $VC && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug vp --stage coding --from claude --to codex-b --prompt p )"
  tmux send-keys -t "$VS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$VS:0.4" hygv5-pblk "( cd $VC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug vp --stage coding --status BLOCKED --worker codex-b --message hold --quiet )"
  run_in_pane "$VS:0.1" hygv5-park "( cd $VC && FORGE_WATCH_TRIGGER=0 $BRIDGE park --slug vp --stage coding --reason hold )" || true
  grep -q 'parked_at:' "$VC/.dev/proposals/vp/forge-log.yml" || bad "T-HYG-V park setup failed"
  run_in_pane "$VS:0.1" hygv5-log "( cd $VC && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug v5 --stage verify --from claude --to codex-a --prompt p )"
  tmux send-keys -t "$VS:0.2" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$VS:0.3" hygv5-cb "( cd $VC && $VENF $BRIDGE callback --slug v5 --stage verify --status DONE --worker codex-a --message ok --quiet )"
  VCB5="$VC/.dev/forge-tmp/callbacks/v5-verify.$VS.$VINC.callback"
  vcbid5="$(grep '^callback_id:' "$VCB5" | awk '{print $2}')"
  vpt5="$(grep '^selected_pending_timestamp:' "$VCB5" | sed 's/^selected_pending_timestamp:[[:space:]]*//; s/^\"//; s/\"$//')"
  mkdir -p "$VC/.dev/qa/v5"
  printf 'verdict: CLEAR\n' > "$VC/.dev/qa/v5/verification-report.yaml"
  mkdir -p "$VC/.dev/attention/archive"
  python3 - "$VC" "$vpt5" <<'PY'
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]); aid='ask-20260101T000000Z-verify-backstop'
record={'schema':'cc-attention/1','event':'ask','variant':'ask','ask_id':aid,'root':str(root),
 'session':None,'emitted_at':'2026-01-01T00:01:00Z','mode':'stage','slug':'v5','stage':'verify',
 'stage_binding':{'binding':'unique','pending_timestamp':sys.argv[2]}}
(root/'.dev/attention'/(aid+'.json')).write_text(json.dumps(record))
PY
  run_in_pane "$VS:0.1" hygv5-vd "( cd $VC && $VENF $BRIDGE verify-decision --slug v5 --callback-id $vcbid5 --pending-timestamp \"$vpt5\" )"
  python3 - "$VC/.dev/attention/archive/ask-20260101T000000Z-verify-backstop.json" <<'PY' \
    && ok "T-D1-VERIFY-BACKSTOP" || bad "T-D1-VERIFY-BACKSTOP"
import json,sys
record=json.load(open(sys.argv[1])); evidence=record['closed']['stage_evidence']
assert evidence['trigger']=='verify_decision' and evidence['pending_timestamp']
PY
  if [ "$(rc_of hygv5-vd)" = 0 ] && out_of hygv5-vd | grep -q '^VERIFIED_INCOMPLETE slug=v5' \
     && [ "$(vterm)" = verified-incomplete ] \
     && grep -q '^COMPLETE: pipeline=v5 .*qualifier=incomplete' "$VEV"; then
    ok "T-HYG-V CLEAR + parked residue → verified-incomplete + one qualified-incomplete"
  else
    bad "T-HYG-V vd-incomplete: rc=$(rc_of hygv5-vd) state=$(vterm)"
  fi
  vppt=$(python3 - "$VC/.dev/proposals/vp/forge-log.yml" <<'PY'
import sys,yaml
rows=(yaml.safe_load(open(sys.argv[1])) or {}).get('entries') or []
print(next(r['timestamp'] for r in rows if r.get('stage')=='coding'))
PY
)
  python3 - "$VC" "$vppt" <<'PY'
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]); aid='ask-20260101T000000Z-park-resolve'
record={'schema':'cc-attention/1','event':'ask','variant':'ask','ask_id':aid,'root':str(root),
 'session':None,'emitted_at':'2026-01-01T00:01:00Z','mode':'stage','slug':'vp','stage':'coding',
 'stage_binding':{'binding':'unique','pending_timestamp':sys.argv[2]}}
(root/'.dev/attention'/(aid+'.json')).write_text(json.dumps(record))
PY
  run_in_pane "$VS:0.1" hygv5-res "( cd $VC && $VENF $BRIDGE park --resolve --slug vp --stage coding --note done )"
  python3 - "$VC/.dev/attention/archive/ask-20260101T000000Z-park-resolve.json" <<'PY' \
    && ok "T-D1-PARK-RESOLVE" || bad "T-D1-PARK-RESOLVE"
import json,sys
record=json.load(open(sys.argv[1])); evidence=record['closed']['stage_evidence']
assert evidence['trigger']=='park_resolve' and evidence['pending_timestamp']
PY
  if [ "$(rc_of hygv5-res)" = 0 ] && out_of hygv5-res | grep -q '^PARK_RESOLVED FINALIZE_READY slug=vp' \
     && ! out_of hygv5-res | grep -q '^PARK RESOLVED ' \
     && [ "$(vterm)" = terminal-cleanup ]; then
    ok "T-HYG-V last park-resolve hands off: PARK_RESOLVED FINALIZE_READY (single line)"
  else
    bad "T-HYG-V park-resolve-handoff: rc=$(rc_of hygv5-res) state=$(vterm) $(out_of hygv5-res | tail -1)"
  fi
  tmux kill-session -t "$VS" 2>/dev/null
else
  echo "  (skip HYG §V: tmux unavailable)"
fi

echo "── HYG §F/§O: finalize + durable outbox + abandon (real tmux, enforce) ──"
if command -v tmux >/dev/null 2>&1; then
  FSs="fbhygf-$$"; FS="$FSs"
  FC="$(mkR hygf)"
mk_session "$FS" 220 50 "$FC"
  FINC="$(tmux display-message -p -t "$FS:0.0" '#{session_created}')"
  sleep 1
  cat > "$WORK/cap-all.yml" <<'YML'
version: 1
families:
  claude:
    proven: true
    new_conversation_anchor: '(?m)^.*Welcome to Claude Code.*$|^\s*/help for help'
    session_id_capture: ''
  codex:
    proven: true
    new_conversation_anchor: '(?m)^\s*OpenAI Codex.*$|^\s*To get started'
    session_id_capture: ''
YML
  printf '❯\n›\n' > "$WORK/hyg-idle-all.txt"
  cat > "$WORK/hyg-proof-all.txt" <<'EOF2'
│ ✻ Welcome to Claude Code!
  OpenAI Codex (v0.9)
  To get started, describe a task
│ >
▌ Send a message
EOF2
  FEV="$FC/.dev/forge-tmp/orchestrator-events.log"
  FJ="$FC/.dev/forge-hygiene.$FS.$FINC.yml"
  FCTX="$FC/.dev/forge-context.$FS.yml"
  FENF="FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=enforce FORGE_RESET_CAPABILITY_FILE=$WORK/cap-all.yml FORGE_IDLE_PROMPTS_FILE=$WORK/hyg-idle-prompts.yml FORGE_WORKER_RESET_PROOF_TIMEOUT_S=1 FORGE_SEND_COMMIT_WAIT_S=0.05 FORGE_HEALTH_FIXTURE=$WORK/hyg-idle-all.txt FORGE_RESET_BASELINE_FIXTURE=$HFIX/deep-conversation-before.txt FORGE_RESET_PROOF_FIXTURE=$WORK/hyg-proof-all.txt"
  fclean(){ rm -rf "$FC/.dev"; mkdir -p "$FC/.dev/proposals" "$FC/.dev/forge-tmp/callbacks"; }
  fstate(){ ID_target_session="$FS" ID_target_incarnation="$FINC" _terminal_state "$FC"; }
  fwr(){ ID_target_session="$FS" ID_target_incarnation="$FINC" _hygiene_write "$FC" "$@"; }
  fdec(){ ID_target_session="$FS" ID_target_incarnation="$FINC" _hygiene_decide "$FC" "$1" '' ''; }
  fresets(){ grep -c '^RESET: ' "$FEV" 2>/dev/null | tr -d ' '; }
  fcompletes(){ grep -c "^COMPLETE: pipeline=$1 " "$FEV" 2>/dev/null | tr -d ' '; }
  fsetup(){  # <slug> — drive verify/DONE + CLEAR decision to terminal-cleanup
    run_in_pane "$FS:0.1" "hf$1log" "( cd $FC && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug $1 --stage verify --from claude --to codex-a --prompt p )"
    tmux send-keys -t "$FS:0.2" C-c 2>/dev/null; sleep 0.3
    run_in_pane "$FS:0.3" "hf$1cb" "( cd $FC && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=enforce $BRIDGE callback --slug $1 --stage verify --status DONE --worker codex-a --message ok --quiet )"
    local cb="$FC/.dev/forge-tmp/callbacks/$1-verify.$FS.$FINC.callback" cbid pt
    cbid="$(grep '^callback_id:' "$cb" 2>/dev/null | awk '{print $2}')"
    pt="$(grep '^selected_pending_timestamp:' "$cb" 2>/dev/null | sed 's/^selected_pending_timestamp:[[:space:]]*//; s/^\"//; s/\"$//')"
    mkdir -p "$FC/.dev/qa/$1"; printf 'verdict: CLEAR\nsummary: ok\n' > "$FC/.dev/qa/$1/verification-report.yaml"
    run_in_pane "$FS:0.1" "hf$1vd" "( cd $FC && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=enforce $BRIDGE verify-decision --slug $1 --callback-id $cbid --pending-timestamp \"$pt\" )"
    out_of "hf$1vd" | grep -q FINALIZE_READY
  }
  # A. crash/outbox sequence on slug f4. Seed a delivered generation per worker so reset
  # coverage can bind latest_generation (a never-dispatched pane is unprovable by design).
  fsetup f4 || bad "T-HYG-F f4 setup did not reach FINALIZE_READY"
  fg=1
  for fw in claude-opus codex-a codex-b claude-sonnet; do
    fwr delivery "$fw" "id=seed$fg" "generation=$fg" "kind=dispatch" >/dev/null
    fwr delivered "$fw" >/dev/null
    fg=$((fg+1))
  done
  run_in_pane "$FS:0.1" hff4dry "( cd $FC && $FENF $BRIDGE finalize --slug f4 --dry-run )"
  [ "$(rc_of hff4dry)" = 0 ] && out_of hff4dry | grep -q '^FINALIZE_DRYRUN ' \
    && [ "$(fresets)" = 0 ] && [ "$(fstate)" = terminal-cleanup ] \
    && ok "T-HYG-F dry-run reports plan, clears nothing" \
    || bad "T-HYG-F dry-run: rc=$(rc_of hff4dry) resets=$(fresets) state=$(fstate)"
  run_in_pane "$FS:0.1" hff4c1 "( cd $FC && $FENF FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=fin-resets $BRIDGE finalize --slug f4 )"
  [ "$(rc_of hff4c1)" = 99 ] && [ "$(fresets)" = 4 ] \
    && ok "T-HYG-F crash at fin-resets: four confirmed resets, no publication" \
    || bad "T-HYG-F fin-resets crash: rc=$(rc_of hff4c1) resets=$(fresets)"
  chmod u-w "$FC/.dev"
  run_in_pane "$FS:0.1" hff4ow "( cd $FC && $FENF $BRIDGE finalize --slug f4 )"
  chmod u+w "$FC/.dev"
  [ "$(rc_of hff4ow)" != 0 ] && out_of hff4ow | grep -q 'FINALIZE_OUTBOX_WRITE_FAILED' \
    && [ "$(fcompletes f4)" = 0 ] && [ "$(fresets)" = 4 ] \
    && ok "T-HYG-OUTBOX-WRITE-FAIL aborts before COMPLETE; reset-proven reuse (no 5th /clear)" \
    || bad "T-HYG-OUTBOX-WRITE-FAIL rc=$(rc_of hff4ow) completes=$(fcompletes f4) resets=$(fresets) $(out_of hff4ow | tail -1)"
  run_in_pane "$FS:0.1" hff4c2 "( cd $FC && $FENF FORGE_HYGIENE_TEST=1 FORGE_HYGIENE_CRASH_AT=fin-event $BRIDGE finalize --slug f4 )"
  [ "$(rc_of hff4c2)" = 99 ] && [ "$(fcompletes f4)" = 1 ] && [ "$(fstate)" = outbox-pending ] \
    && ok "T-HYG-EVENT-TORN crash after append: one COMPLETE, outbox event-pending" \
    || bad "T-HYG-EVENT-TORN rc=$(rc_of hff4c2) completes=$(fcompletes f4) state=$(fstate)"
  FTLOCK="$FC/.dev/forge-tmp/hygiene-locks/$FS.$FINC.terminal.lock"
  python3 - "$FTLOCK" <<'PY' &
import fcntl,sys,time
f=open(sys.argv[1],'w'); fcntl.flock(f,fcntl.LOCK_EX); time.sleep(6)
PY
  FHOLD=$!
  sleep 0.5
  run_in_pane "$FS:0.1" hff4busy "( cd $FC && $FENF FORGE_TERMINAL_LOCK_WAIT_S=1 $BRIDGE finalize --slug f4 )"
  [ "$(rc_of hff4busy)" != 0 ] && out_of hff4busy | grep -q 'FINALIZE_BUSY terminal-lock' \
    && ok "T-HYG-FINALIZE-CONCURRENT second finalizer blocks on the terminal mutex" \
    || bad "T-HYG-FINALIZE-CONCURRENT rc=$(rc_of hff4busy)"
  kill "$FHOLD" 2>/dev/null; wait "$FHOLD" 2>/dev/null
  run_in_pane "$FS:0.1" hff4pub "( cd $FC && $FENF $BRIDGE finalize --slug f4 )"
  fcid="$(out_of hff4pub | sed -n 's/.*completion_id=\([0-9a-f]*\).*/\1/p' | head -1)"
  if [ "$(rc_of hff4pub)" = 0 ] && out_of hff4pub | grep -q '^FINALIZE_PUBLISHED state=complete ' \
     && [ "$(fcompletes f4)" = 1 ] && [ "$(fstate)" = complete ] \
     && grep -q 'next_stage: complete$' "$FCTX" && grep -q "completion_id: $fcid" "$FCTX"; then
    ok "T-HYG-F retry converges: ONE COMPLETE, ONE context completion_id, state complete"
  else
    bad "T-HYG-F publish: rc=$(rc_of hff4pub) completes=$(fcompletes f4) state=$(fstate)"
  fi
  python3 - "$FJ" <<'PY' && ok "T-HYG-OUTBOX-SCHEMA finalization snapshot carries per-worker reset ids" || bad "T-HYG-OUTBOX-SCHEMA missing fields"
import sys,yaml
d=yaml.safe_load(open(sys.argv[1])) or {}
f=((d.get("terminal") or {}).get("finalization") or {})
assert f.get("id") and f.get("phase")=="published", f
assert str(f.get("context_written"))=="true" and str(f.get("event_written"))=="true", f
w=f.get("workers") or {}
assert len(w)==4, w
for rec in w.values():
    assert rec.get("reset_id") and rec.get("covers_generation")==rec.get("latest_generation"), rec
PY
  run_in_pane "$FS:0.1" hff4noop "( cd $FC && $FENF $BRIDGE finalize --slug f4 )"
  out_of hff4noop | grep -q "FINALIZE_NOOP already-published completion_id=$fcid" \
    && ok "T-HYG-F re-finalize is an idempotent NOOP with the same id" \
    || bad "T-HYG-F noop: $(out_of hff4noop | tail -1)"
  run_in_pane "$FS:0.1" hff4emit "( cd $FC && $FENF $BRIDGE emit COMPLETE --slug f4 )"
  [ "$(rc_of hff4emit)" = 0 ] && out_of hff4emit | grep -q 'already published' && [ "$(fcompletes f4)" = 1 ] \
    && ok "T-HYG-F emit COMPLETE after publish: no-op re-echo, never a second COMPLETE" \
    || bad "T-HYG-F emit noop: rc=$(rc_of hff4emit) completes=$(fcompletes f4)"
  run_in_pane "$FS:0.1" hff4ab "( cd $FC && $FENF $BRIDGE hygiene-abandon --slug f4 --reason nope )"
  [ "$(rc_of hff4ab)" != 0 ] && out_of hff4ab | grep -q 'REFUSED' \
    && ok "T-HYG-F abandon refused on a published slug" \
    || bad "T-HYG-F abandon-published: rc=$(rc_of hff4ab)"
  # B. preflight-all-then-clear + malformed journal.
  fclean
  fsetup f3 || bad "T-HYG-F f3 setup failed"
  run_in_pane "$FS:0.1" hff3busy "( cd $FC && $FENF FORGE_HEALTH_FIXTURE=$WORK/hyg-busy.txt $BRIDGE finalize --slug f3 )"
  [ "$(rc_of hff3busy)" != 0 ] && out_of hff3busy | grep -q 'FINALIZE_UNCONFIRMED' \
    && [ "$(fresets)" = 0 ] && [ "$(fcompletes f3)" = 0 ] \
    && ok "T-HYG-F preflight-all-then-clear: not-idle pane leaves ALL panes uncleared" \
    || bad "T-HYG-F preflight: rc=$(rc_of hff3busy) resets=$(fresets)"
  cp "$FJ" "$FJ.bak"; printf '{{{corrupt\n' > "$FJ"
  run_in_pane "$FS:0.1" hff3mal "( cd $FC && $FENF $BRIDGE finalize --slug f3 )"
  [ "$(rc_of hff3mal)" != 0 ] && out_of hff3mal | grep -q 'REFUSED: journal identity/schema preflight failed' \
    && [ "$(fresets)" = 0 ] \
    && ok "T-HYG-FINALIZE-MALFORMED unreadable journal → refuse, clear nothing" \
    || bad "T-HYG-FINALIZE-MALFORMED rc=$(rc_of hff3mal)"
  mv "$FJ.bak" "$FJ"
  # T-HYG-CTX-CID-CONFLICT: context carrying a DIFFERENT completion_id refuses the write.
  printf 'active_pipeline: f3\nnext_stage: terminal-cleanup\ncompletion_id: deadbeefdeadbeef\n' > "$FCTX"
  run_in_pane "$FS:0.1" hff3cid "( cd $FC && $FENF $BRIDGE finalize --slug f3 )"
  [ "$(rc_of hff3cid)" != 0 ] && out_of hff3cid | grep -q 'FINALIZE_CONTEXT_WRITE_FAILED' \
    && [ "$(fcompletes f3)" = 0 ] \
    && ok "T-HYG-CTX-CID-CONFLICT conflicting stored id → no COMPLETE" \
    || bad "T-HYG-CTX-CID-CONFLICT rc=$(rc_of hff3cid) completes=$(fcompletes f3)"
  # C. degraded family → qualified completion.
  fclean
  fsetup f13 || bad "T-HYG-F f13 setup failed"
  run_in_pane "$FS:0.1" hff13 "( cd $FC && $FENF FORGE_WORKER_AUTO_RESET_CODEX=0 FORGE_WORKER_HYGIENE_DEGRADED_CODEX=1 $BRIDGE finalize --slug f13 )"
  if [ "$(rc_of hff13)" = 0 ] && out_of hff13 | grep -q '^FINALIZE_PUBLISHED state=complete-qualified ' \
     && grep -q '^COMPLETE: pipeline=f13 .*qualifier=hygiene-disabled workers_dirty=codex-a,codex-b' "$FEV" \
     && grep -q 'next_stage: complete-qualified' "$FCTX"; then
    ok "T-HYG-F degraded codex → ONE qualified COMPLETE, state complete-qualified"
  else
    bad "T-HYG-F degraded: rc=$(rc_of hff13) $(out_of hff13 | tail -1)"
  fi
  # T-EV-QUAL-PERSIST: a hygiene-disabled finalize must persist the token set into the context
  # file. Runs with FORGE_EVIDENCE_MODE unset, so it proves P25 independently of Steps 1-6/8-10.
  grep -q '^qualifier: hygiene-disabled$' "$FCTX" \
    && ok "T-EV-QUAL-PERSIST qualifier token set persisted in the final context write (F5)" \
    || bad "T-EV-QUAL-PERSIST qualifier not persisted"
  # D. hygiene-abandon lifecycle.
  fclean
  fsetup f8 || bad "T-HYG-F f8 setup failed"
  fwr delivery claude-opus "id=s" "generation=7" "kind=dispatch" >/dev/null; fwr delivered claude-opus >/dev/null
  fwr reset claude-opus "id=r7" "generation=7" "reason=threshold" "proof_kind=post-baseline-anchor" "proof_hash=beef" >/dev/null
  [ "$(fdec claude-opus | awk '{print $1}')" = KEEP_RESET_PROVEN ] || bad "T-HYG-F abandon seed not proven"
  run_in_pane "$FS:0.1" hff8obs "( cd $FC && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE hygiene-abandon --slug f8 --reason x )"
  [ "$(rc_of hff8obs)" != 0 ] && out_of hff8obs | grep -q 'enforce-mode command' \
    && ok "T-HYG-F abandon hard-refuses in observe" || bad "T-HYG-F abandon observe: rc=$(rc_of hff8obs)"
  run_in_pane "$FS:0.1" hff8wrong "( cd $FC && $FENF $BRIDGE hygiene-abandon --slug not-mine --reason x )"
  [ "$(rc_of hff8wrong)" != 0 ] && out_of hff8wrong | grep -q 'does not own the current terminal state' \
    && ok "T-HYG-F abandon refuses a slug that does not own terminal.slug" \
    || bad "T-HYG-F abandon ownership: rc=$(rc_of hff8wrong)"
  run_in_pane "$FS:0.1" hff8 "( cd $FC && $FENF $BRIDGE hygiene-abandon --slug f8 --reason operator-stuck )"
  if [ "$(rc_of hff8)" = 0 ] && out_of hff8 | grep -q '^HYGIENE_ABANDONED slug=f8 ' \
     && [ "$(fstate)" = cleanup-abandoned ] && grep -q 'next_stage: cleanup-abandoned' "$FCTX" \
     && grep -q '^HYGIENE_ABANDON: pipeline=f8 .*reason=operator-stuck' "$FEV" \
     && [ "$(fcompletes f8)" = 0 ]; then
    ok "T-HYG-F abandon → cleanup-abandoned, audited, never COMPLETE"
  else
    bad "T-HYG-F abandon: rc=$(rc_of hff8) state=$(fstate)"
  fi
  case "$(fdec claude-opus)" in
    RESET_UNPROVEN*) ok "T-HYG-F abandon invalidates even a previously proven worker (P1-2)" ;;
    *) bad "T-HYG-F abandon left claude-opus proven: $(fdec claude-opus)" ;;
  esac
  run_in_pane "$FS:0.1" hff8again "( cd $FC && $FENF $BRIDGE hygiene-abandon --slug f8 --reason x )"
  [ "$(rc_of hff8again)" != 0 ] && ok "T-HYG-F abandon refuses from cleanup-abandoned" \
    || bad "T-HYG-F abandon re-run accepted"
  # E. emit COMPLETE delegation refusals + verified-incomplete reproduction.
  fclean
  run_in_pane "$FS:0.1" hfemitfresh "( cd $FC && $FENF $BRIDGE emit COMPLETE --slug zz )"
  [ "$(rc_of hfemitfresh)" != 0 ] && out_of hfemitfresh | grep -q 'no exact verify decision' \
    && ok "T-HYG-F emit COMPLETE refused with no verify decision (enforce)" \
    || bad "T-HYG-F emit fresh: rc=$(rc_of hfemitfresh)"
  run_in_pane "$FS:0.1" hfvp2log "( cd $FC && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug vp2 --stage coding --from claude --to codex-b --prompt p )"
  tmux send-keys -t "$FS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$FS:0.4" hfvp2blk "( cd $FC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug vp2 --stage coding --status BLOCKED --worker codex-b --message hold --quiet )"
  run_in_pane "$FS:0.1" hfvp2park "( cd $FC && FORGE_WATCH_TRIGGER=0 $BRIDGE park --slug vp2 --stage coding --reason hold )" || true
  grep -q 'parked_at:' "$FC/.dev/proposals/vp2/forge-log.yml" || bad "T-HYG-F vp2 park setup failed"
  fsetup f9v && bad "T-HYG-F f9v unexpectedly FINALIZE_READY (parked residue present)" || true
  [ "$(fstate)" = verified-incomplete ] \
    && ok "T-HYG-F CLEAR + residue lands verified-incomplete (setup)" \
    || bad "T-HYG-F f9v state=$(fstate)"
  run_in_pane "$FS:0.1" hff9vemit "( cd $FC && $FENF $BRIDGE emit COMPLETE --slug f9v )"
  [ "$(rc_of hff9vemit)" = 0 ] && grep -c "^COMPLETE: pipeline=f9v .*qualifier=incomplete" "$FEV" | grep -q '^2$' \
    && ok "T-HYG-F verified-incomplete emit reproduces the qualified-incomplete signal" \
    || bad "T-HYG-F vi emit: rc=$(rc_of hff9vemit) count=$(grep -c 'pipeline=f9v' "$FEV")"
  # F. _completion_id determinism.
  cidA="$(_completion_id s1 i1 slg cb pt rh)"; cidB="$(_completion_id s1 i1 slg cb pt rh)"; cidC="$(_completion_id s1 i1 slg cb pt2 rh)"
  cidPy="$(python3 -c 'import json,hashlib;o={"session":"s1","incarnation":"i1","slug":"slg","verify_callback_id":"cb","pending_timestamp":"pt","report_sha256":"rh"};print(hashlib.sha256(json.dumps(o,ensure_ascii=False,sort_keys=False,separators=(",",":")).encode()).hexdigest())')"
  [ "$cidA" = "$cidB" ] && [ "$cidA" != "$cidC" ] && [ "$cidA" = "$cidPy" ] \
    && ok "T-HYG-F completion id deterministic + canonical-JSON pinned" \
    || bad "T-HYG-F completion id: $cidA vs $cidB vs $cidC vs $cidPy"
  # G. T-HYG-EVENT-SPOOF: unrelated/foreign records never satisfy the exact match.
  echo "STAGE: pipeline=f4 completion_id=$fcid decoy=1" >> "$FEV"
  echo "COMPLETE: pipeline=other-slug completion_id=$fcid" >> "$FEV"
  _event_has_completion "$FEV" f5-never "$fcid" && bad "T-HYG-EVENT-SPOOF matched a foreign pipeline" \
    || ok "T-HYG-EVENT-SPOOF exact-record parse rejects spoofed/unrelated lines"
  tmux kill-session -t "$FS" 2>/dev/null
else
  echo "  (skip HYG §F/§O: tmux unavailable)"
fi

echo "── HYG §M: emit whitelist round-trip ──"
MR="$(mkR hygm)"
for et in RESET HYGIENE_DECISION HYGIENE_ABANDON HYGIENE_BYPASSED RESET_UNAVAILABLE OBSERVE_ONLY; do
  ( cd "$MR" && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe "$BRIDGE" emit "$et" --slug m1 worker=codex-a ) >/dev/null 2>&1; rc=$?
  if [ "$rc" = 0 ] && grep -q "^$et: pipeline=m1 " "$MR/.dev/forge-tmp/orchestrator-events.log"; then
    ok "T-HYG-EMIT $et round-trips cmd_emit"
  else
    bad "T-HYG-EMIT $et failed rc=$rc"
  fi
done
o=$( cd "$MR" && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe "$BRIDGE" emit BOGUS --slug m1 2>&1 ); rc=$?
# Pin MEMBERSHIP plus the message SHAPE, not the tail of the list. The original assertion
# grepped 'OBSERVE_ONLY; got', which broke the moment the whitelist legitimately grew — it
# was only ever accidentally correct.
[ "$rc" != 0 ] && echo "$o" | grep -q 'OBSERVE_ONLY' \
  && echo "$o" | grep -q 'WORKER_LOW_CONTEXT' && echo "$o" | grep -q 'ORCHESTRATOR_LOW_CONTEXT' \
  && echo "$o" | grep -q "; got 'BOGUS'" \
  && ok "T-HYG-EMIT BOGUS rejected with the updated whitelist error" \
  || bad "T-HYG-EMIT BOGUS: rc=$rc $o"
for et in WORKER_LOW_CONTEXT ORCHESTRATOR_LOW_CONTEXT; do
  ( cd "$MR" && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe "$BRIDGE" emit "$et" --slug m1 worker=codex-a headroom=9 ) >/dev/null 2>&1; rc=$?
  [ "$rc" = 0 ] && grep -q "^$et: pipeline=m1 " "$MR/.dev/forge-tmp/orchestrator-events.log" \
    && ok "T-ACM-EMIT $et round-trips cmd_emit" || bad "T-ACM-EMIT $et failed rc=$rc"
done

echo "── ACM §T: threshold resolution ──"
[ "$(FORGE_CONTEXT_ALERT_HEADROOM=25 _context_alert_headroom claude-opus)" = 25 ] \
  && ok "T-ACM-THRESHOLDS shared 25 resolves" || bad "T-ACM-THRESHOLDS shared wrong"
[ "$(FORGE_CONTEXT_ALERT_HEADROOM=25 FORGE_CONTEXT_ALERT_HEADROOM_CODEX=15 _context_alert_headroom codex-b)" = 15 ] \
  && ok "T-ACM-THRESHOLDS codex family override wins" || bad "T-ACM-THRESHOLDS codex override lost"
[ "$(FORGE_CONTEXT_ALERT_HEADROOM=25 FORGE_CONTEXT_ALERT_HEADROOM_CODEX=15 _context_alert_headroom claude-sonnet)" = 25 ] \
  && ok "T-ACM-THRESHOLDS unset family inherits shared" || bad "T-ACM-THRESHOLDS inherit broken"
o=$(FORGE_CONTEXT_ALERT_HEADROOM=abc _context_alert_headroom claude-opus 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q CONFIG_ERROR \
  && ok "T-ACM-THRESHOLDS non-integer → CONFIG_ERROR rc1" || bad "T-ACM-THRESHOLDS abc accepted: rc=$rc"
o=$(FORGE_CONTEXT_ALERT_HEADROOM=25 FORGE_CONTEXT_ALERT_HEADROOM_CLAUDE=200 _context_alert_headroom claude-opus 2>&1); rc=$?
[ "$rc" = 1 ] && echo "$o" | grep -q 'FORGE_CONTEXT_ALERT_HEADROOM_CLAUDE' \
  && ok "T-ACM-THRESHOLDS family out-of-range → CONFIG_ERROR rc1" || bad "T-ACM-THRESHOLDS 200 accepted"
[ "$(FORGE_ORCHESTRATOR_ALERT_HEADROOM=30 _orchestrator_alert_headroom)" = 30 ] \
  && ok "T-ACM-THRESHOLDS orchestrator alert resolves" || bad "T-ACM-THRESHOLDS orch wrong"
[ "$(FORGE_USAGE_MAX_AGE_S=abc _usage_max_age_s)" = 900 ] \
  && ok "T-ACM-THRESHOLDS max-age falls back (display-only knobs are never fatal)" || bad "T-ACM-THRESHOLDS max-age wrong"

echo "── ACM §M: MONOTONE-CONSERVATIVE property table ──"
mono_rank() { case "$1" in RESET_THRESHOLD|RESET_UNPROVEN) echo 1 ;; *) echo 0 ;; esac; }
mono() {  # mono <dec> <hr> <conf> <min> <proof_kind> <want_dec> <want_src> <want_div>
  local out d r s v
  out="$(_hygiene_live_override "$1" seed "$2" "$3" "$4" "$5")"
  IFS=$'\t' read -r d r s v <<< "$out"
  if [ "$d" = "$6" ] && [ "$s" = "$7" ] && [ "$v" = "$8" ] \
     && [ -n "$d" ] && [ -n "$r" ] && [ -n "$s" ] && [ -n "$v" ] \
     && [ "$(mono_rank "$d")" -ge "$(mono_rank "$1")" ]; then
    ok "T-ACM-MONOTONE $1 + live($2,$3) pk=${5:-none} → $d source=$s divergent=$v"
  else
    bad "T-ACM-MONOTONE $1 + live($2,$3) pk=${5:-none} got '$out' want '$6/$7/$8'"
  fi
}
# live high-LOW
mono KEEP_OBSERVED     20 high 75 ''                    RESET_THRESHOLD live 0
mono KEEP_RESET_PROVEN 20 high 75 pristine-state        RESET_THRESHOLD live 0
mono KEEP_RESET_PROVEN 20 high 75 post-baseline-anchor  KEEP_RESET_PROVEN journal 1
mono KEEP_RESET_PROVEN 20 high 75 session-id-change     KEEP_RESET_PROVEN journal 1
mono KEEP_RESET_PROVEN 20 high 75 ''                    KEEP_RESET_PROVEN journal 1
mono KEEP_RESET_PROVEN 20 high 75 nonsense-kind         KEEP_RESET_PROVEN journal 1
mono RESET_THRESHOLD   20 high 75 ''                    RESET_THRESHOLD journal 0
mono RESET_UNPROVEN    20 high 75 ''                    RESET_UNPROVEN  journal 0
# live high-OK (above threshold) — must NEVER relax anything
mono KEEP_OBSERVED     90 high 75 ''                    KEEP_OBSERVED     journal 0
mono KEEP_RESET_PROVEN 90 high 75 pristine-state        KEEP_RESET_PROVEN journal 0
mono RESET_THRESHOLD   90 high 75 ''                    RESET_THRESHOLD   journal 0
mono RESET_UNPROVEN    90 high 75 ''                    RESET_UNPROVEN    journal 0
# live UNKNOWN / low confidence — inert in both directions
mono KEEP_OBSERVED     unknown none 75 ''               KEEP_OBSERVED   journal 0
mono KEEP_OBSERVED     20 low  75 ''                    KEEP_OBSERVED   journal 0
mono RESET_UNPROVEN    unknown none 75 ''               RESET_UNPROVEN  journal 0
# NO live capture at all (supersede path, observe mode)
mono KEEP_OBSERVED     '' none 75 ''                    KEEP_OBSERVED   journal 0
mono KEEP_RESET_PROVEN '' none 75 pristine-state        KEEP_RESET_PROVEN journal 0
# BOUNDARY: exactly at the threshold is INCLUSIVE (shipped contract, headroom <= mn resets)
mono KEEP_OBSERVED     75 high 75 ''                    RESET_THRESHOLD live 0
mono KEEP_OBSERVED     76 high 75 ''                    KEEP_OBSERVED  journal 0
# An empty journal reason must not collapse the tab-separated output.
out="$(_hygiene_live_override KEEP_OBSERVED '' 20 high 75 '')"
IFS=$'\t' read -r d r s v <<< "$out"
[ "$d" = RESET_THRESHOLD ] && [ "$s" = live ] && [ "$v" = 0 ] && [ -n "$r" ] \
  && ok "T-ACM-MONOTONE empty reason does not shift the tab fields" \
  || bad "T-ACM-MONOTONE field shift on empty reason: '$out'"

echo "── ACM §F: freshness source ──"
AF="$WORK/acmFresh"; mkdir -p "$AF/.dev"
python3 - "$AF/.dev/forge-usage.acmF.yml" <<'PY'
import sys,yaml,datetime
now=datetime.datetime.now(datetime.timezone.utc)
old=(now-datetime.timedelta(hours=22)).strftime('%Y-%m-%dT%H:%M:%SZ')
yaml.safe_dump({"updated":now.strftime('%Y-%m-%dT%H:%M:%SZ'),
                "workers":{"codex-b":{"family":"codex","headroom":40,"confidence":"high",
                                      "measured_at":old,"observed_by":"callback",
                                      "pct":60,"tokens":None,"stage":"coding","reason":None,
                                      "raw":"Context 40% left","source":"pane-footer"}}},
               open(sys.argv[1],"w"), default_flow_style=False, sort_keys=True)
PY
a=$(_usage_record_age_s "$AF/.dev/forge-usage.acmF.yml" codex-b)
[ -n "$a" ] && [ "$a" -gt 79000 ] \
  && ok "T-ACM-FRESHNESS-SOURCE age derives from per-record measured_at (${a}s), not the fresh file-level updated:" \
  || bad "T-ACM-FRESHNESS-SOURCE age wrong: '$a'"

echo "── ACM §P: parser extraction equivalence ──"
. "$ROOT/tests/forge-bridge/fixtures/observe-usage-pre-extraction.sh"
AP1="$WORK/acmPreA"; AP2="$WORK/acmPreB"; mkdir -p "$AP1/.dev" "$AP2/.dev"
acm_norm() {  # acm_norm <usage_file> <worker>  -> the record with measured_at blanked
  python3 - "$1" "$2" <<'PY'
import sys,yaml,json
d=yaml.safe_load(open(sys.argv[1])) or {}
r=dict(((d.get("workers") or {}).get(sys.argv[2]) or {}))
for k in ("measured_at","observed_by","generation","stage"): r.pop(k,None)
print(json.dumps(r,sort_keys=True))
PY
}
peq_fail=0
for pf in "$UFIX"/*.txt; do
  [ -f "$pf" ] || continue
  case "$(basename "$pf")" in claude-*|*opus*|*sonnet*) pfam=claude; pw=claude-opus ;; *) pfam=codex; pw=codex-a ;; esac
  rm -f "$AP1/.dev/u.yml" "$AP2/.dev/u.yml"
  # NEW path: extracted parser + shared upsert.
  FORGE_U_FAMILY="$pfam" FORGE_U_STAGE=x FORGE_U_AT=T FORGE_U_OBSBY=callback \
    _usage_upsert "$AP1/.dev/u.yml" "workers/$pw" record -1 "$(_usage_parse_capture "$pf" "$pfam")" >/dev/null
  # PRE-EXTRACTION path: the verbatim b1f5142 body, driven through its fixture seam.
  ( _usage_file(){ printf '.dev/u.yml'; }
    _emit_event(){ :; }
    timestamp(){ printf 'T'; }
    FORGE_USAGE_FIXTURE="$pf" _observe_usage_pre "$pw" s x 0 "$AP2" >/dev/null 2>&1 )
  if [ "$(acm_norm "$AP1/.dev/u.yml" "$pw")" != "$(acm_norm "$AP2/.dev/u.yml" "$pw")" ]; then
    peq_fail=1
    echo "    parser drift on $(basename "$pf"):"
    echo "      new: $(acm_norm "$AP1/.dev/u.yml" "$pw")"
    echo "      pre: $(acm_norm "$AP2/.dev/u.yml" "$pw")"
  fi
done
[ "$peq_fail" = 0 ] \
  && ok "T-ACM-PARSER-EQUIV extracted parser reproduces the pre-extraction record on every V2 fixture" \
  || bad "T-ACM-PARSER-EQUIV extracted parser drifted from the pre-extraction path"
# The `null` sentinel must survive the round trip: a codex reading has an EMPTY tokens field,
# which would collapse under IFS=$'\t' if the sentinel were dropped.
pl="$(_usage_parse_capture "$UFIX/codex-73.txt" codex)"
IFS=$'\t' read -r q_pct q_tok q_hr q_cf q_rs q_raw <<< "$pl"
[ "$q_pct" = 27 ] && [ "$q_tok" = null ] && [ "$q_hr" = 73 ] && [ "$q_cf" = high ] && [ "$q_rs" = null ] \
  && ok "T-ACM-PARSER-SENTINEL absent fields are 'null', so no tab field can collapse" \
  || bad "T-ACM-PARSER-SENTINEL field shift: pct=$q_pct tok=$q_tok hr=$q_hr cf=$q_cf rs=$q_rs"

echo "── ACM §S: sample mode ──"
AFIX="$WORK/acmfix"; mkdir -p "$AFIX"
printf '  [Opus 4.8] ctx: 42k (81%%)\n' > "$AFIX/claude-81.txt"
printf '  gpt-5.5 · Context 9%% left · ~/repo\n'  > "$AFIX/codex-9.txt"
printf '  gpt-5.5 · Context 73%% left · ~/repo\n' > "$AFIX/codex-73.txt"
printf 'no anchor anywhere\n' > "$AFIX/no-anchor.txt"
AS="$WORK/acmSample"; mkdir -p "$AS/.dev"
_resolve_project_root(){ printf '%s' "$AS"; }
_session_or_sentinel(){ printf 'acmS'; }
ACM_UF="$AS/$(_usage_file)"
ACM_EV="$AS/events.log"; : > "$ACM_EV"
_emit_event(){ printf '%s: pipeline=%s %s\n' "$1" "$2" "$3" >> "$ACM_EV"; }
# T-ACM-SAMPLE-1 — a high-confidence sample upserts and labels its provenance.
_observe_usage codex-a s1 st 3 "$AS" "$AFIX/codex-73.txt" sample sample >/dev/null
python3 - "$ACM_UF" <<'PY' && ok "T-ACM-SAMPLE-1 sample upserts with observed_by" || bad "T-ACM-SAMPLE-1 wrong"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['codex-a']
assert r['headroom']==73 and r['confidence']=='high' and r['observed_by']=='sample', r
PY
# T-ACM-SAMPLE-2 — a NO-ANCHOR sample over a good record leaves it BYTE-IDENTICAL.
sha_b=$(shasum -a 256 "$ACM_UF" | awk '{print $1}')
_observe_usage codex-a s1 st 3 "$AS" "$AFIX/no-anchor.txt" sample sample >/dev/null
sha_a=$(shasum -a 256 "$ACM_UF" | awk '{print $1}')
[ "$sha_b" = "$sha_a" ] && ok "T-ACM-SAMPLE-2 non-destructive: a bad parse preserves last-known-good byte-identically" \
  || bad "T-ACM-SAMPLE-2 sample clobbered a good record"
# T-ACM-SAMPLE-3 — RECORD mode with the same fixture DOES overwrite to unknown.
_observe_usage codex-a s1 st 3 "$AS" "$AFIX/no-anchor.txt" record callback >/dev/null
python3 - "$ACM_UF" <<'PY' && ok "T-ACM-SAMPLE-3 record mode still degrades honestly to unknown" || bad "T-ACM-SAMPLE-3 wrong"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['codex-a']
assert r['headroom']=='unknown' and r['confidence']=='none', r
PY
# T-ACM-SAMPLE-4 — a CROSSING emits exactly one `USAGE ... sampled=1`; a second sample at the
# same level emits none; a sample NEVER emits a per-call USAGE event (R8).
: > "$ACM_EV"
FORGE_CONTEXT_ALERT_HEADROOM=25 _observe_usage codex-a s1 st 3 "$AS" "$AFIX/codex-73.txt" sample sample >/dev/null
: > "$ACM_EV"
FORGE_CONTEXT_ALERT_HEADROOM=25 _observe_usage codex-a s1 st 3 "$AS" "$AFIX/codex-9.txt" sample sample >/dev/null
n1=$(grep -c 'USAGE: .*sampled=1' "$ACM_EV" | tr -d ' ')
FORGE_CONTEXT_ALERT_HEADROOM=25 _observe_usage codex-a s1 st 3 "$AS" "$AFIX/codex-9.txt" sample sample >/dev/null
n2=$(grep -c 'USAGE: .*sampled=1' "$ACM_EV" | tr -d ' ')
[ "$n1" = 1 ] && [ "$n2" = 1 ] && [ "$(grep -c 'USAGE: ' "$ACM_EV" | tr -d ' ')" = 1 ] \
  && ok "T-ACM-SAMPLE-4 one crossing event, silent re-sample, zero per-call USAGE events" \
  || bad "T-ACM-SAMPLE-4 counts n1=$n1 n2=$n2 total=$(grep -c 'USAGE: ' "$ACM_EV")"
# A CONFIG_ERROR in the alert knob degrades crossing detection, never the observation.
o=$(FORGE_CONTEXT_ALERT_HEADROOM=abc _observe_usage codex-a s1 st 3 "$AS" "$AFIX/codex-73.txt" sample sample 2>/dev/null)
[ "$o" = "73 high" ] \
  && ok "T-ACM-SAMPLE a bad alert knob never breaks an observation" \
  || bad "T-ACM-SAMPLE alert config error broke an observation: '$o'"
# T-ACM-CAPTURE-REUSE — with a POSITIVE CONTROL. Assertion (a) proves nothing unless
# assertion (b) shows the spy records a capture when one is actually taken.
ACM_SPY="$AS/tmux.spy"; : > "$ACM_SPY"
tmux(){ echo "tmux $*" >> "$ACM_SPY"; return 0; }
_observe_usage claude-opus s1 st 0 "$AS" "$AFIX/claude-81.txt" record callback >/dev/null
grep -q 'capture-pane' "$ACM_SPY" \
  && bad "T-ACM-CAPTURE-REUSE issued a tmux capture-pane despite a supplied capture" \
  || ok "T-ACM-CAPTURE-REUSE (a) supplied capture issues no tmux capture-pane"
: > "$ACM_SPY"
# sample mode: capture attempt still proves the live path; non-destructive rule keeps the record intact for the agreement check below.
ID_target_session=acmS WINDOW=0 _observe_usage claude-opus s1 st 0 "$AS" "" sample callback >/dev/null
grep -q 'capture-pane' "$ACM_SPY" \
  && ok "T-ACM-CAPTURE-REUSE (b) POSITIVE CONTROL: no capture supplied => the spy DOES record capture-pane" \
  || bad "T-ACM-CAPTURE-REUSE positive control failed — assertion (a) is vacuous"
unset -f tmux
python3 - "$ACM_UF" <<'PY' && ok "T-ACM-CAPTURE-REUSE capture_file and the live path agree" || bad "T-ACM-CAPTURE-REUSE differ"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['claude-opus']
assert (r['pct'],r['tokens'],r['headroom'],r['confidence'])==(81,'42k',19,'high'), r
PY
# Stdout contract: EXACTLY two fields, on both the written and the skipped path.
[ "$(_observe_usage codex-b s1 st 4 "$AS" "$AFIX/codex-9.txt" sample sample)" = "9 high" ] \
  && ok "T-ACM-STDOUT _observe_usage echoes exactly '<headroom> <confidence>'" || bad "T-ACM-STDOUT wrong"
[ "$(_observe_usage codex-b s1 st 4 "$AS" "$AFIX/no-anchor.txt" sample sample)" = "unknown none" ] \
  && ok "T-ACM-STDOUT a skipped upsert still reports the LIVE parse" || bad "T-ACM-STDOUT skip path wrong"

echo "── ACM §H: _worker_health compatibility ──"
h3="$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" _worker_health s 0 claude-opus)"
ACM_KEEP="$WORK/acm-keep.txt"; rm -f "$ACM_KEEP"
h4="$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" _worker_health s 0 claude-opus "$ACM_KEEP")"
[ "$h3" = "$h4" ] && ok "T-ACM-HEALTH-COMPAT stdout byte-identical with and without the out-param" \
  || bad "T-ACM-HEALTH-COMPAT stdout changed: '$h3' vs '$h4'"
[ -s "$ACM_KEEP" ] && cmp -s "$ACM_KEEP" "$HFIX/claude-opus-clear-before.txt" \
  && ok "T-ACM-HEALTH-COMPAT copy-out works UNDER FORGE_HEALTH_FIXTURE (hermetic live path)" \
  || bad "T-ACM-HEALTH-COMPAT copy-out empty or wrong"
h5="$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" _worker_health s 0 claude-opus /nonexistent-dir/x.txt)"
[ "$h5" = "$h3" ] && ok "T-ACM-HEALTH-COMPAT an unwritable copy-out never changes the verdict" \
  || bad "T-ACM-HEALTH-COMPAT unwritable path leaked: $h5"

echo "── pane-state: the bridge entry IS _worker_health (headless-start-update-prompts step 7) ──"
# Same function, so this is a wiring test: for every fixture the CLI prints byte-for-byte what
# the sourced classifier returns.
_ps_bad=""
for _fx in claude-opus-clear-before.txt claude-opus-idle-low.txt claude-sonnet-clear-after.txt \
           codex-a-clear-after.txt codex-a-clear-before.txt codex-b-clear-before.txt \
           deep-conversation-before.txt startup-screens/codex-update-synthetic.txt; do
  case "$_fx" in
    claude-sonnet*) _k=claude-sonnet ;;
    codex-b*) _k=codex-b ;;
    codex-*|startup-screens/codex-*) _k=codex-a ;;
    *) _k=claude-opus ;;
  esac
  _want="$(FORGE_IDLE_PROMPTS_FILE="$ROOT/config/idle-prompts.yml" FORGE_HEALTH_FIXTURE="$HFIX/$_fx" _worker_health s 3 "$_k")"
  _got="$(FORGE_IDLE_PROMPTS_FILE="$ROOT/config/idle-prompts.yml" FORGE_HEALTH_FIXTURE="$HFIX/$_fx" "$BRIDGE" pane-state --session s --pane 3 --kind "$_k")"
  [ -n "$_want" ] && [ "$_want" = "$_got" ] || _ps_bad="$_ps_bad $_fx:$_want/$_got"
done
[ -z "$_ps_bad" ] && ok "T-PANE-STATE pane-state prints exactly _worker_health's verdict on every fixture" \
  || bad "T-PANE-STATE diverged:$_ps_bad"
# Review B3: an update (or any start-up) screen must never classify idle. The G1 control
# capture of the real Codex update screen (and G6's Claude capture, if one appears) is committed
# into fixtures/startup-screens/ beside the synthetic one; this loop then covers it.
_ss_bad=""; _ss_n=0
for _fx in "$HFIX"/startup-screens/*.txt; do
  _ss_n=$((_ss_n+1))
  case "$(basename "$_fx")" in claude*) _k=claude-opus ;; *) _k=codex-a ;; esac
  _st="$(FORGE_IDLE_PROMPTS_FILE="$ROOT/config/idle-prompts.yml" FORGE_HEALTH_FIXTURE="$_fx" "$BRIDGE" pane-state --session s --pane 3 --kind "$_k")"
  [ "$_st" != idle ] || _ss_bad="$_ss_bad $(basename "$_fx")"
done
[ "$_ss_n" -ge 1 ] && [ -z "$_ss_bad" ] && ok "T-PANE-STATE-STARTUP $_ss_n start-up screen fixture(s) never read idle (B3)" \
  || bad "T-PANE-STATE-STARTUP idle start-up screen(s):$_ss_bad (n=$_ss_n)"
"$BRIDGE" pane-state --session s --pane 3 >/dev/null 2>&1; _rc1=$?
"$BRIDGE" pane-state --session s --pane x --kind codex-a >/dev/null 2>&1; _rc2=$?
"$BRIDGE" pane-state --session s --pane 3 --kind claude >/dev/null 2>&1; _rc3=$?
[ "$_rc1" = 2 ] && [ "$_rc2" = 2 ] && [ "$_rc3" = 2 ] && ok "T-PANE-STATE usage errors exit 2" \
  || bad "T-PANE-STATE usage rc=$_rc1/$_rc2/$_rc3"

echo "── ACM §R: post-reset ledger truth ──"
# D-2: the shipped HYG §Reset block unsets its tmux stub at run.sh:2132, ~800 lines above
# this insertion point. _reset_worker_locked issues `tmux send-keys`, so without a stub this
# block drives REAL tmux against a session that does not exist.
ACM_RSPY="$WORK/acmR-tmux.spy"; : > "$ACM_RSPY"
tmux(){ echo "tmux $*" >> "$ACM_RSPY"; return 0; }
AR2="$WORK/acmReset"; mkdir -p "$AR2/.dev/forge-tmp/hygiene-locks" "$AR2/.dev/proposals"
export DEV_DIR=".dev"
_resolve_project_root(){ printf '%s' "$AR2"; }
_resolve_session(){ printf 'hygS'; }
_session_or_sentinel(){ printf 'hygS'; }
ARU="$AR2/$(_usage_file)"
FORGE_U_FAMILY=claude FORGE_U_STAGE=pre FORGE_U_AT="$(timestamp)" FORGE_U_OBSBY=callback \
  _usage_upsert "$ARU" workers/claude-opus record -1 "$(printf '91\t42k\t9\thigh\tnull\tctx: 42k (91%%)')" >/dev/null
_hygiene_write "$AR2" delivery claude-opus "id=seed" "generation=1" "kind=dispatch" >/dev/null
_hygiene_write "$AR2" delivered claude-opus >/dev/null
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_PROOF_FIXTURE="$HFIX/claude-opus-clear-after.txt" \
    _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 0 ] || bad "T-ACM-RESET-LEDGER reset itself failed: $o"
python3 - "$ARU" <<'PY' && ok "T-ACM-RESET-LEDGER post-reset record is honestly unknown (never 100)" || bad "T-ACM-RESET-LEDGER wrong"
import sys,yaml
r=yaml.safe_load(open(sys.argv[1]))['workers']['claude-opus']
assert r['headroom']=='unknown', r
assert r['headroom']!=100 and r['pct'] is None and r['tokens'] is None
assert r['confidence']=='none' and r['reason']=='post-reset-unmeasured'
assert r['observed_by']=='reset' and r.get('reset_at')
PY
# CASE 2: the LEDGER write fails (usage path is a directory) — the journal write still
# succeeds, so the reset must remain proven AND usable.
rm -f "$ARU"; mkdir -p "$ARU"
_hygiene_write "$AR2" delivery claude-opus "id=seed2" "generation=2" "kind=dispatch" >/dev/null
_hygiene_write "$AR2" delivered claude-opus >/dev/null
o=$(FORGE_HEALTH_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_BASELINE_FIXTURE="$HFIX/claude-opus-clear-before.txt" \
    FORGE_RESET_PROOF_FIXTURE="$HFIX/claude-opus-clear-after.txt" \
    _reset_worker_locked hygS 1 claude-opus threshold rslug 2>&1); rc=$?
[ "$rc" = 0 ] && echo "$o" | grep -q '^RESET_OK' \
  && ok "T-ACM-RESET-LEDGER a ledger-write failure is advisory: the reset still confirms" \
  || bad "T-ACM-RESET-LEDGER advisory contract broken: rc=$rc $o"
[ "$(_hygiene_decide "$AR2" claude-opus '' '' | awk '{print $1}')" = KEEP_RESET_PROVEN ] \
  && ok "T-ACM-RESET-LEDGER the reset is USABLE after a ledger-write failure, not merely non-fatal" \
  || bad "T-ACM-RESET-LEDGER decide=$(_hygiene_decide "$AR2" claude-opus '' '')"
rmdir "$ARU" 2>/dev/null
unset -f tmux

echo "── ACM §1: pane-1 observation ──"
AP="$WORK/acmPane1"; mkdir -p "$AP/.dev"
_resolve_project_root(){ printf '%s' "$AP"; }
_session_or_sentinel(){ printf 'acmP'; }
# Local footer fixture; P4 descriptor validation has separate host-binding tests.
_orchestrator_provider(){ printf 'claude'; }
FORGE_PANE1_FIXTURE="$AFIX/claude-81.txt" _observe_pane1 "$AP" p1slug >/dev/null
python3 - "$AP/$(_usage_file)" <<'PY' && ok "T-ACM-PANE1 record lands under top-level orchestrator:, never under workers:" || bad "T-ACM-PANE1 placement wrong"
import sys,yaml
d=yaml.safe_load(open(sys.argv[1]))
assert isinstance(d.get('orchestrator'),dict), d
assert d['orchestrator']['headroom']==19 and d['orchestrator']['observed_by']=='pane1'
for bad_key in ('claude','claude-orchestrator','pane-1','orchestrator'):
    assert bad_key not in (d.get('workers') or {}), bad_key
PY
_hygiene_worker_ok claude && bad "T-ACM-PANE1 _hygiene_worker_ok accepted the orchestrator name 'claude'" \
  || ok "T-ACM-PANE1 _hygiene_worker_ok rejects the orchestrator by NAME (claude), not by index"
o=$(_reset_worker_locked hygS 1 claude idle-proactive p1 2>&1); rc=$?
[ "$rc" = 2 ] && echo "$o" | grep -q 'non-worker\|pane-not-worker' \
  && ok "T-ACM-PANE1 _reset_worker_locked refuses the orchestrator seat rc2" || bad "T-ACM-PANE1 reset rc=$rc $o"
grep -q 'local order="claude-opus codex-a codex-b claude-sonnet"' "$BRIDGE" \
  && ok "T-ACM-PANE1 cmd_finalize's four-worker order list is unaffected" || bad "T-ACM-PANE1 order list changed"
# Static scan: order-independent and cannot silently degrade.
sed -n '/^_observe_pane1()/,/^}$/p' "$BRIDGE" | grep -Eq 'send-keys|/clear|/new|/compact' \
  && bad "T-ACM-PANE1 the pane-1 observer contains a mutation verb" \
  || ok "T-ACM-PANE1 the pane-1 observer contains no mutation verb"
# Spy: catches an indirect call the static scan would miss.
P1SPY="$AP/tmux.spy"; : > "$P1SPY"
tmux(){ echo "tmux $*" >> "$P1SPY"; return 0; }
FORGE_PANE1_FIXTURE="$AFIX/claude-81.txt" _observe_pane1 "$AP" p1slug >/dev/null
unset -f tmux
grep -q 'send-keys' "$P1SPY" && bad "T-ACM-PANE1 a keystroke reached the orchestrator seat" \
  || ok "T-ACM-PANE1 no keystroke, no reset, no compact reached the orchestrator seat"
# ORCHESTRATOR_LOW_CONTEXT fires once per crossing (ledger-state dedup, no journal marker).
P1EV="$AP/events.log"; : > "$P1EV"
_emit_event(){ printf '%s: pipeline=%s %s\n' "$1" "$2" "$3" >> "$P1EV"; }
printf '  [Opus 4.8] ctx: 190k (95%%)\n' > "$AFIX/claude-lo.txt"
FORGE_PANE1_FIXTURE="$AFIX/claude-81.txt" _observe_pane1 "$AP" p1 >/dev/null   # 19 -> already low
: > "$P1EV"
FORGE_PANE1_FIXTURE="$AFIX/claude-lo.txt" _observe_pane1 "$AP" p1 >/dev/null   # 5, still low
[ "$(grep -c '^ORCHESTRATOR_LOW_CONTEXT:' "$P1EV" | tr -d ' ')" = 0 ] \
  && ok "T-ACM-PANE1 a second low reading does not re-fire ORCHESTRATOR_LOW_CONTEXT" \
  || bad "T-ACM-PANE1 re-fired on a non-crossing"

echo "── ACM §I: plane isolation (the ledger cannot influence enforcement) ──"
AI="$WORK/acmIso"; mkdir -p "$AI/.dev"
_resolve_project_root(){ printf '%s' "$AI"; }
_session_or_sentinel(){ printf 'hygS'; }
acm_ledger() {  # acm_ledger <root> <worker> <headroom> <confidence>
  FORGE_U_FAMILY=claude FORGE_U_STAGE=x FORGE_U_AT="$(timestamp)" FORGE_U_OBSBY=callback \
    _usage_upsert "$1/$(_usage_file)" "workers/$2" record -1 \
      "$(printf 'null\tnull\t%s\t%s\tnull\tnull' "$3" "$4")" >/dev/null
}
hj_obs "$AI" claude-opus 4 4 90 high
acm_ledger "$AI" claude-opus 5 high
[ "$(_hygiene_decide "$AI" claude-opus '' '' | awk '{print $1}')" = KEEP_OBSERVED ] \
  && ok "T-ACM-ISOLATION-READ journal 90 wins over ledger 5" || bad "T-ACM-ISOLATION-READ ledger leaked into the gate"
hj_obs "$AI" claude-opus 4 4 5 high
acm_ledger "$AI" claude-opus 90 high
[ "$(_hygiene_decide "$AI" claude-opus '' '' | awk '{print $1}')" = RESET_THRESHOLD ] \
  && ok "T-ACM-ISOLATION-READ journal 5 wins over ledger 90" || bad "T-ACM-ISOLATION-READ inverted case leaked"
# T-ACM-NO-TTL (regression) — the rejected wall-clock age guard STAYS rejected.
hj_obs "$AI" claude-opus 4 4 90 high    # measured_at pinned to 2020 in hj_obs
[ "$(_hygiene_decide "$AI" claude-opus '' '' | awk '{print $1}')" = KEEP_OBSERVED ] \
  && ok "T-ACM-NO-TTL a 2020 reading that still covers the generation is still KEEP_OBSERVED" \
  || bad "T-ACM-NO-TTL an age TTL crept into the decision path"

echo "── ACM §D: the live gate, end to end (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  # r1 · BLOCK-LOCAL SESSION. HYG §Dispatch kills its own session at run.sh:2368, ~700 lines
  # above this insertion point, so `$DS` is DEAD here and every run_in_pane against it burns
  # 30s and writes TIMEOUT. Each ACM tmux block therefore builds a fresh session + root and
  # kills it again at the end; re-binding $DS/$DCA/$DINC is deliberate — the suite's EXIT trap
  # already covers "${DS:-none}", so an aborted run cannot leak the session.
  DS="fbacmd-$$"; DCA="$(mkR acmd)"
mk_session "$DS" 220 50 "$DCA"
  DINC="$(tmux display-message -p -t "$DS:0.0" '#{session_created}')"
  sleep 1
  # Journal helpers bound to THIS session/incarnation (the HYG §Dispatch idiom). The suite's
  # `session_incarnation_of` is a stub pinned to 42 (run.sh:1983), so the real journal path
  # must come from $DINC, never from that stub.
  dwr(){ local r="$1"; shift; ID_target_session="$DS" ID_target_incarnation="$DINC" _hygiene_write "$r" "$@"; }
  dgen(){ ID_target_session="$DS" ID_target_incarnation="$DINC" _hygiene_current_gen "$1" "$2"; }
  # ONE fixture that is simultaneously IDLE BY ANCHOR and LOW BY FOOTER — which is F6 made
  # executable: the idle anchor and the number sit in the same footer region. No shipped
  # fixture can drive the override (the codex reset fixtures carry no context anchor at all,
  # and claude-opus-clear-before.txt reads ctx: 32k (3%) = headroom 97).
  GLOW="$ROOT/tests/forge-bridge/fixtures/claude-opus-idle-low.txt"
  EVL="$DCA/.dev/forge-tmp/orchestrator-events.log"
  GUF="$DCA/.dev/forge-usage.$DS.yml"
  mkdir -p "$DCA/.dev/forge-tmp"
  # Seed a journal that KEEPs: a covered, high-confidence observation at headroom 90.
  # `delivery` establishes latest_generation and `delivered` clears the attempting state, so
  # _hygiene_decide can reach the observation branch at all (the HYG §Reset seeding idiom).
  dwr "$DCA" delivery claude-opus "id=acm-seed-1" "generation=1" "kind=dispatch" >/dev/null
  dwr "$DCA" delivered claude-opus >/dev/null
  dwr "$DCA" observe-known claude-opus "generation=$(dgen "$DCA" claude-opus)" \
      "callback_id=acmcb1" "pending_timestamp=acmpt1" "usage_record_hash=acmh1" \
      "headroom=90" "confidence=high" >/dev/null
  # ---- (1) P20/P21 on a KEEP dispatch: the gate parses the RETAINED capture and writes the
  # ledger ONCE with dispatch provenance. It has to be asserted here and not on the resetting
  # dispatch below, because S2.1's post-reset marker legitimately rewrites the same record to
  # observed_by=reset — so a resetting dispatch can never witness observed_by=dispatch.
  run_in_pane "$DS:0.1" acmgatek "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $PBRIDGE dispatch --slug agate1 --stage adhoc --worker claude-opus )"
  python3 - "$GUF" <<'PY' && ok "T-ACM-GATE the gate reading is recorded with observed_by: dispatch" \
    || bad "T-ACM-GATE no dispatch-provenance ledger record"
import sys,yaml
r=(yaml.safe_load(open(sys.argv[1])) or {})['workers']['claude-opus']
# headroom 97 is the LIVE gate capture (ctx: 32k (3%)); the journal said 90 and the ledger
# has no other writer on this path, so this pins "the 4th _worker_health arg was passed AND
# its capture reached _usage_parse_capture".
assert r['observed_by']=='dispatch', r
assert r['headroom']==97 and r['confidence']=='high' and r['pct']==3, r
PY
  grep -q 'HYGIENE_DECISION: .*worker=claude-opus .*action=KEEP_OBSERVED .*source=journal' "$EVL" \
    || bad "T-ACM-GATE the KEEP seed did not produce a journal-sourced KEEP_OBSERVED: $(grep 'HYGIENE_DECISION' "$EVL" | tail -1)"
  tmux send-keys -t "$DS:0.0" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.0" acmgatek-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug agate1 --stage adhoc --status DONE --worker claude-opus --message d --quiet )"
  # ---- (2) the live override: re-seed the SAME covered KEEP at the new generation, then
  # dispatch against the idle+low fixture. Reset fixtures are supplied so the resulting
  # RESET_THRESHOLD completes rather than failing the dispatch on an unconfirmable reset.
  dwr "$DCA" observe-known claude-opus "generation=$(dgen "$DCA" claude-opus)" \
      "callback_id=acmcb2" "pending_timestamp=acmpt2" "usage_record_hash=acmh2" \
      "headroom=90" "confidence=high" >/dev/null
  : > "$EVL"
  run_in_pane "$DS:0.1" acmgate "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$GLOW FORGE_RESET_BASELINE_FIXTURE=$CLB FORGE_RESET_PROOF_FIXTURE=$CLA $PBRIDGE dispatch --slug agate2 --stage adhoc --worker claude-opus )"
  grep -q 'HYGIENE_DECISION: .*worker=claude-opus action=RESET_CONFIRMED .*source=live live_headroom=10' "$EVL" \
    && ok "T-ACM-GATE the retained capture is parsed and the live override fires (P20/P21/P22/P25)" \
    || bad "T-ACM-GATE no source=live decision: $(grep 'HYGIENE_DECISION' "$EVL" | tail -1)"
  # Field ORDER is confidence= … source=, so the two cannot be grepped source-first.
  grep -q 'HYGIENE_DECISION: .*confidence=none .*source=live' "$EVL" \
    && ok "T-ACM-GATE a live-driven decision never claims journal confidence" \
    || bad "T-ACM-GATE confidence=high on a live-driven decision"
  out_of acmgate | grep -q '^HYGIENE claude-opus: ' \
    && ok "T-ACM-GATE the dispatch echo reaches stderr (P1)" || bad "T-ACM-GATE no HYGIENE echo"
  tmux send-keys -t "$DS:0.0" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.0" acmgate-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug agate2 --stage adhoc --status DONE --worker claude-opus --message d --quiet )"
  unset -f dwr dgen
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — ACM §D)"
fi

echo "── ACM §E: direct-send coverage (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  # r1 · BLOCK-LOCAL SESSION (see ACM §D): every earlier real-tmux section kills its own
  # session, so $DS is dead at this insertion point and must be rebuilt per block.
  DS="fbacme-$$"; DCA="$(mkR acme)"
mk_session "$DS" 220 50 "$DCA"
  DINC="$(tmux display-message -p -t "$DS:0.0" '#{session_created}')"
  sleep 1
  EVL="$DCA/.dev/forge-tmp/orchestrator-events.log"
  mkdir -p "$DCA/.dev/forge-tmp"
  printf '  gpt-5.5 · Context 40%% left · ~/repo\n' > "$WORK/acm-40.txt"
  run_in_pane "$DS:0.1" acmsend "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$AFIX/codex-9.txt FORGE_CONTEXT_ALERT_HEADROOM=25 $BRIDGE send --force codex-a hello )"
  [ "$(rc_of acmsend)" = 0 ] \
    && out_of acmsend | grep -q 'WARNING: codex-a headroom=9 is at or below the alert threshold (25)' \
    && grep -q 'HYGIENE_DECISION: .*action=SEND_CONTINUATION .*headroom=9 confidence=high' "$EVL" \
    && ok "T-ACM-SEND warns, records the real headroom, and DELIVERS (rc 0)" \
    || bad "T-ACM-SEND wrong: rc=$(rc_of acmsend)"
  # r1 · the floor / boundary / unknown cells must use a PLAIN send (with --force the floor is
  # bypassed outright and all three cells pass vacuously). A plain send first has to clear the
  # shipped "no pending log entry targeting <worker>" guard, so seed ONE pending log entry and
  # reuse it: a send never closes the pending, and a refused send never touches it.
  run_in_pane "$DS:0.1" acmfloor-seed "( cd $DCA && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug acmf1 --stage adhoc --from claude --to codex-a --prompt p )"
  if [ "$(rc_of acmfloor-seed)" != 0 ]; then
    python3 "$P0_HELPER" retain "$WORK/out.acmfloor-seed" "$P0_EVIDENCE/acmfloor-seed.redacted.bin"
    bad "T-ACM-SEND floor seed failed; full output retained in $P0_EVIDENCE/acmfloor-seed.redacted.bin"
    for _dependent in floor boundary force unknown family callback-stdout generation; do
      not_run "T-ACM-SEND $_dependent: floor seed did not succeed"
    done
  else
  run_in_pane "$DS:0.1" acmfloor "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-40.txt FORGE_SEND_MIN_HEADROOM=50 $BRIDGE send codex-a hello )"
  [ "$(rc_of acmfloor)" != 0 ] && out_of acmfloor | grep -q 'below FORGE_SEND_MIN_HEADROOM=50' \
    && out_of acmfloor | grep -q 'send --force' \
    && ok "T-ACM-SEND the floor refuses a plain send at 40 with an explicit --force hint" \
    || bad "T-ACM-SEND floor did not refuse"
  # BOUNDARY: the floor is STRICTLY BELOW, so headroom == floor is PERMITTED.
  printf '  gpt-5.5 · Context 50%% left · ~/repo\n' > "$WORK/acm-50.txt"
  run_in_pane "$DS:0.1" acmbound "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-50.txt FORGE_SEND_MIN_HEADROOM=50 $BRIDGE send codex-a hello )"
  [ "$(rc_of acmbound)" = 0 ] \
    && ok "T-ACM-SEND headroom == floor is PERMITTED (the floor is strictly-below, unlike the four inclusive knobs)" \
    || bad "T-ACM-SEND boundary at exactly the floor was refused"
  run_in_pane "$DS:0.1" acmforce "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$AFIX/codex-9.txt FORGE_SEND_MIN_HEADROOM=50 $BRIDGE send --force codex-a hello )"
  [ "$(rc_of acmforce)" = 0 ] \
    && ok "T-ACM-SEND --force at headroom 9 is PERMITTED under a floor of 50 (the BLOCKED path is untouchable)" \
    || bad "T-ACM-SEND --force was blocked by the floor"
  run_in_pane "$DS:0.1" acmunk "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$AFIX/no-anchor.txt FORGE_SEND_MIN_HEADROOM=50 $BRIDGE send codex-a hello )"
  [ "$(rc_of acmunk)" = 0 ] && ok "T-ACM-SEND an unknown reading never triggers the floor" || bad "T-ACM-SEND unknown refused"
  run_in_pane "$DS:0.1" acmfam "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$AFIX/codex-73.txt FORGE_CONTEXT_ALERT_HEADROOM_CODEX=80 $BRIDGE send --force codex-a hello )"
  out_of acmfam | grep -q 'WARNING: codex-a headroom=73' \
    && ok "T-ACM-SEND the family override moves the warning point" || bad "T-ACM-SEND family override ignored"
  # P13 — the cmd_callback redirect (Step 11). _observe_usage now echoes "<headroom>
  # <confidence>" on stdout; without the redirect that pair would land in cmd_callback's
  # stdout, which cmd_wait and the orchestrator parse. Assert the pair is ABSENT.
  run_in_pane "$DS:0.1" acmcbso "( cd $DCA && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug acmcb --stage adhoc --from claude --to codex-a --prompt p )"
  run_in_pane "$DS:0.3" acmcbso2 "( cd $DCA && FORGE_WATCH_TRIGGER=0 FORGE_USAGE_FIXTURE=$AFIX/codex-73.txt $BRIDGE callback --slug acmcb --stage adhoc --status DONE --worker codex-a --message m --quiet )"
  [ "$(rc_of acmcbso2)" = 0 ] \
    && ! out_of acmcbso2 | sed 's/^DONE_.*//' | grep -qE '^(unknown|[0-9]+) (high|low|none)$' \
    && ok "T-ACM-CALLBACK-STDOUT the observer's two-field stdout never reaches cmd_callback's stdout (P13)" \
    || bad "T-ACM-CALLBACK-STDOUT observer stdout leaked into the callback: [$(out_of acmcbso2 | tr '\n' '|')]"
  # F8: a send NEVER manufactures journal coverage for the new generation. The journal path
  # comes from $DINC — the suite's session_incarnation_of is a stub pinned to 42 (run.sh:1983).
  python3 - "$DCA/.dev/forge-hygiene.$DS.$DINC.yml" <<'PY' \
    && ok "T-ACM-SEND a pre-send measurement is never coverage for the new generation (F8)" \
    || bad "T-ACM-SEND a send manufactured coverage"
import sys,yaml
d=yaml.safe_load(open(sys.argv[1])) or {}
ws=(d.get("workers") or {})
assert ws, d          # a vacuous pass is a failure: the sends above must have written here
for w,r in ws.items():
    o=(r or {}).get("observation") or {}
    if o.get("state")=="known" and o.get("covers_generation")==r.get("latest_generation"):
        assert o.get("callback_id"), (w,o)   # only a callback may establish coverage
PY
  fi  # seed success: no dependent send/assertion runs after a failed seed
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — ACM §E)"
fi

echo "── ACM §W: mid-stage sampler (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  # r1 · BLOCK-LOCAL SESSION (see ACM §D).
  DS="fbacmw-$$"; DCA="$(mkR acmw)"
mk_session "$DS" 220 50 "$DCA"
  DINC="$(tmux display-message -p -t "$DS:0.0" '#{session_created}')"
  sleep 1
  EVL="$DCA/.dev/forge-tmp/orchestrator-events.log"
  mkdir -p "$DCA/.dev/forge-tmp"
  # r1 · ONE `%%` per literal percent. `%%%%` emits `%%`, and the codex anchor is
  # `Context (\d+)% left` — a double percent silently never matches, so every reading would
  # come back `unknown` and the whole block would pass vacuously.
  for h in 90 60 20 10; do printf '  gpt-5.5 · Context %s%% left · ~/repo\n' "$h" > "$WORK/acm-$h.txt"; done
  # r1 · The dedup marker is keyed on the generation, and _acm_sample_tick SKIPS the dedup
  # when _hygiene_current_gen is empty (`[ -n "$_g" ] && ...`). On a fresh root there is no
  # generation at all, so without this seeding send the notification fires on every low
  # sample and "exactly one per generation" is untestable. A REAL send, not a synthetic
  # _hygiene_write — the same reason the re-arm below uses one.
  run_in_pane "$DS:0.1" acmms-gen0 "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-90.txt $BRIDGE send --force codex-b seed )"
  [ "$(rc_of acmms-gen0)" = 0 ] || bad "T-ACM-MIDSTAGE generation seed failed: $(out_of acmms-gen0 | tail -1)"
  run_in_pane "$DS:0.1" acmsc1 "( cd $DCA && $ENF $BRIDGE stall-check --project-root $DCA codex-b )"
  sc_before="$(out_of acmsc1 | sed 's/^DONE_.*//' | tr -d '\n')"
  : > "$EVL"
  for hf in 90 60 20 10; do
    run_in_pane "$DS:0.1" "acmms-$hf" "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-$hf.txt FORGE_CONTEXT_ALERT_HEADROOM=25 FORGE_USAGE_SAMPLE_INTERVAL_S=1 FORGE_WAIT_INTERVAL_S=1 $BRIDGE wait --slug ams --stage coding --worker codex-b --timeout 3 )"
  done
  n=$(grep -c '^WORKER_LOW_CONTEXT: ' "$EVL" | tr -d ' ')
  [ "$n" = 1 ] && ok "T-ACM-MIDSTAGE exactly one WORKER_LOW_CONTEXT per generation (got $n)" \
    || bad "T-ACM-MIDSTAGE emitted $n WORKER_LOW_CONTEXT lines"
  # RE-ARM: advance the generation with a REAL send, not a synthetic _hygiene_write. An
  # implementation that keyed the marker on next_generation instead of latest_generation
  # would pass the synthetic version and fail this one.
  run_in_pane "$DS:0.1" acmrearm "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-90.txt $BRIDGE send --force codex-b bump )"
  run_in_pane "$DS:0.1" acmms2 "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-10.txt FORGE_CONTEXT_ALERT_HEADROOM=25 FORGE_USAGE_SAMPLE_INTERVAL_S=1 FORGE_WAIT_INTERVAL_S=1 $BRIDGE wait --slug ams --stage coding --worker codex-b --timeout 3 )"
  n2=$(grep -c '^WORKER_LOW_CONTEXT: ' "$EVL" | tr -d ' ')
  [ "$n2" = 2 ] && ok "T-ACM-MIDSTAGE a new generation re-arms the notification (got $n2)" \
    || bad "T-ACM-MIDSTAGE re-arm failed: $n2"
  # r1 · cmd_stall_check is deliberately untouched by Step 24, so what is pinned is its
  # POSITIONAL CONTRACT — `<STATE> pane=<worker> …` — not the state word, which legitimately
  # changes as work runs. Comparing the state token before/after a wait compares two different
  # facts (here: UNKNOWN baseline_pending vs ACTIVE elapsed=3s) and can only fail spuriously.
  run_in_pane "$DS:0.1" acmsc2 "( cd $DCA && $ENF $BRIDGE stall-check --project-root $DCA codex-b )"
  sc_after="$(out_of acmsc2 | sed 's/^DONE_.*//' | tr -d '\n')"
  printf '%s' "$sc_before" | grep -qE '^[A-Z_]+ pane=codex-b( |$)' \
    && printf '%s' "$sc_after" | grep -qE '^[A-Z_]+ pane=codex-b( |$)' \
    && ok "T-ACM-MIDSTAGE cmd_stall_check's positional contract is unchanged" \
    || bad "T-ACM-MIDSTAGE stall-check output shape changed: before=[$sc_before] after=[$sc_after]"
  # r1 · Re-arm again before the interval-0 cell, otherwise the generation is still the one
  # the re-arm test already notified on and the sampler would be silent even if it ran —
  # the negative would pass for the wrong reason.
  : > "$EVL"
  run_in_pane "$DS:0.1" acmoff-rearm "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-90.txt $BRIDGE send --force codex-b bump2 )"
  run_in_pane "$DS:0.1" acmoff "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-10.txt FORGE_CONTEXT_ALERT_HEADROOM=25 FORGE_USAGE_SAMPLE_INTERVAL_S=0 FORGE_WAIT_INTERVAL_S=1 $BRIDGE wait --slug ams --stage coding --worker codex-b --timeout 3 )"
  [ "$(grep -c 'WORKER_LOW_CONTEXT\|sampled=1' "$EVL" | tr -d ' ')" = 0 ] \
    && ok "T-ACM-MIDSTAGE interval 0 disables the sampler entirely" || bad "T-ACM-MIDSTAGE interval 0 still sampled"
  : > "$EVL"
  run_in_pane "$DS:0.1" acmflood "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$WORK/acm-90.txt FORGE_USAGE_SAMPLE_INTERVAL_S=1 FORGE_WAIT_INTERVAL_S=1 $BRIDGE wait --slug ams --stage coding --worker codex-b --timeout 5 )"
  fl=$(grep -c 'USAGE: ' "$EVL" | tr -d ' ')
  [ "$fl" -le 1 ] && ok "T-ACM-MIDSTAGE healthy sampling adds at most one USAGE line (R8)" \
    || bad "T-ACM-MIDSTAGE event-log flooding: $fl USAGE lines"
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — ACM §W)"
fi

echo "── ACM §J: reset-idle + planning snapshot (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  # r1 · BLOCK-LOCAL SESSION (see ACM §D).
  DS="fbacmj-$$"; DCA="$(mkR acmj)"
mk_session "$DS" 220 50 "$DCA"
  DINC="$(tmux display-message -p -t "$DS:0.0" '#{session_created}')"
  sleep 1
  EVL="$DCA/.dev/forge-tmp/orchestrator-events.log"
  mkdir -p "$DCA/.dev/forge-tmp"
  # r1 · the journal path comes from $DINC. The suite's `session_incarnation_of` is a stub
  # pinned to 42 (run.sh:1983), so "$DS.$(session_incarnation_of "$DS").yml" names a file that
  # does not exist and every assertion reading it is vacuous or errors.
  jf="$DCA/.dev/forge-hygiene.$DS.$DINC.yml"
  run_in_pane "$DS:0.1" acmri1 "( cd $DCA && $ENF FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE reset-idle --worker codex-a )"
  out_of acmri1 | grep -q 'observe mode' && grep -q '^OBSERVE_ONLY: .*command=reset-idle' "$EVL" \
    && ok "T-ACM-RESETIDLE observe mode is a no-op with an OBSERVE_ONLY audit" || bad "T-ACM-RESETIDLE observe wrong"
  run_in_pane "$DS:0.1" acmri2 "( cd $DCA && $ENF $BRIDGE reset-idle --worker claude )"
  [ "$(rc_of acmri2)" != 0 ] && out_of acmri2 | grep -q 'structurally un-resettable' \
    && ok "T-ACM-RESETIDLE refuses pane 1" || bad "T-ACM-RESETIDLE pane 1 not refused"
  run_in_pane "$DS:0.1" acmri3 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$WORK/hyg-busy.txt $BRIDGE reset-idle --worker claude-opus )"
  [ "$(rc_of acmri3)" != 0 ] && out_of acmri3 | grep -q 'not-idle' \
    && ok "T-ACM-RESETIDLE refuses non-idle health" || bad "T-ACM-RESETIDLE non-idle accepted"
  # r1 · the journal must EXIST before a hash can prove --dry-run did not change it; on a
  # fresh root nothing has written one yet, so seed a generation with a real send.
  run_in_pane "$DS:0.1" acmri-seed "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$AFIX/codex-73.txt $BRIDGE send --force claude-opus seed )"
  [ -s "$jf" ] || bad "T-ACM-RESETIDLE journal seed failed (no $jf)"
  ju_before="$(shasum -a 256 "$jf" | awk '{print $1}')"
  run_in_pane "$DS:0.1" acmri4 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $BRIDGE reset-idle --worker claude-opus --dry-run )"
  out_of acmri4 | grep -q '^DRY-RUN claude-opus' \
    && [ "$(shasum -a 256 "$jf" | awk '{print $1}')" = "$ju_before" ] \
    && ok "T-ACM-RESETIDLE --dry-run reports health, pending and decision, and mutates nothing" \
    || bad "T-ACM-RESETIDLE dry-run mutated"
  run_in_pane "$DS:0.1" acmri5 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB FORGE_RESET_BASELINE_FIXTURE=$CLB FORGE_RESET_PROOF_FIXTURE=$CLA $BRIDGE reset-idle --worker claude-opus )"
  [ "$(rc_of acmri5)" = 0 ] && out_of acmri5 | grep -q 'RESET_CONFIRMED — idle-proactive' \
    && ok "T-ACM-RESETIDLE the success path confirms" || bad "T-ACM-RESETIDLE success rc=$(rc_of acmri5)"
  # r1 · NOT --dry-run. cmd_dispatch returns at bin/forge-bridge:3803 on the dry-run path,
  # which is BEFORE the whole hygiene gate (:3878-:4010) — no HYGIENE_DECISION is ever
  # emitted, so the assertion below could never see action=KEEP_RESET_PROVEN.
  run_in_pane "$DS:0.1" acmri6 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLA $PBRIDGE dispatch --slug ari --stage adhoc --worker claude-opus )"
  grep -q 'action=KEEP_RESET_PROVEN' "$EVL" \
    && ok "T-ACM-RESETIDLE the following dispatch reads KEEP_RESET_PROVEN (the reset moved off the critical path)" \
    || bad "T-ACM-RESETIDLE the follow-on dispatch did not reuse the proof: $(grep 'HYGIENE_DECISION' "$EVL" | tail -1)"
  tmux send-keys -t "$DS:0.0" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.0" acmri6-close "( cd $DCA && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug ari --stage adhoc --status DONE --worker claude-opus --message d --quiet )"
  run_in_pane "$DS:0.1" acmri7 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB $BRIDGE reset-idle --all --dry-run )"
  ord="$(out_of acmri7 | sed -n 's/^DRY-RUN \([a-z-]*\) .*/\1/p' | tr '\n' ' ')"
  [ "$ord" = "claude-opus codex-a codex-b claude-sonnet " ] \
    && ok "T-ACM-RESETIDLE --all walks the canonical worker order" || bad "T-ACM-RESETIDLE order was '$ord'"
  # T-ACM-JSON — schema, recommendation domain, sampled_state domain, orchestrator row.
  run_in_pane "$DS:0.1" acmjson "( cd $DCA && $ENF $BRIDGE usage --json )"
  out_of acmjson | sed 's/^DONE_.*//' | python3 -c '
import json,sys
b=json.loads(sys.stdin.read().strip())
assert b["schema"]=="forge-usage/1", b.get("schema")
assert b["workers"], b          # a vacuous pass is a failure: the resets above wrote records
for w in b["workers"]:
    assert w["recommendation"] in ("reset-first","ok","busy","unknown"), w
    assert w["sampled_state"] in ("idle","in-flight"), w
    for k in ("age_s","stale","observed_by","measured_at","stage"): assert k in w, (k,w)
o=b.get("orchestrator")
if o is not None:
    assert o["recommendation"]=="observe-only", o
' && ok "T-ACM-JSON usage --json schema, recommendation/sampled_state domains, observe-only orchestrator" \
  || bad "T-ACM-JSON schema wrong: [$(out_of acmjson | tail -3 | tr '\n' '|')]"
  # T-ACM-ISOLATION-WRITE — the strongest test in the suite.
  # r1 · project only the observations that EXIST. A send or a reset legitimately creates a
  # worker entry that carries no `observation` key at all, and comparing the raw per-worker
  # map would fail on those `null`s — reporting "wrote an observation" for a path that wrote
  # none. Filtering to non-null keeps the obligation intact in BOTH directions: an existing
  # observation may not change, and a NEW one may not appear.
  acm_obs(){ python3 - "$1" <<'PY'
import sys,yaml,json
d=yaml.safe_load(open(sys.argv[1])) or {}
o={w:(r or {}).get("observation") for w,r in (d.get("workers") or {}).items()}
print(json.dumps({w:v for w,v in o.items() if v is not None},sort_keys=True))
PY
  }
  ob="$(acm_obs "$jf")"
  run_in_pane "$DS:0.1" acmiso1 "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$AFIX/codex-9.txt $BRIDGE send --force codex-a x )"
  run_in_pane "$DS:0.1" acmiso2 "( cd $DCA && $ENF FORGE_USAGE_FIXTURE=$AFIX/codex-9.txt $BRIDGE usage --refresh )"
  run_in_pane "$DS:0.1" acmiso3 "( cd $DCA && $ENF FORGE_HEALTH_FIXTURE=$CLB FORGE_RESET_BASELINE_FIXTURE=$CLB FORGE_RESET_PROOF_FIXTURE=$CLA $BRIDGE reset-idle --worker claude-sonnet )"
  [ "$ob" != "{}" ] && [ "$ob" = "$(acm_obs "$jf")" ] \
    && ok "T-ACM-ISOLATION-WRITE send / --refresh / reset-idle leave every journal observation byte-unchanged" \
    || bad "T-ACM-ISOLATION-WRITE a non-callback path wrote journal observation: before=$ob after=$(acm_obs "$jf")"
  unset -f acm_obs
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — ACM §J)"
fi

echo "── T-CODEX-ADMIT: codex admission verdict gates classification (real tmux) ──"
# Issue #39. The classifier used to gate every codex pane on membership in
# `supported.codex_versions` against $FORGE_CODEX_VERSION — a variable no program ever
# wrote — so it refused every codex pane at every version, forever, before every state
# branch. The gate is now the ADMISSION VERDICT its launch stamped on the pane
# (@forge-codex-admission), read pane-scoped. These cases drive REAL tmux and the REAL
# `show-options -p -qv` reader end to end; a spec re-implemented in python is what let the
# original defect ship, so there is deliberately no test seam and no override variable.
#
# Every assertion greps the capture FILE rather than piping `out_of` into grep: this suite
# runs under `set -o pipefail`, and a `grep -q` that matches early can SIGPIPE its producer,
# which turns a matching pipeline into a non-zero one. That flips `&& bad || ok` guards into
# passing vacuously — measured, not hypothetical.
if command -v tmux >/dev/null 2>&1; then
  # BLOCK-LOCAL SESSION (see ACM §D).
  DS="fbadm-$$"; DCA="$(mkR admit)"
mk_session "$DS" 220 50 "$DCA"
  sleep 1
  CADIR="$WORK/admit-cache"; mkdir -p "$CADIR"
  # The fixture deliberately OMITS the stamped version from supported.codex_versions. That
  # is the point of check (a): membership must be off the classifier's critical path, which
  # is what distinguishes this fix from appending one more version to the list. The rest of
  # the file — including the real (?ms) codex approval_prompt — is copied verbatim.
  sed 's/^  codex_versions: .*/  codex_versions: ["0.145.0"]/' \
      "$ROOT/config/idle-prompts.yml" > "$WORK/ca-prompts.yml"
  grep -q '"0.145.0"\]' "$WORK/ca-prompts.yml" \
    || bad "T-CODEX-ADMIT fixture did not narrow supported.codex_versions"
  printf '  gpt-5.5 · Context 90%% left · ~/repo\nCODEXADMITIDLE\n' > "$WORK/ca-idle.txt"
  printf 'Would you like to run the following command?\n\n  npm test\n\n> 1. Yes, proceed\n  2. No\nCODEXADMITPROMPT\n' > "$WORK/ca-prompt.txt"
  ADMTOK='schema=1 admitted=1 by=containment-probe version=0.150.0 policy=probe'
  AENV="FORGE_WATCH_TRIGGER=0 FORGE_IDLE_PROMPTS_FILE=$WORK/ca-prompts.yml FORGE_CACHE_DIR=$CADIR"
  # Render a fixture into a worker pane and wait for it to actually appear in the capture;
  # a poll against an unrendered pane would decide on the wrong text.
  adm_paint() {
    local p="$1" f="$2" marker="$3" i=0
    tmux send-keys -t "$p" "cat $f" Enter
    while [ $i -lt 40 ]; do
      tmux capture-pane -p -t "$p" -S -50 > "$WORK/ca-cap.txt" 2>/dev/null
      grep -q "$marker" "$WORK/ca-cap.txt" && return 0
      sleep 0.25; i=$((i+1))
    done
    bad "T-CODEX-ADMIT fixture never rendered in $p ($marker)"; return 1
  }

  # A1 · check (a): an ADMITTED pane whose version is in NO allowlist is classified.
  tmux set-option -p -t "$DS:0.3" @forge-codex-admission "$ADMTOK"
  adm_paint "$DS:0.3" "$WORK/ca-idle.txt" CODEXADMITIDLE
  rm -f "$CADIR/$DS-pane3.snapshot" "$CADIR/$DS-pane3.last-stall-check"
  run_in_pane "$DS:0.1" adm1a "( cd $DCA && $AENV $BRIDGE stall-check --project-root $DCA codex-a )"
  # Poll 1 is a POSITIVE assertion, not a weak one: `UNKNOWN … baseline_pending` is emitted
  # from the no-cache branch, which sits AFTER the guard's sys.exit(0) — observing it proves
  # the guard was passed. A single poll asserting a non-UNKNOWN word would fail for the
  # wrong reason. If that branch is ever legitimately changed this line must be updated;
  # poll 2's IDLE carries the load-bearing signal.
  grep -qx "UNKNOWN pane=codex-a baseline_pending" "$WORK/out.adm1a" \
    && ok "T-CODEX-ADMIT/A1 poll 1 reaches the cache baseline (guard passed)" \
    || bad "T-CODEX-ADMIT/A1 poll 1: $(out_of adm1a)"
  run_in_pane "$DS:0.1" adm1b "( cd $DCA && $AENV $BRIDGE stall-check --project-root $DCA codex-a )"
  grep -qx "IDLE pane=codex-a" "$WORK/out.adm1b" \
    && ok "T-CODEX-ADMIT/A1 poll 2 reports a real state for an UNLISTED version" \
    || bad "T-CODEX-ADMIT/A1 poll 2: $(out_of adm1b)"
  grep -qE "classifier_unsupported|classifier_unadmitted" "$WORK/out.adm1a" "$WORK/out.adm1b" \
    && bad "T-CODEX-ADMIT/A1 a refusal token survived" \
    || ok "T-CODEX-ADMIT/A1 no refusal token on either poll"

  # A2 · check (b): the PROMPTING branch is reachable for an admitted codex pane.
  # No excerpt assertion: the per-line excerpt scan cannot match the multi-line (?ms)
  # pattern, so `excerpt=none` is the correct output (out-of-scope follow-up).
  adm_paint "$DS:0.3" "$WORK/ca-prompt.txt" CODEXADMITPROMPT
  run_in_pane "$DS:0.1" adm2 "( cd $DCA && $AENV $BRIDGE stall-check --project-root $DCA codex-a )"
  grep -q "^PROMPTING pane=codex-a" "$WORK/out.adm2" \
    && ok "T-CODEX-ADMIT/A2 an admitted codex pane reaches PROMPTING" \
    || bad "T-CODEX-ADMIT/A2: $(out_of adm2)"

  # A3 · check (c): fail-closed. Identical capture to A2 on a genuinely unstamped REAL
  # pane — same input, opposite verdict, decided solely by the stamp.
  adm_paint "$DS:0.4" "$WORK/ca-prompt.txt" CODEXADMITPROMPT
  rm -f "$CADIR/$DS-pane4.snapshot" "$CADIR/$DS-pane4.last-stall-check"
  run_in_pane "$DS:0.1" adm3a "( cd $DCA && $AENV $BRIDGE stall-check --project-root $DCA codex-b )"
  { grep -qx "UNKNOWN pane=codex-b reason=classifier_unadmitted detail=no-launch-stamp" "$WORK/out.adm3a" \
      && ! grep -q "^PROMPTING" "$WORK/out.adm3a"; } \
    && ok "T-CODEX-ADMIT/A3 an unstamped pane is refused, PROMPTING not reached" \
    || bad "T-CODEX-ADMIT/A3 cell 1: $(out_of adm3a)"
  # Defense D1, folded in: the refusal must NOT refresh the file that certifies classifier
  # coverage. cmd_stall_check_status derives its age from this file alone and never inspects
  # the state word, so a touching refusal reports health during a total outage — the
  # mechanism that kept #39 silent for a month.
  [ ! -f "$CADIR/$DS-pane4.last-stall-check" ] \
    && ok "T-CODEX-ADMIT/A3 the refusal does not certify its own coverage (D1)" \
    || bad "T-CODEX-ADMIT/A3 refusal touched .last-stall-check (D1 regressed)"
  # Cell 2 · a NEGATIVE verdict is refused too, and says so differently.
  tmux set-option -p -t "$DS:0.4" @forge-codex-admission "schema=1 admitted=0 by=none version=0.150.0 policy=refuse"
  run_in_pane "$DS:0.1" adm3b "( cd $DCA && $AENV $BRIDGE stall-check --project-root $DCA codex-b )"
  grep -qx "UNKNOWN pane=codex-b reason=classifier_unadmitted detail=not-admitted" "$WORK/out.adm3b" \
    && ok "T-CODEX-ADMIT/A3 a negative verdict is refused with detail=not-admitted" \
    || bad "T-CODEX-ADMIT/A3 cell 2: $(out_of adm3b)"
  # Cell 3 · the scope-inheritance discriminator. `#{@name}` format lookups — including the
  # `#{E:...}` expand form — inherit SESSION and GLOBAL scope, so a reader written that way
  # would admit a pane that was never launched: a fail-open gate wearing a fail-closed
  # comment. `show-options -p -qv` returns empty here and the pane stays refused.
  # Session scope, NEVER -g: this suite runs on the DEFAULT tmux server, and a global decoy
  # would land on the operator's live server and could mask other real-tmux groups.
  tmux set-option -p -u -t "$DS:0.4" @forge-codex-admission
  tmux set-option -t "$DS" @forge-codex-admission "schema=1 admitted=1 by=containment-probe version=0.150.0 policy=probe"
  run_in_pane "$DS:0.1" adm3c "( cd $DCA && $AENV $BRIDGE stall-check --project-root $DCA codex-b )"
  grep -qx "UNKNOWN pane=codex-b reason=classifier_unadmitted detail=no-launch-stamp" "$WORK/out.adm3c" \
    && ok "T-CODEX-ADMIT/A3 a session-scoped decoy does not admit an unstamped pane" \
    || bad "T-CODEX-ADMIT/A3 cell 3 (scope inheritance — reader must be show-options -p -qv): $(out_of adm3c)"
  tmux set-option -u -t "$DS" @forge-codex-admission
  unset -f adm_paint
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — T-CODEX-ADMIT)"
fi

echo "── ACM §V: render surfaces ──"
AV="$WORK/acmView"; mkdir -p "$AV/.dev/forge-tmp"
_resolve_project_root(){ printf '%s' "$AV"; }
_session_or_sentinel(){ printf 'acmV'; }
# r1 · $HFNS (run.sh:1259) extracts the hygiene/usage helpers only — `_render_status_file`
# and the two path helpers it calls are NOT in it, so calling it here is `command not found`
# and every assertion below degrades to a vacuous pass on a status file that was never
# written. Extract them block-locally instead of widening the C1-committed extraction list;
# T-ACM-EXTRACT builds its want-list by grepping THIS file for /^name()/ patterns, so the
# three added patterns only widen `want` and the got-minus-want check is unaffected.
AVFNS="$WORK/acmV-fns.sh"
# `_context_file` and `_status_file_name` are ONE-LINE functions: a `,/^}$/` range over
# either over-runs to the next `^}$` far below and drags neighbouring code in (the exact
# hazard T-ACM-EXTRACT exists for), so print the single line — the `/^_usage_file()/p` idiom.
sed -n '/^_context_file()/p; /^_status_file_name()/p; /^_render_status_file()/,/^}$/p' "$BRIDGE" > "$AVFNS"
cmd_infra_lock(){ :; }   # best-effort line in the renderer; not under test here
# shellcheck disable=SC1090
. "$AVFNS"
python3 - "$AV/.dev/forge-usage.acmV.yml" <<'PY'
import sys,yaml,datetime
now=datetime.datetime.now(datetime.timezone.utc)
old=(now-datetime.timedelta(hours=22)).strftime('%Y-%m-%dT%H:%M:%SZ')
yaml.safe_dump({"updated":now.strftime('%Y-%m-%dT%H:%M:%SZ'),
  "workers":{"codex-a":{"family":"codex","headroom":9,"confidence":"high","measured_at":old,
                        "observed_by":"callback","pct":91,"tokens":None,"stage":"coding",
                        "reason":None,"raw":"Context 9% left","source":"pane-footer"}},
  "orchestrator":{"family":"claude","headroom":22,"confidence":"high",
                  "measured_at":now.strftime('%Y-%m-%dT%H:%M:%SZ'),"observed_by":"pane1"}},
  open(sys.argv[1],"w"), default_flow_style=False, sort_keys=True)
PY
printf 'HYGIENE_DECISION: pipeline=v1 worker=codex-a action=RESET_CONFIRMED reason=headroom=9<=75 source=live\n' \
  > "$AV/.dev/forge-tmp/orchestrator-events.log"
# r1 · $FORGE_USAGE_MAX_AGE_S is a bridge-level default that $HFNS does not carry, and the
# suite runs under `set -u`, so an unprefixed call prints "unbound variable". Pin the
# documented default explicitly here; the second render below moves it.
FORGE_USAGE_MAX_AGE_S=900 _render_status_file
SF="$AV/.dev/forge-status.acmV.md"
# r1 · section slicing: the renderer puts a BLANK LINE directly under every `## ` heading, so
# `/## Worker context/,/^$/` stops one line into the section and can never see a row. Slice to
# the next heading instead.
acm_vsec(){ sed -n '/^## Worker context/,/^## Recent hygiene decisions/p' "$SF"; }
[ -s "$SF" ] || bad "T-ACM-STATUS the renderer produced no status file (the negative below would be vacuous)"
grep -q '^## Worker context' "$SF" && grep -q 'codex-a .*headroom=9' "$SF" && grep -q 'STALE' "$SF" \
  && ok "T-ACM-STATUS the status file renders Worker context with a per-record STALE tag" \
  || bad "T-ACM-STATUS Worker context block wrong: $(acm_vsec)"
grep -q '^## Recent hygiene decisions' "$SF" && grep -q 'action=RESET_CONFIRMED' "$SF" \
  && ok "T-ACM-STATUS the status file renders Recent hygiene decisions" || bad "T-ACM-STATUS decisions block missing"
acm_vsec | grep -q 'pane-0 (orch).*OBSERVE-ONLY' \
  && ok "T-ACM-STATUS the orchestrator row is present and distinct from the worker rows" \
  || bad "T-ACM-STATUS orchestrator row wrong"
# The freshness bound must actually be honored (it arrives as argv, not os.environ).
FORGE_USAGE_MAX_AGE_S=999999 _render_status_file
if [ -s "$SF" ] && ! acm_vsec | grep -q 'STALE'; then
  ok "T-ACM-STATUS FORGE_USAGE_MAX_AGE_S is honored by the renderer (argv, not environ)"
else
  bad "T-ACM-STATUS FORGE_USAGE_MAX_AGE_S is inert in the renderer"
fi
unset -f cmd_infra_lock acm_vsec

echo "── Codex root/delivery/permission boundary ──"
RR="$WORK/root-id"; git init -q "$RR"; git -C "$RR" config user.name t; git -C "$RR" config user.email t@x
touch "$RR/base"; git -C "$RR" add base; git -C "$RR" commit -qm base
git -C "$RR" worktree add -q "$WORK/wt-a" -b wt-a; git -C "$RR" worktree add -q "$WORK/wt-b" -b wt-b
ra="$(ownership_root "$WORK/wt-a")"; rb="$(ownership_root "$WORK/wt-b")"
[ "$ra" != "$rb" ] && [ "$(root_identity "$ra")" != "$(root_identity "$rb")" ] && ok "linked worktrees remain distinct" || bad "linked worktrees collapsed"
mkdir -p "$WORK/wt-a/.claude"; printf 'forge:\n  expected_root: ../wt-b\n' > "$WORK/wt-a/.claude/forge-project.yml"
[ "$(ownership_root "$WORK/wt-a")" = "$ra" ] && [ "$(expected_root_for "$ra")" = "$rb" ] && ok "relative expected root validates without owning" || bad "expected root changed ownership"
# Source pins prove the hook-first attention probe and typed result are in production wait.
grep -q 'STATUS: needs_permission' "$BRIDGE" \
  && grep -q 'active-delivery' "$BRIDGE" \
  && grep -q "d\['emitted_at'\]" "$BRIDGE" \
  && grep -q 'permission_correlation_ambiguous' "$BRIDGE" \
  && ok "typed fast permission path installed" || bad "fast permission path absent"

echo "── #17 same-pane permission pile-up correlates to a single row ──"
# bin/forge-bridge is deliberately NOT changed by the #17 fix: the pile-up is prevented
# upstream (forge-cc-hook sweeps superseded same-pane wperm records on write). This
# asserts the POST-FIX property at the bridge boundary. The correlation probe is
# EXTRACTED VERBATIM from $BRIDGE — production code, not a copy of it.
PP="$WORK/perm-probe.py"
sed -n '/^import datetime,glob,json,os,sys$/,/^PY$/p' "$BRIDGE" | sed '$d' > "$PP"
grep -q "ambiguous" "$PP" && ok "#17 permission-correlation probe extracted from bin/forge-bridge" \
  || bad "#17 could not extract the correlation probe (anchor drifted)"
PR="$WORK/perm17"; PA="$PR/.dev/attention"
mkdir -p "$PA" "$PR/.dev/forge-broker/envelopes"
PSESS="fbperm17-$$"
python3 - "$PR" "$PSESS" <<'PY'
import json,os,sys
root,sess=sys.argv[1],sys.argv[2]
d={"schema":"forge-delivery/1","state":"open","delivery_id":"delivery-perm17","session":sess,
   "pane_index":1,"session_incarnation":"inc-perm17","physical_code_root":os.path.realpath(root),
   "root_identity":"rid-perm17","slug":"perm17-slug","stage":"fix-code",
   "capability_class":"workspace","prompt_sha256":"a"*64}
json.dump(d,open(os.path.join(root,".dev","forge-broker","envelopes","delivery-perm17.json"),"w"))
PY
for c in "first command" "second command" "third command"; do
  printf '{"tool_name":"Bash","tool_input":{"command":"%s"}}' "$c" \
    | FORGE_CC_PANE_META="$(printf '1\t%s\t%s\t5' "$PSESS" "$PR")" "$ROOT/bin/forge-cc-hook" permissionrequest >/dev/null
done
PAUTH="$(python3 - "$PR" <<'PY'
import datetime,json,os,sys
n=datetime.datetime.now(datetime.timezone.utc)
f=lambda d:(n+datetime.timedelta(seconds=d)).strftime('%Y-%m-%dT%H:%M:%SZ')
print(json.dumps({"delivery_id":"delivery-perm17","session_incarnation":"inc-perm17",
  "physical_code_root":os.path.realpath(sys.argv[1]),"root_identity":"rid-perm17",
  "stage":"fix-code","prompt_sha256":"a"*64,"opened_at":f(-3600),"expires_at":f(3600)}))
PY
)"
probe17(){ FORGE_ACTIVE_DELIVERY="$PAUTH" python3 "$PP" "$PA" "$PSESS" 1 perm17-slug fix-code; }
PJ="$(probe17)"
{ [ -n "$PJ" ] && ! printf '%s' "$PJ" | grep -q '"ambiguous"'; } \
  && ok "#17 three same-pane permission requests correlate to a SINGLE bridge row" \
  || bad "#17 bridge correlation returned [$PJ]"
printf '%s' "$PJ" | python3 -c 'import hashlib,json,sys; d=json.load(sys.stdin); assert d["command_hash"]==hashlib.sha256(b"third command").hexdigest(), d["command_hash"]' \
  && ok "#17 the correlated row is the NEWEST request" || bad "#17 bridge correlated a superseded row"
# Negative control: the probe really is live — a second matching record still trips ambiguity,
# so the single-row result above comes from the upstream sweep, not from a probe that never matches.
cp "$(ls "$PA"/wperm."$PSESS".p1.*.json | head -1)" "$PA/wperm.$PSESS.p1.delivery-perm17.ffffffffffff.json"
printf '%s' "$(probe17)" | grep -q '"ambiguous": true' \
  && ok "#17 negative control: a genuine same-pane duplicate still reports ambiguous" \
  || bad "#17 negative control did not trip — the assertion above is vacuous"
rm -rf "$PR"

echo "── alias-self-test negative fixtures ──"
alias_negative() {
  local id="$1" edit="$2" needle="$3" d out rc
  d="$(mktemp -d)"
  cp "$ROOT/bin/forge-bridge" "$d/forge-bridge"
  cp "$ROOT/bin/forge-watch" "$d/forge-watch"
  chmod +x "$d/forge-bridge" "$d/forge-watch"
  python3 - "$d/forge-bridge" "$edit" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1]); s = p.read_text(); mode = sys.argv[2]
replacements = {
    "nti": ("NAME_TO_IDX = {'claude': 0, 'claude-opus': 1, 'claude-sonnet': 2, 'codex-a': 3, 'codex-b': 4}", "NAME_TO_IDX = {'claude': 9, 'claude-opus': 8, 'claude-sonnet': 7, 'codex-a': 6, 'codex-b': 5}"),
    "bij": ('        4) echo "codex-b" ;;\n', ''),
    "health": ('        "codex-a:3:codex-a"', '        "codex-a:9:codex-a"'),
    "trans": ('        codex|codex-a)                                  echo "3" ;;', '        codex|codex-a)                                  echo "4" ;;'),
}
old, new = replacements[mode]
if s.count(old) != 1:
    raise SystemExit(f"fixture setup failed: {mode} matched {s.count(old)} times")
s = s.replace(old, new, 1)
p.write_text(s)
PY
  out=$("$d/forge-bridge" alias-self-test --strict 2>&1); rc=$?
  { [ "$rc" -ne 0 ] && printf '%s\n' "$out" | grep -q "$needle"; } \
    && ok "$id fails at the named replica" || bad "$id rc=$rc: $out"
  rm -rf "$d"
}
# The unperturbed tree must pass CLEAN. `alias-self-test` otherwise appears in this suite
# only on PERTURBED replicas asserting rc!=0, so nothing proves the real binaries pass — and
# bin/forge-start runs it at every session start on every root. `skipped=none` is load-bearing
# on its own: a guard that silently SKIPs because a sibling path resolved wrong would pass.
out=$("$ROOT/bin/forge-bridge" alias-self-test --strict 2>&1); rc=$?
{ [ "$rc" -eq 0 ] && printf '%s' "$out" | grep -q 'skipped=none'; } \
  && ok "alias-self-test passes clean on the real tree" \
  || bad "alias-self-test rc=$rc: $out"
alias_negative N-NTI nti "NAME_TO_IDX: 'claude-opus'"
alias_negative N-BIJ bij "has no pane_name() row"
alias_negative N-HEALTH health "cmd_health specs: 'codex-a'"
alias_negative N-TRANS trans "map#"

# Each extension fixture gets a fresh directory because sibling edits must not leak.
# The copy MUST name bin/forge explicitly: the `bin/forge-*` glob misses it, and the
# self-test treats a missing sibling as SKIPPED, so bin/forge's ORCH_PANE_INDEX would go
# unproven. N-ORCH is split per sibling because the plan calls the pairing non-negotiable
# and one perturbation cannot prove the other file is being read.
for _case in orch orch-forge wl lit stamps admstamp; do
  _d="$(mktemp -d)"; cp "$ROOT/bin/forge" "$ROOT/bin/forge-"* "$_d/" 2>/dev/null || true
  case "$_case" in
    orch) perl -pi -e "s/ORCH_PANE_INDEX = '0'/ORCH_PANE_INDEX = '9'/" "$_d/forge-cc-hook"; _needle='forge-cc-hook: ORCH_PANE_INDEX=9' ;;
    orch-forge) perl -pi -e "s/ORCH_PANE_INDEX = '0'/ORCH_PANE_INDEX = '9'/" "$_d/forge"; _needle='forge: ORCH_PANE_INDEX=9' ;;
    wl) perl -pi -e 's/case "\$idx" in 1\|2\|3\|4\)/case "\$idx" in 1\|2\|4\)/' "$_d/forge-bridge"; _needle='worker whitelist' ;;
    lit) printf '\n# fixture raw target: $WINDOW.1\n' >> "$_d/forge-bridge"; _needle='raw pane target' ;;
    stamps) perl -ni -e 'print unless /\@forge-worker/' "$_d/forge-start"; _needle='forge-start pane stamps' ;;
    # Defense D2 (issue #39). The producer is the one component of the admission chain no
    # test can execute — there is no codex binary in this suite and cmd_codex_launch ends in
    # exec — so a rename or relocation of the stamp write would leave every suite green
    # while every codex pane silently returned to classifier_unadmitted: #39's failure shape
    # in mirror image. RENAME rather than delete: deleting the lines would leave `if`/`elif`
    # bodies empty and the replica would fail bash syntax instead of the guard.
    admstamp) perl -pi -e 's/\@forge-codex-admission/\@forge-worker-bogus/g' "$_d/forge"; _needle='forge never writes it' ;;
  esac
  # Anti-no-op: the perturbation must have actually changed the sibling it names.
  case "$_case" in
    orch) grep -q "ORCH_PANE_INDEX = '9'" "$_d/forge-cc-hook" || bad "N-orch fixture did not perturb forge-cc-hook" ;;
    orch-forge) grep -q "ORCH_PANE_INDEX = '9'" "$_d/forge" || bad "N-orch-forge fixture did not perturb forge" ;;
    stamps) grep -q '@forge-worker' "$_d/forge-start" && bad "N-stamps fixture left stamps in forge-start" ;;
    admstamp) grep -q '@forge-codex-admission' "$_d/forge" && bad "N-admstamp fixture left the stamp in forge" ;;
  esac
  _out=$("$_d/forge-bridge" alias-self-test --strict 2>&1); _rc=$?
  { [ "$_rc" -ne 0 ] && printf '%s\n' "$_out" | grep -qF "$_needle"; } \
    && ok "N-${_case} fails at the named replica" || bad "N-${_case}: $_out"
  rm -rf "$_d"
done
echo "── live layout receipt guard ──"
# Every failure path here kills its own session, and the EXIT trap holds US/SW/RS/HH as a
# backstop, so an aborted run never leaks a real tmux session onto the operator's server.
layout_send_refused() {
  local s="$1" needle="$2" out rc i
  out=$(cd "$rootA" && FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe \
    "$BRIDGE" send --target-session "$s" --cross-session claude-opus "guard-marker-$s" 2>&1); rc=$?
  if [ "$rc" -eq 0 ] || ! printf '%s\n' "$out" | grep -qi "$needle"; then
    bad "$s did not refuse with $needle: rc=$rc $out"
    tmux kill-session -t "$s" 2>/dev/null; return
  fi
  for i in 0 1 2 3 4; do
    tmux capture-pane -p -t "$s:0.$i" | grep -q "guard-marker-$s" \
      && { bad "$s delivered to pane $i despite refusal"; tmux kill-session -t "$s" 2>/dev/null; return; }
  done
  ok "$s refused before delivery ($needle)"
}

US="forge-unstamped-$$"
tmux new-session -d -s "$US" -x 200 -y 50 -c "$rootA" "${FORGE_PARENT_ENV[@]}"
i=0; while [ "$i" -lt 4 ]; do tmux split-window -d -t "$US:0" -c "$rootA"; i=$((i+1)); done
layout_send_refused "$US" "layout generation"
tmux kill-session -t "$US" 2>/dev/null

SW="forge-swapped-$$"; mk_session "$SW" 200 50 "$rootA"
tmux swap-pane -s "$SW:.1" -t "$SW:.3"
layout_send_refused "$SW" "pane 1"
tmux kill-session -t "$SW" 2>/dev/null

# T-STAMP-RESPLIT: killing .2 and re-splitting .1 relies on tmux renumbering the survivors
# and placing the new pane back at index 2 (measured on tmux 3.6a). Derive the index rather
# than assuming it, so a different tmux renumbering policy fails the assertion, not the setup.
RS="forge-resplit-$$"; mk_session "$RS" 200 50 "$rootA"
tmux kill-pane -t "$RS:.2"; tmux split-window -d -t "$RS:.1" -c "$rootA"
_rs_bare=$(tmux list-panes -t "$RS" -F '#{pane_index} #{@forge-worker}' | awk '$2==""{print $1; exit}')
[ -n "$_rs_bare" ] && ok "T-STAMP-RESPLIT the replacement pane is unstamped (index $_rs_bare)" \
  || bad "T-STAMP-RESPLIT setup produced no unstamped pane"
layout_send_refused "$RS" "unstamped"
tmux kill-session -t "$RS" 2>/dev/null

HH="forge-health-$$"; mk_session "$HH" 200 50 "$rootA"
hout=$(cd "$rootA" && TMUX_SESSION="$HH" FORGE_WATCH_TRIGGER=0 "$BRIDGE" health 2>&1 || true)
for spec in 'claude 0' 'claude-opus 1' 'claude-sonnet 2' 'codex-a 3' 'codex-b 4'; do
  set -- $spec
  printf '%s\n' "$hout" | grep -q "pane=$1 idx=$2" || bad "T-HEALTH missing $1/$2: $hout"
done
ok "T-HEALTH names all five canonical pane/index pairs"
# headless-start-update-prompts step 17: process facts join health through the probe seam.
HSX="$WORK/health-exe"; mkdir -p "$HSX/0.175.0"; : > "$HSX/0.175.0/codex"
# Every fixture maps panes 0, 3 and 4 to fixture pids, so no run ever probes a real process: when
# this suite runs inside a live forge session, health may resolve that session's panes (the
# pre-existing T-HEALTH reads whichever session identity resolves), and a real stale Codex there
# must not leak into the comparison. The screen side is identical across the four runs.
_hpids='"panes": {"0": 91090, "3": 91000, "4": 91040}'
_hshells='{"pid": 91090, "ppid": 1, "comm": "/bin/zsh"}, {"pid": 91000, "ppid": 1, "comm": "/bin/zsh"}, {"pid": 91040, "ppid": 1, "comm": "/bin/zsh"}'
printf '{%s, "procs": [%s]}\n' "$_hpids" "$_hshells" > "$WORK/health-none.json"
printf '{%s, "procs": [%s, {"pid": 91001, "ppid": 91000, "comm": "/opt/homebrew/bin/codex", "args": "codex", "exe": "%s"}]}\n' \
  "$_hpids" "$_hshells" "$HSX/0.173.0/codex" > "$WORK/health-stale.json"
printf '{%s, "procs": [%s, {"pid": 91001, "ppid": 91000, "comm": "/opt/homebrew/bin/codex", "args": "codex", "exe": "%s"}]}\n' \
  "$_hpids" "$_hshells" "$HSX/0.175.0/codex" > "$WORK/health-unmanaged.json"
printf '{"error": true}\n' > "$WORK/health-probe-error.json"
# The guard switch is cleared in every run (`env -u`) so a caller's FORGE_STALE_BINARY_GUARD cannot
# leak in; the refuse run sets it explicitly after the unset.
_hrun(){ ( cd "$rootA" && env -u FORGE_STALE_BINARY_GUARD TMUX_SESSION="$HH" FORGE_WATCH_TRIGGER=0 "$@" "$BRIDGE" health 2>&1 ); }
_hpanes(){ printf '%s\n' "$1" | grep -E '^(OK|DEAD|WRONG_PROCESS|UNKNOWN|SUMMARY) ' | sed 's/ identity_state=.*$//'; }
hbase="$(_hrun FORGE_PANE_EXE_FIXTURE="$WORK/health-none.json")"; hbase_rc=$?
# Ruling 9: under the default guard (report) a stale pane is a WARN line only — every verdict
# line, the SUMMARY counts and the exit status equal the no-stale run.
hst="$(_hrun FORGE_PANE_EXE_FIXTURE="$WORK/health-stale.json")"; hst_rc=$?
printf '%s\n' "$hst" | grep -qx "WARN pane=codex-a idx=3 reason=stale-binary path=$HSX/0.173.0/codex guard=report counted=no" \
  && ! printf '%s\n' "$hst" | grep -q 'got=stale-binary' \
  && [ "$(_hpanes "$hbase")" = "$(_hpanes "$hst")" ] && [ "$hbase_rc" = "$hst_rc" ] \
  && ok "T-HEALTH-STALE guard=report (default): a replaced Codex binary prints a WARN line; verdict lines, SUMMARY and exit status unchanged (ruling 9)" \
  || bad "T-HEALTH-STALE base_rc=$hbase_rc rc=$hst_rc: $(printf '%s\n' "$hst" | grep -E 'idx=3|^SUMMARY')"
# Only under refuse is it the wrong process: counted under wrong, no WARN line, health exits 1.
hsr="$(_hrun FORGE_STALE_BINARY_GUARD=refuse FORGE_PANE_EXE_FIXTURE="$WORK/health-stale.json")"; hsr_rc=$?
_bw="$(printf '%s\n' "$hbase" | sed -n 's/^SUMMARY .* wrong=\([0-9]*\) .*/\1/p')"; _rw="$(printf '%s\n' "$hsr" | sed -n 's/^SUMMARY .* wrong=\([0-9]*\) .*/\1/p')"
_b3w="$(printf '%s\n' "$hbase" | grep -c '^WRONG_PROCESS pane=codex-a idx=3 ')"
printf '%s\n' "$hsr" | grep -qx "WRONG_PROCESS pane=codex-a idx=3 expected=codex-a got=stale-binary path=$HSX/0.173.0/codex" \
  && ! printf '%s\n' "$hsr" | grep -q '^WARN ' && [ "$hsr_rc" = 1 ] \
  && [ -n "$_rw" ] && [ "$_rw" = "$(( _bw + 1 - _b3w ))" ] \
  && ok "T-HEALTH-STALE-REFUSE guard=refuse: WRONG_PROCESS got=stale-binary path=…, counted under wrong; health exits 1" \
  || bad "T-HEALTH-STALE-REFUSE rc=$hsr_rc base_wrong=$_bw wrong=$_rw: $(printf '%s\n' "$hsr" | grep -E 'idx=3|^SUMMARY|^WARN')"
hun="$(_hrun FORGE_PANE_EXE_FIXTURE="$WORK/health-unmanaged.json")"; hun_rc=$?
_b3="$(printf '%s\n' "$hbase" | grep '^[A-Z_]* pane=codex-a idx=3 ')"; _u3="$(printf '%s\n' "$hun" | grep '^[A-Z_]* pane=codex-a idx=3 ')"
[ "$(_hpanes "$hbase" | grep '^SUMMARY')" = "$(_hpanes "$hun" | grep '^SUMMARY')" ] && [ "$hbase_rc" = "$hun_rc" ] \
  && [ "$_u3" = "$_b3 note=unmanaged-argv" ] \
  && ok "T-HEALTH-UNMANAGED unmanaged argv adds a suffix only: SUMMARY counts and exit status identical (B4)" \
  || bad "T-HEALTH-UNMANAGED base='$_b3' rc=$hbase_rc unmanaged='$_u3' rc=$hun_rc"
hpe="$(_hrun FORGE_PANE_EXE_FIXTURE="$WORK/health-probe-error.json")"; hpe_rc=$?
[ "$(_hpanes "$hbase")" = "$(_hpanes "$hpe")" ] && [ "$hbase_rc" = "$hpe_rc" ] \
  && ok "T-HEALTH-PROBE-ERROR a probe error changes no health line, count or exit status" \
  || bad "T-HEALTH-PROBE-ERROR output changed"
tmux kill-session -t "$HH" 2>/dev/null

python3 - "$FORGE_BROKER_CAPTURE" <<'PY' \
  && ok "T-LIFECYCLE-PAYLOAD callbacks carry strict path and digest evidence" \
  || bad "T-LIFECYCLE-PAYLOAD strict reconcile evidence missing"
import json,os,re,sys
all_rows=[]
for line in open(sys.argv[1]):
    try: row=json.loads(line)
    except Exception: continue
    all_rows.append(row)
rows=[row for row in all_rows if row.get('action')=='reconcile-delivery']
assert rows, 'no strict reconcile action captured'
for row in rows:
    assert os.path.isabs(str(row.get('callback_path') or '')), row
    assert re.fullmatch(r'[0-9a-f]{64}',str(row.get('callback_sha256') or '')), row
assert not any(row.get('action')=='terminalize-delivery' for row in all_rows), all_rows
PY

echo "── EV: evidence-gated completion ──"
# Pure-helper extraction: source only the evidence functions, so probe/shim units run without
# a tmux session. Mirrors the suite's existing extraction idiom.
EVFNS="$WORK/ev-fns.sh"
sed -n '/^_evidence_mode()/,/^}$/p;/^_evidence_enforcing()/,/^}$/p;/^_ev_timed()/,/^}$/p;
        /^_ev_is_timeout() {.*}$/p;/^_evidence_cfg()/,/^}$/p;
        /^_evidence_probe_timeout()/,/^}$/p;/^_evidence_net_timeout()/,/^}$/p;
        /^_ev_pt() {.*}$/p;/^_ev_nt() {.*}$/p;
        /^_ev_emit()[[:space:]]*{.*}/p;/^_ev_grade()[[:space:]]*{.*}/p;/^_ev_detail()[[:space:]]*{.*}/p;
        /^_ev_probe_/,/^}$/p;/^_evidence_baseline()/,/^}$/p;
        /^_evidence_stage_record()/,/^}$/p;/^_ev_verdict()/,/^}$/p;
        /^_merge_state_probe()/,/^}$/p;/^_ms_field()/,/^}$/p' "$BRIDGE" > "$EVFNS"
# shellcheck disable=SC1090
. "$EVFNS"

# mkG <name>  -> a git-backed project root with one seeded commit; echoes the path
mkG() {
  local d; d="$(mkR "$1")"
  git -C "$d" init -q 2>/dev/null
  git -C "$d" config user.email t@t; git -C "$d" config user.name t
  printf 'seed\n' > "$d/seed.txt"; git -C "$d" add -A; git -C "$d" commit -qm seed
  printf '%s' "$d"
}
# ev_shim <dir> <binname> <body> -> a PATH shim that shadows the real binary
ev_shim() { mkdir -p "$1"; printf '#!/bin/sh\n%s\n' "$3" > "$1/$2"; chmod +x "$1/$2"; }
# ev_report <root> <slug> <status> [extra]
ev_report() {
  mkdir -p "$2/.dev/proposals/$3" 2>/dev/null
  mkdir -p "$1/.dev/proposals/$2" 2>/dev/null
  printf '# Coder Report\n\n**Status**: %s\n\n%s\n' "$3" "${4:-}" > "$1/.dev/proposals/$2/coder-report.md"
}
# ev_dispatch_event <root> <slug> <stage> <head> <branch> <pending_ts>
ev_dispatch_event() {
  mkdir -p "$1/.dev/forge-tmp"
  printf 'DISPATCH: pipeline=%s stage=%s worker=codex-a head=%s branch=%s pending_timestamp=%s\n' \
    "$2" "$3" "$4" "$5" "$6" >> "$1/.dev/forge-tmp/orchestrator-events.log"
}

# T-EV-TIMEOUT-SHIM — the highest-value addition: without it, every other probe test passes
# for the wrong reason if the bounded-exec primitive silently degrades, and the plan mandates
# a binary (timeout(1)) that does not exist on this machine.
t0=$(date +%s); _ev_timed 1 sleep 5 >/dev/null 2>&1; trc=$?; t1=$(date +%s)
{ [ $((t1-t0)) -lt 4 ] && _ev_is_timeout "$trc"; } \
  && ok "T-EV-TIMEOUT-SHIM bounded exec kills a 5s child under a 1s budget (rc=$trc)" \
  || bad "T-EV-TIMEOUT-SHIM elapsed=$((t1-t0))s rc=$trc"
_ev_timed 5 false >/dev/null 2>&1; prc=$?
[ "$prc" = 1 ] && ok "T-EV-TIMEOUT-SHIM passes the child rc through (false -> 1)" \
                || bad "T-EV-TIMEOUT-SHIM passthrough rc=$prc"
_ev_timed 5 /nonexistent-binary-xyz >/dev/null 2>&1; erc=$?
{ [ "$erc" != 0 ] && ! _ev_is_timeout "$erc"; } \
  && ok "T-EV-TIMEOUT-SHIM exec failure is non-zero and NOT a timeout (rc=$erc)" \
  || bad "T-EV-TIMEOUT-SHIM exec-failure rc=$erc misreads as a grade"

# T-EV-MODE-BOGUS
o=$(FORGE_EVIDENCE_MODE=bogus bash -c ". '$EVFNS'; _evidence_mode" 2>&1); rc=$?
{ [ "$rc" = 1 ] && printf '%s' "$o" | grep -q CONFIG_ERROR; } \
  && ok "T-EV-MODE-BOGUS invalid mode is a HARD config error" || bad "T-EV-MODE-BOGUS rc=$rc o=$o"
FORGE_EVIDENCE_MODE=bogus bash -c ". '$EVFNS'; _evidence_enforcing" >/dev/null 2>&1
[ $? = 2 ] && ok "T-EV-MODE-BOGUS _evidence_enforcing returns rc2 on an invalid mode" \
           || bad "T-EV-MODE-BOGUS enforcing rc"
FORGE_EVIDENCE_MODE=observe bash -c ". '$EVFNS'; _evidence_enforcing" >/dev/null 2>&1
[ $? = 1 ] && ok "T-EV-MODE-BOGUS observe is not enforcing" || bad "T-EV-MODE-BOGUS observe rc"

# T-EV-PREFLIGHT-PARITY — 4 arms (arms 3 and 4 are what catch a sanitized-detail regression)
EPF="$(mkG evpf)"
pf="$( cd "$EPF" && "$BRIDGE" preflight 2>&1 )"
probe="$(_merge_state_probe "$EPF")"
p_br="$(_ms_field "$probe" 1)"; p_base="$(_ms_field "$probe" 2)"
p_st="$(_ms_field "$probe" 3)"; p_det="$(_ms_field "$probe" 5)"
printf '%s' "$pf" | grep -q "^branch: *$p_br\$"       && ok "T-EV-PREFLIGHT-PARITY branch"      || bad "T-EV-PREFLIGHT-PARITY branch '$p_br'"
printf '%s' "$pf" | grep -q "^base_ref: *$p_base\$"   && ok "T-EV-PREFLIGHT-PARITY base_ref"    || bad "T-EV-PREFLIGHT-PARITY base_ref '$p_base'"
printf '%s' "$pf" | grep -q "^merge_state: *$p_st\$"  && ok "T-EV-PREFLIGHT-PARITY merge_state" || bad "T-EV-PREFLIGHT-PARITY merge_state '$p_st'"
# ARM 3: the oracle's detail must reach preflight VERBATIM. This is the assertion that would
# have caught sanitizing `detail` inside the helper.
printf '%s' "$pf" | grep -q "^merge_check_detail: *$p_det\$" \
  && ok "T-EV-PREFLIGHT-PARITY merge_check_detail renders the oracle's detail VERBATIM" \
  || bad "T-EV-PREFLIGHT-PARITY detail drift: probe='$p_det'"
# ARM 4: the sanitizer's own signature must never appear in preflight output.
printf '%s' "$pf" | grep -qE '^merge_check_detail:.*[a-z0-9]_[a-z0-9]+_[a-z0-9]' \
  && bad "T-EV-PREFLIGHT-PARITY detail was whitespace-collapsed (R1 regression)" \
  || ok "T-EV-PREFLIGHT-PARITY detail is not whitespace-collapsed"

# T-EV-GH-TIMEOUT — 2 arms (N4; one per bounded gh call)
EGH="$(mkG evgh)"
ev_shim "$WORK/gh-auth" gh 'case "$1" in auth) sleep 30 ;; *) echo "[]" ;; esac'
ev_shim "$WORK/gh-list" gh 'case "$1" in auth) exit 0 ;; *) sleep 30 ;; esac'
for arm in gh-auth gh-list; do
  t0=$(date +%s)
  line="$(PATH="$WORK/$arm:$PATH" FORGE_EVIDENCE_NET_TIMEOUT_S=1 _merge_state_probe "$EGH")"
  t1=$(date +%s)
  st="$(_ms_field "$line" 3)"; meth="$(_ms_field "$line" 4)"
  { [ "$st" = BRANCH_UNCLEAR ] && [ "$meth" = gh-timeout ] && [ $((t1-t0)) -lt 15 ]; } \
    && ok "T-EV-GH-TIMEOUT $arm hung gh -> BRANCH_UNCLEAR/gh-timeout in $((t1-t0))s" \
    || bad "T-EV-GH-TIMEOUT $arm state=$st method=$meth elapsed=$((t1-t0))s"
done
g="$(PATH="$WORK/gh-list:$PATH" FORGE_EVIDENCE_NET_TIMEOUT_S=1 _ev_probe_merge_state "$EGH")"
[ "$(_ev_grade "$g")" = UNKNOWN ] \
  && ok "T-EV-GH-TIMEOUT merge-state grades UNKNOWN (never a refusal)" || bad "T-EV-GH-TIMEOUT grade $g"

# T-EV-PROBE-TIMEOUT — incl. the config-spawn-count arm (N11)
ETO="$(mkG evto)"
ev_shim "$WORK/slowgit" git 'sleep 60'
t0=$(date +%s)
tor="$(FORGE_EVIDENCE_PROBE_TIMEOUT_S=1 PATH="$WORK/slowgit:$PATH" _ev_probe_clean_tree "$ETO")"
t1=$(date +%s)
{ [ "$(_ev_grade "$tor")" = UNKNOWN ] && [ "$(_ev_detail "$tor")" = timeout ] && [ $((t1-t0)) -lt 10 ]; } \
  && ok "T-EV-PROBE-TIMEOUT hung git -> UNKNOWN:timeout in $((t1-t0))s (bounded, no stall)" \
  || bad "T-EV-PROBE-TIMEOUT out=$tor elapsed=$((t1-t0))s"
# A probe NEVER fails its caller.
_ev_probe_clean_tree "$ETO" >/dev/null 2>&1
[ $? = 0 ] && ok "T-EV-PROBE-TIMEOUT probes always return rc 0" || bad "T-EV-PROBE-TIMEOUT probe rc"
# N11: one config parse per recording pass, not one per child. Count python3 invocations that
# read forge-project.yml via a counting shim.
CNT="$WORK/py-count"; : > "$CNT"
ev_shim "$WORK/pyshim" python3 "echo \$@ >> '$CNT'; exec /opt/homebrew/bin/python3 \"\$@\""
EPC="$(mkG evpc)"; mkdir -p "$EPC/.claude"
printf 'evidence:\n  probe_timeout_s: 4\n' > "$EPC/.claude/forge-project.yml"
_EV_T="$(_evidence_probe_timeout "$EPC")"
: > "$CNT"
PATH="$WORK/pyshim:$PATH" _ev_probe_clean_tree "$EPC" >/dev/null 2>&1
PATH="$WORK/pyshim:$PATH" _ev_probe_git_state  "$EPC" >/dev/null 2>&1
[ "$(grep -c 'forge-project.yml' "$CNT" 2>/dev/null)" = 0 ] \
  && ok "T-EV-PROBE-TIMEOUT primed budget: probes re-parse no config (N11)" \
  || bad "T-EV-PROBE-TIMEOUT config re-parsed per child: $(grep -c 'forge-project.yml' "$CNT")"
_EV_T=""

# T-EV-COMMITTED / T-EV-NOBASE / T-EV-ANCESTRY-WRONGBRANCH / T-EV-ANCESTRY-RENAME
EC="$(mkG evc)"; BASE="$(git -C "$EC" rev-parse HEAD)"
anc="$(_ev_probe_baseline_ancestry "$EC" "$BASE")"
[ "$(_ev_grade "$anc")" = PASS ] || bad "T-EV-COMMITTED setup ancestry"
# no commit yet
[ "$(_ev_grade "$(_ev_probe_committed "$EC" "$BASE" PASS)")" = FAIL ] \
  && ok "T-EV-COMMITTED no commit -> FAIL" || bad "T-EV-COMMITTED no-commit"
# real commit
printf 'x\n' >> "$EC/seed.txt"; git -C "$EC" commit -aqm real
[ "$(_ev_grade "$(_ev_probe_committed "$EC" "$BASE" PASS)")" = PASS ] \
  && ok "T-EV-COMMITTED real commit -> PASS" || bad "T-EV-COMMITTED real"
# empty commit: >=1 commit but ZERO files (R12)
EE="$(mkG eve)"; EB="$(git -C "$EE" rev-parse HEAD)"
git -C "$EE" commit -q --allow-empty -m empty
r="$(_ev_probe_committed "$EE" "$EB" PASS)"
{ [ "$(_ev_grade "$r")" = FAIL ] && printf '%s' "$r" | grep -q 'files=0'; } \
  && ok "T-EV-COMMITTED --allow-empty -> FAIL (>=1 file required, R12)" || bad "T-EV-COMMITTED empty: $r"
# no baseline
[ "$(_ev_detail "$(_ev_probe_baseline_ancestry "$EC" '')")" = no-baseline ] \
  && ok "T-EV-NOBASE missing DISPATCH baseline -> UNKNOWN:no-baseline" || bad "T-EV-NOBASE"
# wrong branch: commit on a DIVERGED branch. `committed` alone would grade PASS (count=3 with
# a real delta) — ancestry is what catches it, and it POISONS committed to UNKNOWN.
EW="$(mkG evw)"; WB="$(git -C "$EW" rev-parse HEAD)"
git -C "$EW" checkout -q -b other "$WB~0"; git -C "$EW" checkout -q --detach "$WB"
git -C "$EW" checkout -q -B diverged "$WB"; git -C "$EW" commit -q --allow-empty -m d1
git -C "$EW" checkout -q -B main "$WB"; printf 'a\n' >> "$EW/seed.txt"; git -C "$EW" commit -aqm mainline
git -C "$EW" checkout -q diverged; printf 'b\n' >> "$EW/seed.txt"; git -C "$EW" commit -aqm div
WBASE="$(git -C "$EW" rev-parse main)"
wanc="$(_ev_probe_baseline_ancestry "$EW" "$WBASE")"
wcom="$(_ev_probe_committed "$EW" "$WBASE" "$(_ev_grade "$wanc")")"
{ [ "$(_ev_grade "$wanc")" = FAIL ] && [ "$(_ev_grade "$wcom")" = UNKNOWN ]; } \
  && ok "T-EV-ANCESTRY-WRONGBRANCH ancestry FAIL poisons committed to UNKNOWN (never green)" \
  || bad "T-EV-ANCESTRY-WRONGBRANCH anc=$wanc com=$wcom"
# benign RENAME: commits preserved, name changed -> ancestry PASS, committed PASS
ER="$(mkG evr)"; RB="$(git -C "$ER" rev-parse HEAD)"
printf 'c\n' >> "$ER/seed.txt"; git -C "$ER" commit -aqm work
git -C "$ER" branch -m renamed-branch
ranc="$(_ev_probe_baseline_ancestry "$ER" "$RB")"
rcom="$(_ev_probe_committed "$ER" "$RB" "$(_ev_grade "$ranc")")"
{ [ "$(_ev_grade "$ranc")" = PASS ] && [ "$(_ev_grade "$rcom")" = PASS ]; } \
  && ok "T-EV-ANCESTRY-RENAME rename preserves ancestry (no false positive)" \
  || bad "T-EV-ANCESTRY-RENAME anc=$ranc com=$rcom"

# T-EV-REPORT / T-EV-STALE-REPORT
EP="$(mkR evrep)"
for pair in "COMPLETE PASS" "FAILED FAIL" "PARTIAL FAIL" "VALIDATION_FAILED FAIL"; do
  set -- $pair
  ev_report "$EP" rp "$1"
  [ "$(_ev_grade "$(_ev_probe_report_consistent "$EP" rp '')")" = "$2" ] \
    && ok "T-EV-REPORT status=$1 -> $2" || bad "T-EV-REPORT $1"
done
ev_report "$EP" rp COMPLETE "Group 2: NOT COMMITTED"
r="$(_ev_probe_report_consistent "$EP" rp '')"
{ [ "$(_ev_grade "$r")" = FAIL ] && printf '%s' "$r" | grep -q not-committed-marker; } \
  && ok "T-EV-REPORT 'NOT COMMITTED' marker -> FAIL even with status COMPLETE" || bad "T-EV-REPORT marker: $r"
rm -f "$EP/.dev/proposals/rp/coder-report.md"
[ "$(_ev_detail "$(_ev_probe_report_consistent "$EP" rp '')")" = no-report ] \
  && ok "T-EV-REPORT missing report -> UNKNOWN:no-report" || bad "T-EV-REPORT missing"
# staleness: mtime strictly older than the stage's dispatch pending ts -> UNKNOWN, NEVER FAIL
ev_report "$EP" rp FAILED
touch -t 202001010000 "$EP/.dev/proposals/rp/coder-report.md"
[ "$(_ev_detail "$(_ev_probe_report_consistent "$EP" rp '2026-07-26T00:00:00Z')")" = stale-report ] \
  && ok "T-EV-STALE-REPORT report older than dispatch -> UNKNOWN:stale-report, never FAIL" \
  || bad "T-EV-STALE-REPORT"

# T-EV-CLEAN-TREE-UNTRACKED / T-EV-NONGIT (first assertion only; the observe-grade arm
# needs _ev_observe_grade, added in Group 5 — see coder-report.md)
ECT="$(mkG evct)"; printf 'stray\n' > "$ECT/stray.swp"
[ "$(_ev_probe_clean_tree "$ECT")" != "" ] && \
[ "$(_ev_detail "$(_ev_probe_clean_tree "$ECT")")" = tracked-clean ] \
  && ok "T-EV-CLEAN-TREE-UNTRACKED stray untracked file does NOT grade dirty" \
  || bad "T-EV-CLEAN-TREE-UNTRACKED untracked: $(_ev_probe_clean_tree "$ECT")"
printf 'edit\n' >> "$ECT/seed.txt"
[ "$(_ev_grade "$(_ev_probe_clean_tree "$ECT")")" = FAIL ] \
  && ok "T-EV-CLEAN-TREE-UNTRACKED a TRACKED edit does grade dirty" || bad "T-EV-CLEAN-TREE-UNTRACKED tracked"
# evidence-gated-completion Group 4 fix: mkR (tests/forge-bridge/run.sh:59) runs
# `git -C "$d" init -q`, so it is NOT a non-git root — a real non-git-repo probe here
# needs a directory outside any git work tree, which $WORK already is.
ENG="$WORK/evng-plain"; mkdir -p "$ENG"
[ "$(_ev_detail "$(_ev_probe_git_state "$ENG")")" = not-a-git-repo ] \
  && ok "T-EV-NONGIT non-git root -> UNKNOWN:not-a-git-repo" || bad "T-EV-NONGIT"

# T-EV-DISPATCH-BASELINE
EDB="$(mkG evdb)"
ev_dispatch_event "$EDB" db coding deadbeefcafe feat/x '2026-07-26T10:00:00Z'
b="$(_evidence_baseline "$EDB" db coding '2026-07-26T10:00:00Z')"
[ "$b" = "deadbeefcafe|feat/x" ] \
  && ok "T-EV-DISPATCH-BASELINE head/branch/pending_timestamp round-trip" || bad "T-EV-DISPATCH-BASELINE '$b'"
[ -z "$(_evidence_baseline "$EDB" db coding '2026-07-26T11:11:11Z')" ] \
  && ok "T-EV-DISPATCH-BASELINE a non-matching pending ts selects nothing (exact match only)" \
  || bad "T-EV-DISPATCH-BASELINE fuzzy match"

# T-EV-RERUN / T-EV-REDISPATCH-OPEN (+ the shared-fold standing guard)
ERR="$(mkR evrr)"; mkdir -p "$ERR/.dev/proposals/rr" "$ERR/.dev/forge-tmp"
cat > "$ERR/.dev/proposals/rr/forge-log.yml" <<'YML'
entries:
  - timestamp: "2026-07-26T09:00:00Z"
    stage: coding
    response: "FORGE_DONE: coding"
  - timestamp: "2026-07-26T10:00:00Z"
    stage: coding
    response: "FORGE_DONE: coding"
YML
printf 'EVIDENCE: pipeline=rr stage=coding pending_timestamp=2026-07-26T09:00:00Z committed=FAIL verdict=contradicted\n' >> "$ERR/.dev/forge-tmp/orchestrator-events.log"
printf 'EVIDENCE: pipeline=rr stage=coding pending_timestamp=2026-07-26T10:00:00Z committed=PASS verdict=ok\n'          >> "$ERR/.dev/forge-tmp/orchestrator-events.log"
_evidence_stage_record "$ERR" rr coding | grep -q 'pending_timestamp=2026-07-26T10:00:00Z' \
  && ok "T-EV-RERUN latest CLOSED entry by dispatch ts wins -> the clean re-run is selected" \
  || bad "T-EV-RERUN selected the wrong record"
# latest entry still OPEN -> UNKNOWN:stage-in-flight, no refusal
awk '/response: "FORGE_DONE: coding"/{n++} n==2{sub(/response: "FORGE_DONE: coding"/,"response: null")} {print}' \
  "$ERR/.dev/proposals/rr/forge-log.yml" > "$ERR/.dev/proposals/rr/forge-log.yml.new" \
  && mv "$ERR/.dev/proposals/rr/forge-log.yml.new" "$ERR/.dev/proposals/rr/forge-log.yml"
[ "$(_evidence_stage_record "$ERR" rr coding)" = "UNKNOWN:stage-in-flight" ] \
  && ok "T-EV-REDISPATCH-OPEN latest entry open -> UNKNOWN:stage-in-flight (no refusal)" \
  || bad "T-EV-REDISPATCH-OPEN: $(_evidence_stage_record "$ERR" rr coding)"
# Standing guard: the watcher-side fold this deliberately DIFFERS from must still exist.
grep -q 'closed_max_ts' "$ROOT/bin/forge-watch" \
  && ok "T-EV-RERUN watcher closed_max_ts fold still present (shared-spec obligation, 698eaea)" \
  || bad "T-EV-RERUN watcher fold refactored away — re-read _evidence_stage_record's contract"

echo "── EV Group 8: status Delivery section (T-EV-STATUS-LEGACY / T-EV-STATUS-SECTIONS) ──"
# _terminal_field's only dependency is _hygiene_file; _hygiene_write seeds the journal entry
# the renderer reads. Mirrors the suite's existing extraction idiom ($EVFNS above, $AVFNS at
# ACM §V) rather than widening either.
SFFNS="$WORK/sf-fns.sh"
sed -n '/^_hygiene_file()/,/^}$/p;/^_hygiene_write()/,/^}$/p;/^_terminal_field()/,/^}$/p;
        /^_context_file()/p;/^_status_file_name()/p;/^_render_status_file()/,/^}$/p' "$BRIDGE" > "$SFFNS"
# shellcheck disable=SC1090
. "$SFFNS"
cmd_infra_lock(){ :; }
SFR="$(mkR sfstatus)"
_resolve_project_root(){ printf '%s' "$SFR"; }
_session_or_sentinel(){ printf 'sfS'; }
SF="$SFR/.dev/forge-status.sfS.md"

# LEGACY: no terminal decision in the journal -> the Delivery section is entirely absent, and
# every pre-existing section still renders (nothing else about the legacy path is disturbed).
# (A literal pre-/post-diff byte comparison would need a frozen copy of the prior renderer
# embedded in this file to stay reproducible on a future checkout — brittle against any
# unrelated future edit to the same function — so this proves the same invariant structurally:
# the ONLY diff a no-evidence render can have from a legacy one is the Delivery section, and
# that section is verified fully absent below.)
_render_status_file
[ -s "$SF" ] || bad "T-EV-STATUS-LEGACY the renderer produced no status file (later assertions would be vacuous)"
grep -q '^## Delivery' "$SF" \
  && bad "T-EV-STATUS-LEGACY Delivery section emitted with no evidence" \
  || ok "T-EV-STATUS-LEGACY Delivery section omitted entirely when absent"
_sf_missing=""
for h in '# Forge Pipeline Status' '## Recent activity' '## Pending callbacks' '## Artifacts' '## Notes'; do
  grep -qF "$h" "$SF" || _sf_missing="$_sf_missing|$h"
done
[ -z "$_sf_missing" ] \
  && ok "T-EV-STATUS-LEGACY all pre-existing sections still render with no evidence present" \
  || bad "T-EV-STATUS-LEGACY missing sections: $_sf_missing"

# SECTIONS: seed a terminal decision, then confirm the documented headings appear in order as
# an ORDERED SUBSEQUENCE (not exact-list equality) — active-context-management's S1 inserts
# sections into this same renderer; an exact pin would go red on a legitimate insertion, and
# the cheapest fix would be to rewrite the assertion, destroying the property. A subsequence
# still proves "## Delivery" comes last, which is the invariant that matters.
export ID_target_session=sfS ID_target_incarnation=1
_hygiene_write "$SFR" terminal "" \
  "delivery_grade=committed-local merge_state=BRANCH_UNMERGED branch=feat/x head_sha=abc123def dirty_tracked=0 evidence_ack= evidence_at=2026-09-03T00:00:00Z" \
  >/dev/null 2>&1
_render_status_file
grep -q '^## Delivery' "$SF" && grep -q 'Delivery:  committed-local' "$SF" \
  && ok "T-EV-STATUS-SECTIONS Delivery section renders once a terminal decision exists" \
  || bad "T-EV-STATUS-SECTIONS Delivery section missing/wrong: $(grep -A2 '^## Delivery' "$SF")"
python3 - "$SF" <<'PY' && ok "T-EV-STATUS-SECTIONS documented headings appear in order (insertions allowed)" || bad "T-EV-STATUS-SECTIONS order violated"
import re,sys
# want[] reconciled against the renderer's ACTUAL headings (applier note, implementation.md
# Diff 11a): active-context-management's S4.1 already inserted 'Worker context' and 'Recent
# hygiene decisions' ahead of this feature; only the trailing 'Delivery' is contributed here.
want=['# Forge Pipeline Status','## Recent activity','## Pending callbacks',
      '## Worker context','## Recent hygiene decisions','## Artifacts','## Notes','## Delivery']
got=[l.rstrip() for l in open(sys.argv[1]) if re.match(r'^(# Forge Pipeline Status|## )',l)]
i=0
for h in got:
    if i < len(want) and h == want[i]: i += 1
assert i == len(want), "missing/out-of-order: got=%r want=%r stopped at %r" % (got, want, want[i:i+1])
PY
unset -f cmd_infra_lock
unset ID_target_session ID_target_incarnation

echo "── EV Group 9: EVIDENCE_ACK emit whitelist (T-EV-EMIT-BLOCKED) ──"
EVMR="$(mkR ev9emit)"
o=$( cd "$EVMR" && FORGE_WATCH_TRIGGER=0 "$BRIDGE" emit EVIDENCE --slug x 2>&1 ); rc=$?
{ [ "$rc" != 0 ] && printf '%s' "$o" | grep -q 'emit TYPE must be one of'; } \
  && ok "T-EV-EMIT-BLOCKED 'emit EVIDENCE' is refused (bridge-authored only, not on the whitelist)" \
  || bad "T-EV-EMIT-BLOCKED EVIDENCE rc=$rc o=$o"
( cd "$EVMR" && FORGE_WATCH_TRIGGER=0 "$BRIDGE" emit EVIDENCE_ACK --slug m1 reason=ok ) >/dev/null 2>&1 \
  && grep -q '^EVIDENCE_ACK: pipeline=m1 ' "$EVMR/.dev/forge-tmp/orchestrator-events.log" \
  && ok "T-EV-EMIT-BLOCKED EVIDENCE_ACK round-trips cmd_emit" || bad "T-EV-EMIT-BLOCKED ack"
# Standing guard: EVIDENCE_ACK must still be membership-testable in the whitelist source, and
# the BOGUS-rejection message must still name it.
grep -qE "(\||^| )EVIDENCE_ACK(\||\)| )" "$BRIDGE" \
  && ok "T-EV-EMIT-BLOCKED EVIDENCE_ACK present in the whitelist source" \
  || bad "T-EV-EMIT-BLOCKED EVIDENCE_ACK missing from whitelist source"
o=$( cd "$EVMR" && FORGE_WATCH_TRIGGER=0 "$BRIDGE" emit BOGUS --slug m1 2>&1 ); rc=$?
{ [ "$rc" != 0 ] && printf '%s' "$o" | grep -q 'EVIDENCE_ACK' && printf '%s' "$o" | grep -q "; got 'BOGUS'"; } \
  && ok "T-EV-EMIT-BLOCKED BOGUS rejection message names EVIDENCE_ACK" \
  || bad "T-EV-EMIT-BLOCKED bogus message: $o"

echo "── EV Group 9: gate + acknowledge (real tmux) ──"
# implementation.md §6.1's T-EV-ENFORCE-REFUSE/-OBSERVE-INERT/-ACK* read fixtures
# ($EOB/$EEN/$EACK/$EAS/$ENOOP/$ENS/$EBEV) that are never assigned anywhere in the document —
# the same "fixtures never defined" plan-authoring defect already recorded for
# T-EV-CB-NEUTRAL/T-EV-ARTIFACT (coder-report.md, Group 5/7). Rather than guess the intended
# shape, this reuses two ALREADY-ESTABLISHED, in-file idioms instead: the manual
# forge-log.yml + EVIDENCE-line construction T-EV-RERUN already uses to drive
# _evidence_stage_record without a real coding dispatch+callback cycle, and the real-tmux
# verify/DONE + verify-decision flow HYG §V already uses (vclean/hygv1-log/hygv1-cb). Each
# slug below is independent and journal-isolated by a full `.dev` wipe between them, mirroring
# HYG §V's `vclean`, because the hygiene journal is one file PER SESSION+INCARNATION, shared
# across every slug run in it.
if command -v tmux >/dev/null 2>&1; then
  GV9S="fbev9-$$"
  GV9C="$(mkR ev9)"
  git -C "$GV9C" config user.email t@t; git -C "$GV9C" config user.name t
  git -C "$GV9C" branch -M main 2>/dev/null
  printf 'seed\n' > "$GV9C/seed.txt"; git -C "$GV9C" add -A; git -C "$GV9C" commit -qm seed
mk_session "$GV9S" 220 50 "$GV9C"
  GV9INC="$(tmux display-message -p -t "$GV9S:0.0" '#{session_created}')"
  sleep 1
  GV9EV="$GV9C/.dev/forge-tmp/orchestrator-events.log"
  GV9ENF="FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=enforce"
  gv9clean(){ rm -rf "$GV9C/.dev"; mkdir -p "$GV9C/.dev/proposals" "$GV9C/.dev/forge-tmp/callbacks"; GV9EV="$GV9C/.dev/forge-tmp/orchestrator-events.log"; }
  gv9term(){ ID_target_session="$GV9S" ID_target_incarnation="$GV9INC" _terminal_state "$GV9C"; }
  gv9field(){ ID_target_session="$GV9S" ID_target_incarnation="$GV9INC" _terminal_field "$GV9C" "$1"; }
  # Seed a coding-stage EVIDENCE record with committed=FAIL/verdict=contradicted, then a real
  # verify/DONE callback + CLEAR report for <slug>, and print "<callback_id> <pending_ts>".
  gv9_seed_contradiction() {   # <slug>
    local slug="$1"
    mkdir -p "$GV9C/.dev/proposals/$slug"
    printf 'entries:\n  - timestamp: "2026-09-03T00:00:00Z"\n    stage: coding\n    response: "FORGE_DONE: coding"\n' \
      > "$GV9C/.dev/proposals/$slug/forge-log.yml"
    printf 'EVIDENCE: pipeline=%s stage=coding worker=codex-a callback_id=cb-seed pending_timestamp=2026-09-03T00:00:00Z session=%s incarnation=%s git-state=PASS baseline-ancestry=PASS committed=FAIL clean-tree=PASS report-consistent=UNKNOWN tests=claim:UNKNOWN verdict=contradicted artifact=seed.yaml\n' \
      "$slug" "$GV9S" "$GV9INC" >> "$GV9EV"
  }
  gv9_verify_callback() {   # <slug> -> sets gv9_cbid / gv9_pt
    local slug="$1"
    run_in_pane "$GV9S:0.1" "gv9-$slug-log" "( cd $GV9C && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug $slug --stage verify --from claude --to codex-a --prompt p )"
    tmux send-keys -t "$GV9S:0.2" C-c 2>/dev/null; sleep 0.3
    run_in_pane "$GV9S:0.3" "gv9-$slug-cb" "( cd $GV9C && $GV9ENF $BRIDGE callback --slug $slug --stage verify --status DONE --worker codex-a --message ok --quiet )"
    local cb="$GV9C/.dev/forge-tmp/callbacks/$slug-verify.$GV9S.$GV9INC.callback"
    gv9_cbid="$(grep '^callback_id:' "$cb" 2>/dev/null | awk '{print $2}')"
    gv9_pt="$(grep '^selected_pending_timestamp:' "$cb" 2>/dev/null | sed 's/^selected_pending_timestamp:[[:space:]]*//; s/^\"//; s/\"$//')"
    [ -n "$gv9_cbid" ] && [ -n "$gv9_pt" ] || bad "EV Group 9 setup: callback id/ts extraction failed for $slug"
    mkdir -p "$GV9C/.dev/qa/$slug"
    printf 'verdict: CLEAR\nsummary: ok\n' > "$GV9C/.dev/qa/$slug/verification-report.yaml"
  }

  # ── T-EV-OBSERVE-INERT: FORGE_EVIDENCE_MODE unset (default observe) — records +
  # renders, refuses NOTHING, even with a real committed=FAIL contradiction present. ──
  gv9clean; gv9_seed_contradiction ev9o; gv9_verify_callback ev9o
  run_in_pane "$GV9S:0.1" gv9-obs "( cd $GV9C && $GV9ENF $BRIDGE verify-decision --slug ev9o --callback-id $gv9_cbid --pending-timestamp \"$gv9_pt\" )"
  { [ "$(rc_of gv9-obs)" = 0 ] && out_of gv9-obs | grep -q '^EVIDENCE_OBSERVED slug=ev9o' \
      && out_of gv9-obs | grep -q 'verdict=contradicted' \
      && grep -q '^EVIDENCE: .*pipeline=ev9o stage=verify.*verdict=contradicted' "$GV9EV"; } \
    && ok "T-EV-OBSERVE-INERT observe records verdict=contradicted and refuses NOTHING" \
    || bad "T-EV-OBSERVE-INERT rc=$(rc_of gv9-obs) $(out_of gv9-obs | tail -3)"

  # ── T-EV-ENFORCE-REFUSE + T-EV-ACK-EMPTY + T-EV-ACK + T-EV-JOURNAL-WS: same shape,
  # FORGE_EVIDENCE_MODE=enforce this time, on a fresh slug. ──
  gv9clean; gv9_seed_contradiction ev9r; gv9_verify_callback ev9r
  GV9TERM_BEFORE="$(gv9term)"
  GV9J="$GV9C/.dev/forge-hygiene.$GV9S.$GV9INC.yml"
  GV9J_BEFORE="$(shasum -a 256 "$GV9J" 2>/dev/null | awk '{print $1}')"
  run_in_pane "$GV9S:0.1" gv9-enf "( cd $GV9C && $GV9ENF FORGE_EVIDENCE_MODE=enforce $BRIDGE verify-decision --slug ev9r --callback-id $gv9_cbid --pending-timestamp \"$gv9_pt\" )"
  { [ "$(rc_of gv9-enf)" = 1 ] && out_of gv9-enf | grep -q 'REFUSED: evidence contradicts' \
      && [ "$(gv9term)" = "$GV9TERM_BEFORE" ] \
      && [ "$(shasum -a 256 "$GV9J" 2>/dev/null | awk '{print $1}')" = "$GV9J_BEFORE" ]; } \
    && ok "T-EV-ENFORCE-REFUSE enforce refuses; terminal state AND journal unchanged" \
    || bad "T-EV-ENFORCE-REFUSE rc=$(rc_of gv9-enf) $(out_of gv9-enf | tail -3)"
  o="$(out_of gv9-enf)"
  { printf '%s' "$o" | grep -q 'contradiction:' && printf '%s' "$o" | grep -q 'command run:' \
      && printf '%s' "$o" | grep -q 'remedy:'; } \
    && ok "T-EV-ENFORCE-REFUSE names the class, the command run, and the remedy" \
    || bad "T-EV-ENFORCE-REFUSE message incomplete: $o"
  run_in_pane "$GV9S:0.1" gv9-ackempty "( cd $GV9C && $GV9ENF FORGE_EVIDENCE_MODE=enforce $BRIDGE verify-decision --slug ev9r --callback-id $gv9_cbid --pending-timestamp \"$gv9_pt\" --acknowledge-evidence '' )"
  [ "$(rc_of gv9-ackempty)" = 1 ] \
    && ok "T-EV-ACK-EMPTY empty reason is rc 1" || bad "T-EV-ACK-EMPTY rc=$(rc_of gv9-ackempty)"
  run_in_pane "$GV9S:0.1" gv9-ack "( cd $GV9C && $GV9ENF FORGE_EVIDENCE_MODE=enforce $BRIDGE verify-decision --slug ev9r --callback-id $gv9_cbid --pending-timestamp \"$gv9_pt\" --acknowledge-evidence 'operator accepts this run' )"
  { [ "$(rc_of gv9-ack)" = 0 ] && out_of gv9-ack | grep -q '^EVIDENCE_ACKNOWLEDGED slug=ev9r' \
      && [ "$(gv9field evidence_ack)" = 1 ] \
      && grep -q '^EVIDENCE_ACK: pipeline=ev9r ' "$GV9EV" \
      && [ "$(gv9term)" = terminal-cleanup ]; } \
    && ok "T-EV-ACK acknowledged contradiction proceeds; evidence_ack=1 + EVIDENCE_ACK recorded" \
    || bad "T-EV-ACK rc=$(rc_of gv9-ack) term=$(gv9term) ack=$(gv9field evidence_ack) $(out_of gv9-ack | tail -3)"
  { [ -n "$(gv9field evidence_ack_reason)" ] && printf '%s' "$(gv9field evidence_ack_reason)" | grep -q '_' \
      && [ -n "$(gv9field delivery_grade)" ] && [ -n "$(gv9field evidence_at)" ]; } \
    && ok "T-EV-JOURNAL-WS spaced ack reason is sanitized; delivery_grade/evidence_at round-trip" \
    || bad "T-EV-JOURNAL-WS reason=$(gv9field evidence_ack_reason)"

  # ── T-EV-ACK-NOOP: a CLEAN slug (no seeded contradiction) — the escape is inert and
  # cannot downgrade a clean run. ──
  gv9clean
  # 77b P31: verify-decision's new constraint-ledger check (Step 86) runs unconditionally,
  # and this fixture predates it — without a ledger here, a MISSING one is itself a fresh
  # contradiction under FORGE_EVIDENCE_MODE=enforce, which is exactly what this test exists
  # to prove does NOT happen. Same treatment T-PROMPT-RENDER needed at Step 34.
  mkdir -p "$GV9C/.dev/proposals/ev9c"
  cat > "$GV9C/.dev/proposals/ev9c/constraints.yml" <<'YML'
schema: forge-constraints/1
constraints: []
none_recorded_reason: "T-EV-ACK-NOOP fixture — no operator constraints for this probe"
YML
  run_in_pane "$GV9S:0.1" gv9c-log "( cd $GV9C && FORGE_WATCH_TRIGGER=0 $BRIDGE log --slug ev9c --stage verify --from claude --to codex-a --prompt p )"
  tmux send-keys -t "$GV9S:0.2" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$GV9S:0.3" gv9c-cb "( cd $GV9C && $GV9ENF $BRIDGE callback --slug ev9c --stage verify --status DONE --worker codex-a --message ok --quiet )"
  GV9CCB="$GV9C/.dev/forge-tmp/callbacks/ev9c-verify.$GV9S.$GV9INC.callback"
  gv9c_cbid="$(grep '^callback_id:' "$GV9CCB" | awk '{print $2}')"
  gv9c_pt="$(grep '^selected_pending_timestamp:' "$GV9CCB" | sed 's/^selected_pending_timestamp:[[:space:]]*//; s/^\"//; s/\"$//')"
  mkdir -p "$GV9C/.dev/qa/ev9c"; printf 'verdict: CLEAR\nsummary: ok\n' > "$GV9C/.dev/qa/ev9c/verification-report.yaml"
  run_in_pane "$GV9S:0.1" gv9c-noop "( cd $GV9C && $GV9ENF FORGE_EVIDENCE_MODE=enforce $BRIDGE verify-decision --slug ev9c --callback-id $gv9c_cbid --pending-timestamp \"$gv9c_pt\" --acknowledge-evidence 'nothing to see' )"
  { [ "$(rc_of gv9c-noop)" = 0 ] && out_of gv9c-noop | grep -q 'NOTE: --acknowledge-evidence ignored' \
      && [ -z "$(gv9field evidence_ack)" ] && [ "$(gv9term)" = terminal-cleanup ]; } \
    && ok "T-EV-ACK-NOOP no contradiction -> ack is inert, no evidence_ack recorded" \
    || bad "T-EV-ACK-NOOP rc=$(rc_of gv9c-noop) $(out_of gv9c-noop | tail -3)"

  tmux kill-session -t "$GV9S" 2>/dev/null
else
  echo "  (skip EV Group 9: tmux unavailable)"
fi

echo "── SEND-MAX §54: cmd_send payload ceiling (real tmux + tmux invocation spy) ──"
# Issue #54: a ~3-4KB `send --force` was delivered TRUNCATED (front dropped, tail kept) while
# the sender saw a normal HYGIENE ... SEND_CONTINUATION success line. `tmux send-keys -l`
# returns rc 0 whether or not the receiving TUI accepted the whole payload, and cmd_send
# printed its success line BEFORE attempting delivery. The fix refuses over-length payloads
# ahead of the hook, the bookkeeping, the success line and any keystroke.
#
# These cases assert against CAPTURED TMUX INVOCATIONS, not just exit codes: a `tmux` shim on
# the pane's PATH appends every invocation to a log and then execs the real binary. "No
# keystroke" is therefore a positive observation, not an inference from rc.
if command -v tmux >/dev/null 2>&1; then
  SMS="fbsendmax-$$"
  export DEV_DIR=".dev"
  SMC="$(mkR sendmax)"
mk_session "$SMS" 220 50 "$SMC"
  SMINC="$(tmux display-message -p -t "$SMS:0.0" '#{session_created}')"
  sleep 1
  SMJ="$SMC/.dev/forge-hygiene.$SMS.$SMINC.yml"
  SMEV="$SMC/.dev/forge-tmp/orchestrator-events.log"
  SMSPYDIR="$WORK/sendmax-bin"; mkdir -p "$SMSPYDIR"
  SMSPY="$WORK/sendmax-tmux.log"; : > "$SMSPY"
  SMREALTMUX="$(command -v tmux)"
  {
    echo '#!/bin/bash'
    echo "printf '%s\\n' \"\$*\" >> '$SMSPY'"
    echo "exec '$SMREALTMUX' \"\$@\""
  } > "$SMSPYDIR/tmux"
  chmod +x "$SMSPYDIR/tmux"

  # Fixtures. SMBIG is the reported repro size (3400 bytes) and carries a marker so the
  # worker pane can be checked for the payload directly. SMMB is UNDER the 2048 ceiling in
  # CHARACTERS (1117) but OVER it in BYTES (2217) — the byte-vs-character case.
  SMBIG="$WORK/sm-big.txt";   python3 -c "import sys; sys.stdout.write('SENDMAX_BIG_MARKER'+'A'*3382)" > "$SMBIG"
  SMMB="$WORK/sm-mb.txt";     python3 -c "import sys; sys.stdout.write('SENDMAX_MB_MARKER'+'é'*1100)" > "$SMMB"
  SMSHORT="$WORK/sm-short.txt"; printf '%s' 'SENDMAX_SHORT_MARKER' > "$SMSHORT"
  SM100="$WORK/sm-100.txt";   python3 -c "import sys; sys.stdout.write('B'*100)" > "$SM100"
  [ "$(wc -c < "$SMBIG" | tr -d ' ')" = 3400 ] && [ "$(wc -c < "$SMMB" | tr -d ' ')" = 2217 ] \
    && ok "T-SENDMAX-FIXTURES repro payload is 3400 bytes; multibyte payload is 2217 bytes / 1117 chars" \
    || bad "T-SENDMAX-FIXTURES big=$(wc -c < "$SMBIG") mb=$(wc -c < "$SMMB")"

  # sm_script <name> <payload-file> <env-assignments|""> <send-arg...> — emits a runnable
  # script and echoes its path. A script file (rather than an inline run_in_pane string) is
  # required because run_in_pane's command may not contain unescaped double quotes and these
  # payloads are long quoted strings.
  sm_script(){
    local name="$1" pf="$2" envline="$3"; shift 3
    local sh="$WORK/sm-$name.sh" a
    {
      echo '#!/bin/bash'
      echo "cd '$SMC' || exit 90"
      echo "export PATH='$SMSPYDIR':\$PATH"
      echo 'export FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe'
      [ -n "$envline" ] && echo "export $envline"
      echo "PAYLOAD=\"\$(cat '$pf')\""
      printf 'exec %s send' "$BRIDGE"
      for a in "$@"; do printf ' %s' "$a"; done
      printf ' "$PAYLOAD"\n'
    } > "$sh"
    printf '%s' "$sh"
  }
  sm_run(){   # sm_run <name> <script-path> — truncates the spy log, then runs in pane 0
    : > "$SMSPY"
    run_in_pane "$SMS:0.0" "$1" "bash $2"
  }
  sm_sk(){      grep -c 'send-keys' "$SMSPY" 2>/dev/null | tr -d ' \n'; }
  sm_sk_text(){ grep -n 'send-keys .* -l ' "$SMSPY" 2>/dev/null | head -1 | cut -d: -f1; }
  sm_sk_enter(){ grep -n 'send-keys .*[[:space:]]Enter$' "$SMSPY" 2>/dev/null | head -1 | cut -d: -f1; }
  sm_ev_cont(){ grep -c 'SEND_CONTINUATION' "$SMEV" 2>/dev/null | tr -d ' \n'; }
  sm_gen(){     ID_target_session="$SMS" ID_target_incarnation="$SMINC" _hygiene_current_gen "$SMC" "$1"; }
  smdel(){   # smdel <worker> <field>
    python3 - "$SMJ" "$1" "$2" <<'PY'
import sys,yaml,os
try: d=(yaml.safe_load(open(sys.argv[1])) or {}) if os.path.exists(sys.argv[1]) else {}
except Exception: d={}
w=(d.get("workers") or {}).get(sys.argv[2]) or {}
print((w.get("delivery") or {}).get(sys.argv[3]) or "")
PY
  }
  sm_pane_has(){   # sm_pane_has <pane> <needle>
    local captured; captured="$(tmux capture-pane -p -S - -t "$SMS:0.$1" 2>/dev/null | tr -d '\n')" || return 1
    case "$captured" in *"$2"*) return 0 ;; *) return 1 ;; esac
  }

  # ── T5/T6 (D2/D1 must-not-break): a normal short send is completely unaffected. ──
  run_in_pane "$SMS:0.0" sm-log1 "( cd $SMC && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug sm1 --stage adhoc --from claude --to codex-a --prompt p )"
  sm_run sm-short "$(sm_script short "$SMSHORT" '' codex-a)"
  if [ "$(rc_of sm-short)" = 0 ] && out_of sm-short | grep -q 'SEND_CONTINUATION' \
     && [ "$(smdel codex-a state)" = delivered ] && [ "$(smdel codex-a kind)" = send ]; then
    ok "T-SENDMAX-SHORT-OK short send still succeeds, still emits SEND_CONTINUATION, still marks delivered"
  else
    bad "T-SENDMAX-SHORT-OK rc=$(rc_of sm-short) state='$(smdel codex-a state)' kind='$(smdel codex-a kind)'"
  fi
  smt="$(sm_sk_text)"; sme="$(sm_sk_enter)"
  if [ "$(sm_sk)" = 2 ] && [ -n "$smt" ] && [ -n "$sme" ] && [ "$smt" -lt "$sme" ]; then
    ok "T-SENDMAX-TWO-EVENT success path still issues two distinct send-keys: literal text, then a standalone Enter"
  else
    bad "T-SENDMAX-TWO-EVENT send-keys=$(sm_sk) text_line='$smt' enter_line='$sme'"
  fi
  tmux send-keys -t "$SMS:0.3" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$SMS:0.3" sm1-close "( cd $SMC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug sm1 --stage adhoc --status DONE --worker codex-a --message d --quiet )"

  # ── T1/T2/T3/T8/T9: the reported repro size on the DEFAULT path, no env var set. ──
  sm_gen_before="$(sm_gen codex-a)"; sm_ev_before="$(sm_ev_cont)"
  sm_state_before="$(smdel codex-a state)"
  run_in_pane "$SMS:0.0" sm-log2 "( cd $SMC && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug sm2 --stage adhoc --from claude --to codex-a --prompt p )"
  sm_run sm-big "$(sm_script big "$SMBIG" '' codex-a)"
  [ "$(rc_of sm-big)" = 1 ] && [ "$(sm_sk)" = 0 ] && ! sm_pane_has 3 SENDMAX_BIG_MARKER \
    && ok "T-SENDMAX-REFUSE 3400-byte payload exits non-zero and issues ZERO send-keys (T1)" \
    || bad "T-SENDMAX-REFUSE rc=$(rc_of sm-big) send-keys=$(sm_sk)"
  out_of sm-big | grep -q '3400 bytes' && out_of sm-big | grep -q '2048 bytes' \
    && ok "T-SENDMAX-DEFAULT-REPRO the DEFAULT path (no FORGE_SEND_MAX_BYTES set) refuses the reported repro size at 2048 (T8)" \
    || bad "T-SENDMAX-DEFAULT-REPRO $(out_of sm-big | head -2 | tr '\n' ' ')"
  { ! out_of sm-big | grep -q 'SEND_CONTINUATION'; } && [ "$(sm_ev_cont)" = "$sm_ev_before" ] \
    && ok "T-SENDMAX-NO-FALSE-SUCCESS refusal prints no SEND_CONTINUATION and records no HYGIENE_DECISION SEND_CONTINUATION event (T2)" \
    || bad "T-SENDMAX-NO-FALSE-SUCCESS stderr/event leak: events ${sm_ev_before} -> $(sm_ev_cont)"
  out_of sm-big | grep -q 'SEND REFUSED' && out_of sm-big | grep -q '.dev/forge-tmp' \
    && out_of sm-big | grep -q 'FORGE_SEND_MAX_BYTES' \
    && ok "T-SENDMAX-ACTIONABLE refusal names the measured length, the ceiling, the knob and the write-to-file workaround (T3)" \
    || bad "T-SENDMAX-ACTIONABLE $(out_of sm-big | head -3 | tr '\n' ' ')"
  [ "$(sm_gen codex-a)" = "$sm_gen_before" ] && [ "$(smdel codex-a state)" = "$sm_state_before" ] \
    && [ "$(smdel codex-a state)" != attempting ] \
    && ok "T-SENDMAX-NO-STATE refusal advances no generation and writes no attempting delivery record (T9)" \
    || bad "T-SENDMAX-NO-STATE gen ${sm_gen_before} -> $(sm_gen codex-a) state ${sm_state_before} -> $(smdel codex-a state)"

  # ── T4: --force is the path in the incident report and does NOT bypass the ceiling. ──
  sm_run sm-force "$(sm_script force "$SMBIG" '' --force codex-a)"
  [ "$(rc_of sm-force)" = 1 ] && [ "$(sm_sk)" = 0 ] && out_of sm-force | grep -q 'SEND REFUSED' \
    && { ! out_of sm-force | grep -q 'SEND_CONTINUATION'; } \
    && ok "T-SENDMAX-FORCE --force does not bypass the ceiling: refused, zero send-keys (T4)" \
    || bad "T-SENDMAX-FORCE rc=$(rc_of sm-force) send-keys=$(sm_sk)"

  # ── T7: the ceiling is configurable under the named contract, both directions. ──
  run_in_pane "$SMS:0.0" sm-log3 "( cd $SMC && FORGE_WATCH_TRIGGER=0 $PBRIDGE log --slug sm3 --stage adhoc --from claude --to codex-a --prompt p )"
  sm_run sm-raise "$(sm_script raise "$SMBIG" 'FORGE_SEND_MAX_BYTES=8192' codex-a)"
  sm_raise_sk="$(sm_sk)"
  tmux send-keys -t "$SMS:0.3" C-c 2>/dev/null; sleep 0.3
  sm_run sm-lower "$(sm_script lower "$SM100" 'FORGE_SEND_MAX_BYTES=64' --force codex-a)"
  if [ "$(rc_of sm-raise)" = 0 ] && [ "$sm_raise_sk" -ge 2 ] \
     && [ "$(rc_of sm-lower)" = 1 ] && out_of sm-lower | grep -q 'ceiling is 64 bytes'; then
    ok "T-SENDMAX-CONFIGURABLE FORGE_SEND_MAX_BYTES=8192 admits 3400 bytes; =64 refuses 100 bytes (T7)"
  else
    bad "T-SENDMAX-CONFIGURABLE raise rc=$(rc_of sm-raise) sk=$sm_raise_sk / lower rc=$(rc_of sm-lower)"
  fi
  run_in_pane "$SMS:0.3" sm3-close "( cd $SMC && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug sm3 --stage adhoc --status DONE --worker codex-a --message d --quiet )"

  # ── T7b: invalid values normalize UP to the default, never to "disabled". A typo must not
  # silently restore the silent-truncation bug. ──
  sm_bad_ok=1
  for sm_bad in EMPTY abc 0; do
    case "$sm_bad" in EMPTY) sm_env='FORGE_SEND_MAX_BYTES=' ;; *) sm_env="FORGE_SEND_MAX_BYTES=$sm_bad" ;; esac
    sm_run "sm-bad-$sm_bad" "$(sm_script "bad-$sm_bad" "$SMBIG" "$sm_env" --force codex-a)"
    { [ "$(rc_of "sm-bad-$sm_bad")" = 1 ] && [ "$(sm_sk)" = 0 ] \
        && out_of "sm-bad-$sm_bad" | grep -q 'ceiling is 2048 bytes'; } \
      || { sm_bad_ok=0; bad "T-SENDMAX-INVALID-FALLBACK '$sm_bad' rc=$(rc_of "sm-bad-$sm_bad") sk=$(sm_sk)"; }
  done
  [ "$sm_bad_ok" = 1 ] && ok "T-SENDMAX-INVALID-FALLBACK empty/abc/0 each fall back to 2048 and still refuse; no value disables the guard (T7b)"

  # ── T10: BYTES, not characters. 1117 characters, 2217 bytes. ──
  sm_run sm-mb "$(sm_script mb "$SMMB" '' --force codex-a)"
  [ "$(rc_of sm-mb)" = 1 ] && [ "$(sm_sk)" = 0 ] && out_of sm-mb | grep -q '2217 bytes' \
    && ok "T-SENDMAX-BYTES a 1117-character / 2217-byte payload is refused — the ceiling counts bytes (T10)" \
    || bad "T-SENDMAX-BYTES rc=$(rc_of sm-mb) sk=$(sm_sk) $(out_of sm-mb | head -1)"

  tmux send-keys -t "$SMS:0.3" C-c 2>/dev/null; sleep 0.3
  tmux kill-session -t "$SMS" 2>/dev/null
else
  echo "  (skip SEND-MAX §54: tmux unavailable)"
fi

echo "── #27 residual A: the 'unknown' legacy sentinel (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  # r1 · BLOCK-LOCAL SESSION (the ACM §D idiom): every earlier real-tmux section kills
  # its own session, so $DS is dead at this insertion point and is rebuilt here. The
  # suite's EXIT trap already covers "${DS:-none}", so an aborted run cannot leak it.
  DS="fbunk-$$"; UNKR="$(mkR unkroot)"
  mk_session "$DS" 220 50 "$UNKR"
  sleep 1
  # DSINC: this session's own `session_created`. The producer stamps exactly this value
  # into a row's `incarnation:` at the same moment it stamps `session: unknown`
  # (bin/forge-bridge:418 is unconditional; :417 charset-gates the name), and tmux
  # PRESERVES session_created across `rename-session` — which is the diagnosis's own
  # rename-transition, and the identity shape QA measured for CRIT-1.
  DSINC="$(tmux display-message -p -t "$DS:0.0" '#{session_created}')"
  UNKENV="FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe"

  # unk_fixture <slug> <session-value> [to] — ONE pending row, response: null, in BOTH
  # the summary log (which has_pending_log_for and stall-check-status read) and the
  # per-pipeline log (which the orphan guard and log-response read). printf heredocs,
  # DELIBERATELY: these model the "pre-2026-07-11 fixture row read by today's binary"
  # transition the diagnosis names, and a row that went through cmd_log could not carry
  # an arbitrary session value anyway.
  # R3/QA MIN-3: the 4th argument is the row's `incarnation:`, defaulting to EMPTY.
  # BOTH columns are live and BOTH are covered, which is why this is a parameter and not a
  # replacement. EMPTY is the legacy shape the diagnosis and problem-statement are about —
  # still mintable today by the no-tmux unique-root-candidate arm — and it is the shape QA
  # MAJ-1 turned into a hard refusal. NON-EMPTY is the only shape the diagnosed producer can
  # emit: `bin/forge-bridge:418` stamps ID_host_incarnation unconditionally while `:417`
  # charset-gates ID_host_session, so a live `session: unknown` row always carries an
  # incarnation. R2's central supersede test asserted against the shape the binary CANNOT
  # mint, which is how CRIT-1 survived two rounds green.
  # With no 4th argument the emitted bytes are UNCHANGED, so every T-UNK-* fixture below
  # that predates R3 is byte-identical to R2's.
  unk_fixture(){
    local slug="$1" sess="$2" to="${3:-claude-opus}" inc="${4:-}" incval=""
    [ -n "$inc" ] && incval=" \"$inc\""
    mkdir -p "$UNKR/.dev/proposals/$slug"
    printf 'entries:\n\n  - timestamp: "2026-07-01T00:00:00Z"\n    stage: fix-code\n    from: claude\n    to: %s\n    session: %s\n    incarnation:%s\n    prompt: "p"\n    response: null\n    files: []\n' "$to" "$sess" "$incval" > "$UNKR/.dev/proposals/$slug/forge-log.yml"
    printf 'entries:\n\n  - timestamp: "2026-07-01T00:00:00Z"\n    pipeline: %s\n    stage: fix-code\n    from: claude\n    to: %s\n    session: %s\n    incarnation:%s\n    response: null\n' "$slug" "$to" "$sess" "$incval" > "$UNKR/.dev/forge-log.yml"
  }

  # ── T-UNK-HOOK ─────────────────────────────────────────────────────────────────
  # THE TEST-DESIGN HAZARD, recorded so nobody "simplifies" this into a test that
  # proves nothing: the HOOK BLOCKED symptom requires a SESSION-IDENTITY TRANSITION.
  # A test shaped "log an unknown row, then send from the same session" PASSES ON
  # BROKEN CODE — `send` is host-pane (:2911) and require_identity's pane precondition
  # refuses first with "requires a live forge session", so the hook at :2980-2989 is
  # never reached. The row must be a FIXTURE carrying a different (here: sentinel)
  # session, read back by this live one. Note also :2984 had ZERO coverage before this.
  # H6 (diagnosis): the incarnation skip at :2657-2661 emits a BYTE-IDENTICAL HOOK
  # BLOCKED through the same negated caller at :2983 — the fixtures carry an EMPTY
  # incarnation so that path cannot mask this one.
  unk_fixture unkhook unknown
  run_in_pane "$DS:0.0" unkhook "( cd $UNKR && $UNKENV $BRIDGE send claude-opus hello-unknown )"
  { [ "$(rc_of unkhook)" = 0 ] && ! out_of unkhook | grep -q 'HOOK BLOCKED'; } \
    && ok "T-UNK-HOOK a 'session: unknown' pending reads as LEGACY — the send is not blocked" \
    || bad "T-UNK-HOOK rc=$(rc_of unkhook) $(out_of unkhook | tr '\n' ' ')"

  # NEGATIVE CONTROL, in the same test by design: an identical row stamped with a
  # DIFFERENT, NAMED session from the SAME sender MUST still block. Without it the fix
  # could pass by making every row legacy, which would delete the guard outright.
  unk_fixture unkhook2 forge-other
  run_in_pane "$DS:0.0" unkhook2 "( cd $UNKR && $UNKENV $BRIDGE send claude-opus hello-named )"
  { [ "$(rc_of unkhook2)" != 0 ] && out_of unkhook2 | grep -q 'HOOK BLOCKED'; } \
    && ok "T-UNK-HOOK negative control: a NAMED foreign session still blocks" \
    || bad "T-UNK-HOOK negative control rc=$(rc_of unkhook2) $(out_of unkhook2 | tr '\n' ' ')"
  rm -f "$UNKR/.dev/forge-log.yml"

  # ── T-UNK-PRODUCER ─────────────────────────────────────────────────────────────
  # P2 admission requires a resolved session before any new pending row. Legacy
  # unknown-session rows above still need their recovery behavior, but this
  # producer must no longer create one even while the H9 identity gap remains.
  UNKBAD="fbunk+bad-$$"
  tmux new-session -d -s "$UNKBAD" -x 200 -y 50 -c "$UNKR" -e FORGE_LAYOUT=2 "${FORGE_PARENT_ENV[@]}" 2>/dev/null
  if tmux has-session -t "$UNKBAD" 2>/dev/null; then
    # Round 5 B6: this test pins session admission, not the plan check, so its row uses a REGISTERED
    # stage (never plan-checked) and runs under the enforce default with no override.
    run_in_pane "$UNKBAD:0.0" unkprod "( cd $UNKR && $UNKENV $BRIDGE log --slug unkprod --stage review --from claude --to codex-a --prompt p )"
    { [ "$(rc_of unkprod)" != 0 ] \
      && out_of unkprod | grep -q INVALID_SESSION \
      && [ ! -e "$UNKR/.dev/proposals/unkprod/forge-log.yml" ]; } \
      && ok "T-UNK-PRODUCER P2 admission rejects unresolved session before pending creation" \
      || bad "T-UNK-PRODUCER rc=$(rc_of unkprod) $(out_of unkprod | tr '\n' ' ')"

    # ── T-UNK-SIG ────────────────────────────────────────────────────────────────
    # Named SEPARATELY so it cannot be trimmed away with the case above. It pins the H9
    # state/value gap as an OBSERVED FACT even though H9 is deliberately NOT fixed here
    # (it is a class fix touching every host-session/host-degrade command; the diagnosis
    # records it as the deeper cause and explicitly NOT the fix site). Admission
    # prevents new rows; the earlier tests retain historical-row coverage.
    run_in_pane "$UNKBAD:0.0" unksig "( cd $UNKR && $UNKENV $BRIDGE identity )"
    { out_of unksig | grep -q 'identity_state=MATCH' \
      && out_of unksig | grep -q 'target_session=none'; } \
      && ok "T-UNK-SIG the H9 gap is live: identity_state=MATCH alongside target_session=none" \
      || bad "T-UNK-SIG $(out_of unksig | tr '\n' ' ')"
    tmux kill-session -t "$UNKBAD" 2>/dev/null
  else
    bad "T-UNK-PRODUCER/T-UNK-SIG could not create an invalid-named tmux session"
  fi
  rm -rf "$UNKR/.dev/proposals/unkprod"

  # ── T-UNK-CLOSE (:4104) ────────────────────────────────────────────────────────
  # Base behaviour: ERR_NO_MATCH:--to=claude-opus --stage=fix-code — UNCLOSEABLE.
  unk_fixture unkclose unknown
  run_in_pane "$DS:0.0" unkclose "( cd $UNKR && $UNKENV $BRIDGE log-response --slug unkclose --to claude-opus --stage fix-code --response done )"
  { [ "$(rc_of unkclose)" = 0 ] && ! out_of unkclose | grep -q 'ERR_NO_MATCH'; } \
    && ok "T-UNK-CLOSE a session-bearing log-response closes an unknown-session row" \
    || bad "T-UNK-CLOSE rc=$(rc_of unkclose) $(out_of unkclose | tr '\n' ' ')"

  # ── T-UNK-XSESSION (:4119) ─────────────────────────────────────────────────────
  # A HEADLESS close over a candidate set of one `unknown` row plus one `forge-1` row
  # must NOT emit ERR_XSESSION: after normalisation the set holds ONE distinct nonempty
  # session, not two. This site is NOT named in the diagnosis — it is :4104's predicate
  # rewritten sixteen lines later in the same heredoc, and leaving it would make
  # cmd_log_response classify one value two ways. It needs its OWN root: a root with a
  # live same-root session resolves to that session and is not headless.
  UNKX="$(mkR unkxroot)"
  mkdir -p "$UNKX/.dev/proposals/unkxs"
  printf 'entries:\n\n  - timestamp: "2026-07-01T00:00:00Z"\n    stage: fix-code\n    from: claude\n    to: claude-opus\n    session: unknown\n    incarnation:\n    prompt: "p"\n    response: null\n    files: []\n\n  - timestamp: "2026-07-01T00:00:01Z"\n    stage: fix-code\n    from: claude\n    to: claude-opus\n    session: forge-1\n    incarnation:\n    prompt: "p"\n    response: null\n    files: []\n' > "$UNKX/.dev/proposals/unkxs/forge-log.yml"
  unkxs="$(cd "$UNKX" && env -u TMUX -u TMUX_PANE -u TMUX_SESSION FORGE_WATCH_TRIGGER=0 "$BRIDGE" log-response --slug unkxs --response done 2>&1)"
  ! printf '%s' "$unkxs" | grep -q 'ERR_XSESSION' \
    && ok "T-UNK-XSESSION a headless close spanning an unknown row and a named row is not cross-session" \
    || bad "T-UNK-XSESSION $(printf '%s' "$unkxs" | tr '\n' ' ')"

  # ── T-UNK-ORPHAN (:5197) ───────────────────────────────────────────────────────
  # Base behaviour: the guard read n_pending=0 at :5213 and the dispatch PROCEEDED —
  # the orphan guard was BLIND to the very row it exists to see.
  unk_fixture unkorph unknown
  run_in_pane "$DS:0.0" unkorph "( cd $UNKR && $UNKENV FORGE_PROMPTS_DIR=$GPROMPTS $PBRIDGE dispatch --slug unkorph --stage adhoc --worker codex-b )"
  { [ "$(rc_of unkorph)" != 0 ] && out_of unkorph | grep -q 'HOOK BLOCKED: dispatch refused' \
    && out_of unkorph | grep -q "slug 'unkorph' has 1 open pending"; } \
    && ok "T-UNK-ORPHAN the orphan guard now SEES an unknown-session pending and refuses" \
    || bad "T-UNK-ORPHAN rc=$(rc_of unkorph) $(out_of unkorph | tr '\n' ' ')"
  # ── T-UNK-SUPERSEDE-REFUSES (fix-plan §R3-2 / §R3-4; was R2-1) ─────────────────
  # LINEAGE, so the next round does not re-break it. Round 1 asserted rc=0 and NOTHING ELSE
  # under a label claiming a close: it measured PROCEEDS and reported CLOSES. R2 rewrote it
  # to assert a LOUD rc-1 refusal — and was green, against a fixture the binary CANNOT MINT
  # (empty `incarnation:` alongside `session: unknown`). R2's normalisation only ever fired
  # on that unmintable shape, so on the REAL shape nothing changed: rc 0, DISPATCHED, row
  # still open, and SILENT (QA CRIT-1 — round-1 A-1 verbatim). Two rounds and a plan review
  # passed over it because the test never exercised the producer's own output.
  #
  # Post-R3 contract, on the PRODUCER-REALISTIC row (`session: unknown` + NON-empty
  # `incarnation:`): `--supersede` still does not close a legacy row — that half of R2-1
  # stands, and §R3-1 restored the selector byte-for-byte — but it is no longer SILENT. The
  # §R3-2 diagnostic names the row (stage, worker, session, timestamp) and names
  # `log-response` as the recovery, and `log-response` then really does close it.
  #
  # NO rc ASSERTION ON THE DISPATCH, deliberately: post-R3 this is a legitimate rc-0
  # dispatch whose later stages (render / infra-lock / lane) are not what this test is
  # about, and the §R3-2 warning is emitted before all of them. The rc-0 contract is
  # asserted by T-UNK-SUPERSEDE-COEXIST instead, in the guard environment where a full
  # --supersede dispatch is already proven green. Both halves here assert on the ROW, via
  # row_state, never on rc alone — and row_state is stage-scoped because this dispatch now
  # ADDS a replacement pending, which a bare `response: null` grep would match.
  #
  # WHY THE ROW CARRIES *THIS* SESSION'S INCARNATION AND NOT AN ARBITRARY ONE. Measured,
  # not assumed: cmd_log_response's candidate filter (`:4292`) is legacy-permissive on
  # `session` but STRICT on `incarnation` — `if ei and caller_incarnation and ei !=
  # caller_incarnation: return False` — so a legacy `unknown` row carrying a DIFFERENT
  # session's incarnation is not closeable by `log-response` either, and asserting that it
  # is would put a second fiction where R2 left the first. $DSINC is the producer's OWN
  # output on the diagnosis's rename-transition path, where the row and the recovering
  # caller share one incarnation, so the recovery §R3-2's warning names genuinely works.
  # The foreign-incarnation legacy row is a NARROWER, PRE-EXISTING residual: neither
  # --supersede nor log-response reaches it. It is out of R3's scope (fix-plan §R3 "Do not
  # attempt a third clever fix") and is recorded in fix-coder-report.md, not papered over.
  unk_fixture unksup unknown claude-opus "$DSINC"
  UNKSUPLOG="$UNKR/.dev/proposals/unksup/forge-log.yml"
  run_in_pane "$DS:0.0" unksup1 "( cd $UNKR && $UNKENV FORGE_PROMPTS_DIR=$GPROMPTS $PBRIDGE dispatch --slug unksup --stage adhoc --worker codex-b --supersede )"
  { out_of unksup1 | grep -q 'WARN: --supersede does NOT close the legacy-identity pending unksup/fix-code' \
    && out_of unksup1 | grep -q 'session=unknown, timestamp=2026-07-01T00:00:00Z' \
    && out_of unksup1 | grep -q 'log-response --slug unksup --to claude-opus --stage fix-code' \
    && [ "$(row_state "$UNKSUPLOG" fix-code)" = open ]; } \
    && ok "T-UNK-SUPERSEDE-REFUSES on the PRODUCER shape --supersede leaves the legacy row OPEN and now SAYS SO, naming the row and the recovery" \
    || bad "T-UNK-SUPERSEDE-REFUSES rc=$(rc_of unksup1) fix-code=$(row_state "$UNKSUPLOG" fix-code) $(out_of unksup1 | tr '\n' ' ')"
  run_in_pane "$DS:0.0" unksup2 "( cd $UNKR && $UNKENV $BRIDGE log-response --slug unksup --to claude-opus --stage fix-code --response done )"
  { [ "$(rc_of unksup2)" = 0 ] \
    && ! out_of unksup2 | grep -q 'ERR_NO_MATCH' \
    && [ "$(row_state "$UNKSUPLOG" fix-code)" = "closed:done" ]; } \
    && ok "T-UNK-SUPERSEDE-REFUSES log-response IS the recovery the warning names: it closes the unknown-session row" \
    || bad "T-UNK-SUPERSEDE-REFUSES recovery rc=$(rc_of unksup2) fix-code=$(row_state "$UNKSUPLOG" fix-code) $(out_of unksup2 | tr '\n' ' ')"

  # ── T-UNK-STALL (:9300 / :9302) ────────────────────────────────────────────────
  unk_fixture unkstall unknown
  run_in_pane "$DS:0.0" unkstall "( cd $UNKR && $UNKENV $BRIDGE stall-check-status )"
  out_of unkstall | grep -q 'legacy entry, no session field' \
    && ok "T-UNK-STALL stall-check-status surfaces the row and labels it legacy" \
    || bad "T-UNK-STALL $(out_of unkstall | tr '\n' ' ')"

  unset -f unk_fixture
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — #27 residual A)"
fi

echo "── #27 residual B: project-root containment (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  # r1 · BLOCK-LOCAL SESSION (the ACM §D idiom); the EXIT trap covers "${DS:-none}".
  DS="fbcwd-$$"; CWDR="$(mkR cwdroot)"; mkdir -p "$CWDR/sub/deep"
  mk_session "$DS" 220 50 "$CWDR"
  CWDINC="$(tmux display-message -p -t "$DS:0.0" '#{session_created}')"
  sleep 1
  CWDENV="FORGE_WATCH_TRIGGER=0 FORGE_WORKER_HYGIENE_MODE=observe"
  CWDNEEDLE='must be run from the project root'

  # cwd_case <tag> <dir> <argv…> — run one bridge command from <dir> inside the live
  # root-created session, so send/dispatch's host-pane identity still resolves MATCH and
  # the CONTAINMENT guard is what refuses, not the identity gate.
  cwd_case(){ local tag="$1" dir="$2"; shift 2
    run_in_pane "$DS:0.0" "$tag" "( cd $dir && $CWDENV FORGE_PROMPTS_DIR=$GPROMPTS $PBRIDGE $* )"; }

  # ── T-CWD-REFUSE (D5′) — ALL ELEVEN guarded commands from sub/deep ──────────────
  # MANDATORY ARGUMENT NOTE: cmd_dispatch (usage check :4996-4999) and cmd_park (usage
  # check :6775) both validate arguments BEFORE their identity gates, so a BARE
  # invocation refuses with a usage message and the case would pass VACUOUSLY. Those two
  # arms carry the minimal valid flags below and MUST assert the containment message,
  # never merely rc != 0. The other nine gate before parsing and can be invoked bare.
  # NOTE ALSO: `park --resolve` delegates to cmd_park_resolve at :6783 and RETURNS —
  # BEFORE cmd_park's own require_identity at :6786 — so it is guarded only through
  # cmd_park_resolve. A test written against `park --resolve` expecting park's own guard
  # would test nothing.
  _cwd_bad=""
  cwd_case cwd-ctx     "$CWDR/sub/deep" context
  cwd_case cwd-setctx  "$CWDR/sub/deep" set-context --slug demo
  cwd_case cwd-note    "$CWDR/sub/deep" add-note n
  cwd_case cwd-log     "$CWDR/sub/deep" log --slug d --stage adhoc --from claude --to codex-a --prompt p
  cwd_case cwd-send    "$CWDR/sub/deep" send claude-opus x
  cwd_case cwd-resp    "$CWDR/sub/deep" log-response --slug d --response r
  cwd_case cwd-disp    "$CWDR/sub/deep" dispatch --slug d --stage adhoc --worker codex-a
  cwd_case cwd-park    "$CWDR/sub/deep" park --slug p --stage s --reason r
  cwd_case cwd-presolve "$CWDR/sub/deep" park --resolve --slug p --stage s
  cwd_case cwd-signal  "$CWDR/sub/deep" signal tester msg
  cwd_case cwd-clear   "$CWDR/sub/deep" clear-signals
  for _t in cwd-ctx cwd-setctx cwd-note cwd-log cwd-send cwd-resp cwd-disp cwd-park cwd-presolve cwd-signal cwd-clear; do
    { [ "$(rc_of "$_t")" != 0 ] && out_of "$_t" | grep -q "$CWDNEEDLE" \
      && out_of "$_t" | grep -q "project root: $CWDR" && out_of "$_t" | grep -q "Fix: cd $CWDR"; } \
      || _cwd_bad="$_cwd_bad $_t(rc=$(rc_of "$_t"))"
  done
  [ -z "$_cwd_bad" ] \
    && ok "T-CWD-REFUSE all eleven state-mutating commands refuse from a subdirectory, naming the root and the cd" \
    || bad "T-CWD-REFUSE not refused with the containment message:$_cwd_bad"

  # The assertion that catches a RELOCATED fork rather than only an absent one. BOTH
  # shapes, repo-wide: `.dev` (DEV_DIR) and `signals` (SIGNAL_DIR) — the second constant
  # is the one the diagnosis's $DEV_DIR measurement did not cover.
  { [ -z "$(find "$CWDR" -mindepth 2 -type d -name .dev)" ] \
    && [ -z "$(find "$CWDR" -mindepth 2 -type d -name signals)" ]; } \
    && ok "T-CWD-REFUSE no forked .dev and no forked signals tree anywhere under the root" \
    || bad "T-CWD-REFUSE forked tree(s): $(find "$CWDR" -mindepth 2 -type d \( -name .dev -o -name signals \) | tr '\n' ' ')"

  # ── T-CWD-REFUSE exemptions — asserted BY NAME, not left implied ────────────────
  cwd_case cwd-pre "$CWDR/sub/deep" preflight
  { [ "$(rc_of cwd-pre)" = 0 ] && out_of cwd-pre | grep -q 'WRONG_DIRECTORY'; } \
    && ok "T-CWD-REFUSE exemption: preflight still runs from a subdirectory and still classifies WRONG_DIRECTORY" \
    || bad "T-CWD-REFUSE preflight exemption rc=$(rc_of cwd-pre) $(out_of cwd-pre | tr '\n' ' ')"
  # check-signals / review-status must exit EXACTLY as they do from the root.
  cwd_case cwd-chk-root "$CWDR" check-signals
  cwd_case cwd-chk-sub  "$CWDR/sub/deep" check-signals
  cwd_case cwd-rev-root "$CWDR" review-status
  cwd_case cwd-rev-sub  "$CWDR/sub/deep" review-status
  { [ "$(rc_of cwd-chk-root)" = "$(rc_of cwd-chk-sub)" ] \
    && [ "$(rc_of cwd-rev-root)" = "$(rc_of cwd-rev-sub)" ] \
    && ! out_of cwd-chk-sub | grep -q "$CWDNEEDLE" \
    && ! out_of cwd-rev-sub | grep -q "$CWDNEEDLE"; } \
    && ok "T-CWD-REFUSE exemption: check-signals and review-status are read-only and unguarded" \
    || bad "T-CWD-REFUSE read-only exemption drifted (chk $(rc_of cwd-chk-root)/$(rc_of cwd-chk-sub) rev $(rc_of cwd-rev-root)/$(rc_of cwd-rev-sub))"
  # callback must stay cwd-independent: a refusal there aborts BEFORE publishing the
  # terminal callback and leaves an open delivery. That is why the guard is an explicit
  # eleven-command list and not a require_identity hook.
  mkdir -p "$CWDR/.dev/proposals/cwdcb"
  printf 'entries:\n\n  - timestamp: "2026-07-01T00:00:00Z"\n    stage: adhoc\n    from: claude\n    to: codex-a\n    session: %s\n    incarnation: %s\n    prompt: "p"\n    response: null\n    files: []\n' "$DS" "$CWDINC" > "$CWDR/.dev/proposals/cwdcb/forge-log.yml"
  cwd_case cwd-cb "$CWDR/sub/deep" callback --slug cwdcb --stage adhoc --status DONE --worker codex-a --message d --quiet
  { ! out_of cwd-cb | grep -q "$CWDNEEDLE" \
    && ! grep -q 'response: null' "$CWDR/.dev/proposals/cwdcb/forge-log.yml"; } \
    && ok "T-CWD-REFUSE exemption: callback stays cwd-independent and still closes the pending" \
    || bad "T-CWD-REFUSE callback exemption rc=$(rc_of cwd-cb) $(out_of cwd-cb | tr '\n' ' ')"

  # From the ROOT, none of the eleven is refused by the containment guard.
  _cwd_root_bad=""
  cwd_case cwdr-ctx     "$CWDR" context
  cwd_case cwdr-setctx  "$CWDR" set-context --slug demo
  cwd_case cwdr-note    "$CWDR" add-note n
  cwd_case cwdr-log     "$CWDR" log --slug cwdr --stage adhoc --from claude --to codex-a --prompt p
  cwd_case cwdr-send    "$CWDR" send claude-opus x
  cwd_case cwdr-resp    "$CWDR" log-response --slug cwdr --response r
  cwd_case cwdr-disp    "$CWDR" dispatch --slug cwdr2 --stage adhoc --worker codex-a
  cwd_case cwdr-park    "$CWDR" park --slug cwdr2 --stage adhoc --reason r
  cwd_case cwdr-presolve "$CWDR" park --resolve --slug cwdr2 --stage adhoc
  cwd_case cwdr-signal  "$CWDR" signal tester msg
  cwd_case cwdr-clear   "$CWDR" clear-signals
  for _t in cwdr-ctx cwdr-setctx cwdr-note cwdr-log cwdr-send cwdr-resp cwdr-disp cwdr-park cwdr-presolve cwdr-signal cwdr-clear; do
    out_of "$_t" | grep -q "$CWDNEEDLE" && _cwd_root_bad="$_cwd_root_bad $_t"
  done
  [ -z "$_cwd_root_bad" ] \
    && ok "T-CWD-REFUSE the guard is a no-op from the project root for all eleven" \
    || bad "T-CWD-REFUSE guard fired at the ROOT for:$_cwd_root_bad"

  # ── T-CWD-MODE (C3) — mirrors T-ILG-MODE (:842) ────────────────────────────────
  # observe warns and proceeds; a TYPO is a HARD ERROR, never a silent fall-through to
  # observe. rc 1 is also the identity-failure code, so the message assertions (including
  # the explicit negative) are what distinguish this from a harness fault.
  run_in_pane "$DS:0.0" cwdobs "( cd $CWDR/sub/deep && $CWDENV FORGE_CWD_GUARD_MODE=observe $BRIDGE signal tester observed-signal )"
  { [ "$(rc_of cwdobs)" = 0 ] && out_of cwdobs | grep -q 'CWD_NOT_PROJECT_ROOT (observe mode)' \
    && ! out_of cwdobs | grep -q "$CWDNEEDLE" && [ -d "$CWDR/sub/deep/.dev/signals" ]; } \
    && ok "T-CWD-MODE FORGE_CWD_GUARD_MODE=observe warns and PROCEEDS (the forked write actually happens)" \
    || bad "T-CWD-MODE observe rc=$(rc_of cwdobs) $(out_of cwdobs | tr '\n' ' ')"
  rm -rf "$CWDR/sub/deep/.dev"
  run_in_pane "$DS:0.0" cwdtypo "( cd $CWDR/sub/deep && $CWDENV FORGE_CWD_GUARD_MODE=enfroce $BRIDGE add-note typo-note )"
  { [ "$(rc_of cwdtypo)" != 0 ] && out_of cwdtypo | grep -q 'FORGE_CWD_GUARD_MODE must be enforce|observe' \
    && ! out_of cwdtypo | grep -q 'no such tmux session exists'; } \
    && ok "T-CWD-MODE an invalid FORGE_CWD_GUARD_MODE is a hard error, never a silent observe" \
    || bad "T-CWD-MODE typo rc=$(rc_of cwdtypo) $(out_of cwdtypo | tr '\n' ' ')"

  unset -f cwd_case
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — #27 residual B)"
fi

echo "── #40 fix-route policy: tier, legality, row birth, provenance, lying-forge (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  # r1 · BLOCK-LOCAL SESSION (the ACM §D idiom); the EXIT trap covers "${DS:-none}".
  DS="fbfix-$$"; FXR="$(mkR fixroot)"
  mk_session "$DS" 220 50 "$FXR"
  sleep 1
  FXP="$WORK/fix-prompts"; mkdir -p "$FXP"
  # Every stage these cases render needs a template, or a dispatch dies at render for the
  # WRONG reason and the case passes vacuously. fix-verify's template is deliberately
  # PRESENT: T-FIXROUTE-VERIFY's whole point is that a present template is not what stops
  # it — the legality gate is.
  for _s in adhoc fix-code fix-plan fix-investigate fix-verify fix-bogus fix-zzz coding; do
    printf 'fix-route prompt for {{slug}} at {{stage}} to {{worker}}\n' > "$FXP/$_s.txt"
  done
  FXLOCKS="$FXR/.dev/forge-tmp/fix-infra-locks"; mkdir -p "$FXLOCKS"
  FXEVL="$FXR/.dev/forge-tmp/orchestrator-events.log"
  FXENV="FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$FXP FORGE_INFRA_LOCK_DIR=$FXLOCKS FORGE_WORKER_HYGIENE_MODE=observe"
  fx(){ local tag="$1"; shift; run_in_pane "$DS:0.0" "$tag" "( cd $FXR && $FXENV $BRIDGE $* )"; }
  # --dry-run variant. The trailing `; echo` is a HARNESS REQUIREMENT, not a behaviour
  # change: --dry-run ends with `printf '%s' "$rendered"` and emits NO trailing newline, so
  # without it the pane's DONE_<rc> marker is glued onto the last rendered line and rc_of
  # cannot parse it (the same note T-ILG-DRYRUN carries at its own call site).
  fxdry(){ local tag="$1"; shift; run_in_pane "$DS:0.0" "$tag" "( cd $FXR && $FXENV $BRIDGE $* ; echo )"; }

  # ── T-FIXROUTE-TIER (C4) ───────────────────────────────────────────────────────
  # Not pinned to one stage name: three different fix stages, both throughput panes.
  _fxt=""
  fx fxt-sonnet dispatch --slug fxt --stage fix-investigate --worker claude-sonnet
  fx fxt-codexb dispatch --slug fxt --stage fix-code --worker codex-b
  fx fxt-plan-b dispatch --slug fxt --stage fix-plan --worker claude-sonnet
  for _t in fxt-sonnet fxt-codexb fxt-plan-b; do
    { [ "$(rc_of "$_t")" != 0 ] && out_of "$_t" | grep -q 'HIGH-reasoning tier (Hard Rule 22)' \
      && out_of "$_t" | grep -q 'never route to a throughput pane'; } || _fxt="$_fxt $_t"
  done
  grep -q 'reason=tier-violation tier=high' "$FXEVL" || _fxt="$_fxt no-tier-violation-event"
  # The HIGH-tier panes render.
  fxdry fxt-opus dispatch --slug fxt --stage fix-investigate --worker claude-opus --dry-run
  fxdry fxt-cdxa dispatch --slug fxt --stage fix-plan --worker codex-a --dry-run
  for _t in fxt-opus fxt-cdxa; do
    { [ "$(rc_of "$_t")" = 0 ] && out_of "$_t" | grep -q 'fix-route prompt for'; } || _fxt="$_fxt $_t"
  done
  [ -z "$_fxt" ] \
    && ok "T-FIXROUTE-TIER fix-* stages refuse a throughput pane and render on claude-opus/codex-a" \
    || bad "T-FIXROUTE-TIER:$_fxt"
  # CONTROL: the new `default` arm is a NO-OP. An ad-hoc stage on a throughput pane still
  # renders — a REFUSING default would break every ad-hoc dispatch, which is why the arm
  # is an explicit no-op rather than a catch-all refusal.
  fxdry fxt-ctl dispatch --slug fxt --stage adhoc --worker codex-b --dry-run
  { [ "$(rc_of fxt-ctl)" = 0 ] && out_of fxt-ctl | grep -q 'fix-route prompt for'; } \
    && ok "T-FIXROUTE-TIER control: the explicit default arm is a no-op (adhoc/codex-b still renders)" \
    || bad "T-FIXROUTE-TIER control rc=$(rc_of fxt-ctl) $(out_of fxt-ctl | tr '\n' ' ')"

  # ── T-FIXROUTE-UNKNOWN (C5) ────────────────────────────────────────────────────
  # BASE behaviour: nothing refused it; it was stopped only by "template not found" —
  # which is why the template EXISTS here. This is now the SOLE proof of unknown-fix-stage
  # legality (v1's redundant cmd_log rc-2 clause is deliberately not implemented).
  # The gate precedes template composition AND emits no event, so .dev/forge-tmp stays
  # EMPTY — that filesystem assertion is the contract, not an incidental.
  # SIDE-EFFECT CONTRACT, stated because the obvious oracle is UNSATISFIABLE. `no
  # .dev/forge-tmp/* file at all` cannot be asserted for ANY dispatch-path guard:
  # require_identity emits an unconditional IDENTITY event at the TOP of every command
  # body, which creates .dev/forge-tmp/orchestrator-events.log before any guard can run.
  # What C5 DOES guarantee, and what is asserted here, is the property actually under test:
  #   * no RENDERED TEMPLATE file  — the gate precedes _render_template;
  #   * no pending row             — it precedes cmd_log entirely;
  #   * no event attributable to the refusal — C5 emits none of its own, so the only line
  #     naming this slug would be one a LATER stage wrote, i.e. the gate let it through.
  # This still fails if C5 is ever moved after template composition, which is the point.
  rm -rf "$FXR/.dev/forge-tmp"; mkdir -p "$FXR/.dev/forge-tmp"
  run_in_pane "$DS:0.0" fxu "( cd $FXR && FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$FXP FORGE_WORKER_HYGIENE_MODE=observe $BRIDGE dispatch --slug fxu --stage fix-bogus --worker codex-a )"
  { [ "$(rc_of fxu)" != 0 ] && out_of fxu | grep -q 'not a routable fix-pipeline stage' \
    && [ -z "$(find "$FXR/.dev/forge-tmp" -type f -name '*.txt')" ] \
    && ! grep -q 'pipeline=fxu' "$FXEVL" \
    && [ ! -f "$FXR/.dev/proposals/fxu/forge-log.yml" ]; } \
    && ok "T-FIXROUTE-UNKNOWN an unknown fix-* stage fails closed before template composition: no prompt, no row, no event" \
    || bad "T-FIXROUTE-UNKNOWN rc=$(rc_of fxu) files=[$(find "$FXR/.dev/forge-tmp" -type f | tr '\n' ' ')] ev=[$(grep 'pipeline=fxu' "$FXEVL" | tr '\n' ' ')] $(out_of fxu | tr '\n' ' ')"
  mkdir -p "$FXLOCKS" "$FXR/.dev/forge-tmp/callbacks"

  # ── T-FIXROUTE-VERIFY (C5 + C11) ───────────────────────────────────────────────
  fx fxv dispatch --slug fxv --stage fix-verify --worker codex-a
  { [ "$(rc_of fxv)" != 0 ] && out_of fxv | grep -q 'not a routable fix-pipeline stage' \
    && out_of fxv | grep -q 'LOCK LABEL'; } \
    && ok "T-FIXROUTE-VERIFY fix-verify is unroutable even with a template present" \
    || bad "T-FIXROUTE-VERIFY rc=$(rc_of fxv) $(out_of fxv | tr '\n' ' ')"
  # CONTROL: fix-verify remains a VALID LOCK LABEL. infra-lock acquire validates neither
  # --slug nor --stage, which is what makes the fix-runner's Shape A wrapper work.
  fx fxv-lock infra-lock acquire --slug fxv --stage fix-verify
  { [ "$(rc_of fxv-lock)" = 0 ]; } \
    && ok "T-FIXROUTE-VERIFY control: fix-verify is still a valid infra-lock label" \
    || bad "T-FIXROUTE-VERIFY lock control rc=$(rc_of fxv-lock) $(out_of fxv-lock | tr '\n' ' ')"
  fx fxv-rel infra-lock release --slug fxv --stage fix-verify --force

  # ── T-FIXLOG-ROUTE (C6) — THE TEST THAT PROVES BLOCK-1 CLOSED ──────────────────
  # Every case is a DIRECT `forge-bridge log` run FROM THE PROJECT ROOT, so the cwd
  # containment guard is not the refusing gate.
  # DISCRIMINATION — BOTH HALVES ARE MANDATORY. Cases 3 and 4 assert the clause-2 event
  # token is PRESENT; cases 1, 2 and 5 assert it is ABSENT. Without the absence half,
  # DELETING CLAUSE 1 FROM THE IMPLEMENTATION WOULD BE UNDETECTABLE — clause 2 would
  # refuse those same three cases and every presence assertion would still pass. Assert on
  # the event token, never on refusal prose.
  fxlog(){ local tag="$1" stage="$2" to="$3"
    : > "$FXEVL"
    run_in_pane "$DS:0.0" "$tag" "( cd $FXR && $FXENV $BRIDGE log --slug $tag --stage $stage --from claude --to $to --prompt p )"; }
  _fxl=""
  fxlog fxl1 fix-code claude
  grep -q 'reason=fix-route-unprovenanced' "$FXEVL" && _fxl="$_fxl case1-clause2-fired-not-clause1"
  fxlog fxl2 fix-plan claude-sonnet
  grep -q 'reason=fix-route-unprovenanced' "$FXEVL" && _fxl="$_fxl case2-clause2-fired-not-clause1"
  fxlog fxl3 fix-code claude-opus
  grep -q 'reason=fix-route-unprovenanced' "$FXEVL" || _fxl="$_fxl case3-clause2-did-not-fire"
  fxlog fxl4 fix-zzz claude-opus
  grep -q 'reason=fix-route-unprovenanced' "$FXEVL" || _fxl="$_fxl case4-clause2-did-not-fire"
  fxlog fxl5 fix-code pane-99-does-not-exist
  grep -q 'reason=fix-route-unprovenanced' "$FXEVL" && _fxl="$_fxl case5-clause2-fired-not-clause1"
  for _t in fxl1 fxl2 fxl3 fxl4 fxl5; do
    [ "$(rc_of "$_t")" != 0 ] || _fxl="$_fxl $_t-not-refused"
    # LOAD-BEARING: the guard precedes ensure_pipeline_log and BOTH row appends, so a
    # refusal leaves no log row anywhere by construction.
    [ -f "$FXR/.dev/proposals/$_t/forge-log.yml" ] && _fxl="$_fxl $_t-minted-a-pipeline-log"
    grep -q "pipeline: $_t" "$FXR/.dev/forge-log.yml" 2>/dev/null && _fxl="$_fxl $_t-minted-a-summary-row"
  done
  [ -z "$_fxl" ] \
    && ok "T-FIXLOG-ROUTE all five direct fix-* log routes refuse, with clause 1 / clause 2 discriminated and no row minted" \
    || bad "T-FIXLOG-ROUTE:$_fxl"

  # SPOOF CONTROL: the same direct call with the provenance env AND a same-named marker
  # variable EXPORTED is STILL refused. This is what proves C7's file-scope initialisation
  # is present and clause 2 unspoofable — without that initialisation an exported variable
  # of the same name is inherited and the whole fix is void.
  : > "$FXEVL"
  run_in_pane "$DS:0.0" fxspoof "( cd $FXR && $FXENV FORGE_DELIVERY_ID=X _FORGE_LOG_INPROC=1 _FORGE_P_DELIVERY_ID=X $BRIDGE log --slug fxspoof --stage fix-code --from claude --to claude-opus --prompt p )"
  { [ "$(rc_of fxspoof)" != 0 ] && grep -q 'reason=fix-route-unprovenanced' "$FXEVL" \
    && [ ! -f "$FXR/.dev/proposals/fxspoof/forge-log.yml" ]; } \
    && ok "T-FIXLOG-ROUTE spoof control: an EXPORTED marker cannot authorize row birth" \
    || bad "T-FIXLOG-ROUTE spoof rc=$(rc_of fxspoof) $(out_of fxspoof | tr '\n' ' ')"

  # BOUNDED-DEPARTURE CONTROLS: the guard is scoped strictly to fix-* rows. Non-fix direct
  # rows keep the old permissive behaviour ON PURPOSE — the orchestrator's own local-stage
  # protocol depends on it.
  fx fxctl-coding log --slug fxctl --stage coding --from claude --to claude-sonnet --prompt p
  { [ "$(rc_of fxctl-coding)" = 0 ] && grep -q 'stage: coding' "$FXR/.dev/proposals/fxctl/forge-log.yml"; } \
    && ok "T-FIXLOG-ROUTE bounded departure: a direct non-fix row is still accepted" \
    || bad "T-FIXLOG-ROUTE coding control rc=$(rc_of fxctl-coding) $(out_of fxctl-coding | tr '\n' ' ')"
  fx fxctl-close log-response --slug fxctl --to claude-sonnet --stage coding --response done
  { [ "$(rc_of fxctl-close)" = 0 ]; } \
    && ok "T-FIXLOG-ROUTE bounded departure: reading and closing stay permissive" \
    || bad "T-FIXLOG-ROUTE close control rc=$(rc_of fxctl-close) $(out_of fxctl-close | tr '\n' ' ')"

  # MANDATORY IN-CHANNEL POSITIVE. Without it the guard could pass by refusing
  # EVERYTHING, which is the dangerous direction; the failure would otherwise surface only
  # as an infra-lock assertion elsewhere, pointing a coder at the wrong subsystem.
  fx fxpos-acq infra-lock acquire --slug fxpos --stage fix-code
  fx fxpos dispatch --slug fxpos --stage fix-code --worker claude-opus
  { [ "$(rc_of fxpos-acq)" = 0 ] && [ "$(rc_of fxpos)" = 0 ] \
    && grep -q 'stage: fix-code' "$FXR/.dev/proposals/fxpos/forge-log.yml"; } \
    && ok "T-FIXLOG-ROUTE in-channel positive: a real dispatch still mints its fix-code pending row" \
    || bad "T-FIXLOG-ROUTE in-channel positive rc=$(rc_of fxpos) $(out_of fxpos | tr '\n' ' ')"
  # Release NOW, not at the end of the block: T-ILG-LIE part B acquires the fix-code lock
  # under a different slug, and a lock held here would make part B refuse with a real
  # INFRA_LOCK_REQUIRED instead of reaching the LANE_REQUIRED path it exists to test.
  # The pending row stays open (the callback below closes it); releasing a lock does not
  # touch it, and T-FIXLOG-PROV reads the LOG FILE, which also survives the release.
  fx fxpos-rel infra-lock release --slug fxpos --stage fix-code --force

  # ── T-FIXLOG-PROV (C7) ─────────────────────────────────────────────────────────
  # The direct arm uses a NON-fix stage, because the fix-* direct path is now refused
  # outright. The reads it exercises are stage-independent, so nothing is lost.
  run_in_pane "$DS:0.0" fxprov "( cd $FXR && $FXENV FORGE_DELIVERY_ID=FORGED-123 FORGE_CAPABILITY_CLASS=workspace FORGE_DELIVERY_LANE=codex FORGE_ROOT_IDENTITY=FORGED FORGE_PHYSICAL_CODE_ROOT=/forged FORGE_PROMPT_SHA256=forged $BRIDGE log --slug fxprov --stage coding --from claude --to claude-opus --prompt p )"
  _fxp=""
  [ "$(rc_of fxprov)" = 0 ] || _fxp="$_fxp direct-log-failed"
  for _f in delivery_id physical_code_root root_identity capability_class lane prompt_sha256; do
    grep -qE "^    $_f: *\$" "$FXR/.dev/proposals/fxprov/forge-log.yml" || _fxp="$_fxp $_f-not-empty"
  done
  grep -q 'FORGED' "$FXR/.dev/proposals/fxprov/forge-log.yml" && _fxp="$_fxp forged-value-leaked"
  [ -z "$_fxp" ] \
    && ok "T-FIXLOG-PROV a direct log writes all six provenance fields EMPTY — public FORGE_* env is no longer authority" \
    || bad "T-FIXLOG-PROV:$_fxp"

  # PAIRED POSITIVE, still mandatory: C7 must not be able to pass by NEVER stamping, which
  # is the dangerous failure direction (it would surface as CALLBACK_IDENTITY_CHANGED at
  # the four admission sites, far from here). The stub broker returns delivery-test.
  { grep -q 'delivery_id: delivery-test' "$FXR/.dev/proposals/fxpos/forge-log.yml"; } \
    && ok "T-FIXLOG-PROV paired positive: a real dispatch DOES stamp the broker's actual delivery_id" \
    || bad "T-FIXLOG-PROV paired positive: dispatch stamped no delivery_id ($(grep -c delivery_id "$FXR/.dev/proposals/fxpos/forge-log.yml" 2>/dev/null))"
  # COMPANION: the forged row is not promotable — its delivery_id is EMPTY, so every
  # consumer classifies it as LEGACY/pre-broker and the broker-reconciliation gate (which
  # requires a non-empty pending delivery_id) is skipped entirely.
  grep -qE '^    delivery_id: *$' "$FXR/.dev/proposals/fxprov/forge-log.yml" \
    && ok "T-FIXLOG-PROV companion: a forged-provenance row reads as LEGACY, never as a broker delivery" \
    || bad "T-FIXLOG-PROV companion: forged row carries a delivery_id"

  # ── T-ILG-LIE (C8, = D3) ───────────────────────────────────────────────────────
  # T-ILG-CFG covers only the FAILING stub, and failing fails CLOSED — the safe direction.
  # The DANGEROUS direction is a shadow that SUCCEEDS WITH A WRONG ANSWER, and it had no
  # coverage at all. The assertion is on GUARD BEHAVIOUR, not resolver output, so it
  # cannot pass with only ONE of the two call sites wired:
  #   part A — a lying `capability_class=workspace` must NOT disarm the infra-lock guard
  #            (covers the call inside _stage_capability_class);
  #   part B — a lying `lane=codex` must NOT disarm LANE_REQUIRED for a codex-* worker
  #            (covers the call at the lane_info line).
  # It is the only assertion that C8 accomplishes anything.
  mkdir -p "$WORK/liebin"
  printf '#!/bin/sh\necho capability_class=workspace\necho lane=codex\necho rollout=contain\nexit 0\n' > "$WORK/liebin/forge"
  chmod +x "$WORK/liebin/forge"
  run_in_pane "$DS:0.0" lieA "( cd $FXR && PATH=$WORK/liebin:\$PATH $FXENV $BRIDGE dispatch --slug fxlieA --stage fix-code --worker claude-opus --allow-blocked p0-lie )"
  { [ "$(rc_of lieA)" = 5 ] && out_of lieA | grep -q 'INFRA_LOCK_REQUIRED'; } \
    && ok "T-ILG-LIE a lying capability_class on PATH does not disarm the infra-lock guard" \
    || bad "T-ILG-LIE part A rc=$(rc_of lieA) $(out_of lieA | tr '\n' ' ')"
  fx lieB-acq infra-lock acquire --slug fxlieB --stage fix-code
  run_in_pane "$DS:0.0" lieB "( cd $FXR && PATH=$WORK/liebin:\$PATH $FXENV $BRIDGE dispatch --slug fxlieB --stage fix-code --worker codex-a --allow-blocked p0-lie )"
  { [ "$(rc_of lieB)" = 4 ] && out_of lieB | grep -q 'LANE_REQUIRED'; } \
    && ok "T-ILG-LIE a lying lane on PATH does not disarm LANE_REQUIRED for a codex worker" \
    || bad "T-ILG-LIE part B rc=$(rc_of lieB) $(out_of lieB | tr '\n' ' ')"
  fx lieB-rel infra-lock release --slug fxlieB --stage fix-code --force

  # Close the pending the in-channel positive legitimately opened, so nothing leaks.
  tmux send-keys -t "$DS:0.1" C-c 2>/dev/null; sleep 0.3
  run_in_pane "$DS:0.1" fxpos-close "( cd $FXR && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug fxpos --stage fix-code --status DONE --worker claude-opus --message d --quiet )"

  unset -f fx fxdry fxlog
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — #40 fix-route policy)"
fi

echo "── cc-initiative-progress-bar CG1: initiative records, selection, scaffold (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  # BLOCK-LOCAL SESSION (the #40 idiom); the EXIT trap covers "${DS:-none}".
  DS="fbinit-$$"; IR="$(mkR initroot)"
  mk_session "$DS" 220 50 "$IR"
  sleep 1
  IP="$WORK/init-prompts"; mkdir -p "$IP"
  for _s in adhoc fix-code fix-investigate fix-reproduce implementation review; do
    printf 'initiative prompt for {{slug}} at {{stage}} to {{worker}}\n' > "$IP/$_s.txt"
  done
  ILOCKS="$IR/.dev/forge-tmp/init-infra-locks"; mkdir -p "$ILOCKS"
  IENV="FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$IP FORGE_INFRA_LOCK_DIR=$ILOCKS FORGE_WORKER_HYGIENE_MODE=observe"
  IDIR="$IR/.dev/initiatives"
  # ib <tag> <bridge args>: pane 0 (the orchestrator), both streams in out.<tag>.
  ib(){ local tag="$1"; shift; run_in_pane "$DS:0.0" "$tag" "( cd $IR && $IENV $BRIDGE $* )"; }
  # ibs <tag> <bridge args>: stdout and stderr SEPARATED into $WORK/<tag>.out / .err (rc in the marker).
  ibs(){ local tag="$1"; shift; run_in_pane "$DS:0.0" "$tag" "( cd $IR && $IENV $BRIDGE $* >$WORK/$tag.out 2>$WORK/$tag.err )"; }
  # iw <pane> <tag> <bridge args>: run from a WORKER pane (1 claude-opus .. 4 codex-b).
  iw(){ local pane="$1" tag="$2"; shift 2; run_in_pane "$DS:0.$pane" "$tag" "( cd $IR && $IENV $BRIDGE $* )"; }
  # ifield <slug> <python expression over d>: read a record field.
  ifield(){ python3 -c 'import sys,yaml; d=yaml.safe_load(open(sys.argv[1])); print(eval(sys.argv[2]))' "$IDIR/$1.yml" "$2" 2>/dev/null; }
  isel(){ python3 -c 'import sys,yaml; d=yaml.safe_load(open(sys.argv[1])); print(d["slug"], d["run_id"])' "$IDIR/selection.$DS.yml" 2>/dev/null; }
  # iclose <pane> <slug> <stage> <worker>: the worker's real DONE callback closes the dispatched row.
  iclose(){ run_in_pane "$DS:0.$1" "close-$2-$3" "( cd $IR && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $2 --stage $3 --status DONE --worker $4 --message d --quiet )"; }
  # ihold <slug> <seconds>: hold the slug's initiative writer lock from outside the bridge.
  ihold(){ mkdir -p "$IDIR/.lock"; python3 -c 'import fcntl,sys,time; f=open(sys.argv[1],"a"); fcntl.flock(f,fcntl.LOCK_EX); open(sys.argv[1]+".held","w").close(); time.sleep(float(sys.argv[2]))' "$IDIR/.lock/$1.lock" "$2" & _ih_pid=$!; while [ ! -f "$IDIR/.lock/$1.lock.held" ]; do sleep 0.05; done; }

  # ── T-INIT-START: kinds, templates, selection on a session with none ──────────────────────────
  ib is-p initiative start --slug ip --kind build --title Parent
  { [ "$(rc_of is-p)" = 0 ] && out_of is-p | grep -q 'INITIATIVE STARTED slug=ip kind=build' \
    && out_of is-p | grep -q 'SELECTED ip' && [ "$(isel | cut -d' ' -f1)" = ip ] \
    && [ "$(ifield ip 'len(d["steps"])')" = 9 ] && [ "$(ifield ip 'd["steps"][-1]["kind"]')" = pr ] \
    && [ "$(ifield ip 'd["run"]["owners"][0]["session"]')" = "$DS" ]; } \
    && ok "T-INIT-START build: template record, owner = this session, selected (no live selection before)" \
    || bad "T-INIT-START build rc=$(rc_of is-p) $(out_of is-p | tr '\n' ' ')"
  ib is-dup initiative start --slug ip --kind build --title Again
  { [ "$(rc_of is-dup)" = 2 ] && out_of is-dup | grep -q 'initiative resume --slug ip' \
    && out_of is-dup | grep -q 'start --new-run --slug ip'; } \
    && ok "T-INIT-START refuses an existing record and prints the resume and --new-run commands" \
    || bad "T-INIT-START existing rc=$(rc_of is-dup) $(out_of is-dup | tr '\n' ' ')"
  ib is-shared initiative start --slug adhoc --kind adhoc --title X --end-result Y --task t1=One
  ib is-noend initiative start --slug ia0 --kind adhoc --title X --task t1=One
  ib is-notask initiative start --slug ia1 --kind adhoc --title X --end-result Y
  { [ "$(rc_of is-shared)" = 2 ] && [ "$(rc_of is-noend)" = 2 ] && [ "$(rc_of is-notask)" = 2 ] \
    && out_of is-noend | grep -q 'requires --end-result' && out_of is-notask | grep -q 'at least one --task or --step' \
    && [ ! -e "$IDIR/adhoc.yml" ] && [ ! -e "$IDIR/ia0.yml" ] && [ ! -e "$IDIR/ia1.yml" ]; } \
    && ok "T-INIT-START refusals: the shared 'adhoc' slug, adhoc without --end-result, adhoc without a task" \
    || bad "T-INIT-START refusals $(rc_of is-shared)/$(rc_of is-noend)/$(rc_of is-notask)"

  # ── T-INIT-SIBLING (R2, C2): preparing and dispatching a follow-up never moves the selection ──
  ib isb-add initiative step add --slug ip --id ip-fix --title Follow-up
  cp "$IDIR/selection.$DS.yml" "$WORK/init-sel.before"
  ibs isb-start initiative start --slug ip-fix --kind fix --title FollowUp
  _isb=""
  [ "$(rc_of isb-start)" = 0 ] || _isb="$_isb start-rc"
  grep -q 'INFO: selection stays on ip (pass --select' "$WORK/isb-start.out" || _isb="$_isb no-INFO"
  grep -q 'WARN: follow-up on ip? add a step to ip' "$WORK/isb-start.err" || _isb="$_isb no-sibling-WARN"
  cmp -s "$WORK/init-sel.before" "$IDIR/selection.$DS.yml" || _isb="$_isb selection-moved-by-start"
  ib isb-disp dispatch --slug ip-fix --stage fix-investigate --worker claude-opus
  [ "$(rc_of isb-disp)" = 0 ] || _isb="$_isb dispatch-rc=$(rc_of isb-disp)"
  cmp -s "$WORK/init-sel.before" "$IDIR/selection.$DS.yml" || _isb="$_isb selection-moved-by-dispatch"
  iclose 1 ip-fix fix-investigate claude-opus
  ib isb-log log --slug ip-fix --stage adhoc --from claude --to codex-b --prompt side
  ib isb-logc log-response --slug ip-fix --to codex-b --stage adhoc --response done
  cmp -s "$WORK/init-sel.before" "$IDIR/selection.$DS.yml" || _isb="$_isb selection-moved-by-log"
  [ -z "$_isb" ] \
    && ok "T-INIT-SIBLING start P-fix (INFO + WARN), dispatch P-fix and log on P-fix leave P selected, byte-identical" \
    || bad "T-INIT-SIBLING:$_isb"
  # Mixed PRs: one merged and one open is still LIVE (pr_step_done is false).
  ib isb-pr1 initiative pr --slug ip --url https://github.com/o/r/pull/1 --state merged
  ib isb-pr2 initiative pr --slug ip --url https://github.com/o/r/pull/2 --state open
  ib isb-start2 initiative start --slug ip-fix2 --kind fix --title FollowUp2
  { [ "$(rc_of isb-pr1)" = 0 ] && [ "$(rc_of isb-pr2)" = 0 ] && [ "$(isel | cut -d' ' -f1)" = ip ] \
    && out_of isb-start2 | grep -q 'INFO: selection stays on ip'; } \
    && ok "T-INIT-SIBLING with a merged AND an open PR the parent is still live and keeps the selection" \
    || bad "T-INIT-SIBLING mixed PRs sel=$(isel) $(out_of isb-start2 | tr '\n' ' ')"
  # Only merged (the open one closes): the PR step is done, the selection is no longer live.
  ib isb-pr3 initiative pr --slug ip --url https://github.com/o/r/pull/2 --state closed
  ib isb-new initiative start --slug inew --kind build --title NewWork
  { [ "$(isel | cut -d' ' -f1)" = inew ] && out_of isb-new | grep -q 'SELECTED inew'; } \
    && ok "T-INIT-SELECT a parent whose PR step is done no longer holds the selection: a new start selects itself" \
    || bad "T-INIT-SELECT not-live sel=$(isel) $(out_of isb-new | tr '\n' ' ')"
  ib isel-q initiative start --slug iq --kind fix --title Quick --tier quick --select
  { [ "$(isel | cut -d' ' -f1)" = iq ] \
    && [ "$(ifield iq '[s.get("skip_reason") for s in d["steps"]]')" = "['not requested', 'quick tier', 'quick tier', 'quick tier', None, 'quick tier', None]" ]; } \
    && ok "T-INIT-SELECT --select moves a live selection; --tier quick skips investigate/plan/plan-review/fix-qa, reproduce 'not requested'" \
    || bad "T-INIT-SELECT --select sel=$(isel) steps=$(ifield iq '[s.get("skip_reason") for s in d["steps"]]')"
  ib isel-sib initiative start --slug iq-fix --kind fix --title QuickSibling --select
  { [ "$(isel | cut -d' ' -f1)" = iq-fix ] && out_of isel-sib | grep -q 'WARN: follow-up on iq?'; } \
    && ok "T-INIT-SELECT --select of a sibling of the selected slug is allowed and prints the follow-up WARN" \
    || bad "T-INIT-SELECT sibling --select sel=$(isel) $(out_of isel-sib | tr '\n' ' ')"
  _ioldrun="$(ifield iq-fix 'd["run"]["id"]')"
  ib isel-nr initiative start --new-run --slug iq-fix --kind fix --title QuickSibling
  _inewrun="$(ifield iq-fix 'd["run"]["id"]')"
  { [ "$(rc_of isel-nr)" = 0 ] && [ "$_inewrun" != "$_ioldrun" ] && [ "$(isel)" = "iq-fix $_inewrun" ] \
    && [ -f "$IDIR/archive/iq-fix.$_ioldrun.yml" ]; } \
    && ok "T-INIT-NEWRUN --new-run archives the old record and rewrites the selection's run_id" \
    || bad "T-INIT-NEWRUN old=$_ioldrun new=$_inewrun sel=$(isel) $(out_of isel-nr | tr '\n' ' ')"

  # ── T-INIT-RESUME and the context file (B9) ──────────────────────────────────────────────────
  # Baseline: an unrelated active pipeline recorded in the context file. Only initiative commands
  # run between the snapshot and the comparison (log-response DOES update the context, by design).
  mkdir -p "$IR/.dev/proposals/unrelated-pipeline"
  ib ictx0 set-context --slug unrelated-pipeline
  ICTX="$IR/.dev/forge-context.$DS.yml"
  cp "$ICTX" "$WORK/init-ctx.before" 2>/dev/null
  ib ictx1 initiative start --slug ictx --kind build --title ContextProbe
  ib ires initiative resume --slug ip
  { [ "$(rc_of ires)" = 0 ] && [ "$(isel | cut -d' ' -f1)" = ip ] \
    && [ "$(ifield ip 'len(d["run"]["owners"])')" = 1 ]; } \
    && ok "T-INIT-RESUME selects the record and keeps one owner entry for the same incarnation" \
    || bad "T-INIT-RESUME rc=$(rc_of ires) sel=$(isel) $(out_of ires | tr '\n' ' ')"
  ib iside initiative start --slug iside --kind adhoc --title Side --end-result Done --task t1=One
  ib iside2 initiative step done --slug iside --step t1
  { [ -f "$WORK/init-ctx.before" ] && cmp -s "$WORK/init-ctx.before" "$ICTX" \
    && grep -q 'active_pipeline: unrelated-pipeline' "$ICTX"; } \
    && ok "T-INIT-CONTEXT start, resume and a local side item leave forge-context.<session>.yml byte-identical" \
    || bad "T-INIT-CONTEXT the context file changed: $(diff "$WORK/init-ctx.before" "$ICTX" | tr '\n' ' ')"

  # ── T-INIT-SCAFFOLD (S4) ─────────────────────────────────────────────────────────────────────
  cp "$IDIR/selection.$DS.yml" "$WORK/init-sel.live"
  ib isc0 log --slug isc0 --stage proposal --from claude --to claude --prompt p
  ib isc1 log --slug isc1 --stage review --from claude --to claude-opus --prompt p
  { [ "$(ifield isc0 '[s.get("skip_reason") for s in d["steps"]].count(None)')" = 9 ] \
    && [ "$(ifield isc1 'd["steps"][0].get("skip_reason")')" = "started at review" ] \
    && [ "$(ifield isc1 'd["kind"]')" = build ] \
    && cmp -s "$WORK/init-sel.live" "$IDIR/selection.$DS.yml" \
    && out_of isc1 | grep -q 'WARN: isc1 planned; selection stays on '; } \
    && ok "T-INIT-SCAFFOLD log --stage proposal/review scaffolds the build template (earlier steps skipped) and never moves a live selection" \
    || bad "T-INIT-SCAFFOLD log $(out_of isc1 | tr '\n' ' ')"
  fx_lock(){ ib "lk-$1-$2" infra-lock "$3" --slug "$1" --stage "$2" ${4:-}; }
  fx_lock isc2 fix-code acquire
  ib isc2 dispatch --slug isc2 --stage fix-code --worker claude-opus
  { [ "$(rc_of isc2)" = 0 ] && [ "$(ifield isc2 'd["kind"]')" = fix ] \
    && [ "$(ifield isc2 '[s["id"] for s in d["steps"] if s.get("skip_reason") == "started at fix-code"]')" = "['reproduce', 'investigate', 'plan', 'plan-review']" ]; } \
    && ok "T-INIT-SCAFFOLD the in-process row of a real fix-code dispatch scaffolds the fix template" \
    || bad "T-INIT-SCAFFOLD dispatch rc=$(rc_of isc2) $(out_of isc2 | tr '\n' ' ')"
  iclose 1 isc2 fix-code claude-opus
  fx_lock isc2 fix-code release --force
  ib isc3 initiative start --slug isc3 --kind fix --title Repro
  ib isc3d dispatch --slug isc3 --stage fix-reproduce --worker claude-opus
  { [ "$(ifield isc3 'd["steps"][0].get("skipped_at")')" = None ] \
    && [ "$(ifield isc3 'd["steps"][0]["id"]')" = reproduce ]; } \
    && ok "T-INIT-SCAFFOLD a fix-reproduce row unskips the 'not requested' reproduce step" \
    || bad "T-INIT-SCAFFOLD fix-reproduce $(ifield isc3 'd["steps"][0]')"
  iclose 1 isc3 fix-reproduce claude-opus

  # ── T-INIT-LOCK: a held lock never changes row birth (log and in-process dispatch) ─────────────
  ihold isc4 5
  ibs isc4 log --slug isc4 --stage proposal --from claude --to claude --prompt p
  _ilk=""
  [ "$(rc_of isc4)" = 0 ] || _ilk="$_ilk rc=$(rc_of isc4)"
  [ "$(wc -l < "$WORK/isc4.out" | tr -d ' ')" = 1 ] && grep -q '^Logged: claude → claude | isc4/proposal | ' "$WORK/isc4.out" || _ilk="$_ilk stdout"
  grep -q 'WARN: initiative scaffold for isc4 not written' "$WORK/isc4.err" || _ilk="$_ilk no-WARN"
  grep -q 'stage: proposal' "$IR/.dev/proposals/isc4/forge-log.yml" || _ilk="$_ilk no-row"
  [ ! -e "$IDIR/isc4.yml" ] || _ilk="$_ilk wrote-under-held-lock"
  wait "$_ih_pid" 2>/dev/null; rm -f "$IDIR/.lock/isc4.lock.held"
  ib isc4b log --slug isc4 --stage review --from claude --to claude-opus --prompt p
  [ -f "$IDIR/isc4.yml" ] || _ilk="$_ilk next-row-did-not-retry"
  ihold isc5 5
  ibs isc5 dispatch --slug isc5 --stage review --worker codex-a
  [ "$(rc_of isc5)" = 0 ] || _ilk="$_ilk dispatch-rc=$(rc_of isc5)"
  grep -q '^DISPATCHED stage=review worker=codex-a slug=isc5 ' "$WORK/isc5.out" || _ilk="$_ilk dispatch-stdout"
  grep -q 'WARN: initiative scaffold for isc5 not written' "$WORK/isc5.err" || _ilk="$_ilk dispatch-no-WARN"
  grep -q 'stage: review' "$IR/.dev/proposals/isc5/forge-log.yml" || _ilk="$_ilk dispatch-no-row"
  wait "$_ih_pid" 2>/dev/null; rm -f "$IDIR/.lock/isc5.lock.held"
  iclose 3 isc5 review codex-a
  chmod 555 "$IDIR"
  ibs isc6 log --slug isc6 --stage proposal --from claude --to claude --prompt p
  chmod 755 "$IDIR"
  [ "$(rc_of isc6)" = 0 ] && grep -q '^Logged: ' "$WORK/isc6.out" && grep -q 'WARN: initiative scaffold for isc6 not written' "$WORK/isc6.err" \
    && grep -q 'stage: proposal' "$IR/.dev/proposals/isc6/forge-log.yml" || _ilk="$_ilk unwritable-dir"
  [ -z "$_ilk" ] \
    && ok "T-INIT-LOCK held lock / unwritable dir: log and dispatch exit 0, stdout unchanged, row written, one WARN; the next row retries" \
    || bad "T-INIT-LOCK:$_ilk $(cat "$WORK/isc4.err" "$WORK/isc5.err" "$WORK/isc6.err" 2>/dev/null | tr '\n' ' ')"

  # ── T-INIT-STEP ──────────────────────────────────────────────────────────────────────────────
  ib ist-v initiative step done --slug ip --step verify
  ib ist-p initiative step done --slug ip --step pr
  ib ist-s initiative step skip --slug ip --step review --reason not-needed
  _iskip="$(ifield ip '[s.get("skip_reason") for s in d["steps"] if s["id"] == "review"][0]')"
  ib ist-u initiative step unskip --slug ip --step review
  # R3 (S3): a confirmation binds to the step's closed attempt in this run, so with no incorporate row
  # it is refused; after a closed incorporate row it records that row's log index.
  ib ist-c0 initiative step done --slug ip --step incorporate
  ib ist-cl log --slug ip --stage incorporate --from claude --to claude-opus --prompt p
  ib ist-cr log-response --slug ip --to claude-opus --stage incorporate --response FORGE_DONE:_incorporate
  ib ist-c initiative step done --slug ip --step incorporate
  _icidx="$(python3 -c 'import sys,yaml; e=(yaml.safe_load(open(sys.argv[1])) or {}).get("entries") or []; print([i for i, r in enumerate(e) if r.get("stage") == "incorporate"][-1])' "$IR/.dev/proposals/ip/forge-log.yml" 2>/dev/null)"
  { [ "$(rc_of ist-v)" = 2 ] && out_of ist-v | grep -q 'CLEAR' && [ "$(rc_of ist-p)" = 2 ] \
    && [ "$_iskip" = not-needed ] \
    && [ "$(ifield ip '[s.get("skipped_at") for s in d["steps"] if s["id"] == "review"][0]')" = None ] \
    && [ "$(rc_of ist-c0)" = 2 ] && out_of ist-c0 | grep -q 'no closed attempt in this run' \
    && [ "$(rc_of ist-c)" = 0 ] && [ -n "$_icidx" ] \
    && [ "$(ifield ip '[s.get("confirmed_index") for s in d["steps"] if s["id"] == "incorporate"][0]')" = "$_icidx" ] \
    && [ "$(ifield ip '[bool(s.get("confirmed_at")) for s in d["steps"] if s["id"] == "incorporate"][0]')" = True ]; } \
    && ok "T-INIT-STEP done is refused on verify (CLEAR only) and on the PR step; skip/unskip; done confirms a stage step" \
    || bad "T-INIT-STEP v=$(rc_of ist-v) p=$(rc_of ist-p) skip=$_iskip c0=$(rc_of ist-c0) c=$(rc_of ist-c) idx=$_icidx $(out_of ist-c0 | tr '\n' ' ') | $(out_of ist-c | tr '\n' ' ')"

  # ── T-INIT-TASK: declare, no-op, refuse-without-replace, worker identity ─────────────────────
  ib itk1 initiative task set --slug ip --step coding --noun commit-group --task g1=One --task g2=Two
  ib itk2 initiative task set --slug ip --step coding --noun commit-group --task g1=One --task g2=Two
  ib itk3 initiative task done --slug ip --step coding --task g1
  cp "$IDIR/ip.yml" "$WORK/init-ip.ticked"
  ib itk4 initiative task set --slug ip --step coding --task g1=One --task g3=Three
  { out_of itk1 | grep -q 'DECLARED 2 task' && out_of itk2 | grep -q 'UNCHANGED' && out_of itk3 | grep -q 'TICKED ip/coding/g1' \
    && [ "$(rc_of itk4)" = 0 ] && out_of itk4 | grep -q 'refused without --replace' && cmp -s "$WORK/init-ip.ticked" "$IDIR/ip.yml"; } \
    && ok "T-INIT-TASK identical re-declaration is a no-op; a different set after a tick is refused without --replace (exit 0, WARN)" \
    || bad "T-INIT-TASK $(out_of itk1 | tr '\n' ' ') | $(out_of itk2 | tr '\n' ' ') | $(out_of itk4 | tr '\n' ' ')"
  ib itk-d dispatch --slug ip --stage implementation --worker codex-a
  iw 3 itk-w1 initiative task set --slug ip --step implementation --task r1=Revise
  iw 4 itk-w2 initiative task set --slug ip --step implementation --task r2=Other
  iw 4 itk-w3 initiative task done --slug ip --step implementation --task r1
  { [ "$(rc_of itk-d)" = 0 ] && out_of itk-w1 | grep -q 'DECLARED 1 task' \
    && [ "$(ifield ip '[s.get("tasks_declared_by") for s in d["steps"] if s["id"] == "implementation"][0]')" = codex-a ] \
    && [ "$(rc_of itk-w2)" = 0 ] && out_of itk-w2 | grep -q 'caller codex-b has no open row' \
    && [ "$(rc_of itk-w3)" = 0 ] && out_of itk-w3 | grep -q 'WARN' \
    && [ "$(ifield ip '[t["done_at"] for s in d["steps"] if s["id"] == "implementation" for t in s["tasks"]][0]')" = None ]; } \
    && ok "T-INIT-TASK a worker with an open row on the step writes; a worker without one gets one WARN and exit 0" \
    || bad "T-INIT-TASK worker $(out_of itk-w1 | tr '\n' ' ') | $(out_of itk-w2 | tr '\n' ' ') | $(out_of itk-w3 | tr '\n' ' ')"
  iclose 3 ip implementation codex-a
  ib itk-s1 initiative task set --slug ip --step qa --task q1=One --task q2=Two
  run_in_pane "$DS:0.0" itk-par "( cd $IR && $IENV $BRIDGE initiative task done --slug ip --step qa --task q1 & $IENV $BRIDGE initiative task done --slug ip --step qa --task q2 & wait )"
  { [ "$(ifield ip '[bool(t["done_at"]) for s in d["steps"] if s["id"] == "qa" for t in s["tasks"]]')" = "[True, True]" ]; } \
    && ok "T-INIT-TASK two simultaneous task done calls on one record both land (the writer lock serialises them)" \
    || bad "T-INIT-TASK parallel $(out_of itk-par | tr '\n' ' ') $(ifield ip '[s for s in d["steps"] if s["id"] == "qa"]')"
  ib itk-miss initiative task done --slug no-such-record --step coding --task g1
  { [ "$(rc_of itk-miss)" = 0 ] && out_of itk-miss | grep -q 'WARN: initiative task done: no valid record'; } \
    && ok "T-INIT-TASK a missing record is one WARN and exit 0 (never blocks a stage)" \
    || bad "T-INIT-TASK missing rc=$(rc_of itk-miss) $(out_of itk-miss | tr '\n' ' ')"
  # Round 5 B8: an infrastructure failure on the worker path (no library, state not writable) is also
  # ONE WARN and exit 0, from a Claude and a Codex worker pane; any other subcommand still fails.
  _itk=""
  for _p in 2 4; do
    run_in_pane "$DS:0.$_p" "itk-nolib-$_p" "( cd $IR && FORGE_INITIATIVE_LIB=$WORK/absent/forge_initiative.py $IENV $BRIDGE initiative task done --slug ip --step coding --task g1 >$WORK/itk-nolib-$_p.out 2>$WORK/itk-nolib-$_p.err )"
    [ "$(rc_of "itk-nolib-$_p")" = 0 ] && [ "$(grep -c '^WARN' "$WORK/itk-nolib-$_p.err")" = 1 ] && [ "$(wc -l < "$WORK/itk-nolib-$_p.err" | tr -d ' ')" = 1 ] \
      || _itk="$_itk nolib-$_p(rc=$(rc_of "itk-nolib-$_p"): $(tr '\n' ' ' < "$WORK/itk-nolib-$_p.err"))"
    chmod 555 "$IDIR"
    run_in_pane "$DS:0.$_p" "itk-ro-$_p" "( cd $IR && $IENV $BRIDGE initiative task set --slug ip --step qa --task q9=Nine >$WORK/itk-ro-$_p.out 2>$WORK/itk-ro-$_p.err )"
    chmod 755 "$IDIR"
    [ "$(rc_of "itk-ro-$_p")" = 0 ] && [ "$(grep -c '^WARN' "$WORK/itk-ro-$_p.err")" = 1 ] && [ "$(wc -l < "$WORK/itk-ro-$_p.err" | tr -d ' ')" = 1 ] \
      || _itk="$_itk unwritable-$_p(rc=$(rc_of "itk-ro-$_p"): $(tr '\n' ' ' < "$WORK/itk-ro-$_p.err"))"
  done
  run_in_pane "$DS:0.0" itk-nolib-step "( cd $IR && FORGE_INITIATIVE_LIB=$WORK/absent/forge_initiative.py $IENV $BRIDGE initiative show --slug ip )"
  [ "$(rc_of itk-nolib-step)" != 0 ] || _itk="$_itk show-without-library-succeeded"
  [ -z "$_itk" ] \
    && ok "T-INIT-TASK a missing library or unwritable state on the worker task path is one WARN and exit 0 (Claude and Codex panes); other subcommands keep their status" \
    || bad "T-INIT-TASK infrastructure:$_itk"

  # ── T-INIT-PR: identity from the URL, mismatch refusal, refresh with a stubbed gh ─────────────
  ib ipr1 initiative pr --slug ip --url https://github.com/o/r/pull/12 --state open
  ib ipr2 initiative pr --slug ip --url https://github.com/o/r/pull/12 --repo o/r --number 13 --state open
  ib ipr3 initiative pr --slug ip --url https://example.com/o/r/pull/12 --state open
  { [ "$(rc_of ipr1)" = 0 ] && [ "$(ifield ip '[(p["repo"], p["number"], p["state"]) for p in d["prs"] if p["number"] == 12]')" = "[('o/r', 12, 'open')]" ] \
    && [ "$(rc_of ipr2)" = 2 ] && out_of ipr2 | grep -q 'disagrees' && [ "$(rc_of ipr3)" = 2 ]; } \
    && ok "T-INIT-PR (repo, number) comes from the URL; a mismatched --number and a non-GitHub URL are refused" \
    || bad "T-INIT-PR $(out_of ipr1 | tr '\n' ' ') | $(out_of ipr2 | tr '\n' ' ')"
  mkdir -p "$WORK/ghbin"
  cat > "$WORK/ghbin/gh" <<GHSTUB
#!/bin/sh
echo "\$*" >> "$WORK/gh.calls"
[ -n "\${GH_STUB_SLEEP:-}" ] && sleep "\$GH_STUB_SLEEP"
printf '{"state":"MERGED","url":"https://github.com/%s/pull/%s"}' "\$5" "\$3"
GHSTUB
  chmod +x "$WORK/ghbin/gh"; : > "$WORK/gh.calls"
  run_in_pane "$DS:0.0" iprr "( cd $IR && PATH=$WORK/ghbin:\$PATH $IENV $BRIDGE initiative pr-refresh --slug ip )"
  { [ "$(rc_of iprr)" = 0 ] && grep -q '^pr view 12 --repo o/r --json state,url$' "$WORK/gh.calls" \
    && ! grep -q 'pr list' "$WORK/gh.calls" \
    && [ "$(ifield ip '[p["state"] for p in d["prs"] if p["number"] == 12][0]')" = merged ]; } \
    && ok "T-INIT-PR pr-refresh asks gh only about each recorded (repo, number) with --repo, never gh pr list" \
    || bad "T-INIT-PR refresh rc=$(rc_of iprr) calls=$(tr '\n' ';' < "$WORK/gh.calls") $(out_of iprr | tr '\n' ' ')"
  ib ipr4 initiative start --slug iprt --kind adhoc --title Timeout --end-result E --task t1=One
  ib ipr5 initiative pr --slug iprt --url https://github.com/o/r/pull/5 --state open
  _ipr_t0=$(date +%s)
  run_in_pane "$DS:0.0" iprt "( cd $IR && GH_STUB_SLEEP=9 PATH=$WORK/ghbin:\$PATH $IENV $BRIDGE initiative pr-refresh --slug iprt )"
  _ipr_dt=$(( $(date +%s) - _ipr_t0 ))
  { [ "$(rc_of iprt)" = 0 ] && out_of iprt | grep -q 'failed or timed out' && [ "$_ipr_dt" -lt 9 ] \
    && [ "$(ifield iprt '[p["state"] for p in d["prs"]][0]')" = open ]; } \
    && ok "T-INIT-PR a gh that hangs is cut at 5 s per PR: WARN, exit 0, the recorded state stands" \
    || bad "T-INIT-PR timeout rc=$(rc_of iprt) took=${_ipr_dt}s $(out_of iprt | tr '\n' ' ')"
  # Round 5 B1 (R3 §9.1), through the SHELL entry point: block gh mid-refresh, start a new run that
  # records the SAME PR pair, release gh; the old run's result is discarded with its WARN and the newer
  # record is unchanged. (The library test calls the inner `pr --run-id`; this drives pr-refresh.)
  mkdir -p "$WORK/ghbin-block"
  cat > "$WORK/ghbin-block/gh" <<GHBLOCK
#!/bin/sh
: > "$WORK/gh.blocked"
n=0; while [ ! -f "$WORK/gh.release" ] && [ \$n -lt 40 ]; do sleep 0.1; n=\$((n+1)); done
printf '{"state":"CLOSED","url":"https://github.com/%s/pull/%s"}' "\$5" "\$3"
GHBLOCK
  chmod +x "$WORK/ghbin-block/gh"; rm -f "$WORK/gh.blocked" "$WORK/gh.release"
  ib iprn0 initiative start --slug iprn --kind adhoc --title Race --end-result E --task t1=One
  ib iprn1 initiative pr --slug iprn --url https://github.com/o/r/pull/21 --state open
  run_in_pane "$DS:0.0" iprn "( cd $IR && { PATH=$WORK/ghbin-block:\$PATH $IENV $BRIDGE initiative pr-refresh --slug iprn >$WORK/iprn.out 2>$WORK/iprn.err & } ; \
    n=0; while [ ! -f $WORK/gh.blocked ] && [ \$n -lt 40 ]; do sleep 0.1; n=\$((n+1)); done; sleep 1.1; \
    $IENV $BRIDGE initiative start --new-run --slug iprn --kind adhoc --title Race --end-result E --task t1=One >/dev/null 2>&1; \
    $IENV $BRIDGE initiative pr --slug iprn --url https://github.com/o/r/pull/21 --state open >/dev/null 2>&1; \
    cp $IDIR/iprn.yml $WORK/iprn.newer; : > $WORK/gh.release; wait )"
  { [ -f "$WORK/gh.blocked" ] && grep -q 'WARN: run changed during refresh; result discarded (o/r#21)' "$WORK/iprn.err" \
    && cmp -s "$IDIR/iprn.yml" "$WORK/iprn.newer" \
    && [ "$(ifield iprn '[p["state"] for p in d["prs"]][0]')" = open ]; } \
    && ok "T-INIT-PR a refresh blocked in gh while a new run records the same PR is discarded at the shell entry (WARN; newer record unchanged)" \
    || bad "T-INIT-PR blocked refresh blocked=$([ -f "$WORK/gh.blocked" ] && echo y) err=[$(tr '\n' ' ' < "$WORK/iprn.err")] $(diff "$IDIR/iprn.yml" "$WORK/iprn.newer" | head -4 | tr '\n' ' ')"

  # ── T-INIT-SHOW / T-INIT-CHECK ───────────────────────────────────────────────────────────────
  ib ishow initiative show --slug ip
  # Deliberately unclaimed: under the enforce default the plan check would refuse it (requirement 7).
  run_in_pane "$DS:0.0" ichk-log "( cd $IR && $IENV FORGE_INITIATIVE_MODE=observe $BRIDGE log --slug ip --stage adhoc --from claude --to codex-b --prompt unclaimed )"
  ib ichk initiative check --slug ip
  ib ichk-close log-response --slug ip --to codex-b --stage adhoc --response done
  { out_of ishow | grep -q 'the Command Center bar uses the same rules (standing above)' \
    && ! out_of ishow | grep -qE '[0-9]+ of [0-9]+' \
    && [ "$(rc_of ichk)" = 0 ] && out_of ichk | grep -q 'record ip: valid' \
    && out_of ichk | grep -q 'UNCLAIMED run row .* stage=adhoc'; } \
    && ok "T-INIT-SHOW/CHECK show prints stored facts and no count; check validates and lists run rows no step claims" \
    || bad "T-INIT-SHOW/CHECK $(out_of ishow | tr '\n' ' ') | $(out_of ichk | tr '\n' ' ')"

  unset -f ib ibs iw ifield isel iclose ihold fx_lock
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — cc-initiative-progress-bar CG1)"
fi

echo "── cc-initiative-progress-bar CG4: plan check, verdict capture, unchanged paths (real tmux) ──"
if command -v tmux >/dev/null 2>&1; then
  DS="fbipc-$$"; PR_="$(mkR planroot)"
  mk_session "$DS" 220 50 "$PR_"
  sleep 1
  PP="$WORK/plan-prompts"; mkdir -p "$PP"
  for _s in adhoc invented fix-reproduce fix-scout fix-qa fix-qa-retry review; do
    printf 'plan prompt for {{slug}} at {{stage}} to {{worker}}\n' > "$PP/$_s.txt"
  done
  PLOCKS="$PR_/.dev/forge-tmp/plan-infra-locks"; mkdir -p "$PLOCKS"
  PENV="FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$PP FORGE_INFRA_LOCK_DIR=$PLOCKS FORGE_WORKER_HYGIENE_MODE=observe"
  PEV="$PR_/.dev/forge-tmp/orchestrator-events.log"
  pb(){ local tag="$1" mode="$2"; shift 2; run_in_pane "$DS:0.0" "$tag" "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=$mode $BRIDGE $* )"; }
  pbs(){ local tag="$1" mode="$2"; shift 2; run_in_pane "$DS:0.0" "$tag" "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=$mode $BRIDGE $* >$WORK/$tag.out 2>$WORK/$tag.err )"; }
  pclose(){ run_in_pane "$DS:0.$1" "pclose-$2-$3" "( cd $PR_ && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $2 --stage $3 --status DONE --worker $4 --message $5 --quiet )"; }
  pfield(){ python3 -c 'import sys,yaml; d=yaml.safe_load(open(sys.argv[1])); print(eval(sys.argv[2]))' "$PR_/.dev/initiatives/$1.yml" "$2" 2>/dev/null; }

  # ── T-INIT-PLAN registered and operational stages pass in ENFORCE with no record ────────────
  _ipreg="$(python3 -c 'import json,sys; print(" ".join(s for s in json.load(open(sys.argv[1]))["stages"] if not s.startswith("fix-") and s not in ("qa", "qa-retry")))' "$ROOT/config/orchestrator-assets.json")"
  # orchestrator-delegation D2: a new pane-0 qa/qa-retry row is retired (LOCAL_QA_RETIRED), never planned.
  run_in_pane "$DS:0.0" ipl-qa "( cd $PR_ && for s in qa qa-retry; do $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE log --slug pc-\$s --stage \$s --from claude --to claude --prompt p 2>&1 | grep -q LOCAL_QA_RETIRED && echo RETIRED:\$s; done )"
  [ "$(out_of ipl-qa | grep -c RETIRED:)" = 2 ] && ok "T-INIT-PLAN local qa/qa-retry rows are retired in enforce" || bad "T-INIT-PLAN local qa $(out_of ipl-qa | tr '\n' ' ')"
  run_in_pane "$DS:0.0" ipl-reg "( cd $PR_ && for s in $_ipreg commit-review pr-review sync-main finalize; do $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE log --slug pc-\$s --stage \$s --from claude --to claude --prompt p >/dev/null 2>&1 || echo REFUSED:\$s; done )"
  pb ipl-rep enforce dispatch --slug pc-rep --stage fix-reproduce --worker claude-opus
  pclose 1 pc-rep fix-reproduce claude-opus d
  pb ipl-sct enforce dispatch --slug pc-sct --stage fix-scout --worker codex-a
  pclose 3 pc-sct fix-scout codex-a d
  { ! out_of ipl-reg | grep -q 'REFUSED:' && [ "$(rc_of ipl-rep)" = 0 ] && [ "$(rc_of ipl-sct)" = 0 ] \
    && ! grep -q 'reason=initiative-plan-missing' "$PEV"; } \
    && ok "T-INIT-PLAN every registered stage (log; fix-reproduce/fix-scout via dispatch) and every exempt stage passes in enforce with no record" \
    || bad "T-INIT-PLAN registered $(out_of ipl-reg | tr '\n' ' ') rep=$(rc_of ipl-rep) sct=$(rc_of ipl-sct) $(grep 'initiative-plan-missing' "$PEV" | tr '\n' ' ')"

  # ── T-INIT-PLAN an invented stage: observe warns, enforce refuses (log and dispatch) ──────────
  pbs ipl-obs observe log --slug pc-inv --stage invented --from claude --to codex-b --prompt p
  { [ "$(rc_of ipl-obs)" = 0 ] && grep -q '^Logged: ' "$WORK/ipl-obs.out" \
    && grep -q 'WARN: INITIATIVE_PLAN_MISSING (observe mode, requirement 2)' "$WORK/ipl-obs.err" \
    && grep -q 'initiative start --slug pc-inv --kind adhoc' "$WORK/ipl-obs.err" \
    && grep -q 'GUARD_WARN: pipeline=pc-inv stage=invented reason=initiative-plan-missing requirement=2 mode=observe' "$PEV"; } \
    && ok "T-INIT-PLAN observe: an invented stage warns with the exact start command and the row is still written" \
    || bad "T-INIT-PLAN observe rc=$(rc_of ipl-obs) $(cat "$WORK/ipl-obs.err" | tr '\n' ' ')"
  pb ipl-obsc observe log-response --slug pc-inv --to codex-b --stage invented --response done
  pb ipl-enf enforce log --slug pc-inv2 --stage invented --from claude --to codex-b --prompt p
  pb ipl-enfd enforce dispatch --slug pc-inv3 --stage adhoc --worker codex-b
  { [ "$(rc_of ipl-enf)" = 6 ] && [ "$(rc_of ipl-enfd)" = 6 ] \
    && out_of ipl-enf | grep -q '^INITIATIVE_PLAN_MISSING (requirement 2): ' && out_of ipl-enfd | grep -q '^INITIATIVE_PLAN_MISSING (requirement 2): ' \
    && [ ! -f "$PR_/.dev/proposals/pc-inv2/forge-log.yml" ] && [ ! -f "$PR_/.dev/proposals/pc-inv3/forge-log.yml" ] \
    && grep -q 'GUARD_BLOCK: pipeline=pc-inv3 stage=adhoc reason=initiative-plan-missing requirement=2 mode=enforce' "$PEV"; } \
    && ok "T-INIT-PLAN enforce: an invented stage (log) and an unplanned adhoc dispatch exit 6 before any row is written" \
    || bad "T-INIT-PLAN enforce log=$(rc_of ipl-enf) dispatch=$(rc_of ipl-enfd) $(out_of ipl-enfd | tr '\n' ' ')"
  pb ipl-rec enforce initiative start --slug pc-rec --kind adhoc --title Rec --end-result E --task t1=One
  pb ipl-noclaim enforce dispatch --slug pc-rec --stage adhoc --worker codex-b
  pb ipl-add enforce initiative step add --slug pc-rec --id side --title Side --stages adhoc
  pb ipl-claim enforce dispatch --slug pc-rec --stage adhoc --worker codex-b
  { [ "$(rc_of ipl-noclaim)" = 6 ] && out_of ipl-noclaim | grep -q 'initiative step add --slug pc-rec --id <id> --title "..." --stages adhoc' \
    && [ "$(rc_of ipl-claim)" = 0 ]; } \
    && ok "T-INIT-PLAN a record with no claiming step is refused with the step add command; a claiming step passes" \
    || bad "T-INIT-PLAN claim noclaim=$(rc_of ipl-noclaim) claim=$(rc_of ipl-claim) $(out_of ipl-claim | tr "\n" " ")"
  pclose 4 pc-rec adhoc codex-b d
  pb ipl-sib enforce initiative start --slug pc-par --kind build --title Parent
  pb ipl-sibd enforce dispatch --slug pc-par-fix --stage adhoc --worker codex-b
  { [ "$(rc_of ipl-sibd)" = 6 ] && out_of ipl-sibd | grep -q 'Follow-up on pc-par? Record it as a step of pc-par instead'; } \
    && ok "T-INIT-PLAN a slug that extends an active record leads with the sibling hint" \
    || bad "T-INIT-PLAN sibling $(out_of ipl-sibd | tr '\n' ' ')"
  # ── T-INIT-PLAN-REQ (R3 S15 §9.1; Round 4 F7, round 5 B4): requirements 1-7 through the REAL log AND
  # dispatch, with the row's own (session, incarnation): invalid record, skipped step, unreadable log and
  # every fresh-run recovery included. Each refusal names its requirement on BOTH paths; its printed
  # command is RUN AS PRINTED (placeholders filled) with the exit status that command must have; then
  # the same log and the same dispatch pass, and the passing dispatch wrote a real row with a delivery. ──
  DS2="fbipc2-$$"; mk_session "$DS2" 220 50 "$PR_"; sleep 1
  _ipq=""
  preq(){ local tag="$1" n="$2"                   # refusal shape: exit 6, requirement n, a printed command
    [ "$(rc_of "$tag")" = 6 ] && out_of "$tag" | grep -q "^INITIATIVE_PLAN_MISSING (requirement $n): " \
      && out_of "$tag" | grep -q "^  \[requirement $n\] " || _ipq="$_ipq $tag-not-req$n(rc=$(rc_of "$tag"))"; }
  prun(){ local tag="$1" pane="$2" which="${3:-1}" want="${4:-0}"  # run the which-th printed command, as printed
    out_of "$tag" | grep '^    ~/bin/forge-bridge initiative ' | sed -n "${which}p" | sed -E \
      "s#^    ~/bin/forge-bridge#$BRIDGE#; s#<descriptive-slug>#pc-desc#g; s#<id>=<title>#w1=Work#g; s#<id>#w9#g" > "$WORK/$tag.cmd"
    [ -s "$WORK/$tag.cmd" ] || _ipq="$_ipq $tag-no-command"
    run_in_pane "$pane" "$tag-run" "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce bash $WORK/$tag.cmd )"
    [ "$(rc_of "$tag-run")" = "$want" ] || _ipq="$_ipq $tag-command-rc$(rc_of "$tag-run")-not-$want($(out_of "$tag-run" | tr '\n' ' '))"; }
  plog(){ run_in_pane "$1" "$2" "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE log --slug $3 --stage adhoc --from claude --to codex-b --prompt p )"; }
  pdis(){ pb "$1" enforce dispatch --slug "$2" --stage adhoc --worker codex-b; }
  # both paths refuse with requirement n (nothing written by either)
  pboth(){ local tag="$1" slug="$2" n="$3"
    plog "$DS:0.0" "$tag" "$slug"; preq "$tag" "$n"
    pdis "$tag-d" "$slug"; preq "$tag-d" "$n"; }
  # after the fix: the same log passes (closed again), then the same dispatch passes with a real row and
  # a broker delivery, and its worker closes it.
  ppass(){ local tag="$1" slug="$2"
    plog "$DS:0.0" "$tag-log" "$slug"; [ "$(rc_of "$tag-log")" = 0 ] || _ipq="$_ipq $tag-log-rerun($(out_of "$tag-log" | head -3 | tr '\n' ' '))"
    pb "$tag-logc" enforce log-response --slug "$slug" --to codex-b --stage adhoc --response done
    pdis "$tag-dis" "$slug"; [ "$(rc_of "$tag-dis")" = 0 ] || _ipq="$_ipq $tag-dispatch-rerun($(out_of "$tag-dis" | head -3 | tr '\n' ' '))"
    python3 - "$PR_/.dev/proposals/$slug/forge-log.yml" <<'PY' || _ipq="$_ipq $tag-no-dispatched-row"
import sys, yaml
rows = (yaml.safe_load(open(sys.argv[1])) or {}).get("entries") or []
last = rows[-1] if rows else {}
sys.exit(0 if last.get("stage") == "adhoc" and last.get("to") == "codex-b" and last.get("response") is None
         and str(last.get("delivery_id") or "").startswith("delivery-") else 1)
PY
    pclose 4 "$slug" adhoc codex-b d; }
  # 1. the shared `adhoc` slug: the printed start names a descriptive slug.
  pboth ipq1 adhoc 1; prun ipq1 "$DS:0.0"; ppass ipq1 pc-desc
  # 2. no record: the printed start.
  pboth ipq2 pc-r2 2; prun ipq2 "$DS:0.0"; ppass ipq2 pc-r2
  # 2. an INVALID record: the printed check is a diagnostic (exit 1, names the field); after the plan is
  #    rewritten the same rows pass.
  printf 'schema: nope\n' > "$PR_/.dev/initiatives/pc-r2b.yml"
  pboth ipq2b pc-r2b 2; prun ipq2b "$DS:0.0" 1 1
  grep -q 'INVALID record pc-r2b' "$WORK/out.ipq2b-run" 2>/dev/null || out_of ipq2b-run | grep -q 'INVALID record pc-r2b' || _ipq="$_ipq ipq2b-check-silent"
  rm -f "$PR_/.dev/initiatives/pc-r2b.yml"
  pb ipq2b-s enforce initiative start --slug pc-r2b --kind adhoc --title R2b --end-result E --step w1=Work:adhoc
  ppass ipq2b pc-r2b
  # 3. a closed plan (a historical ad hoc plan never passes): the printed --reopen.
  pb ipq3-s enforce initiative start --slug pc-r3 --kind adhoc --title R3 --end-result E --step w1=Work:adhoc
  pb ipq3-c enforce initiative close --slug pc-r3 --reason done
  pboth ipq3 pc-r3 3; prun ipq3 "$DS:0.0" 1; ppass ipq3 pc-r3
  # 4. a finished plan (PR merged), ad hoc AND build: the printed --new-run, which claims the stage.
  pb ipq4-s enforce initiative start --slug pc-r4 --kind adhoc --title R4 --end-result E --step w1=Work:adhoc
  pb ipq4-p enforce initiative pr --slug pc-r4 --url https://github.com/o/r/pull/4 --state merged
  pboth ipq4 pc-r4 4; prun ipq4 "$DS:0.0"; ppass ipq4 pc-r4
  pb ipq4b-s enforce initiative start --slug pc-r4b --kind build --title R4b
  pb ipq4b-p enforce initiative pr --slug pc-r4b --url https://github.com/o/r/pull/5 --state merged
  pboth ipq4b pc-r4b 4
  out_of ipq4b | grep -q -- '--kind build --title "..." --step "<id>=<title>:adhoc"' || _ipq="$_ipq ipq4b-new-run-has-no-claiming-step"
  sleep 1.1; prun ipq4b "$DS:0.0"; ppass ipq4b pc-r4b
  # 5. a plan owned by ANOTHER session: refused through log AND dispatch with this pane's own pair; the
  #    printed resume (run here) takes it over.
  run_in_pane "$DS2:0.0" ipq5-s "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE initiative start --slug pc-r5 --kind adhoc --title R5 --end-result E --step w1=Work:adhoc )"
  pboth ipq5 pc-r5 5; prun ipq5 "$DS:0.0"; ppass ipq5 pc-r5
  # 6. the run boundary lost (the slug log rewritten under the plan): the printed --new-run.
  run_in_pane "$DS:0.0" ipq6-0 "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE log --slug pc-r6 --stage commit-review --from claude --to claude-opus --prompt p )"
  pb ipq6-s enforce initiative start --slug pc-r6 --kind adhoc --title R6 --end-result E --step w1=Work:adhoc
  [ "$(pfield pc-r6 'd["run"]["log_floor"]')" = 1 ] || _ipq="$_ipq req6-floor-not-1"
  printf 'pipeline: pc-r6\nentries:\n' > "$PR_/.dev/proposals/pc-r6/forge-log.yml"
  pboth ipq6 pc-r6 6; sleep 1.1; prun ipq6 "$DS:0.0"; ppass ipq6 pc-r6
  # 6. an UNREADABLE slug log: not a lost boundary. The printed check reports it (exit 1); --new-run is
  #    not offered (it cannot start from that log); once valid evidence is restored the rows pass.
  pb ipq6b-s enforce initiative start --slug pc-r6b --kind adhoc --title R6b --end-result E --step w1=Work:adhoc
  mkdir -p "$PR_/.dev/proposals/pc-r6b"; printf 'entries: [unclosed\n' > "$PR_/.dev/proposals/pc-r6b/forge-log.yml"
  pboth ipq6b pc-r6b 6
  { out_of ipq6b | grep -q 'is unusable evidence' && out_of ipq6b | grep -q "$PR_/.dev/proposals/pc-r6b/forge-log.yml" \
    && ! out_of ipq6b | grep -q -- '--new-run'; } || _ipq="$_ipq ipq6b-diagnostic($(out_of ipq6b | tr '\n' ' '))"
  prun ipq6b "$DS:0.0" 1 1
  out_of ipq6b-run | grep -q 'INVALID log for pc-r6b' || _ipq="$_ipq ipq6b-check-did-not-name-the-log"
  printf 'pipeline: pc-r6b\nentries:\n' > "$PR_/.dev/proposals/pc-r6b/forge-log.yml"   # valid evidence restored
  ppass ipq6b pc-r6b
  # 7. a plan with no step claiming the stage (a build record): the printed step add.
  pb ipq7-s enforce initiative start --slug pc-r7 --kind build --title R7
  pboth ipq7 pc-r7 7; prun ipq7 "$DS:0.0"; ppass ipq7 pc-r7
  # 7. the claiming step is SKIPPED: the printed unskip.
  pb ipq7b-s enforce initiative start --slug pc-r7b --kind adhoc --title R7b --end-result E --step w1=Work:adhoc --task t1=One
  pb ipq7b-k enforce initiative step skip --slug pc-r7b --step w1 --reason later
  pboth ipq7b pc-r7b 7; prun ipq7b "$DS:0.0"; ppass ipq7b pc-r7b
  [ -z "$_ipq" ] \
    && ok "T-INIT-PLAN-REQ requirements 1-7 (shared slug, none, invalid, closed, finished ad hoc and build, foreign owner, lost boundary, unreadable log, unclaimed, skipped) refuse with their number through log AND dispatch; each printed command runs as printed; the rows then pass and the dispatch writes its row and delivery" \
    || bad "T-INIT-PLAN-REQ:$_ipq"
  unset -f preq prun plog pdis pboth ppass
  : > "$PEV"
  run_in_pane "$DS:0.0" ipl-dry "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE dispatch --slug pc-dry --stage invented --worker codex-b --dry-run >$WORK/ipl-dry.out 2>$WORK/ipl-dry.err; echo )"
  run_in_pane "$DS:0.0" ipl-dry0 "( cd $PR_ && $PENV FORGE_INITIATIVE_LIB=/nonexistent $BRIDGE dispatch --slug pc-dry --stage invented --worker codex-b --dry-run >$WORK/ipl-dry0.out 2>$WORK/ipl-dry0.err; echo )"
  { [ "$(rc_of ipl-dry)" = 0 ] && cmp -s "$WORK/ipl-dry.out" "$WORK/ipl-dry0.out" \
    && [ "$(cat "$WORK/ipl-dry.out")" = "plan prompt for {pc-dry} at {invented} to {codex-b}" ] \
    && [ ! -s "$WORK/ipl-dry.err" ] && ! grep -q 'initiative-plan-missing' "$PEV" \
    && [ ! -f "$PR_/.dev/proposals/pc-dry/forge-log.yml" ]; } \
    && ok "T-ILG-DRYRUN (initiative) --dry-run of an invented stage under enforce renders byte-identically, exits 0, emits nothing" \
    || bad "T-ILG-DRYRUN initiative rc=$(rc_of ipl-dry) out=[$(cat "$WORK/ipl-dry.out")] err=[$(cat "$WORK/ipl-dry.err")]"
  pb ipl-typo enfroce log --slug pc-typo --stage proposal --from claude --to claude --prompt p
  { [ "$(rc_of ipl-typo)" = 1 ] && out_of ipl-typo | grep -q 'FORGE_INITIATIVE_MODE must be enforce|observe' \
    && [ ! -f "$PR_/.dev/proposals/pc-typo/forge-log.yml" ]; } \
    && ok "T-INIT-PLAN an invalid FORGE_INITIATIVE_MODE is a hard error, never a silent observe" \
    || bad "T-INIT-PLAN typo rc=$(rc_of ipl-typo) $(out_of ipl-typo | tr '\n' ' ')"

  # ── T-INIT-VERDICT (S17): capture bound to the attempt row, through the REAL worker callback ───
  pb ivc0 observe initiative start --slug vc --kind fix --title Verdicts
  pb ivc-acq observe infra-lock acquire --slug vc --stage fix-qa
  pb ivc1 observe dispatch --slug vc --stage fix-qa --worker claude-opus
  mkdir -p "$PR_/.dev/qa/vc"; printf 'verdict: PASS\n' > "$PR_/.dev/qa/vc/fix-manifest.yaml"
  pclose 1 vc fix-qa claude-opus fixed
  pb ivc-rel observe infra-lock release --slug vc --stage fix-qa --force
  _ivc_ts="$(python3 -c 'import sys,yaml; print([e["timestamp"] for e in yaml.safe_load(open(sys.argv[1]))["entries"] if e["stage"] == "fix-qa"][0])' "$PR_/.dev/proposals/vc/forge-log.yml")"
  { [ "$(rc_of ivc1)" = 0 ] \
    && [ "$(pfield vc '[(a["stage"], a["row_timestamp"], a["verdict"], len(a["manifest_sha256"] or "")) for a in d["attempts"]]')" = "[('fix-qa', '$_ivc_ts', 'PASS', 64)]" ]; } \
    && ok "T-INIT-VERDICT a fix-qa DONE callback captures the manifest verdict, bound to that attempt's row timestamp" \
    || bad "T-INIT-VERDICT capture ts=$_ivc_ts attempts=$(pfield vc 'd["attempts"]')"
  # A second capture of the same row (what a later orchestrator log-response would run) adds nothing.
  ( cd "$PR_" && python3 "$ROOT/lib/forge_initiative.py" --root "$PR_" capture --slug vc --stage fix-qa --row-ts "$_ivc_ts" ) >/dev/null 2>&1
  [ "$(pfield vc "len([a for a in d['attempts'] if a['row_timestamp'] == '$_ivc_ts'])")" = 1 ] \
    && [ "$(pfield vc '[(a["run_id"] == d["run"]["id"], a["log_index"]) for a in d["attempts"]]')" = "[(True, $(python3 -c 'import sys,yaml; print([n for n, e in enumerate(yaml.safe_load(open(sys.argv[1]))["entries"]) if e["stage"] == "fix-qa"][0])' "$PR_/.dev/proposals/vc/forge-log.yml"))]" ] \
    && ok "T-INIT-VERDICT exactly one capture per attempt row (a repeated capture is a no-op), bound to this run and the row's log index" \
    || bad "T-INIT-VERDICT duplicate capture attempts=$(pfield vc 'd["attempts"]')"
  pb ivc-acq2 observe infra-lock acquire --slug vc --stage fix-qa-retry
  touch -t 202001010000 "$PR_/.dev/qa/vc/fix-manifest.yaml"
  pb ivc2 observe dispatch --slug vc --stage fix-qa-retry --worker claude-opus
  pclose 1 vc fix-qa-retry claude-opus retried
  pb ivc-rel2 observe infra-lock release --slug vc --stage fix-qa-retry --force
  { [ "$(pfield vc '[(a["stage"], a["verdict"], a.get("note")) for a in d["attempts"]][-1]')" = "('fix-qa-retry', None, 'manifest predates attempt')" ]; } \
    && ok "T-INIT-VERDICT a manifest older than the attempt row is captured as verdict null, 'manifest predates attempt'" \
    || bad "T-INIT-VERDICT stale manifest attempts=$(pfield vc 'd["attempts"]')"

  # A later orchestrator log-response on the same (already closed) fix-qa row captures nothing more.
  pb ivc-lr observe log-response --slug vc --to claude-opus --stage fix-qa --response "FORGE_DONE:_fix-qa"
  [ "$(pfield vc "len([a for a in d['attempts'] if a['stage'] == 'fix-qa'])")" = 1 ] \
    && ok "T-INIT-VERDICT a later log-response on the closed fix-qa row adds no second capture" \
    || bad "T-INIT-VERDICT log-response recaptured attempts=$(pfield vc 'd["attempts"]')"

  # ── T-INIT-CB-BOUNDARY (R3 F8; round 5 B5): the callback/broker boundary is the BASELINE's off the
  # verdict path, and a failing or unavailable verdict hook changes nothing but ONE stderr WARN. Every
  # fixture row is born by a real DISPATCH (with its broker delivery), in two roots: once with the bridge
  # of the commit BEFORE this feature (the parent of the commit that added lib/forge_initiative.py),
  # once with this bridge. The worker's callback is NOT --quiet, so its orchestrator notification runs.
  # Compared after normalisation: exit status, stdout, stderr (less the one WARN), the slug log (the
  # broker terminalization of the row), the orchestrator events in order (notification, usage and
  # lock-release rows), each callback file's CONTENT, the broker requests the callback sent (the
  # reconcile intent), the usage state, and a probe that the worker and lifecycle locks were released.
  # A probe library records any initiative process the callback starts. ─────────────────────────────
  _icb=""
  _ibase="$(git -C "$ROOT" log --format=%H -1 --diff-filter=A -- lib/forge_initiative.py 2>/dev/null)"
  BTREE="$WORK/base-tree"; mkdir -p "$BTREE"
  if [ -n "$_ibase" ] && git -C "$ROOT" archive "$_ibase^" bin lib config prompts | tar -x -C "$BTREE" 2>/dev/null \
     && [ ! -f "$BTREE/lib/forge_initiative.py" ]; then
    RA="$(mkR cbbase)"; RB="$(mkR cbnew)"; BB="$BTREE/bin/forge-bridge"
    # One session per root (a callback's identity is its session's root); names normalise to <sess>.
    DSA="fbcba-$$"; DSB="fbcbb-$$"; mk_session "$DSA" 220 50 "$RA"; mk_session "$DSB" 220 50 "$RB"; sleep 1
    sess_of(){ [ "$1" = "$RA" ] && printf '%s' "$DSA" || printf '%s' "$DSB"; }
    for _s in coding commit-review; do printf 'plan prompt for {{slug}} at {{stage}} to {{worker}}\n' > "$PP/$_s.txt"; done
    PROBE="$WORK/init-probe.py"; PROBELOG="$WORK/init-probe.log"
    printf 'import sys\nopen(%s, "a").write(" ".join(sys.argv[1:]) + "\\n")\n' "'$PROBELOG'" > "$PROBE"
    printf 'import sys\nsys.exit(1)\n' > "$WORK/init-exit1.py"
    printf 'import time\ntime.sleep(10)\n' > "$WORK/init-stall.py"
    # G6 (codex usage/generation sampling) postdates this ancient baseline and has no
    # equivalent there, so its own additions are filtered rather than normalised:
    # the per-dispatch `route:` sub-block (G1 routing, also postdates this baseline),
    # the per-callback `usage_generation:` line, and the codex-only session/incarnation/
    # pane keys G6 adds to the usage ledger record. None of these three shapes occurs
    # anywhere ELSE this helper's callers compare, so deleting them is scoped, not a
    # blanket suppression.
    cbn(){ sed -E "s#$RA#<root>#g; s#$RB#<root>#g; s#$BTREE#<tree>#g; s#$ROOT#<tree>#g; s#$DSA#<sess>#g; s#$DSB#<sess>#g; s/[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z/<ts>/g; s/[0-9]{8}T[0-9]{6}Z/<ts>/g; s/[0-9a-f]{8,}/<hex>/g; s/(elapsed|duration|ms|secs|epoch)=[0-9]+/\1=<n>/g; s/[$][0-9]+/<sid>/g; s/-[0-9]{2,}-[0-9]{2,}/-<n>-<n>/g; s/\b1[0-9]{9}\b/<epoch>/g; /^    route:\$/,/^      decision_id:/d; /^usage_generation: /d; /^ +(session|incarnation|pane|generation|reset_at|delivery_id|boundary): /d" "$@" 2>/dev/null; }
    # G6 postdates this baseline: a codex callback now SAMPLES (no event on a
    # non-crossing read, unlike baseline's unconditional record) and tags its
    # CALLBACK event with delivery_id for a delivery-bound codex worker. Filter
    # both — covered elsewhere (T-USAGE-CODEX-SAMPLE-CROSSING) at the unit level.
    cbevt(){ grep -v initiative | grep -v '^USAGE: .*family=codex' | sed -E 's/ delivery_id=[^ ]+//'; }
    # G6 postdates this baseline: a codex sample that never reaches confidence:high is a
    # deliberate no-op (last-known-good preservation), so a codex worker's ledger record can
    # legitimately keep an EARLIER stage's "stage:" value across a later low-confidence sample
    # — covered at the unit level (T-USAGE-CODEX-*) and the CLI level
    # (T-USAGE-CODEX-SAMPLE-CROSSING); this A/B baseline comparison has no concept of sampling
    # at all and must not fail on that lag.
    cbusg(){ sed -E '/^ +stage: /d'; }
    # Use a valid worker on both bridges: review on Codex A, fix QA on Claude Opus,
    # and the remaining operational stages on Codex B.
    cbw(){ case "$1" in fix-qa) printf 'claude-opus 1' ;; review) printf 'codex-a 3' ;; *) printf 'codex-b 4' ;; esac; }
    cbrow(){ local root="$1" br="$2" slug="$3" stage="$4" w e="$PENV FORGE_INFRA_LOCK_DIR=$1/.dev/forge-tmp/locks FORGE_INITIATIVE_MODE=observe"
      w="$(cbw "$stage")"; w="${w% *}"
      mkdir -p "$root/.dev/forge-tmp/locks"
      # Every fixture row is born by dispatch (a real delivery), under the infra lock where the stage
      # is infra-class, exactly as the orchestrator routes it.
      run_in_pane "$(sess_of "$root"):0.0" "cbl-$(basename "$root")-$slug" "( cd $root && { $e $br infra-lock acquire --slug $slug --stage $stage >/dev/null 2>&1 || true; } && $e $br dispatch --slug $slug --stage $stage --worker $w )"
      python3 - "$root/.dev/proposals/$slug/forge-log.yml" "$stage" <<'PY' || _icb="$_icb $slug-not-dispatched-in-$(basename "$root")[$(out_of "cbl-$(basename "$root")-$slug" | head -6 | tr '\n' ' ')]"
import sys, yaml
rows = (yaml.safe_load(open(sys.argv[1])) or {}).get("entries") or []
sys.exit(0 if rows and rows[-1].get("stage") == sys.argv[2] and rows[-1].get("response") is None
         and str(rows[-1].get("delivery_id") or "").startswith("delivery-") else 1)
PY
    }
    cblocks(){ python3 - "$1/.dev/forge-tmp/locks" <<'PY'
import fcntl, os, sys
held = []
for name in sorted(os.listdir(sys.argv[1])) if os.path.isdir(sys.argv[1]) else []:
    if not (name.startswith("worker") or name.startswith("lifecycle")):
        continue
    with open(os.path.join(sys.argv[1], name), "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            held.append(name)
print("held=" + ",".join(held))
PY
    }
    cbcall(){ local root="$1" br="$2" slug="$3" stage="$4" status="$5" lib="$6" extra="${7:-}" tag="cb-$(basename "$1")-$3" pane w
      w="$(cbw "$stage")"; pane="${w#* }"; w="${w% *}"
      : > "$root/.dev/forge-tmp/orchestrator-events.log" 2>/dev/null; : > "$WORK/$tag.broker"
      tmux clear-history -t "$(sess_of "$root"):0.0" 2>/dev/null
      run_in_pane "$(sess_of "$root"):0.$pane" "$tag" "( cd $root && s=\$(date +%s) && FORGE_WATCH_TRIGGER=0 FORGE_BROKER_CAPTURE=$WORK/$tag.broker $extra ${lib:+FORGE_INITIATIVE_LIB=$lib} $br callback --slug $slug --stage $stage --status $status --worker $w --message cbmark-$slug >$WORK/$tag.out 2>$WORK/$tag.err; r=\$?; echo \$((\$(date +%s)-s)) > $WORK/$tag.secs; exit \$r )"
      sleep 0.5
      tmux capture-pane -p -t "$(sess_of "$root"):0.0" 2>/dev/null | grep -c "cbmark-$slug" > "$WORK/$tag.notified"
      cp "$root/.dev/forge-tmp/orchestrator-events.log" "$WORK/$tag.events" 2>/dev/null || : > "$WORK/$tag.events"
      cblocks "$root" > "$WORK/$tag.locks"
      run_in_pane "$(sess_of "$root"):0.0" "$tag-rel" "( cd $root && $PENV FORGE_INFRA_LOCK_DIR=$root/.dev/forge-tmp/locks $br infra-lock release --slug $slug --stage $stage --force >/dev/null 2>\&1; true )"; }
    cbsame(){ local slug="$1" label="$2" a="cb-$(basename "$RA")-$1" b="cb-$(basename "$RB")-$1"
      [ "$(rc_of "$a")" = "$(rc_of "$b")" ] || _icb="$_icb $label-rc($(rc_of "$a")/$(rc_of "$b"))"
      [ "$(cbn "$WORK/$a.out")" = "$(cbn "$WORK/$b.out")" ] || _icb="$_icb $label-stdout[$(diff <(cbn "$WORK/$a.out") <(cbn "$WORK/$b.out") | head -4 | tr '\n' ' ')]"
      [ "$(cbn "$WORK/$a.err")" = "$(cbn "$WORK/$b.err" | grep -v -e '^WARN: initiative verdict for ' -e '^INITIATIVE: captured ')" ] || _icb="$_icb $label-stderr[$(diff <(cbn "$WORK/$a.err") <(cbn "$WORK/$b.err") | head -4 | tr '\n' ' ')]"
      [ "$(cbn "$RA/.dev/proposals/$slug/forge-log.yml")" = "$(cbn "$RB/.dev/proposals/$slug/forge-log.yml")" ] || _icb="$_icb $label-row"
      [ "$(cbn "$WORK/$a.events" | cbevt)" = "$(cbn "$WORK/$b.events" | cbevt)" ] \
        || _icb="$_icb $label-events[$(diff <(cbn "$WORK/$a.events" | cbevt) <(cbn "$WORK/$b.events" | cbevt) | head -6 | tr '\n' ' ')]"
      [ "$(cbn "$WORK/$a.broker")" = "$(cbn "$WORK/$b.broker")" ] && { [ "${3:-reconcile}" != reconcile ] || grep -q '"action":"reconcile-delivery"' "$WORK/$b.broker"; } \
        || _icb="$_icb $label-broker[$(cbn "$WORK/$b.broker" | tr '\n' ' ' | head -c 200)]"
      [ "$(cat "$WORK/$a.notified")" = "$(cat "$WORK/$b.notified")" ] && [ "$(cat "$WORK/$b.notified")" -ge 1 ] || _icb="$_icb $label-notify($(cat "$WORK/$a.notified")/$(cat "$WORK/$b.notified"))"
      [ "$(cat "$WORK/$a.locks")" = "held=" ] && [ "$(cat "$WORK/$b.locks")" = "held=" ] || _icb="$_icb $label-locks($(cat "$WORK/$a.locks")/$(cat "$WORK/$b.locks"))"
      local ca cb_
      ca="$(cd "$RA/.dev/forge-tmp" 2>/dev/null && find callbacks -type f -name "*$slug*" 2>/dev/null | sort | while read -r f; do printf '== %s\n' "$f"; cat "$f"; done | cbn)"
      cb_="$(cd "$RB/.dev/forge-tmp" 2>/dev/null && find callbacks -type f -name "*$slug*" 2>/dev/null | sort | while read -r f; do printf '== %s\n' "$f"; cat "$f"; done | cbn)"
      [ -n "$ca" ] && [ "$ca" = "$cb_" ] || _icb="$_icb $label-callback-contents[$(diff <(printf '%s\n' "$ca") <(printf '%s\n' "$cb_") | head -4 | tr '\n' ' ')]"
      [ "$(cat "$RA"/.dev/forge-usage.*.yml 2>/dev/null | cbn | cbusg)" = "$(cat "$RB"/.dev/forge-usage.*.yml 2>/dev/null | cbn | cbusg)" ] \
        || _icb="$_icb $label-usage[$(diff <(cat "$RA"/.dev/forge-usage.*.yml 2>/dev/null | cbn | cbusg) <(cat "$RB"/.dev/forge-usage.*.yml 2>/dev/null | cbn | cbusg) | tr '\n' ' ')]"; }
    # Off the verdict path: DONE on an ordinary build stage (review: a dispatched `coding` row needs a
    # commit lane this fixture does not have), an operational review and an ad hoc stage. No initiative
    # process may start, and no WARN is printed.
    for _st in review commit-review adhoc; do
      cbrow "$RA" "$BB" "cbo-$_st" "$_st"; cbrow "$RB" "$BRIDGE" "cbo-$_st" "$_st"
      cbcall "$RA" "$BB" "cbo-$_st" "$_st" DONE ""; : > "$PROBELOG"
      cbcall "$RB" "$BRIDGE" "cbo-$_st" "$_st" DONE "$PROBE"
      [ ! -s "$PROBELOG" ] || _icb="$_icb $_st-spawned($(tr '\n' ' ' < "$PROBELOG"))"
      ! grep -q 'initiative' "$WORK/cb-$(basename "$RB")-cbo-$_st.err" || _icb="$_icb $_st-warned"
      cbsame "cbo-$_st" "$_st"
      { [ "$(rc_of "cb-$(basename "$RB")-cbo-$_st")" = 0 ] && ! grep -q 'response: null' "$RB/.dev/proposals/cbo-$_st/forge-log.yml"; } \
        || _icb="$_icb $_st-not-closed($(head -c 300 "$WORK/cb-$(basename "$RB")-cbo-$_st.err" | tr '\n' ' '))"
    done
    [ -z "$_icb" ] \
      && ok "T-INIT-CB-BOUNDARY DONE on dispatched review, commit-review and adhoc rows matches the baseline bridge (status, stdout, stderr, row, ordered events, callback contents, broker reconcile, notification, usage, lock release) and starts no initiative process" \
      || bad "T-INIT-CB-BOUNDARY off-path:$_icb"
    # On the verdict path with the hook (a) unavailable, (b) exiting 1, (c) stalled past its 3 s box,
    # (d) blocked on a held writer lock: the callback is the baseline's, plus exactly ONE stderr WARN
    # (and its durable event), and the record gains no attempt. (e) the broker DEFERS terminalization
    # (reconcile exit 5 → TERMINALIZE_DEFERRED): the callback is the baseline's and the verdict is
    # still captured once, after the deferred result.
    _icb=""
    mkdir -p "$RB/.dev/initiatives/.lock"
    for _c in a b c d e; do
      run_in_pane "$DSB:0.0" "cbf-$_c-rec" "( cd $RB && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE initiative start --slug cbf-$_c --kind fix --title F$_c >/dev/null 2>&1 )"
      cbrow "$RA" "$BB" "cbf-$_c" fix-qa; cbrow "$RB" "$BRIDGE" "cbf-$_c" fix-qa
      mkdir -p "$RA/.dev/qa/cbf-$_c" "$RB/.dev/qa/cbf-$_c"; sleep 1.1
      printf 'verdict: PASS\n' | tee "$RA/.dev/qa/cbf-$_c/fix-manifest.yaml" > "$RB/.dev/qa/cbf-$_c/fix-manifest.yaml"
      _xe=""; [ "$_c" = e ] && _xe="FORGE_BROKER_RECONCILE_RC=5"
      cbcall "$RA" "$BB" "cbf-$_c" fix-qa DONE "" "$_xe"
      case "$_c" in
        a) cbcall "$RB" "$BRIDGE" cbf-a fix-qa DONE "$WORK/absent/forge_initiative.py" ;;
        b) cbcall "$RB" "$BRIDGE" cbf-b fix-qa DONE "$WORK/init-exit1.py" ;;
        c) cbcall "$RB" "$BRIDGE" cbf-c fix-qa DONE "$WORK/init-stall.py" ;;
        d) python3 -c 'import fcntl,sys,time; f=open(sys.argv[1],"a"); fcntl.flock(f,fcntl.LOCK_EX); open(sys.argv[2],"w").close(); time.sleep(12)' \
             "$RB/.dev/initiatives/.lock/cbf-d.lock" "$WORK/cbf-d.held" & _ilockpid=$!
           for _w in 1 2 3 4 5 6 7 8 9 10; do [ -f "$WORK/cbf-d.held" ] && break; sleep 0.2; done
           cbcall "$RB" "$BRIDGE" cbf-d fix-qa DONE ""
           kill "$_ilockpid" 2>/dev/null; wait "$_ilockpid" 2>/dev/null ;;
        e) cbcall "$RB" "$BRIDGE" cbf-e fix-qa DONE "" "$_xe" ;;
      esac
    done
    for _c in a b c d e; do
      _rb="cb-$(basename "$RB")-cbf-$_c"; _na="$(python3 -c 'import sys,yaml; print(len(yaml.safe_load(open(sys.argv[1])).get("attempts") or []))' "$RB/.dev/initiatives/cbf-$_c.yml" 2>/dev/null)"
      cbsame "cbf-$_c" "hook-$_c"
      { [ "$(rc_of "$_rb")" = 0 ] && ! grep -q 'response: null' "$RB/.dev/proposals/cbf-$_c/forge-log.yml"; } || _icb="$_icb hook-$_c-not-closed"
      ! grep -q 'initiative' "$WORK/cb-$(basename "$RA")-cbf-$_c.events" || _icb="$_icb base-$_c-warned"
      if [ "$_c" = e ]; then
        grep -q 'TERMINALIZE_DEFERRED' "$WORK/$_rb.out" || _icb="$_icb deferred-not-reported"
        [ "$(grep -c '^WARN' "$WORK/$_rb.err")" = 0 ] && [ "$_na" = 1 ] && [ "$(grep -c '^INITIATIVE: captured cbf-e verdict PASS' "$WORK/$_rb.err")" = 1 ] \
          || _icb="$_icb deferred-capture(warn=$(grep -c '^WARN' "$WORK/$_rb.err") attempts=$_na)"
        continue
      fi
      [ "$(grep -c '^WARN: initiative verdict for cbf-'"$_c"'/fix-qa attempt ' "$WORK/$_rb.err")" = 1 ] && [ "$(grep -c '^WARN' "$WORK/$_rb.err")" = 1 ] \
        || _icb="$_icb hook-$_c-stderr-warns[$(tr '\n' ' ' < "$WORK/$_rb.err" | head -c 200)]"
      [ "$(grep -c "^WARN: pipeline=cbf-$_c stage=fix-qa reason=initiative-capture-" "$WORK/$_rb.events")" = 1 ] \
        || _icb="$_icb hook-$_c-warn-events($(grep 'initiative' "$WORK/$_rb.events" | tr '\n' ' '))"
      [ "$_na" = 0 ] || _icb="$_icb hook-$_c-attempt-written($_na)"
    done
    # The stall is cut at its 3 s box: the callback takes at most ~4 s longer than the baseline's.
    [ $(( $(cat "$WORK/cb-$(basename "$RB")-cbf-c.secs") - $(cat "$WORK/cb-$(basename "$RA")-cbf-c.secs") )) -le 4 ] \
      || _icb="$_icb hook-c-not-bounded($(cat "$WORK/cb-$(basename "$RB")-cbf-c.secs")s vs $(cat "$WORK/cb-$(basename "$RA")-cbf-c.secs")s)"
    [ -z "$_icb" ] \
      && ok "T-INIT-CB-BOUNDARY a fix-qa DONE with the hook unavailable, exiting 1, stalled (cut at 3 s) or lock-blocked matches the baseline callback with exactly one stderr WARN and no attempt; a deferred broker result still matches and captures once" \
      || bad "T-INIT-CB-BOUNDARY failing hook:$_icb"
    # ── T-INIT-UNCHANGED-BASELINE (§9.2; Round 4 F11, round 5 B8): every unchanged path against the
    # ARCHIVED BASELINE bridge, case by case, with the status, stdout and the relevant row/context:
    #   previews (registered and invented stage, --dry-run): no slug log, no event, no record written;
    #   direct log and log-response of a registered stage, plan-less and with a build plan;
    #   in-process dispatch of a registered stage with no plan, with a plan and with the record lock HELD;
    #   a late response on an unrelated slug while another pipeline is active (row + context);
    #   a log-response whose update_context FAILS (context read-only; row + context). ───────────────
    _icb=""
    cbx(){ local root="$1" br="$2" tag="$3"; shift 3
      run_in_pane "$(sess_of "$root"):0.0" "$tag-$(basename "$root")" "( cd $root && $PENV FORGE_INITIATIVE_MODE=enforce $br $* >$WORK/$tag-$(basename "$root").out 2>$WORK/$tag-$(basename "$root").err; r=\$?; echo; exit \$r )"; }
    cbxsame(){ local tag="$1" label="$2"
      [ "$(rc_of "$tag-$(basename "$RA")")" = "$(rc_of "$tag-$(basename "$RB")")" ] || _icb="$_icb $label-rc($(rc_of "$tag-$(basename "$RA")")/$(rc_of "$tag-$(basename "$RB")"))"
      [ "$(cbn "$WORK/$tag-$(basename "$RA").out")" = "$(cbn "$WORK/$tag-$(basename "$RB").out")" ] \
        || _icb="$_icb $label-stdout[$(diff <(cbn "$WORK/$tag-$(basename "$RA").out") <(cbn "$WORK/$tag-$(basename "$RB").out") | head -4 | tr '\n' ' ')]"; }
    cbxrow(){ [ "$(cbn "$RA/.dev/proposals/$1/forge-log.yml")" = "$(cbn "$RB/.dev/proposals/$1/forge-log.yml")" ] || _icb="$_icb $2-row"; }
    cbxctx(){ [ "$(cbn "$RA/.dev/forge-context.$DSA.yml" | grep -v updated_at)" = "$(cbn "$RB/.dev/forge-context.$DSB.yml" | grep -v updated_at)" ] || _icb="$_icb $1-context"; }
    both(){ for _r in "$RA:$BB" "$RB:$BRIDGE"; do cbx "${_r%%:*}" "${_r#*:}" "$@"; done; }
    # previews
    : > "$RA/.dev/forge-tmp/orchestrator-events.log"; : > "$RB/.dev/forge-tmp/orchestrator-events.log"
    both ipv-reg dispatch --slug cbu-pv1 --stage review --worker codex-a --dry-run
    both ipv-inv dispatch --slug cbu-pv2 --stage invented --worker codex-b --dry-run
    cbxsame ipv-reg preview-registered; cbxsame ipv-inv preview-invented
    for _p in cbu-pv1 cbu-pv2; do
      [ ! -e "$RB/.dev/proposals/$_p/forge-log.yml" ] && [ ! -e "$RB/.dev/initiatives/$_p.yml" ] || _icb="$_icb preview-$_p-wrote"
    done
    { [ "$(cbn "$RA/.dev/forge-tmp/orchestrator-events.log")" = "$(cbn "$RB/.dev/forge-tmp/orchestrator-events.log")" ] \
      && ! grep -q initiative "$RB/.dev/forge-tmp/orchestrator-events.log"; } \
      || _icb="$_icb preview-events[$(diff <(cbn "$RA/.dev/forge-tmp/orchestrator-events.log") <(cbn "$RB/.dev/forge-tmp/orchestrator-events.log") | head -4 | tr '\n' ' ')]"
    [ ! -s "$WORK/ipv-inv-$(basename "$RB").err" ] || _icb="$_icb preview-stderr"
    # direct log / log-response, plan-less and planned (the plan exists in the patched root only)
    run_in_pane "$DSB:0.0" cbu-lp-rec "( cd $RB && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE initiative start --slug cbu-lp2 --kind build --title B >/dev/null 2>&1 )"
    for _v in cbu-lp1 cbu-lp2; do
      both "ilg-$_v" log --slug $_v --stage review --from claude --to claude-opus --prompt p
      both "ilgr-$_v" log-response --slug $_v --to claude-opus --stage review --response "FORGE_DONE:_review"
      cbxsame "ilg-$_v" "log-$_v"; cbxsame "ilgr-$_v" "log-response-$_v"; cbxrow "$_v" "log-$_v"
    done
    # in-process dispatch: no plan, a plan, the record lock held (a WARN, nothing else differs)
    run_in_pane "$DSB:0.0" cbu-d2-rec "( cd $RB && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE initiative start --slug cbu-d2 --kind build --title D2 >/dev/null 2>&1 )"
    for _v in cbu-d1 cbu-d2 cbu-d3; do
      if [ "$_v" = cbu-d3 ]; then
        mkdir -p "$RB/.dev/initiatives/.lock"
        # held 12 s, not 6: this run holds across TWO full sequential dispatches (RA then RB,
        # via `both`, each round-tripping real tmux and chaining require_identity/route/asset-
        # admission subprocess calls) before RB's own cmd_log->scaffold ever attempts the flock.
        # 6 s was tuned against a single contended call (matches the 8 s/12 s holds used for the
        # single-call scenarios elsewhere in this file, e.g. the cbf-d case above); it is not
        # enough margin for two chained dispatches, so the lock was observed released before RB's
        # scaffold call — no contention, no WARN, a flaky pass/fail rather than a real behavior
        # difference. 12 s matches this file's own precedent for a held-lock check that must
        # survive a comparable amount of preceding dispatch work.
        python3 -c 'import fcntl,sys,time; f=open(sys.argv[1],"a"); fcntl.flock(f,fcntl.LOCK_EX); open(sys.argv[2],"w").close(); time.sleep(12)' \
          "$RB/.dev/initiatives/.lock/$_v.lock" "$WORK/$_v.held" & _ilockpid=$!
        for _w in 1 2 3 4 5 6 7 8 9 10; do [ -f "$WORK/$_v.held" ] && break; sleep 0.2; done
      fi
      both "ibd-$_v" dispatch --slug $_v --stage review --worker codex-a
      [ "$_v" = cbu-d3 ] && { kill "$_ilockpid" 2>/dev/null; wait "$_ilockpid" 2>/dev/null; }
      cbxsame "ibd-$_v" "in-process-dispatch-$_v"; cbxrow "$_v" "in-process-dispatch-$_v"
      [ "$(rc_of "ibd-$_v-$(basename "$RB")")" = 0 ] || _icb="$_icb in-process-dispatch-$_v-failed"
      cbcall "$RA" "$BB" "$_v" review DONE ""; cbcall "$RB" "$BRIDGE" "$_v" review DONE ""
    done
    grep -q 'WARN: initiative scaffold for cbu-d3 not written' "$WORK/ibd-cbu-d3-$(basename "$RB").err" || _icb="$_icb held-lock-no-WARN"
    # a late response on an unrelated slug while another pipeline is active
    both ilc set-context --slug cbu-ctx
    both ill log --slug cbu-late --stage commit-review --from claude --to claude-opus --prompt p
    both ilr log-response --slug cbu-late --to claude-opus --stage commit-review --response "FORGE_DONE:_commit-review"
    cbxsame ilr late-unrelated-response; cbxrow cbu-late late-unrelated-response; cbxctx late-unrelated-response
    # a log-response whose update_context fails
    for _r in "$RA:$BB" "$RB:$BRIDGE"; do
      _rt="${_r%%:*}"; _cf="$_rt/.dev/forge-context.$(sess_of "$_rt").yml"
      cbx "$_rt" "${_r#*:}" ifl log --slug cbu-fail --stage commit-review --from claude --to claude-opus --prompt p
      chmod 444 "$_cf"
      cbx "$_rt" "${_r#*:}" ifr log-response --slug cbu-fail --to claude-opus --stage commit-review --response "FORGE_DONE:_commit-review"
      chmod 644 "$_cf"
    done
    cbxsame ifr update-context-failure; cbxrow cbu-fail update-context-failure; cbxctx update-context-failure
    [ "$(rc_of "ifr-$(basename "$RA")")" != 0 ] || _icb="$_icb update-context-did-not-fail-at-baseline"
    [ -z "$_icb" ] \
      && ok "T-INIT-UNCHANGED-BASELINE previews (registered, invented: no writes or events), log and log-response (plan-less, planned), in-process dispatch (no plan, plan, held lock), a late unrelated response and a failing update_context match the baseline bridge (status, stdout, row, context)" \
      || bad "T-INIT-UNCHANGED-BASELINE:$_icb"
    unset -f cbx cbxsame cbxrow cbxctx both
    # BLOCKED on fix-qa (last: an unresolved BLOCKED item refuses later dispatches) is not hooked.
    _icb=""
    cbrow "$RA" "$BB" cbo-blk fix-qa; cbrow "$RB" "$BRIDGE" cbo-blk fix-qa
    cbcall "$RA" "$BB" cbo-blk fix-qa BLOCKED ""; : > "$PROBELOG"
    cbcall "$RB" "$BRIDGE" cbo-blk fix-qa BLOCKED "$PROBE"
    [ ! -s "$PROBELOG" ] || _icb="$_icb blocked-fix-qa-spawned"
    cbsame cbo-blk blocked-fix-qa any
    [ "$(rc_of "cb-$(basename "$RB")-cbo-blk")" = 0 ] || _icb="$_icb blocked-rc"
    [ -z "$_icb" ] \
      && ok "T-INIT-CB-BOUNDARY BLOCKED on fix-qa matches the baseline bridge and starts no initiative process" \
      || bad "T-INIT-CB-BOUNDARY blocked:$_icb"
    unset -f cbn cbevt cbrow cbcall cbsame sess_of
    tmux kill-session -t "$DSA" 2>/dev/null; tmux kill-session -t "$DSB" 2>/dev/null
  else
    bad "T-INIT-CB-BOUNDARY no baseline bridge (the commit that added lib/forge_initiative.py was not found: '$_ibase')"
  fi

  # ── T-INIT-UNCHANGED (§9.2): log / log-response stdout and status with and without a record ────
  _iuc=""
  norm(){ sed -E 's/[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z/<ts>/g; s/u-[a-z0-9]+/<slug>/g' "$1"; }
  pb iu-b0 observe initiative start --slug u-build --kind build --title B
  pbs iu-log0 observe log --slug u-plain --stage review --from claude --to claude-opus --prompt p
  pbs iu-log1 observe log --slug u-build --stage review --from claude --to claude-opus --prompt p
  pbs iu-miss observe log --slug u-plain --stage review --from claude
  [ "$(rc_of iu-log0)" = 0 ] && [ "$(rc_of iu-log1)" = 0 ] && [ "$(rc_of iu-miss)" = 1 ] || _iuc="$_iuc log-rc"
  [ "$(norm "$WORK/iu-log0.out")" = "$(norm "$WORK/iu-log1.out")" ] || _iuc="$_iuc log-stdout"
  grep -q 'ERROR: Missing required flags.' "$WORK/iu-miss.out" || _iuc="$_iuc missing-args-stdout"
  rm -f "$PR_/.dev/initiatives/u-plain.yml"                  # the plan-less slug stays plan-less
  pb iu-adhoc observe initiative start --slug u-adhoc --kind adhoc --title Ad --end-result E --task t1=One --step s2=Two:adhoc
  pbs iu-log2 observe log --slug u-adhoc --stage adhoc --from claude --to codex-b --prompt p
  pbs iu-r0 observe log-response --slug u-plain --to claude-opus --stage review --response "FORGE_DONE:_review"
  pbs iu-r1 observe log-response --slug u-build --to claude-opus --stage review --response "FORGE_DONE:_review"
  pbs iu-r2 observe log-response --slug u-adhoc --to codex-b --stage adhoc --response "FORGE_DONE:_adhoc"
  [ "$(rc_of iu-r0)" = "$(rc_of iu-r1)" ] && [ "$(rc_of iu-r0)" = "$(rc_of iu-r2)" ] || _iuc="$_iuc response-rc"
  [ "$(norm "$WORK/iu-r0.out" | sed 's/stage=review/stage=X/; s/to=claude-opus/to=X/')" = "$(norm "$WORK/iu-r2.out" | sed 's/stage=adhoc/stage=X/; s/to=codex-b/to=X/; s/FORGE_DONE:_adhoc/FORGE_DONE:_review/')" ] || _iuc="$_iuc response-stdout"
  [ "$(norm "$WORK/iu-r0.out")" = "$(norm "$WORK/iu-r1.out")" ] || _iuc="$_iuc response-stdout-build"
  grep -q 'INITIATIVE: next step of u-adhoc is t1' "$WORK/iu-r2.err" || _iuc="$_iuc no-nudge-on-stderr"
  ! grep -q 'INITIATIVE' "$WORK/iu-r2.out" || _iuc="$_iuc nudge-on-stdout"
  mkdir -p "$WORK/failing-lib"; printf 'import sys\nprint("HOOK STDOUT NOISE")\nsys.exit(9)\n' > "$WORK/failing-lib/lib.py"
  pbs iu-log3 observe log --slug u-plain2 --stage review --from claude --to claude-opus --prompt p
  run_in_pane "$DS:0.0" iu-r3 "( cd $PR_ && $PENV FORGE_INITIATIVE_LIB=$WORK/failing-lib/lib.py $BRIDGE log-response --slug u-plain2 --to claude-opus --stage review --response FORGE_DONE:_review >$WORK/iu-r3.out 2>$WORK/iu-r3.err )"
  [ "$(rc_of iu-r3)" = "$(rc_of iu-r0)" ] || _iuc="$_iuc forced-fail-rc"
  ! grep -q 'HOOK STDOUT NOISE' "$WORK/iu-r3.out" || _iuc="$_iuc forced-fail-stdout"
  [ "$(norm "$WORK/iu-r3.out")" = "$(norm "$WORK/iu-r0.out")" ] || _iuc="$_iuc forced-fail-stdout-shape"
  [ -z "$_iuc" ] \
    && ok "T-INIT-UNCHANGED log and log-response stdout/status are identical plan-less, build, adhoc (nudge on stderr) and with the hook forced to fail" \
    || bad "T-INIT-UNCHANGED:$_iuc | $(cat "$WORK/iu-r0.out" "$WORK/iu-r2.out" "$WORK/iu-r3.out" | tr '\n' ' ')"
  # Late closure of an unrelated active pipeline still updates the context exactly as before.
  pb iu-ctx observe set-context --slug u-plain
  pbs iu-late observe log --slug u-late --stage review --from claude --to claude-opus --prompt p
  pbs iu-late2 observe log-response --slug u-late --to claude-opus --stage review --response "FORGE_DONE:_review"
  { [ "$(rc_of iu-late2)" = 0 ] && grep -q 'last_stage_completed: review' "$PR_/.dev/forge-context.$DS.yml"; } \
    && ok "T-INIT-UNCHANGED the update_context hook still records a late closure (its status is the command's status)" \
    || bad "T-INIT-UNCHANGED late closure $(cat "$PR_/.dev/forge-context.$DS.yml" | tr '\n' ' ')"

  # ── T-INIT-PROVIDER-TICKS (§9.2, Round 4 F11): both provider lanes' coding prompt, rendered by the
  # bridge for a Claude (claude-sonnet) and a Codex (codex-b) worker, carries the tick commands and the
  # "continue the stage" instruction; the commands AS RENDERED, run from that worker's pane, never block:
  # missing record and an invalid task id exit 0 with a WARN; a resumed run re-declares the same ids as a
  # no-op and keeps its ticks. The fix-code prompt's commands exit 0 with a WARN on a missing record.
  _ipt=""
  for _lane in "2:claude-sonnet" "4:codex-b"; do   # coding is THROUGHPUT tier (Hard Rule 22)
    _pn="${_lane%%:*}"; _w="${_lane#*:}"; _sl="pt-$_w"
    run_in_pane "$DS:0.0" "ipt-c-$_w" "( cd $PR_ && $PENV $BRIDGE constraints init --slug $_sl >/dev/null 2>&1 )"   # coding renders the ledger
    run_in_pane "$DS:0.0" "ipt-r-$_w" "( cd $PR_ && $PENV FORGE_PROMPTS_DIR=$ROOT/prompts FORGE_INITIATIVE_MODE=enforce $BRIDGE dispatch --slug $_sl --stage coding --worker $_w --dry-run >$WORK/ipt-$_w.prompt 2>$WORK/ipt-$_w.prompt.err; echo )"
    grep -q 'safe to ignore: continue the stage' "$WORK/ipt-$_w.prompt" || _ipt="$_ipt $_w-no-continue-instruction[$(head -c 300 $WORK/ipt-$_w.prompt.err | tr "\n" " ")]"
    grep '^ *~/bin/forge-bridge initiative task ' "$WORK/ipt-$_w.prompt" | sed -E "s#^ *~/bin/forge-bridge#$BRIDGE#; s#<group ([0-9]) title>#Group \1#g" > "$WORK/ipt-$_w.cmds"
    [ "$(grep -c "initiative task set --slug $_sl --step coding" "$WORK/ipt-$_w.cmds")" = 1 ] \
      && [ "$(grep -c "initiative task done --slug $_sl --step coding --task g<n>" "$WORK/ipt-$_w.cmds")" = 1 ] || _ipt="$_ipt $_w-rendered-commands"
    sed -n 1p "$WORK/ipt-$_w.cmds" > "$WORK/ipt-$_w.set"
    _done(){ sed -n 2p "$WORK/ipt-$_w.cmds" | sed "s/g<n>/$1/" > "$WORK/ipt-$_w.done-$1"; }
    _done g1; _done g2; _done g9
    wrun(){ run_in_pane "$DS:0.$_pn" "$1" "( cd $PR_ && FORGE_WATCH_TRIGGER=0 bash $2 >$WORK/$1.out 2>$WORK/$1.err )"
      [ "$(rc_of "$1")" = 0 ] || _ipt="$_ipt $1-rc=$(rc_of "$1")"; }
    # missing record
    wrun "ipt-m1-$_w" "$WORK/ipt-$_w.set"; wrun "ipt-m2-$_w" "$WORK/ipt-$_w.done-g1"
    grep -q '^WARN' "$WORK/ipt-m1-$_w.err" && grep -q '^WARN' "$WORK/ipt-m2-$_w.err" || _ipt="$_ipt $_w-missing-no-warn"
    # a real run: the coding row to this worker scaffolds the build record with its coding step
    run_in_pane "$DS:0.0" "ipt-l-$_w" "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE log --slug $_sl --stage coding --from claude --to $_w --prompt p >/dev/null 2>&1 )"
    wrun "ipt-s1-$_w" "$WORK/ipt-$_w.set"; wrun "ipt-d1-$_w" "$WORK/ipt-$_w.done-g1"
    wrun "ipt-d9-$_w" "$WORK/ipt-$_w.done-g9"
    grep -q '^WARN' "$WORK/ipt-d9-$_w.err" || _ipt="$_ipt $_w-invalid-id-no-warn"
    [ ! -s "$WORK/ipt-s1-$_w.err" ] && [ ! -s "$WORK/ipt-d1-$_w.err" ] || _ipt="$_ipt $_w-succeeding-command-warned($(cat "$WORK/ipt-s1-$_w.err" "$WORK/ipt-d1-$_w.err" | tr '\n' ' '))"
    # Round 5 B8: a REAL resume. The stage is closed by its worker, the plan is taken over by another
    # orchestrator session with the printed `initiative resume`, the stage is re-dispatched from there,
    # and the worker's re-run re-declares the same ids (a no-op) and ticks the next group; then the
    # worker closes the re-run, the stage action that follows the ticks.
    pclose "$_pn" "$_sl" coding "$_w" d
    run_in_pane "$DS2:0.0" "ipt-rs-$_w" "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE initiative resume --slug $_sl )"
    run_in_pane "$DS2:0.0" "ipt-l2-$_w" "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE log --slug $_sl --stage coding --from claude --to $_w --prompt p >/dev/null 2>&1 )"
    [ "$(rc_of "ipt-rs-$_w")" = 0 ] && [ "$(rc_of "ipt-l2-$_w")" = 0 ] || _ipt="$_ipt $_w-resume(rc=$(rc_of "ipt-rs-$_w")/$(rc_of "ipt-l2-$_w"): $(out_of "ipt-rs-$_w" | tr '\n' ' '))"
    [ "$(pfield "$_sl" 'd["run"]["owners"][-1]["session"]')" = "$DS2" ] || _ipt="$_ipt $_w-not-taken-over"
    wrun "ipt-s2-$_w" "$WORK/ipt-$_w.set"; wrun "ipt-d2-$_w" "$WORK/ipt-$_w.done-g2"
    [ ! -s "$WORK/ipt-s2-$_w.err" ] && [ ! -s "$WORK/ipt-d2-$_w.err" ] || _ipt="$_ipt $_w-resumed-command-warned"
    run_in_pane "$DS2:0.$_pn" "ipt-cb-$_w" "( cd $PR_ && FORGE_WATCH_TRIGGER=0 $BRIDGE callback --slug $_sl --stage coding --status DONE --worker $_w --message d --quiet )"
    [ "$(rc_of "ipt-cb-$_w")" = 0 ] || _ipt="$_ipt $_w-stage-action-after-ticks(rc=$(rc_of "ipt-cb-$_w"))"
    [ "$(pfield "$_sl" '[(t["id"], t.get("done_at") is not None) for s in d["steps"] if s["id"] == "coding" for t in s.get("tasks", [])]')" = "[('g1', True), ('g2', True)]" ] \
      || _ipt="$_ipt $_w-ticks($(pfield "$_sl" '[s.get("tasks") for s in d["steps"] if s["id"] == "coding"]'))"
  done
  # fix-code cannot be previewed without fix-route provenance; its commands come from the shipped prompt.
  sed 's/{slug}/pt-fix/g' "$ROOT/prompts/fix-code.txt" > "$WORK/ipt-fix.prompt"
  grep -q 'safe to ignore: continue the stage' "$WORK/ipt-fix.prompt" || _ipt="$_ipt fix-code-no-continue-instruction"
  grep '^ *~/bin/forge-bridge initiative task ' "$WORK/ipt-fix.prompt" | sed -E "s#^ *~/bin/forge-bridge#$BRIDGE#; s#<group ([0-9]) title>#Group \1#g; s#g<n>#g1#" > "$WORK/ipt-fix.cmds"
  [ "$(wc -l < "$WORK/ipt-fix.cmds" | tr -d ' ')" = 2 ] || _ipt="$_ipt fix-code-rendered-commands"
  _pn=4; wrun ipt-fx-run "$WORK/ipt-fix.cmds"
  grep -q '^WARN' "$WORK/ipt-fx-run.err" || _ipt="$_ipt fix-code-missing-no-warn"
  # Round 5 B8: a FAILED tick from the rendered fix-code command — a real fix record, an undeclared group
  # id, from a worker pane — is exit 0 with exactly one WARN (a fix-code row needs fix-route provenance,
  # so the succeeding tick is the coding lane's above).
  run_in_pane "$DS:0.0" ipt-fx-rec "( cd $PR_ && $PENV FORGE_INITIATIVE_MODE=enforce $BRIDGE initiative start --slug pt-fix --kind fix --title Fix >/dev/null 2>&1 )"
  sed -n 2p "$WORK/ipt-fix.cmds" | sed 's/--task g1/--task g9/' > "$WORK/ipt-fix.bad"
  _pn=4; wrun ipt-fx-bad "$WORK/ipt-fix.bad"
  [ "$(grep -c '^WARN' "$WORK/ipt-fx-bad.err")" = 1 ] || _ipt="$_ipt fix-code-failed-tick($(tr '\n' ' ' < "$WORK/ipt-fx-bad.err"))"
  [ -z "$_ipt" ] \
    && ok "T-INIT-PROVIDER-TICKS both lanes' rendered coding prompt ticks never block (missing record, invalid id: exit 0 + WARN), succeed silently on a real record and after a real resume, and the worker's stage callback follows; fix-code's declared tick succeeds and its failed tick is one WARN" \
    || bad "T-INIT-PROVIDER-TICKS:$_ipt"
  unset -f wrun _done

  unset -f pb pbs pclose pfield norm
  tmux kill-session -t "$DS" 2>/dev/null; tmux kill-session -t "$DS2" 2>/dev/null
else
  echo "  (skip: tmux unavailable — cc-initiative-progress-bar CG4)"
fi

echo "── cc-initiative-progress-bar CG6: enforce is the default (real tmux) ──"
# T-INIT-CALLERS (S18, Round 4 F9): scan the ACTUAL callers — every tracked file, not a fixed list —
# for bridge `log`/`dispatch` writers, with multiline shell commands joined and list-form (Python argv)
# calls read whole. A literal registered or exempt stage passes anywhere. Any other writer (an unplanned
# literal, a stage built at run time, no --stage) must be on the CLOSED list with the way its rows get a
# plan; one found outside it HOLDS the enforce flip (S18: reported, never widened). Self-test: three
# planted writers outside the list (a multiline run-time stage, an unplanned fixture row, a Python argv
# call) must each be reported.
cat > "$WORK/init-callers.py" <<'PY'
import json, pathlib, re, subprocess, sys
root = pathlib.Path(sys.argv[1])
extra = [a.split("=", 1) for a in sys.argv[2:]]          # rel=path: planted files (the self-test), scanned as tracked
registered = set(json.loads((root / "config/orchestrator-assets.json").read_text())["stages"])
exempt = {"commit-review", "pr-review", "sync-main", "finalize"}
# The CLOSED list (S18). Each entry says how its unplanned rows get a plan. Literal registered and
# exempt stages pass anywhere; any other writer — an unplanned literal, a stage built at run time, or
# no --stage at all — outside this list holds the enforce flip.
CLOSED = {
    "skills/forge-orchestrator/SKILL.md": "Hard Rule 25 writes the plan first",
    "codex-skills/forge-orchestrator/SKILL.md": "Hard Rule 25 writes the plan first",
    "skills/forge-orchestrator/references/commit-review.md": "exempt stage",
    "skills/forge-orchestrator/references/pr-review.md": "exempt stage",
    "skills/forge-fix-runner/": "fix stages (registered)",
    "skills/fix-reproducer/": "fix stages (registered)",
    "bin/forge-dispatch-pr-review": "exempt stage",
    "bin/forge-bridge": "the bridge itself: help text and the in-process row (checked by S15)",
    "skills/forge-orchestrator/references/workflow-routes.md": "orchestrator-worker-balance (G9): illustrative routing examples, no stage dispatched",
    "tests/forge-fix-runner/": "fixtures",
    "tests/forge-bridge/": "fixtures: $PBRIDGE writes the plan, or the case pins the mode it tests",
}
SKIP = (".dev/", "tests/fixtures/initiative/", "docs/", "web/frontend/node_modules/")
SOURCE_EXT = (".sh", ".py", ".md", ".ts", ".tsx", ".js", ".mjs", ".txt", ".json", ".yml", ".yaml", ".toml")
def listed(rel):
    return next((k for k in CLOSED if rel == k or (k.endswith("/") and rel.startswith(k))), None)
# A writer site: the bridge (any spelling the repo uses: ~/bin, $HOME/bin, bin/, $ROOT/bin, a $BRIDGE /
# $PBRIDGE / $bridge variable) followed by its log or dispatch verb.
BRIDGE_WORD = r"""(?:~/bin/forge-bridge|\$HOME/bin/forge-bridge|\$\{?ROOT\}?/bin/forge-bridge|(?:\./)?bin/forge-bridge|forge-bridge|\$\{?P?BRIDGE\}?|\$\{?bridge\}?)"""
SHELL = re.compile(BRIDGE_WORD + r""""?\s+(?P<verb>dispatch|log)(?=\s|$|")""")
PYCALL = re.compile(r"""(?:self\.)?(?:cli|run_cli|bridge_cli)\(\s*(?:[\w.]+\s*,\s*)?['"](?P<verb>dispatch|log)['"]""")
# Round 5 B6: real list-form subprocess calls — a list literal whose element names the bridge, followed
# by its verb — wherever they are (subprocess.run/Popen/check_output, or an argv list handed to one).
LISTCALL = re.compile(r"""\[\s*(?:[^\[\]]*?,\s*)?(?:['"][^'"]*forge-bridge['"]|[\w.]*(?:BRIDGE|bridge)[\w.]*)\s*,\s*['"](?P<verb>dispatch|log)['"]""")
STAGE_SH = re.compile(r"""--stage[ =]+["']?([^\s"';)\]]+)""")
STAGE_PY = re.compile(r"""['"]--stage['"]\s*,\s*(['"]([^'"]+)['"]|[\w.\[\]'"]+)""")
problems, seen = [], 0
# Round 5 B6: a CHECKED inventory. git ls-files -z must succeed and name files; a failed or empty
# inventory fails the gate rather than scanning nothing.
listing = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True)
if listing.returncode != 0:
    print("INVENTORY FAILED: git ls-files exited %d: %s" % (listing.returncode, listing.stderr.decode("utf-8", "replace").strip()[:200]))
    sys.exit(1)
tracked = [p for p in listing.stdout.decode("utf-8", "surrogateescape").split("\0") if p]
if not tracked:
    print("INVENTORY FAILED: git ls-files named no files")
    sys.exit(1)
paths = [(rel, root / rel) for rel in tracked if not rel.startswith(SKIP)] + [(rel, pathlib.Path(p)) for rel, p in extra]
def is_source(rel, path):
    if rel.endswith(SOURCE_EXT) or rel.startswith("bin/"):
        return True
    try:
        if path.stat().st_mode & 0o111:
            return True
        with open(path, "rb") as handle:
            return handle.read(2) == b"#!"
    except OSError:
        return True                                                # unreadable: treat as source, fail below
for rel, path in paths:
    if not is_source(rel, path):
        continue                                                   # images, fonts, archives
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        problems.append("UNREADABLE SOURCE %s: %s — the gate cannot see its writers" % (rel, str(exc)[:120]))
        continue
    # Multiline shell commands joined; starts[k] is the original line number of joined line k.
    joined_lines, starts, cont = [], [], False
    for n, raw in enumerate(text.split("\n"), 1):
        if cont:
            joined_lines[-1] += " " + raw.lstrip()
        else:
            joined_lines.append(raw); starts.append(n)
        cont = raw.endswith("\\")
        if cont:
            joined_lines[-1] = joined_lines[-1][:-1]
    joined = "\n".join(joined_lines)
    calls = []
    for m in SHELL.finditer(joined):
        tail = joined[m.end():].split("\n", 1)[0]
        st = STAGE_SH.search(tail)
        head = joined[joined.rfind("\n", 0, m.start()) + 1: m.start()]
        if re.search(r"\b(?:printf|echo)\b[^|;&]*$", head):
            continue                                               # text being written, not a call
        calls.append((starts[joined.count("\n", 0, m.start())], head + joined[m.start():m.end() + len(tail)],
                      st.group(1) if st else None))
    for pattern in (PYCALL, LISTCALL):
        for m in pattern.finditer(text):
            opener = "(" if pattern is PYCALL else "["
            closer = ")" if pattern is PYCALL else "]"
            i = m.start() + text[m.start():].index(opener)
            depth, j = 0, i
            while j < len(text):
                depth += {opener: 1, closer: -1}.get(text[j], 0)
                if depth == 0:
                    break
                j += 1
            call = text[m.start():j + 1]
            st = STAGE_PY.search(call)
            stage = (st.group(2) or "$" + st.group(1)) if st else None
            line_head = text[text.rfind("\n", 0, m.start()) + 1: m.start()]
            if re.search(r"\b(?:printf|echo)\b[^|;&]*$", line_head):
                continue
            calls.append((text.count("\n", 0, m.start()) + 1, call, stage))
    for pos, line, stage in sorted(set(calls)):
        seen += 1
        if stage in registered or stage in exempt:
            continue
        where = "%s:%d" % (rel, pos)
        # Round 5 B6: anything that is not a literal stage name is UNRESOLVED and treated conservatively.
        literal = stage is not None and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", stage) is not None
        kind = "no --stage" if stage is None else ("--stage %s" % stage if literal else "--stage %s (built at run time)" % stage)
        owner = listed(rel)
        if owner is None:
            problems.append("UNLISTED WRITER %s: %s — the enforce flip is held (S18); list it with its plan, never widen" % (where, kind))
            continue
        if rel.startswith("tests/forge-bridge/"):
            # A fixture row of an unplanned stage is planned ($PBRIDGE / initiative start in the same
            # test), pins the mode it is testing, or is refused before the plan check by design.
            ok_fixture = ("$PBRIDGE" in line or "FORGE_INITIATIVE_MODE" in line or "'initiative','start'" in "\n".join(text.split("\n")[max(0, pos - 30):pos])
                          or "--dry-run" in line or stage in {"fix-bogus", "invented", "\\$s"} or "$FXENV" in line
                          or stage is None)
            if not ok_fixture:
                problems.append("UNPLANNED FIXTURE %s: %s — route it through $PBRIDGE or write its plan" % (where, kind))
if seen == 0:
    problems.append("INVENTORY FAILED: no writer call was found in %d tracked files" % len(tracked))
if "initiative start --kind adhoc" not in (root / "skills/forge-orchestrator/SKILL.md").read_text():
    problems.append("skills/forge-orchestrator/SKILL.md lost Hard Rule 25 (the plan its ad hoc rows need)")
# The Codex skill is a pointer that loads the canonical file (§4 conflict 5), so it carries Rule 25 too.
if "../../skills/forge-orchestrator/SKILL.md" not in (root / "codex-skills/forge-orchestrator/SKILL.md").read_text():
    problems.append("codex-skills/forge-orchestrator/SKILL.md no longer loads the canonical skill (Hard Rule 25)")
print("scanned %d writer calls in %d tracked files" % (seen, len(tracked)))
print("\n".join(problems))
sys.exit(1 if problems else 0)
PY
python3 "$WORK/init-callers.py" "$ROOT" \
  && ok "T-INIT-CALLERS every log/dispatch writer in the tree is registered, exempt, or on the closed list with its plan; the suite runs under enforce" \
  || bad "T-INIT-CALLERS an unlisted or unplanned writer holds the enforce flip (see the lines above)"
mkdir -p "$WORK/init-plant"
printf '#!/bin/bash\nst="$1"\n~/bin/forge-bridge log \\\n  --slug x \\\n  --stage "$st" --from claude --to codex-a --prompt p\n' > "$WORK/init-plant/a"
printf 'run_in_pane "$S:0.0" t "( cd $R && $BRIDGE dispatch --slug planted --stage adhoc --worker codex-b )"\n' > "$WORK/init-plant/b"
printf "rc,out=self.cli('dispatch','--slug','x',\n    '--stage',stage,'--worker','codex-b')\n" > "$WORK/init-plant/c"
printf 'import subprocess\nsubprocess.run(["bin/forge-bridge", "dispatch", "--slug", "x", "--stage", "adhoc"])\n' > "$WORK/init-plant/d"
_icp="$(python3 "$WORK/init-callers.py" "$ROOT" "bin/forge-planted=$WORK/init-plant/a" \
        "tests/forge-bridge/planted.sh=$WORK/init-plant/b" "lib/planted.py=$WORK/init-plant/c" \
        "lib/planted_subprocess.py=$WORK/init-plant/d" 2>&1)"; _icprc=$?
{ [ "$_icprc" = 1 ] && printf '%s\n' "$_icp" | grep -q '^UNLISTED WRITER bin/forge-planted:3: --stage \$st (built at run time)' \
  && printf '%s\n' "$_icp" | grep -q '^UNPLANNED FIXTURE tests/forge-bridge/planted.sh:1: --stage adhoc' \
  && printf '%s\n' "$_icp" | grep -q '^UNLISTED WRITER lib/planted.py:1: --stage \$stage (built at run time)' \
  && printf '%s\n' "$_icp" | grep -q '^UNLISTED WRITER lib/planted_subprocess.py:2: --stage adhoc'; } \
  && ok "T-INIT-CALLERS holds the flip on a planted multiline run-time-stage writer, an unplanned fixture row, a Python argv writer and a list-form subprocess writer" \
  || bad "T-INIT-CALLERS planted writers not all reported rc=$_icprc: $(printf '%s' "$_icp" | tr '\n' ' ')"
# Round 5 B6 negative control: a tree with no Git metadata has no checked inventory; the gate FAILS
# (it once exited 0 having scanned zero writers).
mkdir -p "$WORK/init-nogit"; git -C "$ROOT" archive HEAD config skills codex-skills | tar -x -C "$WORK/init-nogit"
_icn="$(python3 "$WORK/init-callers.py" "$WORK/init-nogit" 2>&1)"; _icnrc=$?
{ [ "$_icnrc" = 1 ] && printf '%s\n' "$_icn" | grep -q '^INVENTORY FAILED: git ls-files exited'; } \
  && ok "T-INIT-CALLERS a failed inventory (no Git metadata) fails the gate instead of scanning nothing" \
  || bad "T-INIT-CALLERS failed inventory rc=$_icnrc: $(printf '%s' "$_icn" | tr '\n' ' ')"
if command -v tmux >/dev/null 2>&1; then
  DS="fbidef-$$"; DR_="$(mkR defroot)"
  mk_session "$DS" 220 50 "$DR_"
  sleep 1
  DP="$WORK/def-prompts"; mkdir -p "$DP"; printf 'def prompt for {{slug}}\n' > "$DP/adhoc.txt"
  DENV="FORGE_WATCH_TRIGGER=0 FORGE_PROMPTS_DIR=$DP FORGE_WORKER_HYGIENE_MODE=observe"
  # The suite is not pinned (Round 4, F9); `env -u` still guards against a caller's inherited value.
  run_in_pane "$DS:0.0" idef "( cd $DR_ && env -u FORGE_INITIATIVE_MODE $DENV $BRIDGE dispatch --slug def1 --stage adhoc --worker codex-b )"
  run_in_pane "$DS:0.0" idef-log "( cd $DR_ && env -u FORGE_INITIATIVE_MODE $DENV $BRIDGE log --slug def2 --stage adhoc --from claude --to codex-b --prompt p )"
  run_in_pane "$DS:0.0" idef-obs "( cd $DR_ && $DENV FORGE_INITIATIVE_MODE=observe $BRIDGE log --slug def3 --stage adhoc --from claude --to codex-b --prompt p )"
  run_in_pane "$DS:0.0" idef-reg "( cd $DR_ && env -u FORGE_INITIATIVE_MODE $DENV $BRIDGE log --slug def4 --stage review --from claude --to claude-opus --prompt p )"
  { [ "$(rc_of idef)" = 6 ] && [ "$(rc_of idef-log)" = 6 ] && out_of idef | grep -q '^INITIATIVE_PLAN_MISSING (requirement 2): ' \
    && [ ! -f "$DR_/.dev/proposals/def1/forge-log.yml" ] && [ ! -f "$DR_/.dev/proposals/def2/forge-log.yml" ] \
    && [ "$(rc_of idef-obs)" = 0 ] && [ "$(rc_of idef-reg)" = 0 ]; } \
    && ok "T-INIT-DEFAULT unset FORGE_INITIATIVE_MODE refuses an unplanned ad hoc row (dispatch and log, exit 6); observe is the kill switch; registered stages pass" \
    || bad "T-INIT-DEFAULT dispatch=$(rc_of idef) log=$(rc_of idef-log) obs=$(rc_of idef-obs) reg=$(rc_of idef-reg) $(out_of idef | tr '\n' ' ')"
  tmux kill-session -t "$DS" 2>/dev/null
else
  echo "  (skip: tmux unavailable — cc-initiative-progress-bar CG6)"
fi

echo
echo "== T-CB-SCHEMA-LOCKSTEP: callback writer fields <-> known-field sets =="
python3 - "$ROOT" <<'PY' && ok "T-CB-SCHEMA-LOCKSTEP writer fields covered by both known sets" || bad "T-CB-SCHEMA-LOCKSTEP (see stderr above)"
import re, sys

root = sys.argv[1]
br = open(root + "/bin/forge-bridge").read()

def known_set(tag):
    m = re.search(r"# CALLBACK_SCHEMA_LOCKSTEP " + tag + r" known\nknown=\{([^}]*)\}", br)
    if not m:
        print("missing known-set marker for %s" % tag, file=sys.stderr)
        return None
    return {f.strip().strip("'") for f in m.group(1).split(",")}

scanner_known = known_set("bridge-scanner")
audit_known = known_set("bridge-audit")

heredoc = re.search(r"cb_body=\$\(cat <<EOF\n(.*?)\nEOF\n\)", br, re.S)
if heredoc is None:
    print("callback body heredoc not found", file=sys.stderr)
    sys.exit(1)
fields = set(re.findall(r"^([a-z_]+):", heredoc.group(1), re.M))
fields |= set(re.findall(r'cb_body="\$cb_body".*?"([a-z_]+):\s', br))

errs = []
for label, known in (("bridge-scanner", scanner_known), ("bridge-audit", audit_known)):
    if known is None:
        continue
    missing = fields - known
    if missing:
        errs.append("%s known set is missing writer field(s): %s" % (label, sorted(missing)))
if scanner_known is not None and audit_known is not None and scanner_known != audit_known:
    errs.append("bridge-scanner and bridge-audit known sets diverge: %s" % sorted(scanner_known ^ audit_known))

for e in errs:
    print(e, file=sys.stderr)
sys.exit(1 if errs else 0)
PY

echo
if python3 "$ROOT/tests/forge-bridge/test_fresh_runtime.py"; then
    ok "T-FRESH-RUNTIME status line, roster, proof, and finalize"
else
    bad "T-FRESH-RUNTIME status line, roster, proof, and finalize"
fi

printf 'forge-bridge: %d passed, %d failed, %d not run\n' "$PASS" "$FAIL" "$NOT_RUN"
[ "$FAIL" -eq 0 ] && [ "$NOT_RUN" -eq 0 ]
