#!/bin/bash
# Harness for bin/forge (dispatch/pointer/billing/merge, hermetic) + forge-cc-hook
# (hermetic FORGE_CC_PANE_META branches + a real-tmux structural role-gate test).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
# D3 (command-center-project-inbox): every real-server tmux session this suite starts names the
# checkout and tmux session that launched it, so the Command Center files it under its project.
FORGE_PARENT_ENV=(-e "FORGE_PARENT_ROOT=$ROOT" -e "FORGE_PARENT_SESSION=$( [ -n "${TMUX:-}" ] && tmux display-message -p '#S' 2>/dev/null )")
# Optional immutable baseline copy for before/after regression comparisons.
FORGE="${FORGE_CC_FORGE_BIN:-$ROOT/bin/forge}"; HOOK="$ROOT/bin/forge-cc-hook"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/fc.XXXXXX")"; SESS="fctest-$$"
WORK="$(cd "$WORK" && pwd -P)"
trap 'tmux kill-session -t "$SESS" 2>/dev/null; rm -rf "$WORK"' EXIT
PASS=0; FAIL=0
export FORGE_WATCH_TRIGGER=0     # Step 6: no test spawns a background forge-watch check
# register writes ~/.config/forge/watch-roots — isolate HOME so test runs never
# pollute the real registry. _toolkit_root resolves via $0, unaffected.
FHOME="$WORK/home"; mkdir -p "$FHOME"
# PyYAML lives in the REAL user-site (derived from HOME); pin it or register's
# registry write sees ModuleNotFoundError under the fake HOME (Phase C).
USERSITE="$(python3 -c 'import site; print(site.getusersitepackages())')"
reg(){ HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$FHOME/.config/forge/registry.yml" "$FORGE" register "$@"; }
# cc-thread-from-session-transcript G1: every gc/dispatch/recover in this suite runs under the
# sandbox guard with an empty registry, so a scratch root registered by reg() never joins a fleet
# sweep and no un-rooted call can reach a real root (bin/forge refuses with rc 65).
NOREG="$WORK/registry-none.yml"; : > "$NOREG"
export FORGE_TEST_SANDBOX="$WORK" FORGE_REGISTRY_FILE="$NOREG"
STUB="$WORK/fake-bridge"; cat > "$STUB" <<'SH'
#!/bin/bash
echo "$@" >> "${BRIDGE_LOG:?}"
echo "PWD=$PWD" >> "${BRIDGE_LOG:?}"
exit "${BRIDGE_RC:-0}"
SH
chmod +x "$STUB"
ok(){ PASS=$((PASS+1)); printf '  ok: %s\n' "$1"; }
bad(){ FAIL=$((FAIL+1)); printf '  FAIL: %s\n' "$1"; }
# G1 decoy preflight (before the first test): the guard must refuse a registry decoy and a
# watch-roots decoy outside $WORK and leave both untouched; otherwise stop before anything runs.
DA="$(mktemp -d "${TMPDIR:-/tmp}/fc-decoy.XXXXXX")"; DA="$(cd "$DA" && pwd -P)"
DB="$(mktemp -d "${TMPDIR:-/tmp}/fc-decoy.XXXXXX")"; DB="$(cd "$DB" && pwd -P)"
trap 'tmux kill-session -t "$SESS" 2>/dev/null; rm -rf "$WORK" "$DA" "$DB"' EXIT
for d in "$DA" "$DB"; do git -C "$d" init -q; mkdir -p "$d/.dev/attention"; echo '{}' > "$d/.dev/attention/stop-old.json"; touch -t 202001010000 "$d/.dev/attention/stop-old.json"; done
DSUM="$(shasum "$DA/.dev/attention/stop-old.json" "$DB/.dev/attention/stop-old.json")"
printf 'repos:\n  d:\n    path: "%s"\n' "$DA" > "$WORK/pre-reg.yml"; printf '%s\n' "$DB" > "$WORK/pre-roots"; : > "$WORK/pre.tsv"
pre_rc=0; pre_err="$(HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$WORK/pre-reg.yml" FORGE_WATCH_ROOTS_FILE="$WORK/pre-roots" FORGE_TMUX_LIST="$WORK/pre.tsv" FORGE_WATCH_CACHE_DIR="$WORK/pre-c" "$FORGE" gc 2>&1 >/dev/null)" || pre_rc=$?
if [ "$pre_rc" -ne 65 ] || ! printf '%s' "$pre_err" | grep -qF 'REFUSED gc: outside FORGE_TEST_SANDBOX' \
   || [ "$(shasum "$DA/.dev/attention/stop-old.json" "$DB/.dev/attention/stop-old.json" 2>/dev/null)" != "$DSUM" ]; then
  echo "ISOLATION GUARD BROKEN (rc=$pre_rc): $pre_err"; exit 2
fi
new_root(){
  R="$WORK/$1"
  mkdir -p "$R/.dev/forge-broker/envelopes"
  git -C "$R" init -q 2>/dev/null
  echo '.dev/' > "$R/.gitignore"
  TSV="$WORK/$1.tsv"; printf 'forge-x\t%s\n' "$R" > "$TSV"
  # Worker permission records are accepted only when they correlate to one
  # open broker delivery. Seed one delivery per worker pane used by this suite.
  for pane in 1 3 4; do
    did="delivery-$1-p$pane"
    printf '{"schema":"forge-delivery/1","state":"open","delivery_id":"%s","session":"forge-x","pane_index":%s,"session_incarnation":"test-incarnation","physical_code_root":"%s","root_identity":"rid-%s","slug":"test-slug","stage":"review","capability_class":"workspace","prompt_sha256":"0000000000000000000000000000000000000000000000000000000000000000"}\n' \
      "$did" "$pane" "$R" "$1" > "$R/.dev/forge-broker/envelopes/delivery-$did.json"
  done
}
meta(){ printf '%s\t%s\t%s\t%s' "$1" "forge-x" "$2" "${3:-5}"; }   # pane_index, session, path, window_panes

# C1 web CLI coverage is independent of later web/backend and frontend files.
python3 "$ROOT/tests/forge-bridge/p0-tests.py" WebCCContractTests \
  && ok "C1 web dispatch/answer contract" || bad "C1 web dispatch/answer contract"

echo "── dispatch: inline schema + marker (hermetic) ──"
new_root d1
out=$(FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 "$FORGE" dispatch @forge-x "short instruction" --allow-api-billing --sender seat 2>&1)
ev=$(ls "$R"/.dev/attention/dispatch-*.json 2>/dev/null | head -1)
[ -n "$ev" ] && ok "inline dispatch wrote an event" || bad "no event: $out"
python3 - "$ev" <<'PY' && ok "T-TARGET-PANE inline cc-dispatch/1 fields correct (target_pane=0)" || bad "T-TARGET-PANE inline schema wrong"
import json,sys,hashlib
e=json.load(open(sys.argv[1]))
assert e["schema"]=="cc-dispatch/1" and e["event"]=="dispatch"
assert e["session"]=="forge-x" and e["target_pane"]==0 and e["mode"]=="inline"
assert e["state"]=="queued-input" and e["sender"]=="seat" and e["answers_ask_id"] is None
assert e["instruction_sha256"]==hashlib.sha256(b"short instruction").hexdigest()
PY
echo "$out" | grep -q 'dispatch_id:' && ok "inline inject carries the marker" || bad "no marker"

echo "── dispatch: pointer mode (multiline) atomic + hash ──"
new_root d2
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 "$FORGE" dispatch @forge-x "$(printf 'line one\nline two\nline three')" --allow-api-billing >/dev/null 2>&1
ev=$(ls "$R"/.dev/attention/dispatch-*.json | head -1)
python3 - "$ev" "$R" <<'PY' && ok "pointer payload atomic + sha256 matches, no residue" || bad "pointer mismatch"
import json,sys,hashlib,os
e=json.load(open(sys.argv[1])); root=sys.argv[2]
assert e["mode"]=="pointer"
p=os.path.join(root, e["payload_path"]); body=open(p).read()
assert hashlib.sha256(body.encode()).hexdigest()==e["instruction_sha256"]
assert "line one" in body and "line three" in body
assert not [x for x in os.listdir(os.path.dirname(p)) if ".tmp." in x]
PY

echo "── dispatch: secret redaction in snippet ──"
new_root d3
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 "$FORGE" dispatch @forge-x "deploy with sk-abcdef1234567890 now" --allow-api-billing >/dev/null 2>&1
ev=$(ls "$R"/.dev/attention/dispatch-*.json | head -1)
grep -q 'sk-abcdef' "$ev" && bad "secret leaked into snippet" || ok "secret redacted in snippet"

echo "── dispatch: redaction boundary — English words with key-shaped substrings survive ──"
new_root d3b
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 "$FORGE" dispatch @forge-x "check the task-notification path and risk-assessment doc" --allow-api-billing >/dev/null 2>&1
ev=$(ls "$R"/.dev/attention/dispatch-*.json | head -1)
python3 - "$ev" <<'PY' && ok "task-notification / risk-assessment survive redaction" || bad "boundary fix regressed: words mangled"
import json,sys
s=json.load(open(sys.argv[1]))["instruction_snippet"]
assert "task-notification" in s and "risk-assessment" in s and "«redacted»" not in s, s
PY
new_root d3c
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 "$FORGE" dispatch @forge-x "set token=abc123 but keep atoken=xyz789" --allow-api-billing >/dev/null 2>&1
ev=$(ls "$R"/.dev/attention/dispatch-*.json | head -1)
python3 - "$ev" <<'PY' && ok "KV boundary: token= redacts, atoken= untouched" || bad "KV boundary wrong"
import json,sys
s=json.load(open(sys.argv[1]))["instruction_snippet"]
assert "token=«redacted»" in s and "atoken=xyz789" in s, s
PY

echo "── billing preflight ──"
new_root d4
ANTHROPIC_API_KEY=sk-x FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 "$FORGE" dispatch @forge-x "x" >/dev/null 2>&1 \
  && bad "dispatch proceeded with API key" || ok "dispatch refused with ANTHROPIC_API_KEY set"
derr="$WORK/dispatch-billing.err"; dout="$WORK/dispatch-billing.out"
ANTHROPIC_API_KEY=sk-x FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 \
  "$FORGE" dispatch @forge-x "x" >"$dout" 2>"$derr"
drc=$?
{ [ "$drc" -ne 0 ] && [ -s "$derr" ] && grep -q 'billing preflight' "$derr" && grep -q -- '--allow-api-billing' "$derr"; } \
  && ok "dispatch billing refusal prints diagnostic" || bad "dispatch billing refusal was silent or wrong (rc=$drc)"
pfout=$(ANTHROPIC_API_KEY=sk-x "$FORGE" preflight --root "$R" 2>&1); pfrc=$?
{ [ "$pfrc" -eq 2 ] && echo "$pfout" | grep -q FAIL; } && ok "preflight reports FAIL (exit 2)" || bad "env key missed (exit=$pfrc)"
ANTHROPIC_API_KEY=sk-x "$FORGE" preflight --root "$R" --allow-api-billing >/dev/null 2>&1 && ok "--allow-api-billing → exit 0" || bad "override did not exit 0"
mkdir -p "$R/.claude"; printf '{"apiKeyHelper":"/bin/echo"}' > "$R/.claude/settings.local.json"
pfout=$(env -u ANTHROPIC_API_KEY "$FORGE" preflight --root "$R" 2>&1) || true
echo "$pfout" | grep -q FAIL && ok "apiKeyHelper in settings.local.json caught" || bad "apiKeyHelper missed"
rm -f "$R/.claude/settings.local.json"

echo "── forge-cc-hook: posttooluse resolves pending permission events ──"
new_root pt1
printf '{"tool_name":"Bash","tool_input":{"command":"npm test"}}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest >/dev/null
PH=$(python3 -c "import hashlib;print(hashlib.sha256(b'npm test').hexdigest()[:8])")
test -f "$R/.dev/attention/perm.forge-x.$PH.json" && ok "permissionrequest wrote perm event" || bad "no perm event"
printf '{"tool_name":"Bash","tool_input":{"command":"npm test"}}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" posttooluse >/dev/null
test ! -f "$R/.dev/attention/perm.forge-x.$PH.json" && ok "posttooluse archives the matching perm event" || bad "perm event survived posttooluse"
ls "$R/.dev/attention/archive/perm.forge-x.$PH.json.resolved."* >/dev/null 2>&1 && ok "resolved perm preserved in archive/" || bad "no archived copy"

new_root pt2
printf '{"tool_name":"AskUserQuestion","tool_input":{}}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest >/dev/null
EH=$(python3 -c "import hashlib;print(hashlib.sha256(b'').hexdigest()[:8])")
printf '{"tool_name":"Read","tool_input":{}}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" posttooluse >/dev/null
test -f "$R/.dev/attention/perm.forge-x.$EH.json" && ok "empty-hash collision guarded: Read cannot resolve AskUserQuestion perm" || bad "wrong tool resolved the perm"
printf '{"tool_name":"AskUserQuestion","tool_input":{}}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" posttooluse >/dev/null
test ! -f "$R/.dev/attention/perm.forge-x.$EH.json" && ok "matching tool resolves the AskUserQuestion perm" || bad "AskUserQuestion perm not resolved"

new_root pt3
printf '{"tool_name":"Bash","tool_input":{"command":"pytest"}}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" permissionrequest >/dev/null
WH=$(python3 -c "import hashlib;print(hashlib.sha256(b'pytest').hexdigest()[:8])")
wperm="$(find "$R/.dev/attention" -name 'wperm.forge-x.p1.*.json' -print -quit)"
test -f "$wperm" && python3 - "$wperm" <<'PY' && ok "worker permission is delivery-scoped" || bad "no correlated wperm event"
import json,sys
d=json.load(open(sys.argv[1]))
assert len(d['command_hash'])==64 and d['source']=='hook'
for k in ('delivery_id','session_incarnation','physical_code_root','root_identity','stage','prompt_sha256'): assert d.get(k)
PY
printf '{"tool_name":"Bash","tool_input":{"command":"pytest"}}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" posttooluse >/dev/null
test ! -f "$wperm" && ls "$R"/.dev/attention/archive/"$(basename "$wperm")".resolved.* >/dev/null 2>&1 \
  && ok "worker posttooluse archives the wperm event" || bad "wperm survived posttooluse"

echo "── T-CC-NODELIV-KEEP: permission evidence remains separate from delivery authority ──"
new_root ppv-permission
python3 - "$HOOK" "$R" <<'PY' && ok "T-CC-NODELIV-KEEP worker hook evidence and zero stdout" || bad "T-CC-NODELIV-KEEP"
import hashlib, json, os, pathlib, subprocess, sys
hook, root = sys.argv[1], pathlib.Path(sys.argv[2])
attention = root / '.dev' / 'attention'
envelopes = root / '.dev' / 'forge-broker' / 'envelopes'
exact = envelopes / 'delivery-delivery-ppv-permission-p1.json'
env = dict(os.environ, FORGE_CC_PANE_META=f'1\tforge-x\t{root}\t5\t$7\t1790000000',
           FORGE_ROLE='worker', TMUX_PANE='%31')

def permission(command):
    result = subprocess.run([hook, 'permissionrequest'], env=env, text=True, capture_output=True,
                            input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}}))
    assert (result.returncode, result.stdout) == (0, ''), result.stderr
    return hashlib.sha256(command.encode()).hexdigest()

exact_name = f'wperm.forge-x.p1.delivery-ppv-permission-p1.{permission("pytest")[:12]}.json'
exact_path = attention / exact_name
exact_body = exact_path.read_bytes()
assert json.loads(exact_body)['command'] == 'pytest' and json.loads(exact_body)['tmux_pane'] == '%31'
exact.unlink()
first_digest = permission('TOKEN=fixture-private pytest')
first_path = attention / f'wperm.forge-x.p1.nodelivery.{first_digest[:12]}.json'
first = json.loads(first_path.read_bytes())
assert first['command_hash'] == first_digest and first['command'] == 'TOKEN=«redacted» pytest'
assert first['tmux_pane'] == '%31' and first['delivery_ambiguity'] == 0 and first['source'] == 'hook'
assert all(first[key] is None for key in ('delivery_id', 'session_incarnation', 'physical_code_root',
                                          'root_identity', 'slug', 'stage', 'capability_class', 'prompt_sha256'))
for i in (1, 2):
    (envelopes / f'delivery-{i}.json').write_text(json.dumps(
        {'state': 'open', 'session': 'forge-x', 'pane_index': 1, 'delivery_id': f'delivery-{i}'}))
second_digest = permission('make test')
second_path = attention / f'wperm.forge-x.p1.nodelivery.{second_digest[:12]}.json'
assert json.loads(second_path.read_bytes())['delivery_ambiguity'] == 2
assert exact_path.read_bytes() == exact_body
assert not first_path.exists() and list((attention / 'archive').glob(first_path.name + '.resolved.*'))

# The same production wait probe exercised by tests/forge-bridge/run.sh (#17).
# An exact row matches the open authority, even alongside nodelivery evidence.
# Removing the exact row leaves the same authority with no hook permission match.
from datetime import datetime, timedelta, timezone
bridge = pathlib.Path(hook).with_name('forge-bridge').read_text()
start = bridge.index('import datetime,glob,json,os,sys\n')
probe = bridge[start:bridge.index('\nPY\n', start)]
authority = json.loads(exact_body)
now = datetime.now(timezone.utc)
authority.update(opened_at=(now - timedelta(hours=1)).isoformat(),
                 expires_at=(now + timedelta(hours=1)).isoformat())
probe_env = dict(env, FORGE_ACTIVE_DELIVERY=json.dumps(authority))
probe_command = [sys.executable, '-c', probe, str(attention), 'forge-x', '1', authority['slug'], authority['stage']]
matched = subprocess.run(probe_command, env=probe_env, check=True, text=True, capture_output=True)
assert json.loads(matched.stdout)['delivery_id'] == authority['delivery_id']
exact_path.unlink()
remaining = subprocess.run(probe_command, env=probe_env, check=True, text=True, capture_output=True)
assert remaining.stdout == '', remaining.stdout
PY

echo "── #17 permission lifecycle: PostToolUse registration + same-pane wperm sweep ──"
# C1 — the posttooluse RESOLVER was always tool-agnostic; its REGISTRATION was scoped
# to AskUserQuestion, so a Bash wperm had nothing that would ever resolve it and piled
# up until ZOMBIE_AGE_S. Assert the repo-owned hook block can fire for Bash.
python3 - "$ROOT/config/claude-cc-hooks.json" <<'PY' && ok "#17 PostToolUse registration is no longer scoped to AskUserQuestion" || bad "#17 PostToolUse matcher still cannot fire for Bash"
import json,re,sys
b=json.load(open(sys.argv[1]))
ents=[e for e in b.get("PostToolUse",[])
      if any("forge-cc-hook" in (h.get("command") or "") for h in e.get("hooks",[]) or [])]
assert ents, "no forge-cc-hook PostToolUse entry in the block"
def fires_for(m, tool):
    if m in (None, "", "*"): return True
    return re.fullmatch(m, tool) is not None
assert any(fires_for(e.get("matcher"), "Bash") for e in ents), [e.get("matcher") for e in ents]
assert any(fires_for(e.get("matcher"), "AskUserQuestion") for e in ents), "AskUserQuestion coverage regressed"
PY

new_root pl17a
printf '{"tool_name":"Bash","tool_input":{"command":"terraform apply"}}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" permissionrequest >/dev/null
pl17_live="$(find "$R/.dev/attention" -name 'wperm.forge-x.p1.*.json' -print -quit)"
# same-pane residue for a DIFFERENT command: the resolver must leave it alone.
pl17_other="$R/.dev/attention/wperm.forge-x.p1.delivery-other.ddddddddddd0.json"
python3 - "$pl17_live" "$pl17_other" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); d["command_hash"]="d"*64; d["delivery_id"]="delivery-other"
json.dump(d, open(sys.argv[2], "w"))
PY
printf '{"tool_name":"Bash","tool_input":{"command":"terraform apply"}}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" posttooluse >/dev/null
{ test ! -f "$pl17_live" && ls "$R"/.dev/attention/archive/"$(basename "$pl17_live")".resolved.* >/dev/null 2>&1; } \
  && ok "#17 posttooluse for a NON-AskUserQuestion tool (Bash) archives its wperm" || bad "#17 Bash wperm survived posttooluse"
test -f "$pl17_other" && ok "#17 a same-pane wperm with a different command_hash is untouched" || bad "#17 resolver archived a non-matching record"

# C3 — the writer sweeps superseded same-pane records: a pane has at most ONE open dialog.
new_root pl17b
printf '{"tool_name":"Bash","tool_input":{"command":"step one"}}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" permissionrequest >/dev/null
pl17_first="$(find "$R/.dev/attention" -name 'wperm.forge-x.p1.*.json' -print -quit)"
printf '{"tool_name":"Bash","tool_input":{"command":"other pane"}}' | FORGE_CC_PANE_META="$(meta 3 "$R")" "$HOOK" permissionrequest >/dev/null
pl17_p3="$(find "$R/.dev/attention" -name 'wperm.forge-x.p3.*.json' -print -quit)"
printf '{"tool_name":"Bash","tool_input":{"command":"step two"}}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" permissionrequest >/dev/null
pl17_n=$(ls "$R"/.dev/attention/wperm.forge-x.p1.*.json 2>/dev/null | wc -l | tr -d ' ')
[ "$pl17_n" -eq 1 ] && ok "#17 a second same-pane permissionrequest leaves exactly ONE live wperm" || bad "#17 got $pl17_n live p1 wperm records (pile-up)"
{ test ! -f "$pl17_first" && ls "$R"/.dev/attention/archive/"$(basename "$pl17_first")".resolved.* >/dev/null 2>&1; } \
  && ok "#17 the superseded same-pane wperm is archived, not deleted" || bad "#17 superseded wperm not archived"
python3 -c 'import glob,hashlib,json,sys;p=glob.glob(sys.argv[1])[0];assert json.load(open(p))["command_hash"]==hashlib.sha256(b"step two").hexdigest()' \
  "$R/.dev/attention/wperm.forge-x.p1.*.json" \
  && ok "#17 the surviving p1 record is the NEWEST request" || bad "#17 sweep kept the wrong record"
test -f "$pl17_p3" && ok "#17 the sweep is pane-scoped: another pane's wperm is untouched" || bad "#17 sweep crossed panes"

echo "── forge-cc-hook: AskUserQuestion content capture (Q1-Q5) ──"
AQ='{"tool_name":"AskUserQuestion","tool_input":{"questions":[{"question":"Deploy to prod?","header":"Deploy","multiSelect":false,"options":[{"label":"yes"},{"label":"no"},{"label":"dry-run"}]}]}}'
EH=$(python3 -c "import hashlib;print(hashlib.sha256(b'').hexdigest()[:8])")
new_root aq1
printf '%s' "$AQ" | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest >/dev/null
test -f "$R/.dev/attention/perm.forge-x.$EH.json" && ok "Q1 keying unchanged (empty-command hash)" || bad "Q1 perm file missing or re-keyed"
python3 - "$R/.dev/attention/perm.forge-x.$EH.json" <<'PY' && ok "Q1 question fields captured" || bad "Q1 question fields wrong"
import json,sys
e=json.load(open(sys.argv[1]))
assert e["question_snippet"]=="Deploy to prod?"
assert e["question_options"]==["yes","no","dry-run"]
assert e["question_count"]==1 and e["multi_select"] is False
assert e["tool_name"]=="AskUserQuestion" and e["command"]==""
PY
new_root aq2
printf '%s' "$AQ" | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" permissionrequest >/dev/null
aq2_wperm="$(find "$R/.dev/attention" -name 'wperm.forge-x.p1.*.json' -print -quit)"
python3 - "$aq2_wperm" <<'PY' && ok "Q2 worker wperm carries question fields" || bad "Q2 wperm question fields wrong"
import json,sys
e=json.load(open(sys.argv[1]))
assert e["question_snippet"]=="Deploy to prod?" and e["question_options"][0]=="yes"
PY
new_root aq3
printf '{"tool_name":"AskUserQuestion","tool_input":{"questions":[{"question":"use api_key: sk-abcdef1234567890 ?","options":[{"label":"token=ghp_ABCDEFGHIJKLMNOPQRSTUVWX"}]}]}}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest >/dev/null
{ ! grep -q 'sk-abcdef' "$R/.dev/attention/perm.forge-x.$EH.json" && ! grep -q 'ghp_ABCDEF' "$R/.dev/attention/perm.forge-x.$EH.json"; } \
  && ok "Q3 question text + option labels redacted" || bad "Q3 secret leaked into perm record"
new_root aq4
q4ok=1
for payload in '{"tool_name":"AskUserQuestion","tool_input":{}}' \
               '{"tool_name":"AskUserQuestion","tool_input":{"questions":"what"}}' \
               '{"tool_name":"AskUserQuestion","tool_input":{"questions":[{}]}}' \
               '{"tool_name":"AskUserQuestion","tool_input":{"questions":[{"question":"","options":["notadict"]}]}}'; do
  rm -f "$R/.dev/attention/perm.forge-x.$EH.json"
  printf '%s' "$payload" | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest >/dev/null || q4ok=0
  python3 -c 'import json,sys;e=json.load(open(sys.argv[1]));assert "question_snippet" not in e and "question_options" not in e' \
    "$R/.dev/attention/perm.forge-x.$EH.json" 2>/dev/null || q4ok=0
done
[ "$q4ok" -eq 1 ] && ok "Q4 malformed questions shapes fail-open (record legacy-shaped, exit 0)" || bad "Q4 fail-open violated"
new_root aq5
printf '%s' "$AQ" | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest >/dev/null
printf '%s' "$AQ" | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" posttooluse >/dev/null
test ! -f "$R/.dev/attention/perm.forge-x.$EH.json" && ok "Q5 posttooluse resolves the enriched AskUserQuestion perm" || bad "Q5 enriched perm not resolved"

echo "── forge-cc-hook: hermetic branches (FORGE_CC_PANE_META) ──"
new_root h1
out=$(printf '{"tool_name":"Bash","tool_input":{"command":"rm -rf /"},"permission_suggestions":["allow-once"]}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest)
[ -z "$out" ] && ok "PermissionRequest: zero stdout (fail-open)" || bad "hook printed stdout: $out"
pf=$(ls "$R"/.dev/attention/perm.forge-x.*.json | head -1)
python3 -c 'import json,sys;e=json.load(open(sys.argv[1]));assert e["tool_name"]=="Bash" and e["state"]=="needs-input" and "allow-once" in e["permission_suggestions"]' "$pf" && ok "perm row structured" || bad "perm row wrong"
printf '{"last_assistant_message":"token=ghp_ABCDEFGHIJKLMNOPQRSTUVWX all done"}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
grep -q 'ghp_ABCDEF' "$R/.dev/attention/stop.forge-x.json" && bad "secret leaked in stop snippet" || ok "stop snippet redacted"
printf '{"last_assistant_message":"which table, users or orders?"}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
python3 -c 'import json;assert json.load(open("'"$R"'/.dev/attention/stop.forge-x.json"))["looks_like_question"] is True' && ok "trailing ? → looks_like_question" || bad "question flag missed"
# pane 1 (worker) writes nothing; non-forge root inert
rm -f "$R"/.dev/attention/stop.* "$R"/.dev/attention/wstop.* 2>/dev/null
printf '{"last_assistant_message":"worker done"}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" stop
{ ls "$R"/.dev/attention/wstop.forge-x.p1.*.json >/dev/null 2>&1 && test ! -f "$R/.dev/attention/stop.forge-x.json"; } \
  && ok "pane-1 worker Stop → namespaced wstop; canonical stop.<session> never created" || bad "worker Stop wrong (leaked to canonical or no wstop)"
N="$WORK/notforge"; mkdir -p "$N"
printf '{"prompt":"hi"}' | FORGE_CC_PANE_META="$(meta 0 "$N")" "$HOOK" userpromptsubmit
test ! -d "$N/.dev" && ok "hook inert in non-forge root (no .dev)" || bad "hook wrote into non-forge root"

echo "── forge-cc-hook: STRUCTURAL path on a real tmux session (NO FORGE_ROLE) ──"
if command -v tmux >/dev/null 2>&1; then
  new_root h2
  tmux new-session -d -s "$SESS" -c "$R" "${FORGE_PARENT_ENV[@]}"; tmux split-window -t "$SESS" -c "$R"   # pane 0 + 1
  p0=$(tmux list-panes -t "$SESS" -F '#{pane_index} #{pane_id}' | awk '$1==0{print $2}')
  p1=$(tmux list-panes -t "$SESS" -F '#{pane_index} #{pane_id}' | awk '$1==1{print $2}')
  printf '{"last_assistant_message":"done here"}' | env -u FORGE_ROLE -u TMUX_SESSION TMUX_PANE="$p0" "$HOOK" stop
  test -f "$R/.dev/attention/stop.$SESS.json" && ok "T-ROLE pane 0 in a multi-pane window wrote the canonical stop" || bad "T-ROLE structural pane-0 silent"
  rm -f "$R/.dev/attention/"stop.*.json "$R/.dev/attention/"wstop.*.json 2>/dev/null
  printf '{"last_assistant_message":"worker done"}' | env -u FORGE_ROLE -u TMUX_SESSION TMUX_PANE="$p1" "$HOOK" stop
  { ls "$R/.dev/attention/"wstop."$SESS".p1.*.json >/dev/null 2>&1 && test ! -f "$R/.dev/attention/stop.$SESS.json"; } \
    && ok "T-ROLE pane 1 wrote a namespaced wstop; canonical untouched" || bad "T-ROLE structural pane-1 wrong"
  # Plan §6.2 T-ROLE covers BOTH role-predicate copies. bin/forge's predicate has no other
  # behavioral coverage, so these two assertions are the only proof it classifies correctly.
  (cd "$R" && env -u FORGE_ROLE TMUX_PANE="$p0" FORGE_BRIDGE_BIN="$STUB" "$FORGE" ask --session-scope "role zero" >/dev/null 2>&1)
  _ask0=$(ls -t "$R"/.dev/attention/ask-*.json 2>/dev/null | head -1)
  python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["role"] == "orchestrator"' "$_ask0" 2>/dev/null \
    && ok "T-ROLE forge ask at pane 0 records role=orchestrator" || bad "T-ROLE forge ask pane 0 role wrong: $_ask0"
  (cd "$R" && env -u FORGE_ROLE TMUX_PANE="$p1" FORGE_BRIDGE_BIN="$STUB" "$FORGE" ask --session-scope "role one" >/dev/null 2>&1)
  _ask1=$(ls -t "$R"/.dev/attention/ask-*.json 2>/dev/null | head -1)
  python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["role"] == "worker"' "$_ask1" 2>/dev/null \
    && ok "T-ROLE forge ask at pane 1 records role=worker" || bad "T-ROLE forge ask pane 1 role wrong: $_ask1"
  tmux kill-session -t "$SESS" 2>/dev/null
  SOLO="$SESS-solo"
  rm -f "$R/.dev/attention/"stop.*.json "$R/.dev/attention/"wstop.*.json 2>/dev/null
  tmux new-session -d -s "$SOLO" -c "$R" "${FORGE_PARENT_ENV[@]}"
  solo_p0=$(tmux display-message -p -t "$SOLO:.0" '#{pane_id}')
  printf '{"last_assistant_message":"solo done"}' | env -u FORGE_ROLE -u TMUX_SESSION TMUX_PANE="$solo_p0" "$HOOK" stop
  { ls "$R/.dev/attention/"wstop."$SOLO".p0.*.json >/dev/null 2>&1 && test ! -f "$R/.dev/attention/stop.$SOLO.json"; } \
    && ok "T-ROLE-SOLO index 0 in one-pane window is worker" || bad "T-ROLE-SOLO role false positive"
  tmux kill-session -t "$SOLO" 2>/dev/null
else
  echo "  (skip: no tmux)"
fi

echo "── forge-cc-hook: worker emission (namespaced per-turn) ──"
new_root w1
printf '{"prompt":"do the thing"}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" userpromptsubmit
python3 - "$R" <<'PY' && ok "worker UserPromptSubmit → wprompt (ptask, role=worker, agent=claude)" || bad "worker prompt wrong"
import json,os,sys
e=json.load(open(os.path.join(sys.argv[1],".dev","attention","wprompt.forge-x.p1.json")))
assert e["role"]=="worker" and e["agent"]=="claude" and e["event"]=="userpromptsubmit", e
assert e["task_id"].startswith("ptask-"), e["task_id"]
assert e["prompt_snippet"]=="do the thing" and e["variant"]=="worker-prompt"
PY
printf '{"last_assistant_message":"worker finished the thing"}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" stop
python3 - "$R" <<'PY' && ok "worker Stop → wstop keyed by recovered task_id; canonical stop.<sess> UNTOUCHED" || bad "worker stop wrong"
import json,os,sys,glob
adir=os.path.join(sys.argv[1],".dev","attention")
ws=glob.glob(os.path.join(adir,"wstop.forge-x.p1.ptask-*.json")); assert len(ws)==1, ws
e=json.load(open(ws[0]))
assert e["role"]=="worker" and e["agent"]=="claude" and e["variant"]=="worker-snippet"
assert e["prompt_snippet"]=="do the thing"                  # copied from the sibling wprompt
assert "worker finished" in e["snippet"]
assert not os.path.exists(os.path.join(adir,"stop.forge-x.json"))   # HARD CONSTRAINT
PY
new_root w1b
printf '{"prompt":"<task-notification> <task-id>abc123def456</task-id> done"}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" userpromptsubmit
python3 - "$R" <<'PY' && ok "hook snip: <task-notification> survives redaction unmangled (sk- boundary)" || bad "sk- boundary regressed: tag mangled to ta«redacted»"
import json,os,sys
e=json.load(open(os.path.join(sys.argv[1],".dev","attention","wprompt.forge-x.p1.json")))
assert e["prompt_snippet"].startswith("<task-notification>") and "«redacted»" not in e["prompt_snippet"], e["prompt_snippet"]
PY
printf '{"prompt":"real key sk-abcdef1234567890 here"}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" userpromptsubmit
python3 - "$R" <<'PY' && ok "hook snip: a real sk- key still redacts" || bad "real key leaked through hook snip"
import json,os,sys
e=json.load(open(os.path.join(sys.argv[1],".dev","attention","wprompt.forge-x.p1.json")))
assert "sk-abcdef" not in e["prompt_snippet"] and "«redacted»" in e["prompt_snippet"], e["prompt_snippet"]
PY
new_root w2
for m in one two; do
  printf '{"prompt":"turn %s"}' "$m" | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" userpromptsubmit
  printf '{"last_assistant_message":"answer %s"}' "$m" | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" stop
done
n=$(ls "$R"/.dev/attention/wstop.forge-x.p1.*.json 2>/dev/null | wc -l | tr -d ' ')
[ "$n" -eq 2 ] && ok "two worker Stops in one pane → two distinct wstop files (no LWW collapse)" || bad "got $n wstop (LWW collapse!)"
new_root w3
out=$(printf '{"tool_name":"Bash","tool_input":{"command":"ls"},"permission_suggestions":["allow-once"]}' | FORGE_CC_PANE_META="$(meta 3 "$R")" "$HOOK" permissionrequest)
[ -z "$out" ] && ok "worker PermissionRequest: zero stdout (fail-open)" || bad "worker perm printed: $out"
wpm=$(ls "$R"/.dev/attention/wperm.forge-x.p3.*.json 2>/dev/null | head -1)
python3 -c 'import json,sys;e=json.load(open(sys.argv[1]));assert e["role"]=="worker" and e["tool_name"]=="Bash" and e["state"]=="needs-input"' "$wpm" && ok "wperm row structured (role=worker)" || bad "wperm wrong"

echo "── forge-cc-hook: pane-0 canonical path unchanged ──"
new_root h1d
printf '{"last_assistant_message":"orchestrator answer?"}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
python3 -c 'import json,sys;e=json.load(open(sys.argv[1]));assert e["role"]=="orchestrator" and e["variant"]=="snippet" and e["looks_like_question"] is True and "agent" not in e' "$R/.dev/attention/stop.forge-x.json" \
  && ok "pane-0 stop canonical (no agent field; byte-shape preserved)" || bad "pane-0 canonical drifted"
ls "$R"/.dev/attention/wstop.* >/dev/null 2>&1 && bad "pane-0 wrote a wstop" || ok "pane-0 writes NO wstop"

echo "── forge-cc-hook: worker prompt carrying a backed [dispatch_id] keys the task ──"
new_root h1e
python3 - "$R" <<'PY'
import json,os,sys
adir=os.path.join(sys.argv[1],".dev","attention"); os.makedirs(adir,exist_ok=True)
json.dump({"schema":"cc-dispatch/1","dispatch_id":"cc-relay-1","session":"forge-x"},open(os.path.join(adir,"dispatch-cc-relay-1.json"),"w"))
PY
printf '{"prompt":"do X [dispatch_id:cc-fake] then subtask [dispatch_id:cc-relay-1]"}' | FORGE_CC_PANE_META="$(meta 2 "$R")" "$HOOK" userpromptsubmit
python3 -c 'import json;assert json.load(open("'"$R"'/.dev/attention/wprompt.forge-x.p2.json"))["task_id"]=="cc-relay-1"' \
  && ok "backed relayed dispatch_id is the task_id (unbacked cc-fake filtered)" || bad "task_id not the relayed id"

echo "── forge-cc-hook --codex: adapter maps codex payload → worker emission ──"
new_root cx1
printf '{"prompt":"codex task","turn_id":"turn-abc","session_id":"sid","cwd":"%s"}' "$R" \
  | FORGE_CC_PANE_META="$(meta 3 "$R")" "$HOOK" --codex userpromptsubmit
python3 -c 'import json,os,sys;e=json.load(open(os.path.join(sys.argv[1],".dev","attention","wprompt.forge-x.p3.json")));assert e["agent"]=="codex" and e["role"]=="worker" and e["task_id"]=="turn-abc"' "$R" \
  && ok "codex UserPromptSubmit → agent=codex, task_id=turn_id (native correlation)" || bad "codex prompt wrong"
printf '{"last_assistant_message":"codex done, ok?","turn_id":"turn-abc","stop_hook_active":false}' \
  | FORGE_CC_PANE_META="$(meta 3 "$R")" "$HOOK" --codex stop
python3 -c 'import json,os,sys;e=json.load(open(os.path.join(sys.argv[1],".dev","attention","wstop.forge-x.p3.turn-abc.json")));assert e["agent"]=="codex" and e["task_id"]=="turn-abc" and e["looks_like_question"] is True' "$R" \
  && ok "codex Stop → wstop keyed on turn_id, agent=codex, question detected" || bad "codex stop wrong"

echo "── forge-cc-hook --codex: argv-list command permission (crash fix + writer↔resolver key identity) ──"
# T1 — argv-list permissionrequest writes a stringified wperm (closes the AttributeError crash).
new_root cxp1
printf '{"tool_name":"shell","tool_input":{"command":["bash","-lc","pytest"]}}' \
  | FORGE_CC_PANE_META="$(meta 3 "$R")" "$HOOK" --codex permissionrequest >/dev/null; rc=$?
CXP1_WPERM="$(find "$R/.dev/attention" -name 'wperm.forge-x.p3.*.json' -print -quit)"
{ [ "$rc" -eq 0 ] && test -f "$CXP1_WPERM"; } \
  && ok "codex list-command perm → wperm, no crash, stringified hash" || bad "codex perm crash/miskey (rc=$rc)"
python3 -c 'import hashlib,json,sys;e=json.load(open(sys.argv[1]));assert e["agent"]=="codex" and e["tool_name"]=="shell" and e["command_hash"]==hashlib.sha256(b"bash -lc pytest").hexdigest() and e["command"]=="bash -lc pytest"' \
  "$CXP1_WPERM" && ok "wperm carries full digest and command snippet" || bad "wperm fields wrong"
# T2 — same argv list at posttooluse resolves it (writer↔resolver hash identity).
printf '{"tool_name":"shell","tool_input":{"command":["bash","-lc","pytest"]}}' \
  | FORGE_CC_PANE_META="$(meta 3 "$R")" "$HOOK" --codex posttooluse >/dev/null
test ! -f "$CXP1_WPERM" \
  && ok "codex posttooluse archives the matching wperm (hashes match)" || bad "codex wperm survived"

echo "── forge-cc-hook --codex: apply_patch argv list does not crash ──"
# T3 — apply_patch argv list (patch text as element 1). Newline-free patch body: a raw '\n'
# is INVALID JSON under Python's strict json.load and would be swallowed by except Exception
# (no file written); this exercises the identical list.encode() crash path without that trap.
new_root cxp2
printf '{"tool_name":"apply_patch","tool_input":{"command":["apply_patch","*** Begin Patch pytest *** End Patch"]}}' \
  | FORGE_CC_PANE_META="$(meta 4 "$R")" "$HOOK" --codex permissionrequest >/dev/null; rc=$?
{ [ "$rc" -eq 0 ] && ls "$R"/.dev/attention/wperm.forge-x.p4.*.json >/dev/null 2>&1; } \
  && ok "codex apply_patch list → wperm, no crash" || bad "apply_patch crashed (rc=$rc)"

echo "── forge-cc-hook --codex: empty/missing command + tool_name resolve-guard on the list path ──"
# T4 — empty/missing command → empty-hash, no crash; mismatched tool_name does NOT resolve.
new_root cxp3
printf '{"tool_name":"mcp__x__do","tool_input":{}}' \
  | FORGE_CC_PANE_META="$(meta 3 "$R")" "$HOOK" --codex permissionrequest >/dev/null; rc=$?
CXP3_WPERM="$(find "$R/.dev/attention" -name 'wperm.forge-x.p3.*.json' -print -quit)"
{ [ "$rc" -eq 0 ] && test -f "$CXP3_WPERM"; } \
  && ok "codex empty command → empty-hash wperm, no crash" || bad "empty command crashed/miskey"
printf '{"tool_name":"other","tool_input":{}}' \
  | FORGE_CC_PANE_META="$(meta 3 "$R")" "$HOOK" --codex posttooluse >/dev/null
test -f "$CXP3_WPERM" \
  && ok "mismatched tool_name does NOT resolve codex wperm (guard survives list path)" || bad "wrong tool resolved codex wperm"

echo "── forge-cc-hook: string command (Claude) byte-identical + zero-stdout invariant ──"
# T5 — string command through the orchestrator writer (site 3): identical hash + zero stdout.
new_root cxp4
PH=$(python3 -c "import hashlib;print(hashlib.sha256(b'npm test').hexdigest()[:8])")
out=$(printf '{"tool_name":"Bash","tool_input":{"command":"npm test"}}' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest)
{ test -f "$R/.dev/attention/perm.forge-x.$PH.json" && [ -z "$out" ]; } \
  && ok "string command hashes identically + zero stdout (Claude byte-identical)" || bad "string re-keyed or emitted stdout"
# T5b (guardian completeness add) — orchestrator writer+resolver (sites 3 & 4) on an argv LIST.
# Claude never sends a list today, but the shared helper now makes these two sites list-tolerant;
# this proves site-3↔site-4 key identity directly (the only otherwise-untested list path).
new_root cxp5
LH2=$(python3 -c "import hashlib;print(hashlib.sha256(b'bash -lc make').hexdigest()[:8])")
printf '{"tool_name":"Bash","tool_input":{"command":["bash","-lc","make"]}}' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest >/dev/null; rc=$?
{ [ "$rc" -eq 0 ] && test -f "$R/.dev/attention/perm.forge-x.$LH2.json"; } \
  && ok "orchestrator list-command perm → stringified perm (site 3 helper)" || bad "orch list writer crash/miskey (rc=$rc)"
printf '{"tool_name":"Bash","tool_input":{"command":["bash","-lc","make"]}}' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" posttooluse >/dev/null
test ! -f "$R/.dev/attention/perm.forge-x.$LH2.json" \
  && ok "orchestrator posttooluse resolves the list-keyed perm (site 4 helper, key identity)" || bad "orch list resolver miskey"

echo "── forge-cc-hook: Step 6 worker trigger detaches AND fires (sentinel) ──"
new_root tg1
SENT="$WORK/fired.$$"; rm -f "$SENT"
STUBFW="$WORK/slowwatch"; printf '#!/bin/bash\ntouch %q\nsleep 30\n' "$SENT" > "$STUBFW"; chmod +x "$STUBFW"
start=$(date +%s)
printf '{"last_assistant_message":"done"}' | FORGE_WATCH_TRIGGER=1 FORGE_WATCH_BIN="$STUBFW" FORGE_CC_PANE_META="$(meta 2 "$R")" "$HOOK" stop
elapsed=$(( $(date +%s) - start ))
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -f "$SENT" ] && break; sleep 0.3; done
{ [ "$elapsed" -lt 5 ] && [ -f "$SENT" ]; } && ok "worker Stop trigger detaches (<5s) AND fires (sentinel touched)" || bad "trigger blocked ${elapsed}s or never fired"

echo "── forge-cc-hook: Step 6 orchestrator Stop trigger detaches AND fires (sentinel) ──"
new_root tg2
SENT="$WORK/fired-orch.$$"; rm -f "$SENT"
STUBFW="$WORK/slowwatch2"; printf '#!/bin/bash\ntouch %q\nsleep 30\n' "$SENT" > "$STUBFW"; chmod +x "$STUBFW"
start=$(date +%s)
printf '{"last_assistant_message":"orchestrator done"}' | FORGE_WATCH_TRIGGER=1 FORGE_WATCH_BIN="$STUBFW" FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
elapsed=$(( $(date +%s) - start ))
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -f "$SENT" ] && break; sleep 0.3; done
{ [ "$elapsed" -lt 5 ] && [ -f "$SENT" ]; } && ok "orchestrator Stop trigger detaches AND fires (Diffs 6a/6b)" || bad "orchestrator trigger blocked ${elapsed}s or never fired"

echo "── T-CC-NOTIFY: blocking records survive idle events and kick the watcher ──"
new_root ppv-notification
python3 - "$HOOK" "$R" <<'PY' && ok "T-CC-NOTIFY preserves blocking evidence and legacy layout" || bad "T-CC-NOTIFY"
import json, os, pathlib, subprocess, sys, time
hook, root = sys.argv[1], pathlib.Path(sys.argv[2])
attention = root / '.dev' / 'attention'
stub = root / 'stub-watch'
stub.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$TEST_WATCH_MARKS"\n')
stub.chmod(0o700)

def run(pane, event, data, marks):
    env = dict(os.environ, FORGE_CC_PANE_META=f'{pane}\tforge-x\t{root}\t5\t$7\t1790000000',
               FORGE_ROLE='worker' if pane else 'orchestrator', TMUX_PANE=f'%{pane + 50}',
               FORGE_WATCH_TRIGGER='1', FORGE_WATCH_BIN=str(stub), TEST_WATCH_MARKS=str(marks))
    result = subprocess.run([hook, event], input=json.dumps(data), text=True, env=env, capture_output=True)
    assert (result.returncode, result.stdout) == (0, ''), result.stderr

def notify(pane, kind, should_kick):
    marks = root / f'kick-{pane}-{kind}'
    run(pane, 'notification', {'notification_type': kind, 'message': 'Choose: TOKEN=fixture-private'}, marks)
    if should_kick:
        deadline = time.monotonic() + 3
        while not marks.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert marks.read_text().strip() == 'check'
    else:
        time.sleep(0.1)
        assert not marks.exists(), kind

worker = attention / 'wnotify.forge-x.p1.json'
notify(1, 'idle_prompt', False)
assert not worker.exists()
notify(1, 'permission_prompt', True)
worker_body = worker.read_bytes()
wdata = json.loads(worker_body)
assert wdata['message'] == 'Choose: TOKEN=«redacted»'
assert wdata['session_incarnation'] == '1790000000' and wdata['tmux_pane'] == '%51'
assert wdata['emitted_at_precise']
notify(1, 'idle_prompt', False)
assert worker.read_bytes() == worker_body
legacy = attention / 'notify.forge-x.json'
blocking = attention / 'notify-blocking.forge-x.json'
notify(0, 'idle_prompt', False)
assert not blocking.exists() and json.loads(legacy.read_bytes())['notification_type'] == 'idle_prompt'
notify(0, 'elicitation_dialog', True)
blocking_body = blocking.read_bytes()
bdata = json.loads(blocking_body)
assert bdata.pop('session_incarnation') == '1790000000'
assert bdata['tmux_pane'] == '%50' and bdata == json.loads(legacy.read_bytes())
notify(0, 'idle_prompt', False)
assert json.loads(legacy.read_bytes())['notification_type'] == 'idle_prompt'
assert blocking.read_bytes() == blocking_body
for pane in (0, 1):
    run(pane, 'posttooluse', {'tool_name': 'Bash'}, root / f'kick-{pane}-posttooluse')
assert worker.read_bytes() == worker_body and blocking.read_bytes() == blocking_body
PY

echo "── hook merge tool (on COPIES of live settings) ──"
# Live-settings fixtures are machine-specific and name private projects, so they are
# NOT hardcoded here (this repo is public). Point FORGE_CC_LIVE_SETTINGS at a
# space-separated list of "<root-name>:<expected-hook-event>" pairs under
# FORGE_CC_LIVE_ROOT to exercise this row; unset, the row skips cleanly.
for pair in ${FORGE_CC_LIVE_SETTINGS:-}; do
  name="${pair%%:*}"; expect="${pair##*:}"
  src="${FORGE_CC_LIVE_ROOT:-$HOME/projects}/$name/.claude/settings.json"
  [ -f "$src" ] || { echo "  (skip $name — settings absent)"; continue; }
  C="$WORK/reg-$name"; mkdir -p "$C/.claude" "$C/.dev"; git -C "$C" init -q; echo '.dev/' > "$C/.gitignore"
  cp "$src" "$C/.claude/settings.json"
  reg "$C" >/dev/null 2>&1
  python3 - "$C/.claude/settings.json" "$expect" <<'PY' && ok "$name: preserved + 5 CC hooks added" || bad "$name merge broke data"
import json,sys
d=json.load(open(sys.argv[1])); expect=sys.argv[2]; h=d["hooks"]
for ev in ("UserPromptSubmit","Stop","PermissionRequest","Notification","PostToolUse"):
    assert isinstance(h.get(ev),list) and any("forge-cc-hook" in x["hooks"][0]["command"] for x in h[ev]), ev
if expect!="__nohooks__": assert expect in h, f"lost {expect}"
if "permissions" in d: assert d["permissions"]
PY
  python3 - "$C/.codex/hooks.json" <<'PY' && ok "$name: .codex/hooks.json gains 4 CC events" || bad "$name codex merge incomplete"
import json,sys
h=json.load(open(sys.argv[1]))["hooks"]
for ev in ("UserPromptSubmit","Stop","PermissionRequest","PostToolUse"):
    assert isinstance(h.get(ev),list) and any("--codex "+ev.lower() in x["hooks"][0]["command"] for x in h[ev]), ev
PY
  before=$(md5 -q "$C/.claude/settings.json" 2>/dev/null || md5sum "$C/.claude/settings.json")
  reg "$C" >/dev/null 2>&1
  after=$(md5 -q "$C/.claude/settings.json" 2>/dev/null || md5sum "$C/.claude/settings.json")
  [ "$before" = "$after" ] && ok "$name: re-register idempotent" || bad "$name idempotency broken"
done

echo "── merge tool: refuse ungitignored; --force; no-write on invalid/non-object ──"
# C5: an EMPTY .gitignore is no longer a refusal — the toolkit installs its own
# exclusion in common-dir info/exclude and self-heals. The gate now fires only
# when exclusion cannot be PROVEN, i.e. a higher-precedence project negation
# outranks the toolkit pattern. --force overrides exactly that.
S="$WORK/selfheal"; mkdir -p "$S/.claude" "$S/.dev"; git -C "$S" init -q; : > "$S/.gitignore"
echo '{}' > "$S/.claude/settings.json"
reg "$S" >/dev/null 2>&1 && ok "self-heals an empty .gitignore (no refusal)" || bad "refused a self-healable root"
grep -qx '/.dev/' "$S/.git/info/exclude" 2>/dev/null && ok "self-heal wrote the toolkit exclusion" || bad "no toolkit exclusion written"
U="$WORK/ungit"; mkdir -p "$U/.claude" "$U/.dev"; git -C "$U" init -q
printf '!/.dev/\n!/.dev/**\n' > "$U/.gitignore"
echo '{}' > "$U/.claude/settings.json"
reg "$U" >/dev/null 2>&1 && bad "did not refuse a negated .dev tree" || ok "refuses when exclusion cannot be proven"
reg "$U" --force >/dev/null 2>&1 && ok "--force overrides an unprovable exclusion" || bad "--force failed"
V="$WORK/badjson"; mkdir -p "$V/.claude" "$V/.dev"; git -C "$V" init -q; echo '.dev/' > "$V/.gitignore"
printf '{ broken' > "$V/.claude/settings.json"; b0=$(md5 -q "$V/.claude/settings.json" 2>/dev/null || md5sum "$V/.claude/settings.json")
regout=$(reg "$V" 2>&1) || true
echo "$regout" | grep -qi 'not valid JSON' && ok "refuses invalid JSON" || bad "did not refuse invalid JSON"
b1=$(md5 -q "$V/.claude/settings.json" 2>/dev/null || md5sum "$V/.claude/settings.json")
[ "$b0" = "$b1" ] && ok "invalid file bytes unchanged (no clobber)" || bad "clobbered invalid file"
W="$WORK/nonobj"; mkdir -p "$W/.claude" "$W/.dev"; git -C "$W" init -q; echo '.dev/' > "$W/.gitignore"
printf '{"hooks":"not-an-object"}' > "$W/.claude/settings.json"; w0=$(md5 -q "$W/.claude/settings.json" 2>/dev/null || md5sum "$W/.claude/settings.json")
reg "$W" >/dev/null 2>&1 && bad "accepted non-object .hooks" || ok "refuses non-object .hooks"
w1=$(md5 -q "$W/.claude/settings.json" 2>/dev/null || md5sum "$W/.claude/settings.json")
[ "$w0" = "$w1" ] && ok "non-object file bytes unchanged (no clobber)" || bad "clobbered non-object file"

echo "── gc: task-aware sweep (unterminated EXEMPT), TTL, exit 0 (hermetic) ──"
G="$WORK/gcroot"; mkdir -p "$G/.dev/attention/payloads"
G2="$WORK/gcroot2"; mkdir -p "$G2/.dev/attention"
OLD=202601010000
D3="$(date -v-3d +%Y%m%d%H%M 2>/dev/null || date -d '3 days ago' +%Y%m%d%H%M)"
echo '{}' > "$G/.dev/attention/dispatch-old.json";  touch -t $OLD "$G/.dev/attention/dispatch-old.json"   # unterminated
echo '{}' > "$G/.dev/attention/dispatch-term.json"; touch -t $OLD "$G/.dev/attention/dispatch-term.json"  # terminated
echo 'r' > "$G/.dev/attention/payloads/response.term.txt"; touch -t $OLD "$G/.dev/attention/payloads/response.term.txt"
echo 'p' > "$G/.dev/attention/payloads/misc.txt";   touch -t $OLD "$G/.dev/attention/payloads/misc.txt"
echo 'r' > "$G/.dev/attention/payloads/response.cc-old.txt"; touch -t $OLD "$G/.dev/attention/payloads/response.cc-old.txt"
echo 'r' > "$G/.dev/attention/payloads/response.cc-new.txt"  # fresh
echo '{}' > "$G/.dev/attention/dispatch-new.json"           # fresh
printf '{"task_id":"ptask-t"}' > "$G/.dev/attention/wprompt.forge-x.p1.json"; touch -t $OLD "$G/.dev/attention/wprompt.forge-x.p1.json"
echo '{}' > "$G/.dev/attention/wstop.forge-x.p1.ptask-t.json"; touch -t $OLD "$G/.dev/attention/wstop.forge-x.p1.ptask-t.json"
printf '{"task_id":"ptask-open"}' > "$G/.dev/attention/wprompt.forge-x.p3.json"; touch -t $OLD "$G/.dev/attention/wprompt.forge-x.p3.json"
echo '{}' > "$G2/.dev/attention/stop-old.json";     touch -t $OLD "$G2/.dev/attention/stop-old.json"
GRF="$WORK/gc-roots"; printf '# comment header\n%s\n\n' "$G" > "$GRF"
GTSV="$WORK/gc.tsv"; printf 'gc-sess\t%s\n' "$G2" > "$GTSV"
GFWC="$WORK/gc-fwcache"; mkdir -p "$GFWC"
HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$NOREG" FORGE_WATCH_ROOTS_FILE="$GRF" FORGE_TMUX_LIST="$GTSV" FORGE_WATCH_CACHE_DIR="$GFWC" "$FORGE" gc; grc=$?
[ "$grc" -eq 0 ] && ok "gc sweep exits 0" || bad "gc exited $grc"
test -f "$G/.dev/attention/dispatch-old.json" && ok "UNTERMINATED aged dispatch RETAINED (stuck task never vanishes)" || bad "unterminated dispatch deleted"
test -f "$G/.dev/attention/dispatch-term.json" && ok "terminated aged dispatch RETAINED (G2 conversation content)" || bad "terminated dispatch deleted"
test -f "$G/.dev/attention/payloads/response.term.txt" && ok "terminated response payload RETAINED (G2 conversation content)" || bad "term response deleted"
test -f "$G/.dev/attention/payloads/misc.txt" && ok "stale generic payload: payloads/ retained by location" || bad "stale payload deleted"
test -f "$G/.dev/attention/payloads/response.cc-old.txt" && ok "aged bare response payload RETAINED (G2 conversation content)" || bad "aged response deleted"
test -f "$G/.dev/attention/payloads/response.cc-new.txt" && ok "fresh response payload survives" || bad "fresh response deleted"
test -f "$G/.dev/attention/dispatch-new.json" && ok "fresh event kept (TTL respected)" || bad "fresh event deleted"
test ! -f "$G/.dev/attention/wstop.forge-x.p1.ptask-t.json" && ok "terminated worker turn (wprompt+wstop) GC'd" || bad "terminated worker turn survived"
test -f "$G/.dev/attention/wprompt.forge-x.p3.json" && ok "UNTERMINATED worker prompt (no wstop) RETAINED" || bad "unterminated wprompt deleted"
test ! -f "$G2/.dev/attention/stop-old.json" && ok "tmux-only root also swept (union)" || bad "tmux-only root missed"
echo '{}' > "$G/.dev/attention/dispatch-mid.json";  touch -t "$D3" "$G/.dev/attention/dispatch-mid.json"
echo 'r' > "$G/.dev/attention/payloads/response.mid.txt"; touch -t "$D3" "$G/.dev/attention/payloads/response.mid.txt"
echo '{}' > "$G/.dev/attention/dispatch-stuck.json"; touch -t "$D3" "$G/.dev/attention/dispatch-stuck.json"
echo '{}' > "$G/.dev/attention/stop-mid.json"; touch -t "$D3" "$G/.dev/attention/stop-mid.json"
HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$NOREG" FORGE_WATCH_ROOTS_FILE="$GRF" FORGE_TMUX_LIST="$GTSV" FORGE_WATCH_CACHE_DIR="$GFWC" "$FORGE" gc --days 1
test -f "$G/.dev/attention/dispatch-mid.json" && ok "terminated dispatch RETAINED under --days (G2 conversation content)" || bad "--days deleted a dispatch record"
test ! -f "$G/.dev/attention/stop-mid.json" && ok "--days still overrides TTL for a status record" || bad "--days ignored"
test -f "$G/.dev/attention/dispatch-stuck.json" && ok "--days still EXEMPTS an unterminated dispatch" || bad "--days deleted a stuck task"
mkfile_sz() { dd if=/dev/zero of="$1" bs=1024 count="$2" 2>/dev/null; }
mkfile_sz "$GFWC/launchd.out" $((11 * 1024))   # 11MB > 10MB cap
printf 'small\n' > "$GFWC/launchd.err"          # under cap
HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$NOREG" FORGE_WATCH_ROOTS_FILE="$GRF" FORGE_TMUX_LIST="$GTSV" FORGE_WATCH_CACHE_DIR="$GFWC" "$FORGE" gc >/dev/null
[ "$(stat -f%z "$GFWC/launchd.out")" -eq 0 ] && ok "gc truncates launchd.out past 10MB cap" || bad "launchd.out not truncated"
[ -s "$GFWC/launchd.err" ] && ok "gc leaves under-cap launchd.err alone" || bad "launchd.err wrongly truncated"
# Live-activity interim payloads (final-plan unchanged-path row "gc_root"): (a) survivor,
# (b) reclaim, (c) unindexed, (d) unrelated payload TTL unchanged, (e) live record ages out.
G3="$WORK/gcroot3"; mkdir -p "$G3/.dev/attention/payloads" "$G3/.dev/attention/turns"
CS=t20260101T000000000000Z-0000000a; CE=t20260101T000000000000Z-0000000b
for c in $CS $CE; do
  printf '{"schema":"cc-orchestrator-turn/1","capture_id":"%s","interim":[{"n":1},{"n":2},{"n":3}]}' "$c" \
    > "$G3/.dev/attention/turns/turn.$c.json"
  for n in 001 002 003; do echo i > "$G3/.dev/attention/payloads/turn.$c.m$n.txt"; touch -t $OLD "$G3/.dev/attention/payloads/turn.$c.m$n.txt"; done
done
touch -t $OLD "$G3/.dev/attention/turns/turn.$CE.json"                       # expired owner
echo x > "$G3/.dev/attention/payloads/turn.$CS.m009.txt"; touch -t $OLD "$G3/.dev/attention/payloads/turn.$CS.m009.txt"
echo p > "$G3/.dev/attention/payloads/misc-old.txt"; touch -t $OLD "$G3/.dev/attention/payloads/misc-old.txt"
echo p > "$G3/.dev/attention/payloads/misc-new.txt"
echo '{}' > "$G3/.dev/attention/turns/live.s-old.json"; touch -t $OLD "$G3/.dev/attention/turns/live.s-old.json"
echo '{}' > "$G3/.dev/attention/turns/live.s-new.json"
GRF3="$WORK/gc-roots3"; printf '%s\n' "$G3" > "$GRF3"; GTSV3="$WORK/gc3.tsv"; : > "$GTSV3"
HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$NOREG" FORGE_WATCH_ROOTS_FILE="$GRF3" FORGE_TMUX_LIST="$GTSV3" FORGE_WATCH_CACHE_DIR="$GFWC" "$FORGE" gc >/dev/null
ls "$G3/.dev/attention/payloads/turn.$CS.m00"[123].txt >/dev/null 2>&1 && [ "$(ls "$G3/.dev/attention/payloads/turn.$CS.m00"[123].txt | wc -l | tr -d ' ')" = 3 ] \
  && ok "gc: a surviving turn keeps its indexed interim payloads" || bad "gc deleted a surviving turn's interim payload"
[ -f "$G3/.dev/attention/turns/turn.$CE.json" ] && [ "$(ls "$G3/.dev/attention/payloads/turn.$CE".m00[123].txt 2>/dev/null | wc -l | tr -d ' ')" = 3 ] \
  && ok "gc: an aged turn record and its interim payloads are RETAINED (G2 conversation content)" || bad "gc deleted an aged turn or its interims"
[ -f "$G3/.dev/attention/payloads/turn.$CS.m009.txt" ] && ok "gc: an unindexed interim payload is RETAINED (payloads/ retained by location)" || bad "gc deleted an unindexed interim"
[ -f "$G3/.dev/attention/payloads/misc-old.txt" ] && [ -f "$G3/.dev/attention/payloads/misc-new.txt" ] \
  && ok "gc: payloads/ retained by location (old and fresh kept)" || bad "gc deleted a payload"
[ -f "$G3/.dev/attention/turns/live.s-old.json" ] && [ -f "$G3/.dev/attention/turns/live.s-new.json" ] \
  && ok "gc: open-preview prerequisite retained by turns/ location (old and fresh kept)" || bad "gc deleted a live record"

echo "── forge ask: session-scope event + secret redaction ──"
new_root a1
BRIDGE_LOG="$WORK/bl1"; : > "$BRIDGE_LOG"
BRIDGE_LOG="$BRIDGE_LOG" FORGE_BRIDGE_BIN="$STUB" TMUX_SESSION=forge-x \
  "$FORGE" ask --session-scope "leak sk-abcdef1234567890 token" --root "$R" >/dev/null 2>&1 \
  && ok "ask --session-scope exits 0" || bad "session-scope ask nonzero"
ak=$(ls "$R"/.dev/attention/ask-*.json 2>/dev/null | head -1)
[ -n "$ak" ] && ok "session-scope ask wrote an event" || bad "no ask event"
grep -q 'sk-abcdef' "$ak" && bad "secret leaked in ask snippet" || ok "ask snippet redacted"
python3 -c 'import json,sys;e=json.load(open(sys.argv[1]));assert e["event"]=="ask" and e["variant"]=="ask" and e["mode"]=="session-scope" and e["slug"] is None and e["session"]=="forge-x" and e["ask_id"].startswith("ask-")' "$ak" && ok "session-scope fields (ask-* id, null slug, session)" || bad "session-scope schema wrong"
[ ! -s "$BRIDGE_LOG" ] && ok "session-scope fires NO bridge callback" || bad "session-scope called the bridge"

echo "── forge ask: stage mode (open pending) → event + BLOCKED --quiet callback ──"
new_root a2
mkdir -p "$R/.dev/proposals/p-x"
printf 'entries:\n  - timestamp: "2026-07-03T00:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$R/.dev/proposals/p-x/forge-log.yml"
BRIDGE_LOG="$WORK/bl2"; : > "$BRIDGE_LOG"
BRIDGE_LOG="$BRIDGE_LOG" FORGE_BRIDGE_BIN="$STUB" TMUX_SESSION=forge-x \
  "$FORGE" ask --slug p-x --stage coding --worker codex-a "delete the old table too?" --root "$R" >/dev/null 2>&1
ak=$(ls "$R"/.dev/attention/ask-*.json | head -1)
python3 -c 'import json,sys;e=json.load(open(sys.argv[1]));assert e["mode"]=="stage" and e["slug"]=="p-x" and e["stage"]=="coding" and e["worker"]=="codex-a" and "delete the old table" in e["question_snippet"]' "$ak" && ok "stage-mode ask fields" || bad "stage schema wrong"
{ grep -q -- 'callback .*--slug p-x .*--stage coding .*--status BLOCKED' "$BRIDGE_LOG" && grep -q -- '--quiet' "$BRIDGE_LOG"; } && ok "stage mode raised a quiet BLOCKED callback" || bad "callback args wrong: $(cat "$BRIDGE_LOG")"

echo "── forge ask: NO matching pending → session-scope fallback, warns, no callback ──"
new_root a3
BRIDGE_LOG="$WORK/bl3"; : > "$BRIDGE_LOG"
warn=$(BRIDGE_LOG="$BRIDGE_LOG" FORGE_BRIDGE_BIN="$STUB" TMUX_SESSION=forge-x \
  "$FORGE" ask --slug nope --stage coding --worker codex-a "q?" --root "$R" 2>&1 >/dev/null); rc=$?
[ "$rc" -eq 0 ] && ok "no-pending ask still exits 0 (never fails the worker)" || bad "no-pending ask nonzero"
echo "$warn" | grep -qi 'falling back to session-scope' && ok "warned on fallback" || bad "no fallback warning"
ak=$(ls "$R"/.dev/attention/ask-*.json | head -1)
python3 -c 'import json,sys;assert json.load(open(sys.argv[1]))["mode"]=="session-scope"' "$ak" && ok "fallback event mode=session-scope" || bad "did not downgrade"
[ ! -s "$BRIDGE_LOG" ] && ok "fallback fires no callback" || bad "callback fired without a pending"

echo "── forge ask: bridge callback error still exits 0, event still written ──"
new_root a4
mkdir -p "$R/.dev/proposals/p-x"
printf 'entries:\n  - timestamp: "2026-07-03T00:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$R/.dev/proposals/p-x/forge-log.yml"
BRIDGE_LOG="$WORK/bl4"; : > "$BRIDGE_LOG"
BRIDGE_LOG="$BRIDGE_LOG" BRIDGE_RC=7 FORGE_BRIDGE_BIN="$STUB" TMUX_SESSION=forge-x \
  "$FORGE" ask --slug p-x --stage coding --worker codex-a "q?" --root "$R" >/dev/null 2>&1 \
  && ok "ask exits 0 despite a failing bridge callback" || bad "ask propagated bridge failure"
ls "$R"/.dev/attention/ask-*.json >/dev/null 2>&1 && ok "ask event written on bridge failure" || bad "no event on bridge failure"

echo "── dispatch --answers: archive + consume-once + answers_ask_id ──"
new_root ans1
mkdir -p "$R/.dev/proposals/p-x"
printf 'entries:\n  - timestamp: "2026-07-03T00:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$R/.dev/proposals/p-x/forge-log.yml"
BRIDGE_LOG="$WORK/blA"; : > "$BRIDGE_LOG"
AID=$(BRIDGE_LOG="$BRIDGE_LOG" FORGE_BRIDGE_BIN="$STUB" TMUX_SESSION=forge-x \
  "$FORGE" ask --slug p-x --stage coding --worker codex-a "which table?" --root "$R" 2>/dev/null | awk '/^ASKED/{print $2}')
: > "$BRIDGE_LOG"
out=$(FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BRIDGE_LOG" \
  "$FORGE" dispatch @forge-x "use users" --answers "$AID" --allow-api-billing 2>&1)
{ test ! -f "$R/.dev/attention/$AID.json" && test -f "$R/.dev/attention/archive/$AID.json"; } && ok "ask archived (not deleted)" || bad "ask not archived: $out"
grep -q "callback-consume .*--slug p-x .*--stage coding .*--status BLOCKED" "$BRIDGE_LOG" && ok "consumed the BLOCKED callback once" || bad "no callback-consume: $(cat "$BRIDGE_LOG")"
ev=$(ls "$R"/.dev/attention/dispatch-*.json | head -1)
python3 - "$ev" "$AID" "$R/.dev/attention/archive/$AID.json" <<'PY' \
  && ok "T-ANS-CLOSED-FIELDS dispatch link + recorded close" || bad "T-ANS-CLOSED-FIELDS"
import glob,json,pathlib,sys
event=json.load(open(sys.argv[1])); record=json.load(open(sys.argv[3])); closed=record['closed']
assert event['answers_ask_id']==sys.argv[2]
assert record['answer']=='use users' and record['answered_at'] and record['answer_sha256']
assert closed['via']=='cli_answer' and closed['actor']['who']=='owner'
assert closed['schema']=='cc-ask-close/1' and closed['kind']=='answered' and closed['at'] and closed['reason']
assert closed['owner_message']=={'kind':'dispatch_answer','sender':'seat','dispatch_id':None,
 'payload':None,'payload_sha256':None,
 'pointer_note':'answer-by-id: the dispatch id is minted after the claim; the top-level answer/answer_sha256 is the evidence'}
archive=pathlib.Path(sys.argv[3]).parent
assert [p.name for p in archive.glob(sys.argv[2]+'.json')]==[sys.argv[2]+'.json']
assert set(event)=={'schema','event','dispatch_id','session','root','target_pane','mode','instruction_snippet',
 'instruction_sha256','dispatched_at','sender','state','answers_ask_id','dispatched_at_precise','delivery',
 'dry_run','identity','role','provider'}
PY

echo "── dispatch --answers: double-answer fails loud, no re-consume, no inject ──"
: > "$BRIDGE_LOG"
out2=$(FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BRIDGE_LOG" \
  "$FORGE" dispatch @forge-x "again" --answers "$AID" --allow-api-billing 2>&1); rc2=$?
{ [ "$rc2" -ne 0 ] && echo "$out2" | grep -qi 'already answered'; } && ok "second --answers fails loud" || bad "double-answer not rejected (rc=$rc2)"
[ ! -s "$BRIDGE_LOG" ] && ok "no re-consume on the rejected double-answer" || bad "consume ran on double-answer"

echo "── T-ANS-RACE: asker close wins before --answers ──"
new_root ansrace; mkdir -p "$WORK/ansrace-bin"
cat > "$WORK/ansrace-bin/tmux" <<'SH'
#!/bin/bash
printf '0\tforge-x\t%s\t5\t$7\t1700000000\n' "${FAKE_ROOT:?}"
SH
chmod +x "$WORK/ansrace-bin/tmux"
RACE_ID=ask-20200101T000000Z-answer-race
python3 - "$R" "$RACE_ID" <<'PY'
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]); aid=sys.argv[2]; a=root/'.dev/attention'; a.mkdir(parents=True,exist_ok=True)
(a/(aid+'.json')).write_text(json.dumps({'schema':'cc-attention/1','event':'ask','variant':'ask','ask_id':aid,
 'session':'forge-x','root':str(root.resolve()),'session_id':'$7','session_created':'1700000000',
 'pane_index':'0','role':'orchestrator','emitted_at':'2020-01-01T00:00:00Z','mode':'session-scope'}))
PY
PATH="$WORK/ansrace-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 "$FORGE" asks close "$RACE_ID" --root "$R" --note 'owner already settled' >/dev/null 2>&1
before_race=$(find "$R/.dev/attention" -maxdepth 1 -name 'dispatch-*.json' | wc -l | tr -d ' ')
RACE_LOG="$WORK/ansrace.bridge"; : > "$RACE_LOG"
race_out=$(FORGE_TMUX_LIST="$TSV" FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$RACE_LOG" \
  "$FORGE" dispatch @forge-x 'late answer' --answers "$RACE_ID" --allow-api-billing 2>&1); race_rc=$?
after_race=$(find "$R/.dev/attention" -maxdepth 1 -name 'dispatch-*.json' | wc -l | tr -d ' ')
{ [ "$race_rc" -ne 0 ] && printf '%s' "$race_out" | grep -q 'already answered (archived)' \
  && printf '%s' "$race_out" | grep -q 'asker_close' && [ "$before_race" = "$after_race" ] && [ ! -s "$RACE_LOG" ]; } \
  && ok "T-ANS-RACE" || bad "T-ANS-RACE rc=$race_rc before=$before_race after=$after_race"

echo "── T-ANS-LIB-MISSING: answer still records and delivers ──"
NOLIB="$WORK/answer-no-lib"; mkdir -p "$NOLIB/bin" "$NOLIB/lib"
cp "$FORGE" "$NOLIB/bin/forge"
cp "$ROOT/bin/forge-orchestrator-host" "$ROOT/bin/forge-broker" "$NOLIB/bin/"
cp "$ROOT/lib/forge_orchestrator.py" "$NOLIB/lib/"
chmod +x "$NOLIB/bin/forge" "$NOLIB/bin/forge-orchestrator-host" "$NOLIB/bin/forge-broker"
new_root ansnolib
NOLIB_ID=$(TMUX_SESSION=forge-x FORGE_BRIDGE_BIN=/bin/true "$NOLIB/bin/forge" ask --session-scope 'fallback?' --root "$R" 2>/dev/null | awk '/^ASKED/{print $2}')
NOLIB_LOG="$WORK/ansnolib.bridge"; : > "$NOLIB_LOG"
nolib_out=$(FORGE_TMUX_LIST="$TSV" FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$NOLIB_LOG" \
  "$NOLIB/bin/forge" dispatch @forge-x 'fallback answer' --answers "$NOLIB_ID" --allow-api-billing 2>&1); nolib_rc=$?
python3 - "$R" "$NOLIB_ID" "$nolib_rc" "$nolib_out" "$NOLIB_LOG" <<'PY' \
  && ok "T-ANS-LIB-MISSING" || bad "T-ANS-LIB-MISSING"
import glob,json,pathlib,sys
root=pathlib.Path(sys.argv[1]); aid=sys.argv[2]
assert int(sys.argv[3])==0 and 'recorded without close metadata' in sys.argv[4]
record=json.loads((root/'.dev/attention/archive'/(aid+'.json')).read_text())
assert record['answer']=='fallback answer' and 'closed' not in record
events=[json.load(open(p)) for p in glob.glob(str(root/'.dev/attention/dispatch-*.json'))]
assert any(e.get('answers_ask_id')==aid for e in events)
assert pathlib.Path(sys.argv[5]).read_text()
PY

echo "── T-ANS-CLOSED-FIELDS: browser expectation stamps app_answer ──"
new_root ansapp
APP_ANS_ID=$(TMUX_SESSION=forge-x FORGE_BRIDGE_BIN=/bin/true "$FORGE" ask --session-scope 'app answer?' --root "$R" 2>/dev/null | awk '/^ASKED/{print $2}')
APP_TSV="$WORK/ansapp.tsv"; printf 'forge-x\t%s\t$7\t1700000000\n' "$R" > "$APP_TSV"
APP_ANS_LOG="$WORK/ansapp.bridge"; : > "$APP_ANS_LOG"
FORGE_TMUX_LIST="$APP_TSV" FORGE_DISPATCH_DRY_RUN=1 FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$APP_ANS_LOG" \
  "$FORGE" dispatch @forge-x --sender seat --pointer --expected-root "$R" --expected-session-id '$7' \
  --expected-incarnation 1700000000 --answers "$APP_ANS_ID" --allow-api-billing -- 'from app' >/dev/null 2>&1
python3 - "$R" "$APP_ANS_ID" <<'PY' && ok "T-ANS-CLOSED-FIELDS app_answer" || bad "T-ANS-CLOSED-FIELDS app_answer"
import json,pathlib,sys
archive=pathlib.Path(sys.argv[1])/'.dev/attention/archive'; rows=list(archive.glob(sys.argv[2]+'.json'))
assert len(rows)==1
record=json.loads(rows[0].read_text()); closed=record['closed']
assert closed['schema']=='cc-ask-close/1' and closed['via']=='app_answer'
assert closed['actor']['session']=='forge-x' and closed['owner_message']['sender']=='seat'
assert record['answer']=='from app' and record['answered_at'] and record['answer_sha256']
PY

echo "── dispatch --answers: session-mismatch refused, ask untouched ──"
new_root ans2
T2="$WORK/ans2.tsv"; printf 'forge-y\t%s\n' "$R" > "$T2"     # forge-y → this root
AID=$(FORGE_BRIDGE_BIN=/bin/true TMUX_SESSION=forge-x \
  "$FORGE" ask --session-scope "whose session?" --root "$R" 2>/dev/null | awk '/^ASKED/{print $2}')  # ask.session=forge-x
FORGE_TMUX_LIST="$T2" FORGE_DISPATCH_DRY_RUN=1 FORGE_BRIDGE_BIN=/bin/true \
  "$FORGE" dispatch @forge-y "x" --answers "$AID" --allow-api-billing >/dev/null 2>&1 \
  && bad "answered the wrong session" || ok "session-mismatch answer refused"
test -f "$R/.dev/attention/$AID.json" && ok "refused answer left the ask live (not archived)" || bad "ask archived on refusal"

echo "── dispatch --answers: unknown / traversal ask-id fails loud ──"
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 FORGE_BRIDGE_BIN=/bin/true \
  "$FORGE" dispatch @forge-x "x" --answers ask-does-not-exist --allow-api-billing >/dev/null 2>&1 \
  && bad "unknown ask-id accepted" || ok "unknown ask-id fails loud"
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 FORGE_BRIDGE_BIN=/bin/true \
  "$FORGE" dispatch @forge-x "x" --answers 'ask-../../etc/passwd' --allow-api-billing >/dev/null 2>&1 \
  && bad "path-traversal ask-id accepted" || ok "path-traversal ask-id rejected"

echo "── return-path: R1 stop persists payload keyed by dispatch_id ──"
new_root r1
python3 - "$R" <<'PY'
import json,os,sys
adir=os.path.join(sys.argv[1],".dev","attention"); os.makedirs(adir,exist_ok=True)
json.dump({"schema":"cc-attention/1","event":"userpromptsubmit","session":"forge-x",
           "dispatch_id":"cc-1","dispatch_ids":["cc-1"]},
          open(os.path.join(adir,"prompt.forge-x.json"),"w"))
PY
python3 -c 'import json;print(json.dumps({"last_assistant_message":"preamble sentence. "*40+"which table, users or orders?"}))' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
P="$R/.dev/attention/payloads/response.cc-1.txt"
python3 - "$R" "$P" <<'PY' && ok "R1 payload + stop fields correct" || bad "R1 keying/fields wrong"
import json,os,stat,sys
root,p=sys.argv[1],sys.argv[2]
e=json.load(open(os.path.join(root,".dev","attention","stop.forge-x.json")))
assert e["response_paths"]==[".dev/attention/payloads/response.cc-1.txt"], e.get("response_paths")
assert e["response_dispatch_ids"]==["cc-1"], e.get("response_dispatch_ids")
assert e["looks_like_question"] is True and e["truncated"] is False
b=open(p).read(); assert len(b)>400 and b.rstrip().endswith("?"), (len(b),b[-20:])
assert stat.S_IMODE(os.stat(p).st_mode)==0o600, oct(os.stat(p).st_mode)
PY
test -f "$P" && ok "R1 payload file exists at the did-keyed path" || bad "R1 no payload file"

echo "── return-path: R2 question_snippet is tail-anchored ──"
new_root r2
python3 -c 'import json;print(json.dumps({"last_assistant_message":"This is a long declarative preamble that states many facts. "*10+"So, do you want option A or option B?"}))' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
python3 - "$R" <<'PY' && ok "R2 question_snippet tail has the ?, head snippet does not" || bad "R2 tail/head wrong"
import json,os,sys
e=json.load(open(os.path.join(sys.argv[1],".dev","attention","stop.forge-x.json")))
qs=e["question_snippet"]; head=e["snippet"]
assert qs.rstrip().endswith("?") and "option A or option B" in qs, qs
assert "?" not in head, head          # head is the preamble, no question
PY

echo "── return-path: R3 payload + snippets redacted ──"
new_root r3
python3 -c 'import json;print(json.dumps({"last_assistant_message":"here is a key sk-abcdef1234567890 and a question?"}))' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
if grep -rq 'sk-abcdef' "$R/.dev/attention/"; then bad "R3 secret leaked in payload/snippet"; else ok "R3 secret redacted everywhere"; fi

echo "── return-path: R4 FORGE_CC_RESPONSE_MAX byte-cut ──"
new_root r4
python3 -c 'import json;print(json.dumps({"last_assistant_message":"x"*200}))' \
  | FORGE_CC_RESPONSE_MAX=64 FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
python3 - "$R" <<'PY' && ok "R4 truncated=true, full_bytes=200, payload<=64" || bad "R4 cap wrong"
import json,os,sys
adir=os.path.join(sys.argv[1],".dev","attention")
e=json.load(open(os.path.join(adir,"stop.forge-x.json")))
assert e["truncated"] is True and e["full_bytes"]==200, (e.get("truncated"),e.get("full_bytes"))
b=open(os.path.join(adir,"payloads","response.forge-x.txt"),"rb").read()
assert len(b)<=64, len(b)
PY

echo "── return-path: R5 coalesced dispatch_ids → payload per did ──"
new_root r5
python3 - "$R" <<'PY'
import json,os,sys
adir=os.path.join(sys.argv[1],".dev","attention"); os.makedirs(adir,exist_ok=True)
for d in ("cc-a","cc-b"):
    json.dump({"schema":"cc-dispatch/1","event":"dispatch","dispatch_id":d,"session":"forge-x","sender":"seat"},
              open(os.path.join(adir,f"dispatch-{d}.json"),"w"))
PY
printf '{"prompt":"do both [dispatch_id:cc-a] and [dispatch_id:cc-b]"}' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" userpromptsubmit
python3 -c 'import json;print(json.dumps({"last_assistant_message":"done both, ok?"}))' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
python3 - "$R" <<'PY' && ok "R5 both dids captured + both payloads written" || bad "R5 coalescing wrong"
import json,os,sys
adir=os.path.join(sys.argv[1],".dev","attention")
pj=json.load(open(os.path.join(adir,"prompt.forge-x.json")))
assert pj["dispatch_ids"]==["cc-a","cc-b"], pj.get("dispatch_ids")
e=json.load(open(os.path.join(adir,"stop.forge-x.json")))
assert set(e["response_paths"])=={".dev/attention/payloads/response.cc-a.txt",".dev/attention/payloads/response.cc-b.txt"}, e["response_paths"]
assert os.path.exists(os.path.join(adir,"payloads","response.cc-a.txt"))
assert os.path.exists(os.path.join(adir,"payloads","response.cc-b.txt"))
PY

echo "── return-path: R6 no dids → response.<session>.txt fallback ──"
new_root r6
python3 -c 'import json;print(json.dumps({"last_assistant_message":"just chatting, no dispatch"}))' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
python3 - "$R" <<'PY' && ok "R6 fallback payload + stop event still written" || bad "R6 fallback wrong"
import json,os,sys
adir=os.path.join(sys.argv[1],".dev","attention")
e=json.load(open(os.path.join(adir,"stop.forge-x.json")))
assert e["response_paths"]==[".dev/attention/payloads/response.forge-x.txt"], e["response_paths"]
assert e["response_dispatch_ids"]==[], e["response_dispatch_ids"]
assert os.path.exists(os.path.join(adir,"payloads","response.forge-x.txt"))
PY

echo "── return-path: R7 snippet head-anchored, looks_like_question intact ──"
new_root r7
python3 -c 'import json;print(json.dumps({"last_assistant_message":"HEADWORD marker at the very start then lots of filler. "*8+"and finally?"}))' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
python3 - "$R" <<'PY' && ok "R7 snippet starts at head + still a question" || bad "R7 head anchor wrong"
import json,os,sys
e=json.load(open(os.path.join(sys.argv[1],".dev","attention","stop.forge-x.json")))
assert e["snippet"].startswith("HEADWORD marker at the very start"), e["snippet"][:40]
assert e["looks_like_question"] is True
PY

echo "── return-path: R8 unwritable payloads → fail-open, lifecycle intact ──"
new_root r8
mkdir -p "$R/.dev/attention/payloads"; chmod 500 "$R/.dev/attention/payloads"
python3 -c 'import json;print(json.dumps({"last_assistant_message":"answer that cannot be written?"}))' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop; rc=$?
chmod 700 "$R/.dev/attention/payloads"    # restore for cleanup
python3 - "$R" "$rc" <<'PY' && ok "R8 exit 0 + stop event written, no response_paths" || bad "R8 fail-open broken"
import json,os,sys
assert sys.argv[2]=="0", f"hook exit {sys.argv[2]}"
e=json.load(open(os.path.join(sys.argv[1],".dev","attention","stop.forge-x.json")))
assert e["looks_like_question"] is True            # lifecycle fields present
assert "response_paths" not in e, e.get("response_paths")   # payload block bailed out
PY

echo "── return-path: R9 forge reply reads persisted payloads ──"
new_root r9
a="$R/.dev/attention"; mkdir -p "$a/payloads"
printf 'the full worker answer, ending in a question?' > "$a/payloads/response.cc-1.txt"
python3 - "$a" <<'PY'
import json,os,sys
json.dump({"schema":"cc-attention/1","event":"stop","session":"forge-x","emitted_at":"2026-07-04T00:00:00Z",
           "snippet":"HEAD preview","looks_like_question":True,"response_paths":[".dev/attention/payloads/response.cc-1.txt"],
           "response_dispatch_ids":["cc-1"],"truncated":False,"full_bytes":45},
          open(os.path.join(sys.argv[1],"stop.forge-x.json"),"w"))
PY
FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x       | grep -q 'ending in a question?' && ok "R9 bare @session prints latest payload" || bad "R9 bare reply wrong"
FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x cc-1   | grep -q 'ending in a question?' && ok "R9 @session <did> reads did-keyed file" || bad "R9 did reply wrong"
FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x        | grep -q 'ends in a question' && ok "R9 header flags the question" || bad "R9 header missing question flag"
FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x --snippet | grep -q 'HEAD preview' && ok "R9 --snippet prints the head" || bad "R9 snippet wrong"
FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x --json | python3 -c 'import json,sys;j=json.load(sys.stdin);assert j["response_dispatch_ids"]==["cc-1"]' && ok "R9 --json emits the stop event" || bad "R9 json wrong"
FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x cc-nope >/dev/null 2>&1; [ $? -eq 3 ] && ok "R9 unknown did → exit 3" || bad "R9 unknown did not exit 3"
python3 - "$a" <<'PY'
import json,os,sys
e=json.load(open(os.path.join(sys.argv[1],"stop.forge-x.json"))); e["truncated"]=True; e["full_bytes"]=9999
json.dump(e,open(os.path.join(sys.argv[1],"stop.forge-x.json"),"w"))
PY
FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x | grep -q 'truncated; .* of 9999 bytes' && ok "R9 truncated event → note appended" || bad "R9 truncated note missing"

echo "── return-path: R10 dispatch --wait timeout ──"
new_root r10
BL="$WORK/bl-r10"; : > "$BL"
out=$(FORGE_TMUX_LIST="$TSV" FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BL" TMUX_SESSION=forge-x \
      FORGE_DISPATCH_WAIT_TIMEOUT=1 FORGE_DISPATCH_WAIT_POLL_S=1 \
      "$FORGE" dispatch @forge-x "an open question?" --allow-api-billing --sender seat --wait 2>&1); rc=$?
[ "$rc" -eq 124 ] && ok "R10 --wait timeout → exit 124" || bad "R10 exit=$rc"
echo "$out" | grep -q 'forge reply @forge-x' && ok "R10 timeout prints the reply hint" || bad "R10 no reply hint"
echo "$out" | grep -qi 'absorbed' && ok "R10 timeout hint names absorption" || bad "R10 no absorption note"
[ -s "$BL" ] && ok "R10 dispatch was injected before waiting (bridge logged)" || bad "R10 not injected"
ls "$R"/.dev/attention/dispatch-*.json >/dev/null 2>&1 && ok "R10 dispatch event written (not lost on timeout)" || bad "R10 event lost"
# --timeout as a CLI arg (not the env default) also reaches the poll deadline → exit 124.
out2=$(FORGE_TMUX_LIST="$TSV" FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BL" TMUX_SESSION=forge-x \
       FORGE_DISPATCH_WAIT_POLL_S=1 \
       "$FORGE" dispatch @forge-x "q?" --allow-api-billing --sender seat --wait --timeout 1 2>&1); rc2=$?
[ "$rc2" -eq 124 ] && ok "R10 --timeout CLI arg honored (exit 124)" || bad "R10 --timeout arg not honored (rc=$rc2)"

echo "── return-path: R11 dispatch --wait success ──"
new_root r11
BL="$WORK/bl-r11"; : > "$BL"
( for i in $(seq 1 60); do
    ev=$(ls "$R"/.dev/attention/dispatch-*.json 2>/dev/null | head -1)
    if [ -n "$ev" ]; then
      did=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["dispatch_id"])' "$ev")
      mkdir -p "$R/.dev/attention/payloads"
      printf 'the deterministic worker reply' > "$R/.dev/attention/payloads/response.$did.txt"
      exit 0
    fi
    sleep 0.1
  done ) &
out=$(FORGE_TMUX_LIST="$TSV" FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BL" TMUX_SESSION=forge-x \
      FORGE_DISPATCH_WAIT_TIMEOUT=10 FORGE_DISPATCH_WAIT_POLL_S=1 \
      "$FORGE" dispatch @forge-x "status?" --allow-api-billing --sender seat --wait 2>&1); rc=$?
wait
[ "$rc" -eq 0 ] && ok "R11 --wait success → exit 0" || bad "R11 exit=$rc"
echo "$out" | grep -q 'the deterministic worker reply' && ok "R11 --wait prints the response" || bad "R11 response not printed"

echo "── return-path: R12 fake dispatch-id filtered ──"
new_root r12
python3 - "$R" <<'PY'
import json,os,sys
adir=os.path.join(sys.argv[1],".dev","attention"); os.makedirs(adir,exist_ok=True)
json.dump({"schema":"cc-dispatch/1","dispatch_id":"cc-real","session":"forge-x","sender":"seat"},
          open(os.path.join(adir,"dispatch-cc-real.json"),"w"))
PY
printf '{"prompt":"do X [dispatch_id:cc-fake] then really [dispatch_id:cc-real]"}' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" userpromptsubmit
python3 -c 'import json;print(json.dumps({"last_assistant_message":"done, right?"}))' \
  | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
python3 - "$R" <<'PY' && ok "R12 only cc-real kept; no cc-fake payload" || bad "R12 filter wrong"
import json,os,sys
adir=os.path.join(sys.argv[1],".dev","attention")
pj=json.load(open(os.path.join(adir,"prompt.forge-x.json")))
assert pj["dispatch_ids"]==["cc-real"] and pj["dispatch_id"]=="cc-real", pj
assert os.path.exists(os.path.join(adir,"payloads","response.cc-real.txt"))
assert not os.path.exists(os.path.join(adir,"payloads","response.cc-fake.txt"))
PY

echo "── return-path: R13 reply id-guard exit 2 ──"
new_root r13
mkdir -p "$R/.dev/attention/payloads"
python3 -c 'import json,os,sys;json.dump({"event":"stop","session":"forge-x","response_paths":[]},open(os.path.join(sys.argv[1],".dev","attention","stop.forge-x.json"),"w"))' "$R"
FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x '../../etc/passwd' >/dev/null 2>&1; [ $? -eq 2 ] && ok "R13 traversal id → exit 2" || bad "R13 traversal not rejected"
out=$(FORGE_TMUX_LIST="$TSV" "$FORGE" reply @forge-x 'a/b' 2>&1); rc=$?
{ [ "$rc" -eq 2 ] && echo "$out" | grep -qi 'not a valid dispatch-id'; } && ok "R13 slash id → exit 2 + message" || bad "R13 slash not rejected"

echo "── return-path: R14 RESPONSE_MAX robustness ──"
new_root r14
for v in abc 0 -5; do
  python3 -c 'import json;print(json.dumps({"last_assistant_message":"robustness check?"}))' \
    | FORGE_CC_RESPONSE_MAX="$v" FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop; rc=$?
  { [ "$rc" -eq 0 ] && [ -f "$R/.dev/attention/stop.forge-x.json" ]; } \
    && ok "R14 RESPONSE_MAX=$v → exit 0 + lifecycle written" || bad "R14 crashed on '$v' (rc=$rc)"
  rm -f "$R/.dev/attention/stop.forge-x.json"
done

echo "── return-path: R15 --wait composes with --answers ──"
new_root r15
mkdir -p "$R/.dev/proposals/p-x"
printf 'entries:\n  - timestamp: "2026-07-03T00:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$R/.dev/proposals/p-x/forge-log.yml"
BL="$WORK/bl-r15"; : > "$BL"
AID=$(FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BL" TMUX_SESSION=forge-x \
  "$FORGE" ask --slug p-x --stage coding --worker codex-a "which env?" --root "$R" 2>/dev/null | awk '/^ASKED/{print $2}')
: > "$BL"
FORGE_TMUX_LIST="$TSV" FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BL" TMUX_SESSION=forge-x \
  FORGE_DISPATCH_WAIT_TIMEOUT=1 FORGE_DISPATCH_WAIT_POLL_S=1 \
  "$FORGE" dispatch @forge-x "prod" --answers "$AID" --allow-api-billing --sender seat --wait >/dev/null 2>&1; rc=$?
[ "$rc" -eq 124 ] && ok "R15 --wait --answers → answer injects, then wait times out (124)" || bad "R15 compose exit=$rc"
test -f "$R/.dev/attention/archive/$AID.json" && ok "R15 --answers consumed the ask (archived) despite --wait" || bad "R15 ask not archived under --wait"

echo "── recover registry lockstep 1: writer schema literals ⊆ registry (R2) ──"
# A new "schema": "cc-…" literal in either writer file MUST gain a registry
# entry (the wperm.*-miss failure mode). Recovery's own output schemas are the
# only exemptions. Event-level drift is caught by lockstep 2 below.
"$FORGE" recover --print-registry > "$WORK/reg.json" 2>/dev/null
python3 - "$WORK/reg.json" "$ROOT/bin/forge" "$ROOT/bin/forge-cc-hook" <<'PY' && ok "every writer schema literal is registered" || bad "registry drift (new schema literal?)"
import json, re, sys
reg = json.load(open(sys.argv[1]))
registered = {e["schema"] for e in reg["records"]}
SELF = {"cc-recover-manifest/1", "cc-recover-report/1", "cc-recover-registry/1"}
lit = re.compile(r"""["']schema["']\s*:\s*["'](cc-[a-z-]+/\d+)["']""")
found = set()
for fp in sys.argv[2:]:
    found |= set(lit.findall(open(fp).read()))
missing = found - registered - SELF
assert not missing, "unregistered writer schemas: %s" % missing
PY

echo "── recover registry lockstep 2: driven writers classify (event-level, R-5) ──"
# Run the REAL writer entry points (forge dispatch/ask + every forge-cc-hook
# branch) into a fresh root, then require recover to classify every produced
# record — an unregistered *event* under a known schema fails here even though
# the schema-literal grep above cannot see it. (spawn-state is not CLI-drivable
# without tmux; its fixture lives in tests/forge-recover T2.)
new_root lk
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 "$FORGE" dispatch @forge-x "lockstep probe" --allow-api-billing >/dev/null 2>&1
BL="$WORK/bl-lk"; : > "$BL"
FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BL" TMUX_SESSION=forge-x "$FORGE" ask --session-scope "lockstep?" --root "$R" >/dev/null 2>&1
printf '{"prompt":"hi"}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" userpromptsubmit >/dev/null 2>&1
printf '{}'              | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop >/dev/null 2>&1
printf '{"message":"m"}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" notification >/dev/null 2>&1
printf '{"tool_name":"Bash","tool_input":{"command":"x"}}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest >/dev/null 2>&1
printf '{"prompt":"hi"}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" userpromptsubmit >/dev/null 2>&1
printf '{}'              | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" stop >/dev/null 2>&1
printf '{"tool_name":"Bash","tool_input":{"command":"x"}}' | FORGE_CC_PANE_META="$(meta 1 "$R")" "$HOOK" permissionrequest >/dev/null 2>&1
nrec=$(ls "$R/.dev/attention/"*.json 2>/dev/null | wc -l | tr -d ' ')
out=$(FORGE_RECOVER_TMUX_STATUS=no-server FORGE_WATCH_TRIGGER=0 "$FORGE" recover --root "$R" --dry-run --json 2>/dev/null)
python3 - <<PY && ok "all $nrec driven-writer records classify (0 unknown)" || bad "driven-writer records unclassifiable"
import json
r = json.loads('''$out''')["roots"][0]
assert r["unknown"] == [], r["unknown"]
assert r["candidates"] >= 7, (r["candidates"], r["candidate_files"])
PY

echo "── gc depth pin (Risk R-2): recover archives outside gc reach ──"
new_root gcpin
mkdir -p "$R/.dev/attention/archive/recover-pin-01"
printf '{}' > "$R/.dev/attention/archive/recover-pin-01/x.json"
printf '{}' > "$R/.dev/attention/archive/flat.json"
touch -t 202601010000 "$R/.dev/attention/archive/recover-pin-01/x.json" "$R/.dev/attention/archive/flat.json"
"$FORGE" gc --root "$R" >/dev/null 2>&1
[ -f "$R/.dev/attention/archive/recover-pin-01/x.json" ] && ok "gc never reaches archive/<id>/ (depth-2)" || bad "gc swept a recover archive — R6 broken"
[ ! -f "$R/.dev/attention/archive/flat.json" ] && ok "gc depth-1 reach unchanged" || bad "gc depth-1 sweep regressed"

echo "── T-SEAT-DISPATCH-ROOTBIND: seat send carries cross-session flags + root binding ──"
new_root sb1
BRIDGE_LOG="$WORK/blsb"; : > "$BRIDGE_LOG"
FORGE_TMUX_LIST="$TSV" FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$BRIDGE_LOG" \
  "$FORGE" dispatch @forge-x "rootbind probe" --allow-api-billing >/dev/null 2>&1
grep -q -- 'send --target-session forge-x --cross-session -- claude' "$BRIDGE_LOG" \
  && ok "seat dispatch passes --target-session/--cross-session to send" \
  || bad "seat dispatch argv wrong: $(cat "$BRIDGE_LOG")"
grep -q 'TMUX_SESSION' "$BRIDGE_LOG" && bad "seat dispatch still leans on TMUX_SESSION" || ok "no TMUX_SESSION in the seat send path"
grep -q "PWD=$(cd "$R" && pwd -P)" "$BRIDGE_LOG" && ok "seat send is cd-bound to the target root (MAJOR-1)" || bad "seat send not root-bound: $(grep PWD= "$BRIDGE_LOG")"

echo "── T-SEAT-RELAY-FLAGS: ask relay callback carries the declared target ──"
new_root rf1
mkdir -p "$R/.dev/proposals/p-rf"
printf 'entries:\n  - timestamp: "2026-07-11T00:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$R/.dev/proposals/p-rf/forge-log.yml"
BRIDGE_LOG="$WORK/blrf"; : > "$BRIDGE_LOG"
BRIDGE_LOG="$BRIDGE_LOG" FORGE_BRIDGE_BIN="$STUB" TMUX_SESSION=forge-x \
  "$FORGE" ask --slug p-rf --stage coding --worker codex-a "flags?" --root "$R" >/dev/null 2>&1
{ grep -q -- 'callback --target-session forge-x --cross-session' "$BRIDGE_LOG" \
  && grep -q -- '--status BLOCKED' "$BRIDGE_LOG" && grep -q -- '--quiet' "$BRIDGE_LOG"; } \
  && ok "relay callback declares --target-session/--cross-session (BLOCKED --quiet)" \
  || bad "relay callback argv wrong: $(cat "$BRIDGE_LOG")"
grep -v '^PWD=' "$BRIDGE_LOG" | grep -q 'TMUX_SESSION' && bad "relay still passes TMUX_SESSION" || ok "no TMUX_SESSION in the relay argv"

if command -v tmux >/dev/null 2>&1; then
  echo "── T-SEAT-RELAY-REPORTONLY: real-bridge out-of-tmux relay proceeds (report-only) ──"
  new_root rr1
  RELSESS="fccrel-$$"
  mkdir -p "$R/.claude" "$R/.dev/proposals/p-rr" "$R/.dev/forge-tmp/callbacks"
  printf 'name: rr1\n' > "$R/.claude/forge-project.yml"
  tmux new-session -d -s "$RELSESS" -x 200 -y 50 -c "$R" "${FORGE_PARENT_ENV[@]}"
  tmux set-environment -t "$RELSESS" FORGE_LAYOUT 2
  RELINC="$(tmux display-message -p -t "$RELSESS" '#{session_created}')"
  printf 'entries:\n  - timestamp: "2026-07-11T00:00:01Z"\n    stage: coding\n    to: codex-a\n    session: %s\n    incarnation: %s\n    response: null\n' "$RELSESS" "$RELINC" > "$R/.dev/proposals/p-rr/forge-log.yml"
  _i=0; while [ "$_i" -lt 4 ]; do tmux split-window -d -t "$RELSESS:0" -c "$R"; tmux select-layout -t "$RELSESS:0" tiled >/dev/null 2>&1; _i=$((_i+1)); done
  _i=0
  for _worker in claude claude-opus claude-sonnet codex-a codex-b; do
    tmux set-option -p -t "$RELSESS:0.$_i" @forge-worker "$_worker"
    _i=$((_i+1))
  done
  env -u TMUX -u TMUX_PANE FORGE_WATCH_TRIGGER=0 FORGE_BRIDGE_BIN="$ROOT/bin/forge-bridge" TMUX_SESSION="$RELSESS" \
    "$FORGE" ask --slug p-rr --stage coding --worker codex-a "report-only relay?" --root "$R" >/dev/null 2>&1
  RR_CB="$R/.dev/forge-tmp/callbacks/p-rr-coding.${RELSESS}.${RELINC}.callback"
  RR_OLD_CB="$R/.dev/forge-tmp/callbacks/p-rr-coding.${RELSESS}.callback"
  { [ -f "$RR_CB" ] \
    && [ ! -e "$RR_OLD_CB" ] \
    && grep -Fqx 'status: BLOCKED' "$RR_CB" \
    && grep -Fqx "session: ${RELSESS}" "$RR_CB" \
    && grep -Fqx "incarnation: ${RELINC}" "$RR_CB" \
    && grep -Fqx 'origin: ask' "$RR_CB" \
    && grep -Eq '^callback_id: .+$' "$RR_CB" \
    && grep -Fqx 'selected_pending_timestamp: "2026-07-11T00:00:01Z"' "$RR_CB" \
    && grep -Fqx '    response: null' "$R/.dev/proposals/p-rr/forge-log.yml"; } \
    && ok "out-of-tmux declared relay publishes incarnation-qualified ask callback (BLOCKED keeps pending open; legacy path absent)" \
    || bad "real-bridge relay refused or callback contract mismatch"
  tmux kill-session -t "$RELSESS" 2>/dev/null
else
  echo "  (skip T-SEAT-RELAY-REPORTONLY: no tmux)"
fi

echo "── T-LOCKSTEP: canonical identity rule and native loader ──"
grep -q '~/.claude/skills/forge-orchestrator/SKILL.md' "$ROOT/agents/forge-orchestrator.md" \
  && ok "agent stub loads the canonical protocol" || bad "agent stub missing canonical loader"
for f in "$ROOT/skills/forge-orchestrator/SKILL.md" "$ROOT/commands/forge.md"; do
  [ -f "$f" ] || continue
  grep -q 'export TMUX_SESSION' "$f" && bad "export TMUX_SESSION in $f" || ok "no export TMUX_SESSION: $(basename "$f")"
  grep -q 'forge-bridge identity' "$f" && ok "references forge-bridge identity: $(basename "$f")" || bad "missing forge-bridge identity: $f"
done

echo "── SwiftBar render: parked title/dropdown + enriched blocked (S1–S6) ──"
sb_render() {  # sb_render <board-json>  -> plugin stdout
    local d; d="$(mktemp -d)"; printf '#!/bin/sh\ncat <<'\''JSON'\''\n%s\nJSON\n' "$1" > "$d/forge"
    chmod +x "$d/forge"
    FORGE_BIN="$d/forge" bash "$ROOT/swiftbar/forge-board.5s.sh"
    rm -rf "$d"
}
# S1: parked-only board → title ⏸1, no ✓, no red !
J='{"schema":"cc-board/1","hot":[],"active":[],"parked":[{"slug":"p","stage":"coding","reason":"r","parked_at":"2026-07-01T00:00:00Z","uncommitted":false,"root":"/x","session":"forge-1"}],"episodes":[],"tasks":[]}'
T=$(sb_render "$J" | head -1)
echo "$T" | grep -q '⏸1' && ! echo "$T" | grep -q '✓' && ! echo "$T" | grep -q '!' \
  && ok "S1 parked-only title ⏸1, no ✓/!" || bad "S1 title wrong: $T"
# S2/S3: h_iso_age via a fixture with known parked_at ages (seconds/min/hour/day; malformed; future)
#   → assert the dropdown line's age token (Ns/Nm/Nh/Nd/?/0s)
# S4: parked dropdown line color=gray with slug/stage/reason
sb_render "$J" | grep -q '⏸ p/coding · parked .* · "r" | color=gray' && ok "S4 parked dropdown gray" || bad "S4 dropdown wrong"
# S5: enriched blocked hot row carries slug/stage/age/reason
JB='{"schema":"cc-board/1","hot":[{"condition":"ITEM-BLOCKED","slug":"p","stage":"coding","blocked_at":"2026-07-01T00:00:00Z","reason":"boom","acked":false,"session":"forge-1"}],"active":[],"parked":[],"episodes":[],"tasks":[]}'
sb_render "$JB" | grep -q '! ITEM-BLOCKED · p/coding .* · "boom" | color=red' && ok "S5 enriched blocked row" || bad "S5 blocked row wrong"
# S6: unseen>0 AND parked>0 → title has both 1! and ⏸1, no ✓
J6='{"schema":"cc-board/1","hot":[{"condition":"ITEM-BLOCKED","slug":"p","stage":"coding","acked":false}],"active":[],"parked":[{"slug":"q","stage":"qa","reason":"r","parked_at":"2026-07-01T00:00:00Z","root":"/x","session":"forge-1"}],"episodes":[],"tasks":[]}'
T6=$(sb_render "$J6" | head -1)
echo "$T6" | grep -q '1!' && echo "$T6" | grep -q '⏸1' && ! echo "$T6" | grep -q '✓' \
  && ok "S6 both 1! and ⏸1, no ✓" || bad "S6 title wrong: $T6"

echo "── T-ACM-SWIFTBAR: ◐N segment + dropdown + degradation ──"
JC='{"schema":"cc-board/1","hot":[],"active":[],"parked":[],"episodes":[],"tasks":[],"context":[{"session":"forge-1","worker":"codex-a","role":"worker","headroom":9,"confidence":"high","age_s":30}]}'
TC=$(sb_render "$JC" | head -1)
echo "$TC" | grep -q '◐1' && ! echo "$TC" | grep -q '✓' \
  && ok "T-ACM-SWIFTBAR ◐1 renders and suppresses ✓" || bad "T-ACM-SWIFTBAR title wrong: $TC"
sb_render "$JC" | grep -q '◐ forge-1/codex-a · 9% headroom' \
  && ok "T-ACM-SWIFTBAR dropdown row" || bad "T-ACM-SWIFTBAR dropdown missing"
JE='{"schema":"cc-board/1","hot":[],"active":[],"parked":[],"episodes":[],"tasks":[],"context":[]}'
sb_render "$JE" | head -1 | grep -q '✓' \
  && ok "T-ACM-SWIFTBAR an empty context array still renders ✓" || bad "T-ACM-SWIFTBAR ✓ lost"
# R14: board JSON from an OLDER forge-watch has no `context` key at all.
JO='{"schema":"cc-board/1","hot":[],"active":[],"parked":[],"episodes":[],"tasks":[]}'
sb_render "$JO" | head -1 | grep -q '✓' \
  && ok "T-ACM-SWIFTBAR an absent context key degrades exactly as parked did" || bad "T-ACM-SWIFTBAR degrade wrong"

echo "── forge parked: exit codes + filters + --resolve proxy (P-1) ──"
watch_stub() { local d; d="$(mktemp -d)"; printf '#!/bin/sh\n[ "$1" = status ] && cat <<'\''JSON'\''\n%s\nJSON\n' "$2" > "$d/forge-watch"; chmod +x "$d/forge-watch"; echo "$d"; }
J='{"parked":[{"slug":"p","stage":"coding","worker":"codex-a","session":"forge-1","uncommitted":true,"reason":"r","root":"'"$PWD"'"}]}'
D=$(watch_stub _ "$J")
out=$( FORGE_WATCH_BIN="$D/forge-watch" TMUX_SESSION=forge-1 "$ROOT/bin/forge" parked --root "$PWD" --session forge-1 2>&1 ); rc=$?
[ "$rc" -eq 10 ] && echo "$out" | grep -q 'worker=codex-a' && echo "$out" | grep -q 'session=forge-1' \
  && ok "P-1 exit 10 + worker/session fields" || bad "P-1 wrong: rc=$rc $out"
out=$( FORGE_WATCH_BIN="$D/forge-watch" "$ROOT/bin/forge" parked --root "$PWD" --session other 2>&1 ); rc=$?
[ "$rc" -eq 0 ] && ok "P-1 session filter → exit 0 (empty)" || bad "P-1 filter wrong: rc=$rc"
rm -rf "$D"
# P-1 resolve proxy: stub FORGE_BRIDGE_BIN, assert it is called with the note as one argv
D=$(mktemp -d); printf '#!/bin/sh\necho "$@" > "%s/called"\n' "$D" > "$D/forge-bridge"; chmod +x "$D/forge-bridge"
FORGE_BRIDGE_BIN="$D/forge-bridge" "$ROOT/bin/forge" parked --resolve p coding --note "a b c" >/dev/null 2>&1
grep -q 'park --resolve --slug p --stage coding --note a b c' "$D/called" && ok "P-1 --resolve proxies bridge (note one argv)" || bad "P-1 resolve proxy wrong: $(cat "$D/called")"
rm -rf "$D"

# ── P-BUSY: the board contract's BUSY response (D5 / shared-consumer migration) ──
# `status --board` now answers state.lock contention with NON-EMPTY cc-board/1 JSON and exit 75.
# `forge parked` is a production consumer of that same interface: before this it would have
# parsed the busy payload, found no `parked` rows, and printed "no parked items in scope" — a
# false negative from a perfectly healthy system, which is the defect class #51 is about.
watch_stub_busy() {
  local d; d="$(mktemp -d)"
  cat > "$d/forge-watch" <<'SHBUSY'
#!/bin/sh
[ "$1" = status ] && cat <<'JSONBUSY'
{"schema":"cc-board/1","generated_at":"2026-01-01T00:00:00Z","busy":true,"unavailable_reason":"state_lock_busy","message":"state.lock held by another run for ~2s","hot":[],"active":[],"parked":[],"maintenance":{"collapsed":true,"count":0,"rows":[]},"tasks":[],"episodes":[],"context":[]}
JSONBUSY
exit 75
SHBUSY
  chmod +x "$d/forge-watch"; echo "$d"
}
D=$(watch_stub_busy)
out=$( FORGE_WATCH_BIN="$D/forge-watch" TMUX_SESSION=forge-1 "$ROOT/bin/forge" parked --root "$PWD" --session forge-1 2>&1 ); rc=$?
{ [ "$rc" -eq 75 ] && echo "$out" | grep -q 'watcher busy' \
  && ! echo "$out" | grep -q 'board unavailable' && ! echo "$out" | grep -q 'no parked items'; } \
  && ok "P-BUSY human parked exits 75 with 'watcher busy', never a false 'no parked items'" \
  || bad "P-BUSY human wrong: rc=$rc $out"
jout=$( FORGE_WATCH_BIN="$D/forge-watch" TMUX_SESSION=forge-1 "$ROOT/bin/forge" parked --root "$PWD" --session forge-1 --json 2>/dev/null ); rc=$?
jerr=$( FORGE_WATCH_BIN="$D/forge-watch" TMUX_SESSION=forge-1 "$ROOT/bin/forge" parked --root "$PWD" --session forge-1 --json 2>&1 >/dev/null )
{ [ "$rc" -eq 75 ] && [ "$jout" = "[]" ] && echo "$jerr" | grep -q 'watcher busy'; } \
  && ok "P-BUSY --json parked exits 75 with stdout '[]' and 'watcher busy' on stderr" \
  || bad "P-BUSY json wrong: rc=$rc out=[$jout] err=[$jerr]"
rm -rf "$D"

echo "── T-HYG-LOCKSTEP: bridge-owned hygiene prose in lockstep + emit whitelist ──"
BRIDGE_BIN="$ROOT/bin/forge-bridge"
# The original loop grepped ONE literal for every $et, so it passed six times for one match.
# Grep "$et" per iteration, and cover the two new types in the same loop.
for et in RESET HYGIENE_DECISION HYGIENE_ABANDON HYGIENE_BYPASSED RESET_UNAVAILABLE OBSERVE_ONLY \
          WORKER_LOW_CONTEXT ORCHESTRATOR_LOW_CONTEXT; do
  grep -qE "(\||^| )$et(\||\)| )" "$BRIDGE_BIN" \
    && ok "emit whitelist declares $et" || bad "emit whitelist missing $et"
done
for f in "$ROOT/skills/forge-orchestrator/SKILL.md"; do
  [ -f "$f" ] || continue
  for needle in "bridge owns context" "FORGE_WORKER_MIN_HEADROOM" "verify-decision" "finalize"; do
    grep -q "$needle" "$f" && ok "T-HYG-LOCKSTEP has '$needle': $(basename "$f")" \
      || bad "T-HYG-LOCKSTEP missing '$needle': $f"
  done
  grep -q "observed, never reset" "$f" && bad "T-HYG-LOCKSTEP obsolete 'observed, never reset' in $f" \
    || ok "T-HYG-LOCKSTEP obsolete reset prose absent: $(basename "$f")"
  grep -qE "≤ 20|<=20" "$f" && bad "T-HYG-LOCKSTEP obsolete route-away threshold in $f" \
    || ok "T-HYG-LOCKSTEP route-away threshold absent: $(basename "$f")"
  # active-context-management (S12.5). grep -F on literal sentences — a BRE would mis-handle
  # the `**` emphasis markers, and BSD and GNU grep disagree on where a `*` is literal.
  # EVERY needle sits on ONE prose line; grep is line-oriented, so a wrapped needle silently
  # never matches. The DoD re-checks that property independently.
  for needle in \
    "forge-bridge usage --refresh" \
    "prefer the one with more proven headroom" \
    "tie-break **within**" \
    "stale generation coverage" \
    "reset-idle --worker" \
    "Pane 0 is OBSERVED, never reset" \
    'Pane 0: `claude --model claude-opus-5-5` (NO acceptEdits' \
    'Pane 1: `claude --model claude-opus-5-5 --permission-mode acceptEdits`' \
    'Pane 2: `claude --model claude-sonnet-5 --permission-mode acceptEdits`' \
    'Pane 3: `codex -m gpt-6.2-sol -c model_reasoning_effort=high' \
    'Pane 4: `codex -m gpt-6.2-sol -c model_reasoning_effort=medium' \
    "Batch planning (two or more tasks)" \
    "in \`observe\` mode, and on the orchestrator (pane 0)." \
    "FORGE_ORCHESTRATOR_ALERT_HEADROOM"; do
    grep -qF "$needle" "$f" && ok "T-ACM-LOCKSTEP has '$needle': $(basename "$f")" \
      || bad "T-ACM-LOCKSTEP missing (or line-wrapped) '$needle': $f"
  done
  # G14 reads this row verbatim off the board; keep the rendered text and the gate in step.
  grep -qF 'pane 0 — handoff, never a reset' "$ROOT/swiftbar/forge-board.5s.sh" \
    && ok "T-ACM-LOCKSTEP swiftbar handoff row matches gate G14" \
    || bad "T-ACM-LOCKSTEP swiftbar handoff row does not match gate G14"
  # POSITIVE pin, not a negative pattern-match: a case-sensitive "does it mention hours?"
  # grep is near-vacuous and false-positive-prone. Pin the sentence that must be present.
  grep -qF 'there is **no** age expiry on hygiene evidence' "$f" \
    && ok "T-ACM-LOCKSTEP the no-wall-clock-expiry sentence is present: $(basename "$f")" \
    || bad "T-ACM-LOCKSTEP the no-wall-clock-expiry sentence is missing from $f"
done

echo "── T-HYG-INSTALL: clean-install seeds fail-closed reset-capability ──"
IH="$(mktemp -d)"
IH="$(cd "$IH" && pwd -P)"
( cd "$ROOT" && HOME="$IH" FORGE_CONFIG_DIR="$IH/.config/forge" \
    FORGE_RESET_CAPABILITY_FILE="$IH/.config/forge/reset-capability.yml" bash install.sh --skip-checks --skip-command-center --claude-only ) >/dev/null 2>&1 || true
if [ -f "$IH/.config/forge/reset-capability.yml" ] \
   && grep -q 'proven: false' "$IH/.config/forge/reset-capability.yml" \
   && ! grep -q 'proven: true' "$IH/.config/forge/reset-capability.yml"; then
  ok "T-HYG-INSTALL clean install provisions the fail-closed capability seed"
else
  bad "T-HYG-INSTALL capability seed missing/not fail-closed in $IH/.config/forge/"
fi
rm -rf "$IH"

echo "── T-DELEGATION-REF: commands/forge.md delegation targets exist in SKILL.md ──"
# The bug this row exists to catch (#34): commands/forge.md delegated fix-pipeline routing
# to SKILL.md "Fix Pipeline Mode" from ab4d988 (2026-07-03) onward, and that section had
# never existed on any ref. A prose delegation is an edge like any other — assert it lands.
# Repo-to-repo on purpose: the deployed SKILL.md symlinks into the PRIMARY checkout, which
# is a different branch, so asserting against the deployed copy would test the wrong file.
delref=$(python3 - "$ROOT/commands/forge.md" "$ROOT/skills/forge-orchestrator/SKILL.md" <<'PYDEL'
import re, sys
cmd, skill = (open(p, encoding='utf-8').read() for p in sys.argv[1:3])
# Collapse whitespace on both sides: markdown wraps a quoted section name across lines
# ("Fix\n     Pipeline Mode"), and that is the same target as the one-line spelling.
norm = lambda t: ' '.join(t.split())
targets = sorted({norm(t) for t in re.findall(r'SKILL\.md\s+"([^"]+)"', cmd)})
headings = {norm(h) for h in re.findall(r'^#{1,6}\s+(.+?)\s*$', skill, re.M)}
if not targets:
    print('NO-TARGETS')
    raise SystemExit(0)
missing = [t for t in targets if t not in headings]
print('MISSING ' + ','.join(missing) if missing else 'OK ' + str(len(targets)))
PYDEL
)
case "$delref" in
  OK\ *)      ok "T-DELEGATION-REF all ${delref#OK } SKILL.md delegation targets exist" ;;
  NO-TARGETS) bad "T-DELEGATION-REF found no SKILL.md \"Section\" delegations to check — the extractor or commands/forge.md changed shape" ;;
  MISSING\ *) bad "T-DELEGATION-REF dangling delegation target(s): ${delref#MISSING }" ;;
  *)          bad "T-DELEGATION-REF extractor error: $delref" ;;
esac

# L3: the deployed fix-coder skill licensed pane-local work ("Claude Code local is the
# default") long after the repo text moved to the reviewed-host lane. Same `[ -f ] ||`
# convention as the lockstep loop above — a host with no install is skipped, not failed.
DEPLOYED_FIXCODER="$HOME/.claude/skills/fix-coder/SKILL.md"
if [ -f "$DEPLOYED_FIXCODER" ]; then
  grep -qF 'Claude Code local is the default' "$DEPLOYED_FIXCODER" \
    && bad "T-DELEGATION-REF deployed fix-coder still licenses local work: $DEPLOYED_FIXCODER" \
    || ok "T-DELEGATION-REF deployed fix-coder no longer licenses local work"
fi

echo "── orchestrator-view: pane-0 turn capture (command-center-orchestrator-view) ──"
# 6-field seam = exact identity: pane, session, path, window_panes, $N, created.
meta6(){ printf '%s\t%s\t%s\t%s\t%s\t%s' "$1" "forge-x" "$2" "${3:-5}" '$7' '1700000000'; }
cat > "$WORK/ovlib.py" <<'PY'
import glob, hashlib, json, os, stat
def turns(root):
    out = [json.load(open(p)) for p in glob.glob(os.path.join(root, ".dev/attention/turns/turn.*.json"))]
    return sorted(out, key=lambda r: (r["started_at"], r["capture_id"]))
def current(root):
    c = glob.glob(os.path.join(root, ".dev/attention/turns/current.*.json"))
    assert len(c) <= 1, c
    return json.load(open(c[0])) if c else None
def text(root, rel):
    return open(os.path.join(root, rel), encoding="utf-8").read()
def rec(root, name):
    return json.load(open(os.path.join(root, ".dev/attention", name)))
def mode(root, rel):
    return stat.S_IMODE(os.stat(os.path.join(root, rel)).st_mode)
def inc_key(root, sid="$7", created="1700000000", session="forge-x"):
    return hashlib.sha256("\x00".join((os.path.realpath(root), session, sid, created)).encode()).hexdigest()[:16]
PY
ov(){ python3 - "$R" "$WORK" "$@"; }   # heredoc body: sys.path.insert(0, sys.argv[2]); from ovlib import *
up(){ printf '%s' "$2" | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$HOOK" ${3:-} userpromptsubmit; }
st(){ python3 -c 'import json,sys;print(json.dumps(dict(json.loads(sys.argv[1]))))' "$2" \
        | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$HOOK" ${3:-} stop; }

# T-OV-META-LEGACY: 3/4-field seams and a malformed 6-field tuple stay byte-compatible.
new_root ov0
printf '{"prompt":"hi"}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" userpromptsubmit
printf '{"last_assistant_message":"ok"}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" stop
printf '{"prompt":"hi"}' | FORGE_CC_PANE_META="$(printf '0\tforge-x\t%s\t5\t7\t1700000000' "$R")" "$HOOK" userpromptsubmit
ov <<'PY' && ok "T-OV-META-LEGACY 3/4-field + malformed 6-field: no turns/, no new keys" || bad "T-OV-META-LEGACY legacy seam changed"
import sys, os; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]
assert not os.path.exists(os.path.join(root, ".dev/attention/turns"))
p, s = rec(root, "prompt.forge-x.json"), rec(root, "stop.forge-x.json")
for r in (p, s):
    assert not ({"capture_id", "session_id", "session_created"} & set(r)), r
PY

# T-OV-START / T-OV-0600 / T-OV-INCKEY
new_root ov1
up 0 '{"prompt":"hello there"}'
ov <<'PY' && ok "T-OV-START terminal turn recorded working; prompt record carries capture_id + identity" || bad "T-OV-START"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
assert len(t) == 1, t
t = t[0]
assert t["schema"] == "cc-orchestrator-turn/1" and t["kind"] == "orchestrator-turn" and "event" not in t
assert t["state"] == "working" and t["origin"] == "terminal" and t["pane_index"] == 0
assert (t["session"], t["session_id"], t["session_created"]) == ("forge-x", "$7", "1700000000")
assert text(root, t["owner_payload"]) == "hello there" and t["owner_text_state"] == "full"
p = rec(root, "prompt.forge-x.json")
assert p["capture_id"] == t["capture_id"] and p["session_id"] == "$7" and p["session_created"] == "1700000000"
PY
ov <<'PY' && ok "T-OV-0600 owner payload created 0600; T-OV-INCKEY current.<inc>.json name matches the web lockstep" || bad "T-OV-0600/INCKEY"
import sys, os; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)[0]
assert mode(root, t["owner_payload"]) == 0o600
assert os.path.exists(os.path.join(root, ".dev/attention/turns/current.%s.json" % inc_key(root)))
PY

# T-OV-COMPLETE (Claude local pairing, no overlap)  [PROBE A1]
st 0 '{"last_assistant_message":"All done. Ready to continue?"}'
ov <<'PY' && ok "T-OV-COMPLETE Stop completes the exact current turn; legacy stop fields intact" || bad "T-OV-COMPLETE"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
assert len(t) == 1 and t[0]["state"] == "complete" and t[0]["association"] == "proved", t
assert text(root, t[0]["assistant_payload"]) == "All done. Ready to continue?"
assert t[0]["looks_like_question"] is True and t[0]["question_snippet"]
assert mode(root, t[0]["assistant_payload"]) == 0o600
s = rec(root, "stop.forge-x.json")
assert s["capture_id"] == t[0]["capture_id"] and s["looks_like_question"] is True
assert s["response_paths"] and s["snippet"].startswith("All done")      # legacy return path kept
PY

# T-OV-DUP-STOP / unmatched dedup  [PROBE A5]
st 0 '{"last_assistant_message":"All done. Ready to continue?"}'
st 0 '{"last_assistant_message":"a different late stop"}'
st 0 '{"last_assistant_message":"a different late stop"}'
ov <<'PY' && ok "T-OV-DUP-STOP repeated Stop dedups; a different late Stop is ONE unmatched_stop" || bad "T-OV-DUP-STOP"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
assert [r["origin"] for r in t] == ["terminal", "unmatched_stop"], [r["origin"] for r in t]
assert t[0]["stop_count"] == 1
u = t[1]
assert u["association"] == "unresolved" and u["state"] == "complete" and u["dispatch_ids"] == []
assert text(root, u["assistant_payload"]) == "a different late stop"
PY

# T-OV-DUP-PROMPT: the same prompt bytes twice within the window = one turn.
new_root ov2
up 0 '{"prompt":"same words"}'; up 0 '{"prompt":"same words"}'
ov <<'PY' && ok "T-OV-DUP-PROMPT duplicate UserPromptSubmit does not open a second turn" || bad "T-OV-DUP-PROMPT"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
t = turns(sys.argv[1]); assert len(t) == 1 and t[0]["state"] == "working", t
PY

# T-OV-OVERLAP: second prompt before Stop → first incomplete; ambiguous Stop never pairs. [PROBE A3/A4]
new_root ov3
up 0 '{"prompt":"first request"}'; up 0 '{"prompt":"second request"}'
st 0 '{"last_assistant_message":"which one did I answer"}'
ov <<'PY' && ok "T-OV-OVERLAP superseded=incomplete, overlapped Stop unpaired, text kept as unmatched_stop" || bad "T-OV-OVERLAP"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
o = [r["origin"] for r in t]
assert o == ["terminal", "terminal", "unmatched_stop"], o
assert t[0]["state"] == "incomplete" and t[0]["incomplete_reason"] == "superseded"
assert t[1]["state"] == "incomplete" and t[1]["incomplete_reason"] == "ambiguous-stop" and t[1]["overlap"] is True
assert t[0]["assistant_payload"] is None and t[1]["assistant_payload"] is None
assert text(root, t[2]["assistant_payload"]) == "which one did I answer"
assert "capture_id" not in rec(root, "stop.forge-x.json")
assert current(root)["state"] == "incomplete"
PY

# T-OV-NATIVE (Codex): Stop pairs by native turn id, even a superseded turn; legacy
# parent-prompt mismatch still drops the LEGACY stop record (independence).  [PROBE A2]
new_root ov4
up 0 '{"prompt":"codex one","session_id":"S1","turn_id":"T1"}' --codex
up 0 '{"prompt":"codex two","session_id":"S1","turn_id":"T2"}' --codex
st 0 '{"last_assistant_message":"answer one","session_id":"S1","turn_id":"T1"}' --codex
ov <<'PY' && ok "T-OV-NATIVE native turn id pairs T1 exactly; legacy stop record not written for the stale turn" || bad "T-OV-NATIVE T1"
import sys, os; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = {r["turn_id"]: r for r in turns(root)}
assert t["T1"]["state"] == "complete" and text(root, t["T1"]["assistant_payload"]) == "answer one"
assert t["T2"]["state"] == "working"
assert not os.path.exists(os.path.join(root, ".dev/attention/stop.forge-x.json"))
PY
st 0 '{"last_assistant_message":"answer two","session_id":"S1","turn_id":"T2"}' --codex
ov <<'PY' && ok "T-OV-NATIVE T2 paired by its own id; foreign native session never pairs" || bad "T-OV-NATIVE T2"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = {r["turn_id"]: r for r in turns(root)}
assert t["T2"]["state"] == "complete" and text(root, t["T2"]["assistant_payload"]) == "answer two"
assert rec(root, "stop.forge-x.json")["capture_id"] == t["T2"]["capture_id"]
PY

# T-OV-HARNESS: every watcher tag (after lstrip, incl. legacy mangled form) is ignored mid-turn.  [PROBE A6]
new_root ov5
up 0 '{"prompt":"owner asks"}'
for tag in 'ta«redacted»' task-notification agent-message system-reminder command-name local-command; do
  python3 -c 'import json,sys;print(json.dumps({"prompt":"  \n<"+sys.argv[1]+"> harness body"}))' "$tag" \
    | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$HOOK" userpromptsubmit
done
st 0 '{"last_assistant_message":"owner answered"}'
ov <<'PY' && ok "T-OV-HARNESS 6 harness tags mid-turn: no new/superseded turn, never owner text; the LOCAL Stop pairs the owner turn (HARNESS_MIDTURN_SAME_TURN=True, probe S6)" || bad "T-OV-HARNESS"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
assert [r["origin"] for r in t] == ["terminal"], t
assert text(root, t[0]["owner_payload"]) == "owner asks"          # harness text never owner text
assert t[0]["state"] == "complete" and t[0]["association"] == "proved"
assert text(root, t[0]["assistant_payload"]) == "owner answered"
assert rec(root, "stop.forge-x.json")["capture_id"] == t[0]["capture_id"]
PY

# T-OV-HARNESS-IDLE: an idle harness prompt opens a distinct `harness` turn that its own Stop completes (HARNESS_TURNS=True, probe S7).  [PROBE A8]
up 0 '{"prompt":"<task-notification> bg agent finished"}'
st 0 '{"last_assistant_message":"noted the background result"}'
ov <<'PY' && ok "T-OV-HARNESS-IDLE idle harness prompt opens ONE harness turn (HARNESS_TURNS=True); its Stop completes it, harness text is never owner text, legacy Stop kept" || bad "T-OV-HARNESS-IDLE"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
assert [r["origin"] for r in t] == ["terminal", "harness"], t
assert t[1]["state"] == "complete" and t[1]["association"] == "proved"
assert t[1]["owner_payload"] is None                                                  # the notification is never owner text
assert text(root, t[1]["assistant_payload"]) == "noted the background result"       # the reply is kept, not dropped
assert rec(root, "stop.forge-x.json")["snippet"] == "noted the background result"   # legacy output preserved
assert current(root)["harness_idle_at"] is None
PY

# T-OV-NATIVE-SAME: a 2nd prompt with the SAME native turn id supersedes (NATIVE_SAME_TURN_MERGE=False).  [PROBE A9]
new_root ov5b
up 0 '{"prompt":"codex first","session_id":"S1","turn_id":"T9"}' --codex
up 0 '{"prompt":"codex steer","session_id":"S1","turn_id":"T9"}' --codex
st 0 '{"last_assistant_message":"steered answer","session_id":"S1","turn_id":"T9"}' --codex
ov <<'PY' && ok "T-OV-NATIVE-SAME same native id: no merge; earlier capture superseded, native Stop pairs the newest capture" || bad "T-OV-NATIVE-SAME"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
assert [(r["origin"], r["state"]) for r in t] == [("terminal", "incomplete"), ("terminal", "complete")], t
assert t[0]["incomplete_reason"] == "superseded" and "merged_prompts" not in t[0]
assert text(root, t[0]["owner_payload"]) == "codex first" and text(root, t[1]["owner_payload"]) == "codex steer"
assert text(root, t[1]["assistant_payload"]) == "steered answer" and t[1]["association"] == "proved"
PY

# T-OV-HARNESS-NATIVE: a mid-turn harness prompt never blocks EXACT native pairing (Codex).
new_root ov5c
up 0 '{"prompt":"codex owner","session_id":"S1","turn_id":"T5"}' --codex
up 0 '{"prompt":"<task-notification> bg","session_id":"S1","turn_id":"T5"}' --codex
st 0 '{"last_assistant_message":"native answer","session_id":"S1","turn_id":"T5"}' --codex
ov <<'PY' && ok "T-OV-HARNESS-NATIVE harness mid-turn ignored; native turn id still pairs exactly" || bad "T-OV-HARNESS-NATIVE"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
assert len(t) == 1 and t[0]["state"] == "complete" and t[0]["association"] == "proved", t
assert text(root, t[0]["owner_payload"]) == "codex owner"
PY

# T-OV-NATIVE-FOREIGN: a native Stop naming ANOTHER turn leaves the open turn working.
new_root ov5d
up 0 '{"prompt":"codex open","session_id":"S1","turn_id":"T2"}' --codex
st 0 '{"last_assistant_message":"from elsewhere","session_id":"S1","turn_id":"TX"}' --codex
ov <<'PY' && ok "T-OV-NATIVE-FOREIGN foreign native Stop: open turn stays working, text kept unpaired" || bad "T-OV-NATIVE-FOREIGN"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)
assert [(r["origin"], r["state"]) for r in t] == [("terminal", "working"), ("unmatched_stop", "complete")], t
assert current(root)["state"] == "working"
PY

# T-OV-SCHEMA-LITERAL: both new writer schemas are LITERALS, so lockstep 1 (writer literals ⊆
# recover REGISTRY) actually sees them.
python3 - "$ROOT/bin/forge-cc-hook" <<'PY' && ok "T-OV-SCHEMA-LITERAL turn + current schema literals visible to lockstep 1" || bad "T-OV-SCHEMA-LITERAL"
import re, sys
found = set(re.findall(r'''["']schema["']\s*:\s*["'](cc-[a-z-]+/\d+)["']''', open(sys.argv[1]).read()))
assert {"cc-orchestrator-turn/1", "cc-orchestrator-current/1"} <= found, found
PY

# T-TURN-PROBE: replay every committed Step-0 trace through the CURRENT hook and require sound
# pairing and exactly-once reply rendering against the live run's synthetic tokens. Missing
# evidence FAILS (Step 0 is gating); a replay never counts as a skip.
shopt -s nullglob; ev=( "$ROOT"/tests/forge-orchestrator/evidence/*-pane0-turn-probe-*.json ); shopt -u nullglob
if [ "${#ev[@]}" -eq 0 ]; then bad "T-TURN-PROBE no Step-0 evidence committed (Step 0 is gating)"; fi
for f in "${ev[@]}"; do
  new_root "probe-$(basename "$f" .json)"
  python3 - "$f" "$R" "$HOOK" <<'PY' && ok "T-TURN-PROBE $(basename "$f") sound pairing, every live reply exactly once" || bad "T-TURN-PROBE $(basename "$f")"
import datetime, glob, json, os, re, subprocess, sys
ev, root, hook = sys.argv[1:]
rep = json.load(open(ev)); prov = rep["provider"]

adir = os.path.join(root, ".dev/attention"); os.makedirs(adir, exist_ok=True)
env = dict(os.environ, FORGE_WATCH_TRIGGER="0",
           FORGE_CC_PANE_META="0\tforge-x\t%s\t5\t$7\t1700000000" % root)
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
for e in rep["events"]:                       # back every recorded dispatch marker (exact identity)
    for did in e.get("dispatch_ids") or []:
        json.dump({"schema": "cc-dispatch/1", "event": "dispatch", "dispatch_id": did, "session": "forge-x",
                   "root": root, "target_pane": 0, "dispatched_at": now, "sender": "seat",
                   "session_id": "$7", "session_created": "1700000000"},
                  open(os.path.join(adir, "dispatch-%s.json" % did), "w"))
for i, e in enumerate(rep["events"]):
    name = {"UserPromptSubmit": "userpromptsubmit", "Stop": "stop"}.get(e.get("event"))
    if not name:
        continue
    body = {}
    if e.get("session_id_h8"):
        body["session_id"] = e["session_id_h8"]
    if e.get("has_turn_id"):
        body["turn_id"] = e["turn_id_h8"]
    if name == "userpromptsubmit":
        words = " ".join(e.get("prompt_tokens") or []) or "probe-%d" % i
        if e.get("prompt_tag"):
            words = "<%s> %s" % (e["prompt_tag"], words)
        body["prompt"] = words + "".join(" [dispatch_id:%s]" % d for d in e.get("dispatch_ids") or [])
    else:
        body["last_assistant_message"] = " ".join(e.get("ack_tokens") or []) or ("reply-%d" % i if e.get("reply_bytes") else "")
    argv = [hook] + (["--codex"] if prov == "codex" else []) + [name]
    subprocess.run(argv, input=json.dumps(body).encode(), env=env, capture_output=True, timeout=30)
PTOK = re.compile(r"PROBE-S\d+-([0-9a-f]{6})"); ATOK = re.compile(r"ACK-S\d+-([0-9a-f]{6})")
def body(t, side):
    rel = t.get(side + "_payload")
    return open(os.path.join(root, rel), encoding="utf-8").read() if rel else ""
got = [json.load(open(p)) for p in glob.glob(os.path.join(root, ".dev/attention/turns/turn.*.json"))]
rendered = []
for t in got:
    acks = ATOK.findall(body(t, "assistant"))
    rendered += acks
    if t["state"] == "complete" and t.get("association") == "proved" and t["origin"] == "terminal":
        owner = set(PTOK.findall(body(t, "owner")))
        # Sound = the reply acknowledges THIS turn's prompt. A reply may ALSO carry the token of an
        # earlier prompt that never got its own completion (Esc / overlap: the model answers both
        # in the later turn), so extra tokens are not a mis-pairing. A reply that carries tokens
        # but none of this turn's is. (Subset equality here failed a correctly native-paired
        # synthetic overlap trace; see Section 1b, finding 12.)
        assert not acks or not owner or owner & set(acks), ("mis-paired turn", t["capture_id"], sorted(owner), acks)
live = {a for e in rep["events"] if e.get("event") == "Stop"
        for tok in e.get("ack_tokens") or [] for a in ATOK.findall(tok)}
assert len(rendered) == len(set(rendered)), ("a reply rendered twice", rendered)
assert set(rendered) == live, ("reply text lost or invented", sorted(live ^ set(rendered)))
PY
done

# T-OV-HARNESS-LOCKSTEP: the three _HARNESS_TAG copies compile to the same pattern.
python3 - "$ROOT" <<'PY' && ok "T-OV-HARNESS-LOCKSTEP forge-watch == forge-cc-hook == web orchestrator.py" || bad "T-OV-HARNESS-LOCKSTEP drift"
import ast, re, sys
root = sys.argv[1]
def pattern(path):
    src = open(path, encoding="utf-8").read()
    m = re.search(r"_HARNESS_TAG = re\.compile\(\s*((?:r?'[^']*'\s*)+)\)", src)
    assert m, path
    return "".join(ast.literal_eval(p) for p in re.findall(r"r?'[^']*'", m.group(1)))
import os
# The web copy is created in Commit 3. Commits 1-2 pin the two copies that exist; from Commit 3 on
# all three are compared, and web/backend/tests/test_orchestrator.py pins the web copy
# unconditionally (test_the_harness_tag_matches_the_hook_copy), so absence can never pass silently.
web = "web/backend/src/forge_web/orchestrator.py"
pats = {p: pattern(root + "/" + p) for p in ("bin/forge-watch", "bin/forge-cc-hook", web)
        if p != web or os.path.exists(root + "/" + p)}
assert len(pats) >= 2 and len(set(pats.values())) == 1, pats
PY

# T-OV-DISPATCH-LINK: only backed, identity-matched pane-0 dispatch markers link.
new_root ov6
python3 - "$R" <<'PY'
import json, os, sys, datetime
root = sys.argv[1]; adir = os.path.join(root, ".dev/attention"); os.makedirs(adir, exist_ok=True)
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
base = {"schema": "cc-dispatch/1", "event": "dispatch", "session": "forge-x", "root": root,
        "target_pane": 0, "dispatched_at": now, "sender": "seat"}
cases = {"cc-a": {"session_id": "$7", "session_created": "1700000000"},   # exact
         "cc-b": {},                                                        # limited, after creation
         "cc-c": {"session_id": "$8", "session_created": "1700000000"},   # other incarnation
         "cc-d": {"dry_run": True},
         "cc-e": {"dispatched_at": "2020-01-01T00:00:00Z"},                # before creation
         "cc-f": {"root": "/elsewhere"},
         "cc-g": {"session_id": "$7", "session_created": "1699999999"},   # contradictory tuple
         "cc-h": {"incarnation": "1"}}                                       # binding of another incarnation
for did, extra in cases.items():
    json.dump({**base, "dispatch_id": did, **extra}, open(os.path.join(adir, f"dispatch-{did}.json"), "w"))
PY
up 0 '{"prompt":"do [dispatch_id:cc-a] [dispatch_id:cc-b] [dispatch_id:cc-c] [dispatch_id:cc-d] [dispatch_id:cc-e] [dispatch_id:cc-f] [dispatch_id:cc-g] [dispatch_id:cc-h] [dispatch_id:cc-zz]"}'
ov <<'PY' && ok "T-OV-DISPATCH-LINK links exact+limited only; foreign/dry/pre-creation/other-root/fake refused; legacy ids unchanged" || bad "T-OV-DISPATCH-LINK"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)[0]
assert t["origin"] == "dispatch" and t["dispatch_ids"] == ["cc-a", "cc-b"], t["dispatch_ids"]
assert t["owner_payload"] is None                       # dispatch text lives in the display copy
assert rec(root, "prompt.forge-x.json")["dispatch_ids"] == ["cc-a", "cc-b", "cc-c", "cc-d", "cc-e", "cc-f", "cc-g", "cc-h"]
PY

# T-OV-REDACT-UTF8: redact first, clip 64 KiB on a UTF-8 boundary, raw size separate.
new_root ov7
python3 -c 'import json;print(json.dumps({"prompt":"key sk-abcdef1234567890 "+"é"*40000}))' \
  | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$HOOK" userpromptsubmit
ov <<'PY' && ok "T-OV-REDACT-UTF8 redacted, clipped <=65536 on a char boundary, raw bytes recorded" || bad "T-OV-REDACT-UTF8"
import sys, os; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; t = turns(root)[0]
raw = open(os.path.join(root, t["owner_payload"]), "rb").read()
raw.decode("utf-8")                                        # strict: no split character
assert b"sk-abcdef" not in raw and "«redacted»".encode() in raw
assert len(raw) <= 65536 and t["owner_text_state"] == "truncated" and t["owner_bytes"] == len(raw)
assert t["owner_raw_bytes"] == len(("key sk-abcdef1234567890 " + "é" * 40000).encode())
PY

# T-OV-LWW: later turns overwrite the LWW prompt/stop records, never an earlier turn's text.
new_root ov8
up 0 '{"prompt":"turn A"}'; st 0 '{"last_assistant_message":"reply A"}'
up 0 '{"prompt":"turn B"}'; st 0 '{"last_assistant_message":"reply B"}'
ov <<'PY' && ok "T-OV-LWW turn A text survives the LWW overwrite by turn B" || bad "T-OV-LWW"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]; a, b = turns(root)
assert text(root, a["assistant_payload"]) == "reply A" and text(root, b["assistant_payload"]) == "reply B"
assert rec(root, "stop.forge-x.json")["snippet"].startswith("reply B")
PY

# T-OV-TAIL-BOUND / PARTIAL / FIFO (bounded transcript fallback)
new_root ov9
python3 - "$WORK/tx-big.jsonl" "$WORK/tx-partial.jsonl" <<'PY'
import json, sys
big, part = sys.argv[1], sys.argv[2]
with open(big, "w") as f:
    for i in range(3000):
        f.write(json.dumps({"type": "user", "pad": "x" * 100, "i": i}) + "\n")   # ~330 KiB
    f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "TAILTEXT"}]}}) + "\n")
inner = json.dumps({"role": "assistant", "content": "PARTIAL"})
pad_line = json.dumps({"type": "user", "pad": ""})
need = 262144 - len(inner) - 1                     # bytes that must follow the partial record
filler = json.dumps({"type": "user", "pad": "y" * (need - len(pad_line) - 1)}) + "\n"
assert len(filler) == need, (len(filler), need)
with open(part, "w") as f:
    f.write("{}\n" * 10 + "z" * 5000 + inner + "\n" + filler)
PY
st 0 "$(printf '{"transcript_path":"%s"}' "$WORK/tx-big.jsonl")"
python3 -c 'import json,sys;assert json.load(open(sys.argv[1]))["snippet"]=="TAILTEXT"' "$R/.dev/attention/stop.forge-x.json" \
  && ok "T-OV-TAIL-BOUND >256 KiB transcript: last record found from a bounded tail" || bad "T-OV-TAIL-BOUND"
st 0 "$(printf '{"transcript_path":"%s"}' "$WORK/tx-partial.jsonl")"
python3 -c 'import json,sys;assert "PARTIAL" not in json.load(open(sys.argv[1]))["snippet"]' "$R/.dev/attention/stop.forge-x.json" \
  && ok "T-OV-TAIL-PARTIAL the leading partial record of the window is skipped" || bad "T-OV-TAIL-PARTIAL parsed a partial record"
mkfifo "$WORK/tx.fifo"
( st 0 "$(printf '{"transcript_path":"%s"}' "$WORK/tx.fifo")" ) & tpid=$!
for _ in $(seq 1 50); do kill -0 "$tpid" 2>/dev/null || break; sleep 0.1; done
if kill -0 "$tpid" 2>/dev/null; then kill "$tpid"; bad "T-OV-TAIL-FIFO hook blocked on a FIFO transcript"; else ok "T-OV-TAIL-FIFO non-regular transcript refused without blocking"; fi

# T-OV-FAILOPEN: a broken turns/ path never changes the legacy path or stdout.
new_root ov10
mkdir -p "$R/.dev/attention"      # new_root creates only .dev/forge-broker; without this the redirect fails and turns/ is created normally
printf 'not a dir' > "$R/.dev/attention/turns"
o1=$(up 0 '{"prompt":"still works"}'); o2=$(st 0 '{"last_assistant_message":"still answers"}')
ov <<PY && ok "T-OV-FAILOPEN bookkeeping failure: legacy prompt/stop written, zero stdout" || bad "T-OV-FAILOPEN"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]
assert "$o1$o2" == ""
p, s = rec(root, "prompt.forge-x.json"), rec(root, "stop.forge-x.json")
assert p["prompt_snippet"] == "still works" and "capture_id" not in p
assert s["snippet"] == "still answers" and "capture_id" not in s
PY

# T-OV-LOCK: a held incarnation lock bounds the wait (~2 s) and skips bookkeeping.  [PROBE A7]
# Timing is measured RELATIVE to an unlocked baseline: the orchestrator-host observe subprocess
# runs on every pane-0 event and its cost varies by host.
new_root ov11b
b0=$(python3 -c 'import time;print(time.time())'); up 0 '{"prompt":"baseline"}'; b1=$(python3 -c 'import time;print(time.time())')
new_root ov11
mkdir -p "$R/.dev/attention/turns"
LK="$R/.dev/attention/turns/lock.$(python3 -c 'import sys;sys.path.insert(0,sys.argv[1]);from ovlib import inc_key;print(inc_key(sys.argv[2]))' "$WORK" "$R").txt"
python3 -c 'import fcntl,os,sys,time;fd=os.open(sys.argv[1],os.O_WRONLY|os.O_CREAT,0o600);fcntl.flock(fd,fcntl.LOCK_EX);open(sys.argv[2],"w").close();time.sleep(30)' "$LK" "$WORK/locked" & lpid=$!
for _ in $(seq 1 30); do [ -f "$WORK/locked" ] && break; sleep 0.1; done
t0=$(python3 -c 'import time;print(time.time())'); up 0 '{"prompt":"under lock"}'
t1=$(python3 -c 'import time;print(time.time())'); kill "$lpid" 2>/dev/null; wait "$lpid" 2>/dev/null
ov <<PY && ok "T-OV-LOCK held lock: bounded extra wait (<3 s over baseline), legacy prompt written, no turn" || bad "T-OV-LOCK"
import sys; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]
extra = ($t1 - $t0) - ($b1 - $b0)
assert extra < 3.0, extra
assert turns(root) == [] and rec(root, "prompt.forge-x.json")["prompt_snippet"] == "under lock"
PY

# T-OV-PERM: exact identity on pane-0 permission records; zero stdout; legacy seam unchanged.
new_root ov12
o=$(printf '{"tool_name":"AskUserQuestion","tool_input":{"questions":[{"question":"Pick?","options":[{"label":"A"},{"label":"B"}]}]}}' \
    | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$HOOK" permissionrequest)
printf '{"message":"needs attention"}' | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$HOOK" notification
printf '{"tool_name":"Bash","tool_input":{"command":"ls"}}' | FORGE_CC_PANE_META="$(meta 0 "$R")" "$HOOK" permissionrequest
ov <<PY && ok "T-OV-PERM perm/notify carry session_id+session_created+emitted_at_precise; 4-field perm does not" || bad "T-OV-PERM"
import sys, glob, json; sys.path.insert(0, sys.argv[2]); from ovlib import *
root = sys.argv[1]
assert "$o" == ""
recs = [json.load(open(p)) for p in glob.glob(root + "/.dev/attention/perm.forge-x.*.json")]
ask = [r for r in recs if r["tool_name"] == "AskUserQuestion"][0]
bash = [r for r in recs if r["tool_name"] == "Bash"][0]
assert ask["session_id"] == "\$7" and ask["session_created"] == "1700000000" and ask["emitted_at_precise"]
assert ask["question_options"] == ["A", "B"] and ask["question_count"] == 1
assert not ({"session_id", "session_created", "emitted_at_precise"} & set(bash))
n = rec(root, "notify.forge-x.json"); assert n["session_id"] == "\$7"
assert current(root)["open_perms"] == ["perm.forge-x.%s.json" % ask["command_hash"]]   # exact perm only
PY

# T-OV-WORKER: worker panes never write turn records, even with the 6-field seam.
new_root ov13
printf '{"prompt":"worker turn"}' | FORGE_CC_PANE_META="$(meta6 1 "$R")" "$HOOK" userpromptsubmit
test ! -e "$R/.dev/attention/turns" && ok "T-OV-WORKER pane 1 writes no turns/" || bad "T-OV-WORKER worker wrote turns/"

echo "── orchestrator-delegation F2: ingress refresh hint on a corroborated legacy pane 0 (T-DSP-LEGACY) ──"
LG="$WORK/legacy-hint"; mkdir -p "$LG/h/.claude/skills/forge-orchestrator" "$LG/versions"
cp "$ROOT/skills/forge-orchestrator/SKILL.md" "$LG/h/.claude/skills/forge-orchestrator/SKILL.md"
LGSK="$LG/h/.claude/skills/forge-orchestrator/SKILL.md"
LGDG="$(shasum -a 256 "$LGSK" | cut -d' ' -f1)"
printf '#!/bin/sh\n' > "$LG/versions/2.1.0"; printf '#!/bin/sh\n' > "$LG/versions/2.0.9"; printf '#!/bin/sh\n' > "$LG/other"
chmod +x "$LG/versions/2.1.0" "$LG/versions/2.0.9" "$LG/other"; ln -s "$LG/versions/2.1.0" "$LG/claude"
cat > "$LG/tmux" <<'SH'
#!/bin/bash
# Fake delivery server: the exact pane-0 tuple, an optional provider stamp and an optional
# binding change from the Nth tuple read on (FAKE_CHANGE_AT).
[ "$1" = -u ] && shift
[ "$1" = display-message ] || exit 1
case "$5" in
  '#{@forge-provider}') [ -n "${FAKE_PROVIDER_FAIL:-}" ] && exit 1; printf '%s\n' "${FAKE_PROVIDER:-}"; exit 0 ;;
  *session_name*)
    n=$(cat "$LGCOUNT" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "$LGCOUNT"
    pane=%5; [ -n "${FAKE_CHANGE_AT:-}" ] && [ "$n" -ge "$FAKE_CHANGE_AT" ] && pane=%6
    printf 'forge-x\t$7\t1700000000\t%s\t100\t%s\n' "$pane" "$LGROOT"; exit 0 ;;
esac
exit 1
SH
chmod +x "$LG/tmux"
cat > "$LG/bridge" <<'SH'
#!/bin/bash
printf '%s\n' "$@" > "$LGARGS"
SH
chmod +x "$LG/bridge"
lgfx(){   # <exe-of-101> [second claude exe]
  { printf '{"procs":[{"pid":100,"ppid":1,"comm":"-zsh","exe":"/bin/zsh"},{"pid":101,"ppid":100,"comm":"claude","exe":"%s"}' "$1"
    [ -n "${2:-}" ] && printf ',{"pid":102,"ppid":100,"comm":"2.1.0","exe":"%s"}' "$2"
    printf '],"panes":{}}\n'; } > "$LG/fx.json"
}
lgd(){   # dispatch into the legacy fixture; extra env first via env(1)
  rm -f "$LG/args" "$LG/count"
  ( cd "$LGROOT" && env HOME="$LG/h" FORGE_TMUX_BIN="$LG/tmux" FORGE_PANE_EXE_FIXTURE="$LG/fx.json" \
      FORGE_LEGACY_CLAUDE_BIN="$LG/claude" FORGE_TMUX_LIST="$LG/tsv" FORGE_BRIDGE_BIN="$LG/bridge" \
      LGARGS="$LG/args" LGCOUNT="$LG/count" LGROOT="$LGROOT" TMUX_SESSION=forge-x "${LGENV[@]}" \
      "$FORGE" dispatch @forge-x "$@" --allow-api-billing --sender seat )
}
lgline(){ tail -1 "$LG/args" 2>/dev/null; }
LGHINT="Before acting, check your last complete read of \"$LGSK\" (current SHA-256 $LGDG). If the digest is unknown or differs, reread that file in full and follow it for this request."
new_root dsplg; LGROOT="$R"; printf 'forge-x\t%s\t$7\t1700000000\n' "$R" > "$LG/tsv"; LGENV=()
lgfx "$LG/versions/2.1.0"
lgd "check the queue" >/dev/null 2>&1; rc=$?
{ [ "$rc" = 0 ] && case "$(lgline)" in "$LGHINT check the queue [dispatch_id:cc-"*"]") true ;; *) false ;; esac \
  && grep -qx -- '--expected-session-id' "$LG/args" && grep -qx '\$7' "$LG/args"; } \
  && ok "T-DSP-LEGACY-INLINE a corroborated legacy pane 0 gets the exact hint, pinned to its tuple" || bad "T-DSP-LEGACY-INLINE rc=$rc line=$(lgline)"
python3 - "$(ls -t "$R"/.dev/attention/dispatch-*.json | head -1)" "$R" <<'PY' && ok "T-DSP-LEGACY-RAW raw text, hash, snippet and display copy exclude the hint" || bad "T-DSP-LEGACY-RAW"
import hashlib, json, sys, os
r = json.load(open(sys.argv[1]))
assert r["instruction_snippet"] == "check the queue", r
assert r["instruction_sha256"] == hashlib.sha256(b"check the queue").hexdigest()
assert open(os.path.join(sys.argv[2], r["display_path"])).read() == "check the queue"
PY
lgd "$(printf 'line one\nline two')" >/dev/null 2>&1; rc=$?
{ [ "$rc" = 0 ] && case "$(lgline)" in "$LGHINT Read and follow the dispatched instruction in .dev/attention/payloads/cc-"*) true ;; *) false ;; esac; } \
  && ok "T-DSP-LEGACY-POINTER a pointer envelope carries the hint on the injected line only" || bad "T-DSP-LEGACY-POINTER line=$(lgline)"
big="$(head -c 1900 /dev/zero | tr '\0' a)"
lgd "$big" >/dev/null 2>&1; rc=$?
{ [ "$rc" = 0 ] && case "$(lgline)" in "$LGHINT Read and follow the dispatched instruction in "*) true ;; *) false ;; esac \
  && [ "$(printf '%s' "$(lgline)" | wc -c | tr -d ' ')" -le 2048 ]; } \
  && ok "T-DSP-LEGACY-CEILING an inline text that would exceed the send ceiling with the hint goes by pointer" || bad "T-DSP-LEGACY-CEILING rc=$rc"
lgunhinted(){   # <label> [lgfx args]
  out=$(lgd "check the queue" 2>&1); rc=$?
  { [ "$rc" = 0 ] && case "$(lgline)" in "check the queue [dispatch_id:cc-"*"]") true ;; *) false ;; esac \
    && ! grep -qx -- '--expected-session-id' "$LG/args"; } \
    && ok "T-DSP-LEGACY-NOHINT $1 keeps the original envelope" || bad "T-DSP-LEGACY-NOHINT $1 rc=$rc line=$(lgline) out=$out"
}
LGENV=(FAKE_PROVIDER=claude); lgunhinted "a provider-stamped pane 0"; LGENV=()
LGENV=(FAKE_PROVIDER_FAIL=1); lgunhinted "an unreadable provider stamp"; LGENV=()
lgfx "$LG/other"; lgunhinted "an unverified executable named claude"
lgfx "$LG/versions/2.1.0" "$LG/versions/2.0.9"; lgunhinted "two corroborated Claude processes"
lgfx "/no/such/claude"; lgunhinted "an unmapped executable"
lgfx "$LG/versions/2.0.9"
lgd "check the queue" >/dev/null 2>&1
case "$(lgline)" in "$LGHINT check the queue"*) ok "T-DSP-LEGACY-RETAINED a retained version from the same installer corroborates" ;; *) bad "T-DSP-LEGACY-RETAINED line=$(lgline)" ;; esac
lgfx "$LG/versions/2.1.0"
out=$(lgd "/clear" 2>&1); rc=$?
{ [ "$rc" = 0 ] && [ "$(lgline)" = "/clear" ] || case "$(lgline)" in "/clear [dispatch_id:"*) true ;; *) false ;; esac; } \
  && ok "T-DSP-LEGACY-SLASH slash input is never hinted" || bad "T-DSP-LEGACY-SLASH line=$(lgline) out=$out"
mv "$LGSK" "$LGSK.off"
n0=$(ls "$R"/.dev/attention/dispatch-*.json | wc -l)
out=$(lgd "check the queue" 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'installed canonical workflow .* is missing or unreadable' && [ ! -e "$LG/args" ] \
  && [ "$(ls "$R"/.dev/attention/dispatch-*.json | wc -l)" = "$n0" ]; } \
  && ok "T-DSP-LEGACY-NOSKILL a missing caller copy refuses before any record or keystroke" || bad "T-DSP-LEGACY-NOSKILL rc=$rc out=$out"
mv "$LGSK.off" "$LGSK"
LGENV=(FAKE_CHANGE_AT=3)
out=$(lgd "check the queue" 2>&1); rc=$?
{ [ "$rc" -ne 0 ] && echo "$out" | grep -q 'changed before the send (nothing typed)' && [ ! -e "$LG/args" ]; } \
  && ok "T-DSP-LEGACY-REBIND a binding change between preflight and send refuses without keys" || bad "T-DSP-LEGACY-REBIND rc=$rc out=$out"
LGENV=()
NG="$WORK/legacy-nogit"; mkdir -p "$NG/.dev"; printf 'forge-x\t%s\t$7\t1700000000\n' "$NG" > "$LG/tsv"; LGROOT="$NG"
lgunhinted "a non-Git root"
printf 'forge-x\t%s\t$7\t1700000000\n' "$R" > "$LG/tsv"; LGROOT="$R"

echo "── orchestrator-view: dispatch display copy + delivery + identity ──"
dsp(){ FORGE_TMUX_LIST="${TSVX:-$TSV}" FORGE_BRIDGE_BIN="${BR:-$STUB}" BRIDGE_LOG="$WORK/bl-dsp" TMUX_SESSION=forge-x \
       "$FORGE" dispatch @forge-x "$@" --allow-api-billing; }
lastd(){ ls -t "$R"/.dev/attention/dispatch-*.json | head -1; }
cat > "$WORK/bridge-rm" <<'SH'
#!/bin/bash
rm -f .dev/attention/dispatch-*.json; exit 0
SH
cat > "$WORK/bridge-foreign" <<'SH'
#!/bin/bash
for f in .dev/attention/dispatch-*.json; do python3 -c 'import json,sys;p=sys.argv[1];r=json.load(open(p));r["session"]="someone-else";json.dump(r,open(p,"w"))' "$f"; done; exit 0
SH
chmod +x "$WORK/bridge-rm" "$WORK/bridge-foreign"

# T-DSP-POINTER + T-DSP-QUEUED + T-DSP-LIMITED (2-column TSV = no tmux id) + output unchanged
new_root dsp1
out=$(dsp "$(printf 'line one\nuse sk-abcdef1234567890 here')" --sender seat 2>"$WORK/dsp1.err"); rc=$?
python3 - "$(lastd)" "$R" "$rc" "$out" <<'PY' && ok "T-DSP-POINTER redacted 0600 display copy; raw pointer payload+sha unchanged; delivery queued; identity limited; stdout unchanged" || bad "T-DSP-POINTER"
import hashlib, json, os, re, stat, sys
p, root, rc, out = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
r = json.load(open(p)); did = r["dispatch_id"]
assert rc == 0 and re.fullmatch(r"DISPATCHED @forge-x pane=0 sender=seat", out.strip()), out
assert r["state"] == "queued-input" and r["mode"] == "pointer"
raw = open(os.path.join(root, r["payload_path"])).read()
assert "sk-abcdef1234567890" in raw and hashlib.sha256(raw.encode()).hexdigest() == r["instruction_sha256"]
assert r["display_path"] == ".dev/attention/payloads/display.%s.txt" % did
d = os.path.join(root, r["display_path"]); shown = open(d).read()
assert "sk-abcdef" not in shown and "«redacted»" in shown and shown.startswith("line one")
assert stat.S_IMODE(os.stat(d).st_mode) == 0o600
assert r["display_state"] == "full" and r["display_raw_bytes"] == len(raw.encode())
assert r["delivery"] == "queued" and r["delivery_at"] and r["dispatched_at_precise"]
assert r["identity"] == "limited" and "session_id" not in r and "dry_run" not in r
assert not [x for x in os.listdir(os.path.dirname(p)) if x.endswith(".tmp")]
PY

# T-DSP-INLINE: a control (inline) dispatch also gets a display copy.
dsp "forge-pause" --sender seat >/dev/null 2>&1
python3 -c 'import json,sys,os;r=json.load(open(sys.argv[1]));assert r["mode"]=="inline" and open(os.path.join(sys.argv[2],r["display_path"])).read()=="forge-pause"' "$(lastd)" "$R" \
  && ok "T-DSP-INLINE inline control dispatch has a display copy" || bad "T-DSP-INLINE"

# T-DSP-CLIP: >64 KiB instruction → display truncated on a UTF-8 boundary.
dsp "$(python3 -c 'print("ü"*40000)')" >/dev/null 2>&1
python3 - "$(lastd)" "$R" <<'PY' && ok "T-DSP-CLIP display copy clipped <=65536 bytes, raw bytes recorded" || bad "T-DSP-CLIP"
import json, os, sys
r = json.load(open(sys.argv[1])); b = open(os.path.join(sys.argv[2], r["display_path"]), "rb").read()
b.decode("utf-8")
assert r["display_state"] == "truncated" and len(b) <= 65536 and r["display_bytes"] == len(b)
assert r["display_raw_bytes"] == 80000
PY

# T-DSP-DRY: dry runs are marked and get no display copy and no delivery transition.
new_root dsp2
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 "$FORGE" dispatch @forge-x "dry one" --allow-api-billing >/dev/null 2>&1
python3 - "$(lastd)" "$R" <<'PY' && ok "T-DSP-DRY dry_run=true, delivery unconfirmed, no display copy" || bad "T-DSP-DRY"
import json, os, sys
r = json.load(open(sys.argv[1]))
assert r["dry_run"] is True and r["delivery"] == "unconfirmed" and "display_path" not in r
pd = os.path.join(sys.argv[2], ".dev/attention/payloads")      # a dry inline dispatch never creates payloads/
assert not os.path.isdir(pd) or not [x for x in os.listdir(pd) if x.startswith("display.")]
PY

# T-DSP-FAIL: a known injection failure records delivery=failed and still fails loudly.
new_root dsp3
BRIDGE_RC=7 dsp "will fail" >/dev/null 2>&1; rc=$?
python3 -c 'import json,sys;assert json.load(open(sys.argv[1]))["delivery"]=="failed"' "$(lastd)" && [ "$rc" -ne 0 ] \
  && ok "T-DSP-FAIL injection failure → delivery=failed, nonzero exit unchanged" || bad "T-DSP-FAIL rc=$rc"

# T-DSP-AMBIG: a timeout/kill rc is ambiguous → delivery stays unconfirmed; the send still fails loudly.
for arc in 124 137 143; do
  new_root "dsp3a$arc"
  BRIDGE_RC=$arc dsp "maybe delivered" >/dev/null 2>&1; rc=$?
  python3 -c 'import json,sys;r=json.load(open(sys.argv[1]));assert r["delivery"]=="unconfirmed" and "delivery_at" not in r,r' "$(lastd)" && [ "$rc" -ne 0 ] \
    && ok "T-DSP-AMBIG rc=$arc → delivery stays unconfirmed, nonzero exit unchanged" || bad "T-DSP-AMBIG rc=$arc exit=$rc"
done

# T-DSP-AMBIG-ENTER / T-DSP-REFUSED: stderr classification of a bridge rc 1.
cat > "$WORK/bridge-enter-fail" <<'SH'
#!/bin/bash
echo "SEND_FAILED enter %0" >&2; exit 1
SH
cat > "$WORK/bridge-refused" <<'SH'
#!/bin/bash
echo "SEND_FAILED pane-root-changed %0 — nothing was typed" >&2; exit 1
SH
chmod +x "$WORK/bridge-enter-fail" "$WORK/bridge-refused"
new_root dsp3e; err=$(BR="$WORK/bridge-enter-fail" dsp "typed not submitted" 2>&1 >/dev/null); rc=$?
python3 -c 'import json,sys;assert json.load(open(sys.argv[1]))["delivery"]=="unconfirmed"' "$(lastd)" \
  && [ "$rc" -ne 0 ] && printf '%s' "$err" | grep -q 'SEND_FAILED enter %0' \
  && ok "T-DSP-AMBIG-ENTER text typed, Enter failed → unconfirmed; bridge stderr still shown" || bad "T-DSP-AMBIG-ENTER rc=$rc"
new_root dsp3r; BR="$WORK/bridge-refused" dsp "refused" >/dev/null 2>&1; rc=$?
python3 -c 'import json,sys;assert json.load(open(sys.argv[1]))["delivery"]=="failed"' "$(lastd)" \
  && [ "$rc" -ne 0 ] && ok "T-DSP-REFUSED pre-keystroke refusal → failed" || bad "T-DSP-REFUSED rc=$rc"

# T-DSP-EXACT-CLI: a 4-column tmux identity confirms name+root+$N+created → identity exact.
new_root dsp4
TSVX="$WORK/dsp4.tsv"; printf 'forge-x\t%s\t$7\t1700000000\n' "$R" > "$TSVX"
TSVX="$TSVX" dsp "exact cli" >/dev/null 2>&1
python3 -c 'import json,sys;r=json.load(open(sys.argv[1]));assert (r["identity"],r["session_id"],r["session_created"])==("exact","$7","1700000000"),r' "$(lastd)" \
  && ok "T-DSP-EXACT-CLI CLI dispatch stamped exact identity from session_identity()" || bad "T-DSP-EXACT-CLI"
# ...and a malformed tuple ('$x', non-numeric created) never stamps exact.
printf 'forge-x\t%s\t$x\tnotdigits\n' "$R" > "$WORK/dsp4-bad.tsv"
TSVX="$WORK/dsp4-bad.tsv" dsp "bad ident" >/dev/null 2>&1
python3 -c 'import json,sys;r=json.load(open(sys.argv[1]));assert r["identity"]=="limited" and "session_id" not in r,r' "$(lastd)" \
  && ok "T-DSP-EXACT-CLI malformed tuple never stamps exact" || bad "T-DSP-EXACT-CLI malformed"

# T-DSP-EXPECT: the browser path (validated expectation tuple) stamps exact identity.
new_root dsp5
TSVX="$WORK/dsp5.tsv"; printf 'forge-x\t%s\t$9\t1700000009\n' "$R" > "$TSVX"
TSVX="$TSVX" dsp "browser send" --sender seat --expected-root "$R" --expected-session-id '$9' --expected-incarnation 1700000009 >/dev/null 2>&1
python3 -c 'import json,sys;r=json.load(open(sys.argv[1]));assert (r["identity"],r["session_id"],r["session_created"],r["delivery"])==("exact","$9","1700000009","queued"),r' "$(lastd)" \
  && ok "T-DSP-EXPECT browser expectation tuple → exact identity, queued" || bad "T-DSP-EXPECT"

# T-DSP-MISSING / T-DSP-FOREIGN: the observer never resurrects or rewrites a foreign record.
unset TSVX      # T-DSP-EXPECT left it pointing at dsp5; without this dsp6/dsp7 dispatch into dsp5's root
new_root dsp6
BR="$WORK/bridge-rm" dsp "vanishes" >/dev/null 2>&1; rc=$?
{ [ "$rc" -eq 0 ] && ! ls "$R"/.dev/attention/dispatch-*.json >/dev/null 2>&1; } \
  && ok "T-DSP-MISSING a record removed during send stays missing; send result unchanged" || bad "T-DSP-MISSING rc=$rc"
new_root dsp7
BR="$WORK/bridge-foreign" dsp "rewritten" >/dev/null 2>&1
python3 -c 'import json,sys;r=json.load(open(sys.argv[1]));assert r["session"]=="someone-else" and r["delivery"]=="unconfirmed" and "delivery_at" not in r,r' "$(lastd)" \
  && ok "T-DSP-FOREIGN a record that no longer matches is left exactly as found" || bad "T-DSP-FOREIGN"

echo "── orchestrator-view: gc survivor ownership + display exemption ──"
GO="$WORK/gcov"; A="$GO/.dev/attention"; mkdir -p "$A/payloads" "$A/turns"
python3 - "$GO" <<'PY'
import json, os, sys
root = sys.argv[1]; a = os.path.join(root, ".dev/attention"); P = ".dev/attention/payloads/"
def w(rel, body): open(os.path.join(root, rel), "w").write(body if isinstance(body, str) else json.dumps(body))
# 1 unterminated + old dispatch → its exact display copy is exempt
w(".dev/attention/dispatch-cc-u.json", {"display_path": P + "display.cc-u.txt"}); w(P + "display.cc-u.txt", "u")
# 2 terminated + old dispatch → display copy swept with it
w(".dev/attention/dispatch-cc-t.json", {"display_path": P + "display.cc-t.txt"}); w(P + "display.cc-t.txt", "t")
w(P + "response.cc-t.txt", "r")
# 3 terminated but FRESH dispatch → its old display copy survives (survivor ownership)
w(".dev/attention/dispatch-cc-f.json", {"display_path": P + "display.cc-f.txt"}); w(P + "display.cc-f.txt", "f")
w(P + "response.cc-f.txt", "r")
# 4 FRESH valid turn → its old owner/assistant payloads survive
cid = "t20260101T000000000000Z-aaaaaaaa"
w(".dev/attention/turns/turn.%s.json" % cid, {"schema": "cc-orchestrator-turn/1", "capture_id": cid,
  "owner_payload": P + "turn.%s.owner.txt" % cid, "assistant_payload": P + "turn.%s.assistant.txt" % cid})
w(P + "turn.%s.owner.txt" % cid, "o"); w(P + "turn.%s.assistant.txt" % cid, "a")
# 5 OLD turn → record and payloads swept
old = "t20250101T000000000000Z-bbbbbbbb"
w(".dev/attention/turns/turn.%s.json" % old, {"schema": "cc-orchestrator-turn/1", "capture_id": old,
  "owner_payload": P + "turn.%s.owner.txt" % old})
w(P + "turn.%s.owner.txt" % old, "o")
# 6 FRESH turn naming a FOREIGN payload, and a fresh turn whose capture_id mismatches → no protection
bad = "t20260101T000000000000Z-cccccccc"
w(".dev/attention/turns/turn.%s.json" % bad, {"schema": "cc-orchestrator-turn/1", "capture_id": bad,
  "owner_payload": P + "misc-old.txt"})
w(P + "misc-old.txt", "m")
mis = "t20260101T000000000000Z-dddddddd"
w(".dev/attention/turns/turn.%s.json" % mis, {"schema": "cc-orchestrator-turn/1", "capture_id": "t20260101T000000000000Z-eeeeeeee",
  "owner_payload": P + "turn.t20260101T000000000000Z-eeeeeeee.owner.txt"})
w(P + "turn.t20260101T000000000000Z-eeeeeeee.owner.txt", "x")
# 7 orphans: display copy with no dispatch, current ref, lock file
w(P + "display.cc-orphan.txt", "z"); w(".dev/attention/turns/current.0123456789abcdef.json", {})
w(".dev/attention/turns/lock.0123456789abcdef.txt", "")
PY
for f in dispatch-cc-u.json dispatch-cc-t.json payloads/display.cc-u.txt payloads/display.cc-t.txt payloads/response.cc-t.txt \
         payloads/display.cc-f.txt payloads/response.cc-f.txt "payloads/turn.t20260101T000000000000Z-aaaaaaaa.owner.txt" \
         "payloads/turn.t20260101T000000000000Z-aaaaaaaa.assistant.txt" "turns/turn.t20250101T000000000000Z-bbbbbbbb.json" \
         "payloads/turn.t20250101T000000000000Z-bbbbbbbb.owner.txt" payloads/misc-old.txt \
         "payloads/turn.t20260101T000000000000Z-eeeeeeee.owner.txt" payloads/display.cc-orphan.txt \
         turns/current.0123456789abcdef.json turns/lock.0123456789abcdef.txt; do touch -t $OLD "$A/$f"; done
printf '%s\n' "$GO" > "$WORK/gcov-roots"; : > "$WORK/gcov.tsv"; mkdir -p "$WORK/gcov-c"
mkdir -p "$A/archive" "$GO/.dev/proposals/gc-stage"
CID=t20260101T000000000000Z-ffffffff
printf 'owner words\n' > "$A/payloads/turn.$CID.owner.txt"
printf '{"schema":"cc-orchestrator-turn/1","capture_id":"%s"}\n' "$CID" > "$A/turns/turn.$CID.json"
printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20200101T000000Z-old","closed":{"schema":"cc-ask-close/1","via":"terminal_reply","reason":"owner replied","owner_message":{"kind":"terminal_turn","capture_id":"%s"}}}\n' "$CID" > "$A/archive/ask-20200101T000000Z-old.json"
printf '{"state":"resolved"}\n' > "$A/archive/old-resolved.json"
printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20200101T000000Z-expired","mode":"session-scope","emitted_at":"2020-01-01T00:00:00Z"}\n' > "$A/ask-20200101T000000Z-expired.json"
printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20260101T000000Z-fresh","mode":"session-scope","emitted_at":"2026-01-01T00:00:00Z"}\n' > "$A/ask-20260101T000000Z-fresh.json"
printf 'entries:\n  - timestamp: "2020-01-01T00:00:00Z"\n    stage: coding\n    response: "done"\n' > "$GO/.dev/proposals/gc-stage/forge-log.yml"
printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20200101T000000Z-stranded","mode":"stage","slug":"gc-stage","stage":"coding","emitted_at":"2020-01-01T00:01:00Z","stage_binding":{"binding":"unique","pending_timestamp":"2020-01-01T00:00:00Z"}}\n' > "$A/ask-20200101T000000Z-stranded.json"
touch -t $OLD "$A/archive/ask-20200101T000000Z-old.json" "$A/archive/old-resolved.json" "$A/turns/turn.$CID.json" "$A/payloads/turn.$CID.owner.txt"
touch -t $OLD "$A/ask-20200101T000000Z-expired.json" "$A/ask-20200101T000000Z-stranded.json"
HOME="$FHOME" PYTHONPATH="$USERSITE" FORGE_REGISTRY_FILE="$NOREG" FORGE_WATCH_ROOTS_FILE="$WORK/gcov-roots" FORGE_TMUX_LIST="$WORK/gcov.tsv" FORGE_WATCH_CACHE_DIR="$WORK/gcov-c" "$FORGE" gc >/dev/null 2>&1
{ test -f "$A/archive/ask-20200101T000000Z-old.json" && test ! -f "$A/archive/old-resolved.json" \
  && test -f "$A/turns/turn.$CID.json" && test -f "$A/payloads/turn.$CID.owner.txt"; } \
  && ok "T-GC-KEEPS-ASK-ARCHIVE and T-GC-KEEPS-POINTER" || bad "ask archive/pointer swept"
python3 - "$A" <<'PY' && ok "T-GC-ASK-ARCHIVES, T-GC-FRESH-UNTOUCHED, and T-GC-SWEEP-BACKSTOP" || bad "ask gc lifecycle"
import json,pathlib,sys
a=pathlib.Path(sys.argv[1])
expired=json.loads((a/'archive/ask-20200101T000000Z-expired.json').read_text())
stranded=json.loads((a/'archive/ask-20200101T000000Z-stranded.json').read_text())
assert expired['closed']['via']=='gc_expired' and 'answer' not in expired
assert stranded['closed']['stage_evidence']['trigger']=='gc_sweep'
assert (a/'ask-20260101T000000Z-fresh.json').exists()
PY

echo "── T-GC-SWEEP-BACKSTOP: dispatch invokes reconciliation; no ask means no log read ──"
new_root gcdispatch; mkdir -p "$R/.dev/attention" "$R/.dev/proposals/gc-dispatch"
printf 'entries:\n  - timestamp: "2020-01-01T00:00:00Z"\n    stage: coding\n    response: "done"\n' > "$R/.dev/proposals/gc-dispatch/forge-log.yml"
printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20200101T000000Z-gcdispatch","mode":"stage","slug":"gc-dispatch","stage":"coding","emitted_at":"2020-01-01T00:01:00Z","stage_binding":{"binding":"unique","pending_timestamp":"2020-01-01T00:00:00Z"}}\n' > "$R/.dev/attention/ask-20200101T000000Z-gcdispatch.json"
FORGE_TMUX_LIST="$TSV" FORGE_DISPATCH_DRY_RUN=1 FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$WORK/gcdispatch.bridge" \
  "$FORGE" dispatch @forge-x 'gc backstop' --allow-api-billing >/dev/null 2>&1
python3 - "$R/.dev/attention/archive/ask-20200101T000000Z-gcdispatch.json" <<'PY' \
  && ok "T-GC-SWEEP-BACKSTOP via dispatch" || bad "T-GC-SWEEP-BACKSTOP via dispatch"
import json,sys
assert json.load(open(sys.argv[1]))['closed']['stage_evidence']['trigger']=='gc_sweep'
PY
NOASK="$WORK/gc-noask"; mkdir -p "$NOASK/.dev/attention" "$NOASK/.dev/proposals/unreadable/forge-log.yml"
noask_err=$("$FORGE" gc --root "$NOASK" 2>&1); noask_rc=$?
{ [ "$noask_rc" -eq 0 ] && [ -z "$noask_err" ]; } \
  && ok "T-GC-SWEEP-BACKSTOP no top-level ask never opens unreadable log" || bad "gc touched unreadable log rc=$noask_rc: $noask_err"

echo "── T-GC-KEEPS-POINTER: exact records and owned bytes survive; crafted path protects nothing ──"
new_root gcpointer; AP="$R/.dev/attention"; mkdir -p "$AP/archive" "$AP/turns" "$AP/payloads"
PCID=t20260101T000000000000Z-abababab
printf 'raw owner\n' > "$AP/payloads/turn.$PCID.owner.txt"
printf '{"schema":"cc-orchestrator-turn/1","capture_id":"%s","owner_payload":".dev/attention/payloads/turn.%s.owner.txt"}\n' "$PCID" "$PCID" > "$AP/turns/turn.$PCID.json"
printf 'dispatch raw\n' > "$AP/payloads/cc-keep.txt"; printf 'dispatch display\n' > "$AP/payloads/display.cc-keep.txt"
printf '{"schema":"cc-dispatch/1","dispatch_id":"cc-keep","payload_path":".dev/attention/payloads/cc-keep.txt","display_path":".dev/attention/payloads/display.cc-keep.txt"}\n' > "$AP/dispatch-cc-keep.json"
printf 'crafted\n' > "$AP/payloads/crafted.txt"
printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20200101T000000Z-pointer","closed":{"schema":"cc-ask-close/1","via":"terminal_reply","owner_message":{"kind":"terminal_turn","capture_id":"%s","payload":".dev/attention/payloads/crafted.txt"}}}\n' "$PCID" > "$AP/archive/ask-20200101T000000Z-pointer.json"
touch -t $OLD "$AP/archive/ask-20200101T000000Z-pointer.json" "$AP/turns/turn.$PCID.json" "$AP/payloads/turn.$PCID.owner.txt" \
  "$AP/dispatch-cc-keep.json" "$AP/payloads/cc-keep.txt" "$AP/payloads/display.cc-keep.txt" "$AP/payloads/crafted.txt"
"$FORGE" gc --root "$R" >/dev/null 2>&1
{ test -f "$AP/archive/ask-20200101T000000Z-pointer.json" && test -f "$AP/turns/turn.$PCID.json" \
  && test -f "$AP/payloads/turn.$PCID.owner.txt" && test -f "$AP/dispatch-cc-keep.json" \
  && test -f "$AP/payloads/cc-keep.txt" && test -f "$AP/payloads/display.cc-keep.txt" \
  && test -f "$AP/payloads/crafted.txt"; } \
  && ok "T-GC-KEEPS-POINTER: not owned → retained by payloads/ location" || bad "T-GC-KEEPS-POINTER"
NOLIB="$WORK/no-ask-lib"; mkdir -p "$NOLIB/bin"; cp "$FORGE" "$NOLIB/bin/forge"; chmod +x "$NOLIB/bin/forge"
NLROOT="$WORK/gc-no-lib"; mkdir -p "$NLROOT/.dev/attention"
printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20200101T000000Z-nolib","mode":"session-scope","emitted_at":"2020-01-01T00:00:00Z"}\n' > "$NLROOT/.dev/attention/ask-20200101T000000Z-nolib.json"
touch -t $OLD "$NLROOT/.dev/attention/ask-20200101T000000Z-nolib.json"
"$NOLIB/bin/forge" gc --root "$NLROOT" >/dev/null 2>&1
test -f "$NLROOT/.dev/attention/ask-20200101T000000Z-nolib.json" \
  && ok "T-GC-LIB-MISSING" || bad "gc deleted ask without close library"
P=payloads
test -f "$A/$P/display.cc-u.txt" && ok "T-GC-OV-1 unterminated dispatch keeps its exact display copy" || bad "T-GC-OV-1"
test -f "$A/$P/display.cc-t.txt" && ok "T-GC-OV-2 terminated aged dispatch's display copy RETAINED (G2 conversation content)" || bad "T-GC-OV-2"
test -f "$A/$P/display.cc-f.txt" && ok "T-GC-OV-3 a fresh dispatch protects its aged display copy" || bad "T-GC-OV-3"
{ test -f "$A/$P/turn.t20260101T000000000000Z-aaaaaaaa.owner.txt" && test -f "$A/$P/turn.t20260101T000000000000Z-aaaaaaaa.assistant.txt"; } \
  && ok "T-GC-OV-4 a surviving valid turn protects both sides of the exchange" || bad "T-GC-OV-4"
{ test -f "$A/turns/turn.t20250101T000000000000Z-bbbbbbbb.json" && test -f "$A/$P/turn.t20250101T000000000000Z-bbbbbbbb.owner.txt"; } \
  && ok "T-GC-OV-5 an aged turn and its payload are RETAINED (G2 conversation content)" || bad "T-GC-OV-5"
{ test -f "$A/$P/misc-old.txt" && test -f "$A/$P/turn.t20260101T000000000000Z-eeeeeeee.owner.txt"; } \
  && ok "T-GC-OV-6 payloads/ retained by location" || bad "T-GC-OV-6"
{ test -f "$A/$P/display.cc-orphan.txt" && test -f "$A/turns/current.0123456789abcdef.json" && test -f "$A/turns/lock.0123456789abcdef.txt"; } \
  && ok "T-GC-OV-7 payloads/ and turns/ retained by location" || bad "T-GC-OV-7"

echo "── orchestrator-view: registry + recover + watcher isolation ──"
"$FORGE" recover --print-registry > "$WORK/reg-ov.json" 2>/dev/null
python3 - "$WORK/reg-ov.json" <<'PY' && ok "T-REG-OV-1 turn + current schemas registered (scope never, kind, payload refs); dispatch declares display_path" || bad "T-REG-OV-1"
import json, re, sys
recs = {e["schema"]: e for e in json.load(open(sys.argv[1]))["records"]}
t, c, d = recs["cc-orchestrator-turn/1"], recs["cc-orchestrator-current/1"], recs["cc-dispatch/1"]
assert t["scope"] == c["scope"] == "never" and t["event"] is None and t["kind"] == "orchestrator-turn"
assert re.match(t["filename_re"], "turn.t20260101T000000000000Z-aaaaaaaa.json")
assert not re.match(t["filename_re"], "turn.x.json") and not re.match(t["filename_re"], "turn.t20260101T000000000000Z-aaaaaaaa.json.tmp")
assert t["payload_refs"] == ["owner_payload", "assistant_payload"] and "display_path" in d["payload_refs"]
PY
new_root rov
up 0 '{"prompt":"recover isolation"}'; st 0 '{"last_assistant_message":"done"}'
out=$(FORGE_RECOVER_TMUX_STATUS=no-server FORGE_WATCH_TRIGGER=0 "$FORGE" recover --root "$R" --dry-run --json 2>/dev/null)
python3 - "$out" <<'PY' && ok "T-REG-OV-2 recover dry-run over a root with turns/: 0 unknown, no turns/ candidate" || bad "T-REG-OV-2"
import json, sys
r = json.loads(sys.argv[1])["roots"][0]
assert r["unknown"] == [], r["unknown"]
assert not [f for f in r.get("candidate_files", []) if "/turns/" in f or "turn." in f.split("/")[-1]], r.get("candidate_files")
PY
cp "$(ls "$R"/.dev/attention/turns/turn.*.json | head -1)" "$R/.dev/attention/"
out=$(FORGE_RECOVER_TMUX_STATUS=no-server FORGE_WATCH_TRIGGER=0 "$FORGE" recover --root "$R" --dry-run --json 2>/dev/null)
python3 - "$out" <<'PY' && ok "T-REG-OV-3 a stray top-level turn copy is root-scoped (retained), never a crash candidate" || bad "T-REG-OV-3"
import json, sys
r = json.loads(sys.argv[1])["roots"][0]
assert r["unknown"] == [] and not [f for f in r.get("candidate_files", []) if "turn." in f.split("/")[-1]]
PY
rm -f "$R"/.dev/attention/turn.*.json
echo "$R" > "$WORK/wov.roots"; printf 'forge-x\t%s\t$7\t1700000000\n' "$R" > "$WORK/wov.tsv"
wout=$(FORGE_WATCH_ROOTS_FILE="$WORK/wov.roots" FORGE_WATCH_TMUX_LIST="$WORK/wov.tsv" FORGE_WATCH_CACHE_DIR="$WORK/wov-c" FORGE_WATCH_CONFIG_DIR="$WORK/wov-g" \
       "$ROOT/bin/forge-watch" status 2>/dev/null)
python3 - "$wout" <<'PY' && ok "T-WATCH-OV forge-watch status: no finding/row cites turns/ or a turn capture id" || bad "T-WATCH-OV"
import sys
blob = sys.argv[1]
assert "/turns/" not in blob and "cc-orchestrator-turn" not in blob and "orchestrator-current" not in blob
PY

echo "── live activity G1/G2 focused tests ──"
if python3 "$ROOT/tests/forge-cc/test_live_activity.py" -v; then
  ok "T-LA focused live-record, transcript, fail-open and worker-noop cases"
else
  bad "T-LA focused live-record, transcript, fail-open and worker-noop cases"
fi

new_root termclose; mkdir -p "$R/.dev/attention"
python3 - "$R" <<'PY'
import json,pathlib,sys
a=pathlib.Path(sys.argv[1])/'.dev/attention'
base={'schema':'cc-attention/1','event':'ask','variant':'ask','session':'forge-x','root':str(pathlib.Path(sys.argv[1]).resolve()),
      'session_id':'$7','session_created':'1700000000','emitted_at':'2020-01-01T00:00:00Z',
      'emitted_at_precise':'2020-01-01T00:00:00.000000Z','mode':'session-scope','question_snippet':'q'}
(a/'ask-20200101T000000Z-000missingid.json').write_text(json.dumps({**base,
 'role':'orchestrator','pane_index':'0'}))
for aid,role,pane,mode,session in [
 ('ask-20200101T000000Z-orch','orchestrator','0','session-scope','forge-x'),
 ('ask-20200101T000000Z-worker-stage','worker','2','stage','forge-x'),
 ('ask-20200101T000000Z-worker-session','worker','3','session-scope','forge-x'),
 ('ask-20200101T000000Z-session-null','worker','4','session-scope',None)]:
    record={**base,'ask_id':aid,'role':role,'pane_index':pane,'mode':mode,'session':session}
    if mode=='stage': record.update(slug='s',stage='coding',worker='codex-a')
    (a/(aid+'.json')).write_text(json.dumps(record))
PY
term_started=$(python3 -c 'import time; print(time.monotonic_ns())')
hout=$(up termclose '{"prompt":"use the users table"}')
term_finished=$(python3 -c 'import time; print(time.monotonic_ns())')
python3 - "$R" "$hout" "$term_started" "$term_finished" <<'PY' && ok "T-TERM-CLOSE and T-TERM-SPARES-WORKER" || bad "T-TERM-CLOSE/SPARES-WORKER"
import glob,hashlib,json,pathlib,sys
a=pathlib.Path(sys.argv[1])/'.dev/attention'; arch=a/'archive/ask-20200101T000000Z-orch.json'
assert arch.exists() and not (a/'ask-20200101T000000Z-orch.json').exists()
assert (a/'archive/ask-20200101T000000Z-000missingid.json').exists()
for name in ('worker-stage','worker-session','session-null'):
    assert (a/('ask-20200101T000000Z-'+name+'.json')).exists(),name
r=json.loads(arch.read_text()); closed=r['closed']
assert closed['via']=='terminal_reply' and closed['kind']=='answered_in_terminal'
cid=closed['owner_message']['capture_id']; turn=json.loads((a/'turns'/('turn.'+cid+'.json')).read_text())
assert turn['capture_id']==cid
payload=pathlib.Path(sys.argv[1])/closed['owner_message']['payload']
assert payload.exists() and hashlib.sha256(payload.read_bytes()).hexdigest()==closed['owner_message']['payload_sha256']
assert sys.argv[2]=='' and (int(sys.argv[4])-int(sys.argv[3]))/1_000_000_000 < 1.0
assert 'answer' not in r
PY
new_root termnegative; mkdir -p "$R/.dev/attention"
printf '{"schema":"cc-attention/1","event":"ask","variant":"ask","ask_id":"ask-20200101T000000Z-neg","session":"forge-x","root":"%s","session_id":"$7","session_created":"1700000000","pane_index":"0","role":"orchestrator","emitted_at":"2020-01-01T00:00:00Z","emitted_at_precise":"2020-01-01T00:00:00.000000Z","mode":"session-scope"}\n' "$R" > "$R/.dev/attention/ask-20200101T000000Z-neg.json"
up termnegative '{"prompt":"/clear"}' >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-neg.json" && ok "T-TERM-SLASH" || bad "T-TERM-SLASH"
# F-B01: an empty or whitespace-only userpromptsubmit is not a genuine reply and must not close.
up termnegative '{"prompt":""}' >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-neg.json" && ok "T-TERM-BLANK empty prompt does not close" || bad "T-TERM-BLANK empty prompt"
up termnegative '{"prompt":"   "}' >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-neg.json" && ok "T-TERM-BLANK-WS whitespace-only prompt does not close" || bad "T-TERM-BLANK-WS whitespace prompt"
up termnegative '{"prompt":"FORGE_DONE: qa — done"}' >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-neg.json" && ok "T-TERM-INJECTED" || bad "T-TERM-INJECTED"
for marker in 'FORGE_BLOCKED: qa — wait' 'FORGE_PARKED: qa — later'; do
  up termnegative "{\"prompt\":\"$marker\"}" >/dev/null 2>&1
done
python3 - "$R" <<'PY' && ok "T-TERM-INJECTED records additive classification" || bad "T-TERM-INJECTED classification"
import glob,json,pathlib,sys
root=pathlib.Path(sys.argv[1]); turns=[json.load(open(p)) for p in glob.glob(str(root/'.dev/attention/turns/turn.*.json'))]
injected=[r for r in turns if r.get('injected_by')=='forge-bridge']
assert len(injected)==3 and all(r.get('origin')=='terminal' for r in injected)
PY

echo "── T-TERM-PROJECTION-IDENTITY: real hook adds only injected_by ──"
new_root hookdelta
for variant in on off; do
  HD="$WORK/hook-$variant"; mkdir -p "$HD/bin" "$HD/lib"
  cp "$HOOK" "$HD/bin/forge-cc-hook"; cp "$ROOT/lib/forge_ask.py" "$HD/lib/forge_ask.py"
  python3 - "$HD/bin/forge-cc-hook" "$variant" <<'PY'
import pathlib,re,sys
p=pathlib.Path(sys.argv[1]); text=p.read_text()
text=re.sub(r'def now_precise\(\):\n    return [^\n]+',
            "def now_precise():\n    return '2026-01-01T00:00:00.000000Z'",text,count=1)
text=text.replace("""def mint_capture_id():
    # Sub-second UTC stamp + 32 random bits: collision-resistant, filesystem-safe, sortable.
    return ('t' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            + '-' + secrets.token_hex(4))
""","""def mint_capture_id():
    return 't20260101T000000000000Z-12345678'
""",1)
if sys.argv[2]=='off':
    text=text.replace("        if re.match(r'^FORGE_[A-Z_]+: ', prompt.lstrip()):\n            rec['injected_by'] = 'forge-bridge'\n","")
p.write_text(text)
PY
  chmod +x "$HD/bin/forge-cc-hook"
done
delta_on=$(printf '{"prompt":"FORGE_DONE: qa — identical"}' | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$WORK/hook-on/bin/forge-cc-hook" userpromptsubmit)
cp "$R/.dev/attention/turns/turn.t20260101T000000000000Z-12345678.json" "$WORK/hook-on.json"
cp "$R/.dev/attention/payloads/turn.t20260101T000000000000Z-12345678.owner.txt" "$WORK/hook-on.txt"
rm -rf "$R/.dev/attention/turns" "$R/.dev/attention/payloads"; mkdir -p "$R/.dev/attention/turns" "$R/.dev/attention/payloads"
rm -f "$R/.dev/attention/prompt.forge-x.json" "$R/.dev/attention/live."*.json
delta_off=$(printf '{"prompt":"FORGE_DONE: qa — identical"}' | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$WORK/hook-off/bin/forge-cc-hook" userpromptsubmit)
python3 - "$WORK/hook-on.json" "$R/.dev/attention/turns/turn.t20260101T000000000000Z-12345678.json" \
  "$WORK/hook-on.txt" "$R/.dev/attention/payloads/turn.t20260101T000000000000Z-12345678.owner.txt" "$delta_on" "$delta_off" <<'PY' \
  && ok "T-TERM-PROJECTION-IDENTITY real hook only adds injected_by" || bad "real hook additive-key identity"
import json,pathlib,sys
tagged=json.load(open(sys.argv[1])); control=json.load(open(sys.argv[2]))
assert tagged.pop('injected_by')=='forge-bridge' and tagged==control
assert pathlib.Path(sys.argv[3]).read_bytes()==pathlib.Path(sys.argv[4]).read_bytes()
assert sys.argv[5]==sys.argv[6]==''
PY

seed_terminal_case(){
  local aid="$1" sid="${2:-\$7}" created="${3:-1700000000}" emitted="${4:-2020-01-01T00:00:00Z}" precise="${5:-2020-01-01T00:00:00.000000Z}"
  python3 - "$R" "$aid" "$sid" "$created" "$emitted" "$precise" <<'PY'
import json,pathlib,sys
root,aid,sid,created,emitted,precise=sys.argv[1:]
a=pathlib.Path(root)/'.dev/attention'; a.mkdir(parents=True,exist_ok=True)
record={'schema':'cc-attention/1','event':'ask','variant':'ask','ask_id':aid,'session':'forge-x','root':str(pathlib.Path(root).resolve()),
 'session_id':sid,'session_created':created,'pane_index':'0','role':'orchestrator','emitted_at':emitted,
 'emitted_at_precise':precise,'mode':'session-scope'}
(a/(aid+'.json')).write_text(json.dumps(record))
PY
}
new_root termdispatch; seed_terminal_case ask-20200101T000000Z-dispatch
printf '{"schema":"cc-dispatch/1","dispatch_id":"cc-backed","session":"forge-x","root":"%s","target_pane":0,"sender":"seat","session_id":"$7","session_created":"1700000000","dispatched_at":"2026-01-01T00:00:00Z"}\n' "$R" > "$R/.dev/attention/dispatch-cc-backed.json"
up termdispatch '{"prompt":"delivered [dispatch_id:cc-backed]"}' >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-dispatch.json" && ok "T-TERM-DISPATCH" || bad "T-TERM-DISPATCH"

new_root termharness; seed_terminal_case ask-20200101T000000Z-harness
up termharness '{"prompt":"<task-notification><task-id>abc123def456</task-id>done</task-notification>"}' >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-harness.json" && ok "T-TERM-HARNESS" || bad "T-TERM-HARNESS"

new_root termlater; seed_terminal_case ask-20200101T000000Z-later '$7' 1700000000 '2999-01-01T00:00:00Z' '2999-01-01T00:00:00.999999Z'
seed_terminal_case ask-20200101T000000Z-legacy-same '$7' 1700000000 '2999-01-01T00:00:00Z'
python3 - "$R/.dev/attention/ask-20200101T000000Z-legacy-same.json" <<'PY'
import json,pathlib,sys
p=pathlib.Path(sys.argv[1]); record=json.loads(p.read_text()); record.pop('emitted_at_precise',None); p.write_text(json.dumps(record))
PY
up termlater '{"prompt":"reply before ask"}' >/dev/null 2>&1
{ test -f "$R/.dev/attention/ask-20200101T000000Z-later.json" && test -f "$R/.dev/attention/ask-20200101T000000Z-legacy-same.json"; } \
  && ok "T-TERM-LATER-ASK precise and legacy same-second" || bad "T-TERM-LATER-ASK"

new_root terminc; seed_terminal_case ask-20200101T000000Z-inc '$6' 1600000000
up terminc '{"prompt":"reply in reborn session"}' >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-inc.json" && ok "T-TERM-OTHER-INCARNATION" || bad "T-TERM-OTHER-INCARNATION"

new_root termnonexact; seed_terminal_case ask-20200101T000000Z-nonexact
printf '{"prompt":"legacy seam"}' | FORGE_CC_PANE_META="$(printf '0\tforge-x\t%s' "$R")" "$HOOK" userpromptsubmit >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-nonexact.json" && ok "T-TERM-NONEXACT" || bad "T-TERM-NONEXACT"

echo "── T-TERM-LEGACY-PROMPT: closer success/error/missing-lib stays fail-open ──"
for variant in success raises missing; do
  new_root "legacy-$variant"
  control_out=$(up "legacy-$variant" '{"prompt":"same legacy prompt"}')
  cp "$R/.dev/attention/prompt.forge-x.json" "$WORK/legacy-$variant-control.json"
  seed_terminal_case "ask-20200101T000000Z-$variant"
  if [ "$variant" = raises ]; then
    RH="$WORK/raising-hook"; mkdir -p "$RH/bin" "$RH/lib"; cp "$HOOK" "$RH/bin/forge-cc-hook"; chmod +x "$RH/bin/forge-cc-hook"
    printf 'def close(*args, **kwargs):\n    raise RuntimeError("forced closer failure")\n' > "$RH/lib/forge_ask.py"
    legacy_out=$(printf '{"prompt":"same legacy prompt"}' | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$RH/bin/forge-cc-hook" userpromptsubmit 2>&1)
  elif [ "$variant" = missing ]; then
    MH="$WORK/missing-hook/bin"; mkdir -p "$MH"; cp "$HOOK" "$MH/forge-cc-hook"; chmod +x "$MH/forge-cc-hook"
    legacy_out=$(printf '{"prompt":"same legacy prompt"}' | FORGE_CC_PANE_META="$(meta6 0 "$R")" "$MH/forge-cc-hook" userpromptsubmit 2>&1)
  else
    legacy_out=$(up "legacy-$variant" '{"prompt":"same legacy prompt"}' 2>&1)
  fi
  python3 - "$R/.dev/attention/prompt.forge-x.json" "$WORK/legacy-$variant-control.json" "$control_out" "$legacy_out" <<'PY' \
    || bad "T-TERM-LEGACY-PROMPT $variant"
import json,sys
record=json.load(open(sys.argv[1])); control=json.load(open(sys.argv[2])); assert sys.argv[3]==sys.argv[4]==''
assert record['schema']=='cc-attention/1' and record['event']=='userpromptsubmit' and record['variant']=='dispatch-accept'
assert record['prompt_snippet']=='same legacy prompt' and record['prompt_sha256'] and record['capture_id']
assert record['dispatch_id'] is None and record['dispatch_ids']==[]
assert record['session']=='forge-x' and record['session_id']=='$7' and record['session_created']=='1700000000'
keys=('schema','event','variant','dispatch_id','dispatch_ids','prompt_snippet','prompt_sha256',
      'session','root','pane_index','session_id','session_created','capture_id')
assert {k:record.get(k) for k in keys}=={k:control.get(k) for k in keys}
PY
done
ok "T-TERM-LEGACY-PROMPT success/forced-error/missing-lib"
python3 - "$ROOT" <<'PY' && ok "T-INJECT-LOCKSTEP and T-SEND-PANE0-MARKED" || bad "pane-0 injection lockstep"
import pathlib,re,sys
root=pathlib.Path(sys.argv[1]); bridge=(root/'bin/forge-bridge').read_text()
literal_payloads=re.findall(r'tmux send-keys[^\n]*\$ORCH_IDX[^\n]*-l\s+"([^"$][^"]*)"',bridge)
assert literal_payloads and all(value.startswith('FORGE_') for value in literal_payloads),literal_payloads
assert 'local legacy="FORGE_${status}: ${stage}"' in bridge
hook=(root/'bin/forge-cc-hook').read_text()
terminal=hook[hook.index('def close_orchestrator_asks'):hook.index('def turn_stop')]
for token in ("prompt.lstrip().startswith('/')",'backed_dispatch_ids(raw_ids)',"rec.get('injected_by')",
              "ask.get('role') != 'orchestrator'",'emitted_at_precise','session_created','if emitted >= started'):
    assert token in terminal,token
assert '<task-notification>' in hook and "rec['injected_by'] = 'forge-bridge'" in hook
forge=(root/'bin/forge').read_text(); dispatch=forge[forge.index('cmd_dispatch()'):forge.index('cmd_reply()')]
assert 'f"[dispatch_id:{did}] [sha256:{sha[:12]}]"' in dispatch
assert 'oneliner = f"{instr} [dispatch_id:{did}]"' in dispatch
assert '"$FORGE_BRIDGE_BIN" send --target-session "$session" --cross-session' in dispatch
assert '-- claude "$oneliner"' in dispatch
call_re=re.compile(r'(?:~/bin/forge-bridge|"\$FORGE_BRIDGE_BIN")\s+send\b[^\n]*?(?:--\s+)?claude\b[^\n]*')
calls=[]
for base in ('bin','lib','skills'):
    for path in sorted((root/base).rglob('*')):
        if not path.is_file(): continue
        try: logical=path.read_text().replace('\\\n',' ')
        except UnicodeDecodeError: continue
        calls.extend((path.relative_to(root),call) for call in call_re.findall(logical))
assert calls
for path,call in calls:
    if '$oneliner' in call:
        assert path==pathlib.Path('bin/forge'),(path,call)
    else:
        assert re.search(r'\bclaude\s+"FORGE_[A-Z_]+: ',call),(path,call)
PY
echo "── ask lifecycle closure ──"
new_root asklife
mkdir -p "$R/.dev/attention/archive"
before=$(find "$R/.dev/attention" -maxdepth 1 -name 'ask-*.json' | wc -l | tr -d ' ')
for word in list help ls status close -h; do
  rc=0; out=$(TMUX_SESSION=forge-x FORGE_BRIDGE_BIN="$STUB" "$FORGE" ask --root "$R" --session-scope "$word" 2>&1) || rc=$?
  { [ "$rc" -eq 2 ] && printf '%s' "$out" | grep -q 'forge asks list'; } || bad "T-ASK-BAREWORD $word"
done
after=$(find "$R/.dev/attention" -maxdepth 1 -name 'ask-*.json' | wc -l | tr -d ' ')
[ "$before" = "$after" ] && ok "T-ASK-BAREWORD creates no ask" || bad "T-ASK-BAREWORD wrote an ask"
blank_rc=0; blank_out=$(TMUX_SESSION=forge-x FORGE_BRIDGE_BIN="$STUB" "$FORGE" ask --root "$R" --session-scope '  ' 2>&1) || blank_rc=$?
{ [ "$blank_rc" -ne 0 ] && printf '%s' "$blank_out" | grep -q 'ask requires a question'; } \
  && ok "T-ASK-BLANK keeps the missing-question error" || bad "T-ASK-BLANK rc=$blank_rc: $blank_out"
"$FORGE" --help | grep -q 'forge gc' && ok "T-ASK-HELP keeps gc" || bad "T-ASK-HELP lost gc"
TMUX_SESSION=forge-x FORGE_BRIDGE_BIN="$STUB" "$FORGE" ask --root "$R" --session-scope 'q?' >/dev/null 2>&1 \
  && ok "T-ASK-QMARK-OK" || bad "T-ASK-QMARK-OK"
TMUX_SESSION=forge-x FORGE_BRIDGE_BIN="$STUB" "$FORGE" ask --root "$R" --session-scope 'which route' >/dev/null 2>&1 \
  && ok "T-ASK-FAILOPEN valid multi-word question" || bad "T-ASK-FAILOPEN"
listout=$("$FORGE" asks list --root "$R" --json 2>&1); rc=$?
python3 - "$listout" <<'PY' && ok "T-ASKS-LIST json lists open asks" || bad "T-ASKS-LIST"
import json,sys
rows=json.loads(sys.argv[1]); assert len(rows)==2 and all(r['ask_id'].startswith('ask-') for r in rows)
PY
ASK=$(python3 - "$R" <<'PY'
import glob,json,sys
p=sorted(glob.glob(sys.argv[1]+'/.dev/attention/ask-*.json'))[0]; print(json.load(open(p))['ask_id'])
PY
)
"$FORGE" asks dismiss "$ASK" --root "$R" --by cli --viewer-session forge-x --request-id r1 --reason settled >/dev/null \
  && python3 - "$R" "$ASK" <<'PY' && ok "T-ASKS-DISMISS archives and records" || bad "T-ASKS-DISMISS"
import json,sys
r=json.load(open(sys.argv[1]+'/.dev/attention/archive/'+sys.argv[2]+'.json'))
assert r['closed']['via']=='cli_dismiss' and r['closed']['request_id']=='r1' and 'answer' not in r
PY
new_root stagebinding; mkdir -p "$R/.dev/proposals/bind"
printf 'entries:\n  - timestamp: "2026-01-01T00:00:00Z"\n    stage: coding\n    session: forge-a\n    to: codex-a\n    response: null\n  - timestamp: "2026-01-01T00:01:00Z"\n    stage: coding\n    session: forge-b\n    to: codex-a\n    response: null\n' > "$R/.dev/proposals/bind/forge-log.yml"
TMUX_SESSION=forge-a FORGE_BRIDGE_BIN="$STUB" "$FORGE" ask --root "$R" --slug bind --stage coding --worker codex-a 'which route?' >/dev/null 2>&1
env -u TMUX_SESSION FORGE_BRIDGE_BIN="$STUB" "$FORGE" ask --root "$R" --slug bind --stage coding --worker codex-a 'which owner?' >/dev/null 2>&1
python3 - "$R" <<'PY' && ok "T-ASK-STAGE-BINDING and T-ASK-STAGE-BINDING-XSESSION" || bad "stage binding"
import glob,json,sys
rows=[json.load(open(p)) for p in glob.glob(sys.argv[1]+'/.dev/attention/ask-*.json')]
owned=next(r for r in rows if r.get('session')=='forge-a'); unowned=next(r for r in rows if not r.get('session'))
assert owned['mode']=='stage' and owned['stage_binding']=={
  'binding':'unique','pending_timestamp':'2026-01-01T00:00:00Z','session':'forge-a','to':'codex-a'}
assert unowned['mode']=='stage' and unowned['stage_binding']['binding']=='ambiguous'
assert unowned['stage_binding']['candidates']==['2026-01-01T00:00:00Z','2026-01-01T00:01:00Z']
PY
new_root asksclose; mkdir -p "$R/.dev/attention/payloads" "$WORK/fake-tmux-bin"
cat > "$WORK/fake-tmux-bin/tmux" <<'SH'
#!/bin/bash
printf '%s\tforge-x\t%s\t5\t$7\t1700000000\n' "${FAKE_PANE:-0}" "${FAKE_ROOT:?}"
SH
chmod +x "$WORK/fake-tmux-bin/tmux"
python3 - "$R" <<'PY'
import json,pathlib,sys
a=pathlib.Path(sys.argv[1])/'.dev/attention'
base={'schema':'cc-attention/1','event':'ask','variant':'ask','session':'forge-x','root':sys.argv[1],
 'session_id':'$7','session_created':'1700000000','pane_index':'0','role':'orchestrator',
 'emitted_at':'2020-01-01T00:00:00Z','mode':'session-scope'}
for suffix in ('own','auth','pointer','app'):
 (a/('ask-20200101T000000Z-'+suffix+'.json')).write_text(json.dumps({**base,'ask_id':'ask-20200101T000000Z-'+suffix}))
(a/'dispatch-d1.json').write_text(json.dumps({'schema':'cc-dispatch/1','dispatch_id':'d1','sender':'seat','session':'forge-x','dispatched_at':'2020-01-01T00:01:00Z'}))
(a/'payloads/d1.txt').write_text('owner chose B')
PY
env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 \
  "$FORGE" asks close ask-20200101T000000Z-own --root "$R" --note 'owner chose B' >/dev/null 2>&1; close_rc=$?
env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 \
  "$FORGE" asks close ask-20200101T000000Z-own --root "$R" --note repeat >/dev/null 2>&1; repeat_rc=$?
unknown_out=$(env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 \
  "$FORGE" asks close ask-missing --root "$R" --note none 2>&1); unknown_rc=$?
case "$unknown_out" in
  *"closed by"*) bad "T-ASKS-CLOSE-UNKNOWN-WORDING says 'closed by' for an id that was never closed: $unknown_out" ;;
  "UNKNOWN: ask-missing"*) ok "T-ASKS-CLOSE-UNKNOWN-WORDING" ;;
  *) bad "T-ASKS-CLOSE-UNKNOWN-WORDING unexpected: $unknown_out" ;;
esac
env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 \
  "$FORGE" asks close ../bad --root "$R" --note bad >/dev/null 2>&1; bad_rc=$?
env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" FAKE_PANE=1 TMUX_PANE=%1 "$FORGE" asks close ask-20200101T000000Z-auth --root "$R" --note no >/dev/null 2>&1; auth_rc=$?
env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 \
  "$FORGE" asks close ask-20200101T000000Z-pointer --root "$R" --note 'app reply' --dispatch d1 >/dev/null 2>&1; pointer_rc=$?
APP_BL="$WORK/app-message.bridge"; : > "$APP_BL"
FORGE_TMUX_LIST="$TSV" FORGE_BRIDGE_BIN="$STUB" BRIDGE_LOG="$APP_BL" \
  "$FORGE" dispatch @forge-x "$(printf 'owner chose the indexed route\nrecord this ruling')" --allow-api-billing --sender seat >/dev/null 2>&1
grep -q 'send' "$APP_BL" || bad "T-APP-MESSAGE-CLOSE-FLOW dispatch was not delivered to bridge"
APP_DID=$(python3 - "$R" <<'PY'
import glob,json,sys
rows=[json.load(open(p)) for p in glob.glob(sys.argv[1]+'/.dev/attention/dispatch-*.json')]
print(next(r['dispatch_id'] for r in rows if r.get('dispatch_id')!='d1'))
PY
)
up asksclose "{\"prompt\":\"owner chose indexed [dispatch_id:$APP_DID]\"}" >/dev/null 2>&1
test -f "$R/.dev/attention/ask-20200101T000000Z-app.json" || bad "T-APP-MESSAGE-CLOSE-FLOW dispatch-origin turn auto-closed ask"
env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 \
  "$FORGE" asks close ask-20200101T000000Z-app --root "$R" --note 'owner chose indexed' --dispatch "$APP_DID" >/dev/null 2>&1; app_rc=$?
python3 - "$R" "$ROOT" "$close_rc" "$repeat_rc" "$unknown_rc" "$bad_rc" "$auth_rc" "$pointer_rc" "$app_rc" "$APP_DID" <<'PY' \
  && ok "T-ASKS-CLOSE, T-ASKS-CLOSE-AUTH, T-ASKS-CLOSE-POINTER, and T-APP-MESSAGE-CLOSE-FLOW" || bad "asks close/app flow"
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]); repo=pathlib.Path(sys.argv[2]); codes=list(map(int,sys.argv[3:10])); did=sys.argv[10]
assert codes==[0,3,4,2,2,0,0],codes
a=root/'.dev/attention'; own=json.loads((a/'archive/ask-20200101T000000Z-own.json').read_text())
pointer=json.loads((a/'archive/ask-20200101T000000Z-pointer.json').read_text())
app=json.loads((a/'archive/ask-20200101T000000Z-app.json').read_text())
assert own['closed']['via']=='asker_close' and own['closed']['note']=='owner chose B' and 'answer' not in own
assert (a/'ask-20200101T000000Z-auth.json').exists()
assert pointer['closed']['owner_message']['kind']=='dispatch' and pointer['closed']['owner_message']['dispatch_id']=='d1'
assert pointer['closed']['owner_message']['payload_sha256'] and 'answer' not in pointer
assert app['closed']['owner_message']['dispatch_id']==did and app['closed']['owner_message']['payload_sha256']
assert 'answer' not in app
turns=[json.load(open(p)) for p in (a/'turns').glob('turn.*.json')]
assert any(t.get('origin')=='dispatch' and did in (t.get('dispatch_ids') or []) for t in turns)
sys.path.insert(0,str(repo/'web/backend/src'))
from forge_web.readers import open_asks
assert not any(r.get('ask_id')=='ask-20200101T000000Z-app' for r in open_asks(str(root),'forge-x',1700000000))
PY
python3 - "$ROOT" <<'PY' && ok "T-NO-UNRECORDED-ASK-REMOVAL and T-NO-PHANTOM-ANSWER-ALL" || bad "ask close static audit"
import pathlib,re,sys
root=pathlib.Path(sys.argv[1]); files=[root/'bin/forge',root/'bin/forge-bridge',root/'bin/forge-cc-hook',root/'lib/forge_ask.py']
for p in files:
    text=p.read_text(); assert not re.search(r'(unlink|os\.remove|rm -f).*ask-\*',text),p
lib=(root/'lib/forge_ask.py').read_text(); assert all(x not in lib for x in ('["answer"]','["answer_sha256"]','["answered_at"]'))
forge=(root/'bin/forge').read_text(); asks=forge[forge.index('cmd_asks()'):forge.index('# ── ask (mini-spec 3)')]
for text in (lib,forge,(root/'bin/forge-bridge').read_text(),(root/'bin/forge-cc-hook').read_text()):
    assert 'os.remove(src)' not in text and 'os.unlink(src)' not in text and '.unlink(src)' not in text
assert not re.search(r'find\s+"?\$adir"?[^\n]*-maxdepth\s+1[^\n]*ask-[^\n]*-delete',forge)
assert not re.search(r'rm\s+-[^\n]*(?:\$src|\$\{src\})',forge)
for token in ('only the asker may close this question','session-less ask: use Dismiss',
              'dispatch evidence does not answer this ask','turn evidence does not answer this ask',
              "{'CLOSED':0,'ALREADY_CLOSED':3,'UNKNOWN':4,'REFUSED':2}",'fire_watch_check'):
    assert token in asks,token
answer=forge[forge.index('# ── answer lifecycle'):forge.index("        IFS=$'\\t' read -r ans_mode")]
assert answer.index('rec["answered_at"]') < answer.index('rec["closed"]') < answer.index('os.replace(_atmp, arch)')
assert 'except Exception as ex:' in answer and 'recorded without close metadata' in answer
PY

echo "── T-ASKS-CLOSE-AUTH/POINTER and T-ASKS-DISMISS exhaustive guards ──"
new_root askguards; mkdir -p "$R/.dev/attention/turns" "$R/.dev/attention/payloads" "$R/.dev/forge-tmp/callbacks"
python3 - "$R" <<'PY'
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]); a=root/'.dev/attention'
base={'schema':'cc-attention/1','event':'ask','variant':'ask','root':str(root.resolve()),
 'session':'forge-x','session_id':'$7','session_created':'1700000000','pane_index':'0',
 'role':'orchestrator','emitted_at':'2020-01-01T00:01:00Z','mode':'session-scope'}
rows={
 'other-session':{**base,'session':'forge-y'}, 'session-null':{**base,'session':None},
 'old-inc':{**base,'session_id':'$6','session_created':'1600000000'},
 'nonseat':base, 'dispatch-invalid':base, 'dispatch-missing':base,
 'turn-invalid':base, 'turn-missing':base, 'turn-injected':base, 'turn-other':base, 'turn-before':base,
 'dismiss-own':base, 'dismiss-null':{**base,'session':None},
 'dismiss-other':{**base,'session':'forge-y'},
 'dismiss-stage':{**base,'mode':'stage','slug':'s','stage':'coding'}}
for suffix,record in rows.items():
 aid='ask-20200101T000000Z-'+suffix; (a/(aid+'.json')).write_text(json.dumps({**record,'ask_id':aid}))
(a/'dispatch-nonseat.json').write_text(json.dumps({'schema':'cc-dispatch/1','dispatch_id':'nonseat',
 'sender':'worker','session':'forge-x','dispatched_at':'2020-01-01T00:02:00Z'}))
(a/'payloads/nonseat.txt').write_text('not owner evidence')
(a/'dispatch-missing.json').write_text(json.dumps({'schema':'cc-dispatch/1','dispatch_id':'missing',
 'sender':'seat','session':'forge-x','dispatched_at':'2020-01-01T00:02:00Z'}))
turnbase={'schema':'cc-orchestrator-turn/1','origin':'terminal','session':'forge-x','session_id':'$7',
 'session_created':'1700000000','started_at':'2020-01-01T00:02:00Z','prompt_sha256':'p'}
for cid,extra in [('t20200101T000200000000Z-11111111',{'injected_by':'forge-bridge'}),
 ('t20200101T000200000000Z-22222222',{'session':'forge-y'}),
 ('t20200101T000000000000Z-33333333',{'started_at':'2020-01-01T00:00:00Z'})]:
 payload='payloads/turn.'+cid+'.owner.txt'; (a/payload).write_text('words')
 (a/'turns'/('turn.'+cid+'.json')).write_text(json.dumps({**turnbase,**extra,'capture_id':cid,'owner_payload':payload}))
missing='t20200101T000200000000Z-44444444'
(a/'turns'/('turn.'+missing+'.json')).write_text(json.dumps({**turnbase,'capture_id':missing,
 'owner_payload':'payloads/turn.'+missing+'.owner.txt'}))
cb=root/'.dev/forge-tmp/callbacks/s.coding.BLOCKED.json'; cb.write_text('{"status":"BLOCKED"}\n')
PY
guard_rcs=""
for spec in \
  'ask-20200101T000000Z-other-session --note no' \
  'ask-20200101T000000Z-session-null --note no' \
  'ask-20200101T000000Z-old-inc --note no' \
  'ask-20200101T000000Z-nonseat --note no --dispatch nonseat' \
  'ask-20200101T000000Z-dispatch-invalid --note no --dispatch ../bad' \
  'ask-20200101T000000Z-dispatch-missing --note no --dispatch missing' \
  'ask-20200101T000000Z-turn-invalid --note no --owner-turn ../bad' \
  'ask-20200101T000000Z-turn-missing --note no --owner-turn t20200101T000200000000Z-44444444' \
  'ask-20200101T000000Z-turn-injected --note no --owner-turn t20200101T000200000000Z-11111111' \
  'ask-20200101T000000Z-turn-other --note no --owner-turn t20200101T000200000000Z-22222222' \
  'ask-20200101T000000Z-turn-before --note no --owner-turn t20200101T000000000000Z-33333333'; do
  set -- $spec; rc=0
  env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 \
    "$FORGE" asks close "$@" --root "$R" >/dev/null 2>&1 || rc=$?
  guard_rcs="$guard_rcs $rc"
done
refused_out=$(env PATH="$WORK/fake-tmux-bin:$PATH" FAKE_ROOT="$R" TMUX_PANE=%1 \
  "$FORGE" asks close ask-20200101T000000Z-other-session --note no --root "$R" 2>&1) || true
before_cb=$(shasum -a 256 "$R/.dev/forge-tmp/callbacks/s.coding.BLOCKED.json" | awk '{print $1}')
for suffix in own null other; do
  "$FORGE" asks dismiss "ask-20200101T000000Z-dismiss-$suffix" --root "$R" --by app \
    --viewer-session viewer-x --request-id "req-$suffix" --reason settled >/dev/null 2>&1 || bad "dismiss $suffix"
done
stage_out=$("$FORGE" asks dismiss ask-20200101T000000Z-dismiss-stage --root "$R" --by app \
  --viewer-session viewer-x --request-id req-stage --reason settled 2>&1) || bad "dismiss stage"
after_cb=$(shasum -a 256 "$R/.dev/forge-tmp/callbacks/s.coding.BLOCKED.json" | awk '{print $1}')
python3 - "$R" "$guard_rcs" "$before_cb" "$after_cb" "$stage_out" "$refused_out" <<'PY' \
  && ok "T-ASKS-CLOSE-AUTH/POINTER and T-ASKS-DISMISS exhaustive" || bad "ask guard/dismiss exhaustive"
import json,pathlib,sys
root=pathlib.Path(sys.argv[1]); assert [int(v) for v in sys.argv[2].split()]==[2]*11
assert sys.argv[3]==sys.argv[4]
assert 'stays blocked' in sys.argv[5]
assert 'REFUSED: ask-20200101T000000Z-other-session — only the asker may close this question' in sys.argv[6]
assert 'closed by only the asker' not in sys.argv[6]
for suffix,ask_session in [('own','forge-x'),('null',None),('other','forge-y'),('stage','forge-x')]:
 r=json.loads((root/'.dev/attention/archive'/('ask-20200101T000000Z-dismiss-'+suffix+'.json')).read_text())
 assert r['closed']['via']=='app_dismiss' and r['closed']['ask_session']==ask_session
 assert r['closed']['actor']['session']=='viewer-x' and r['closed']['request_id']=='req-'+suffix
PY

echo "── T-ASKS-LIST archived control and empty root ──"
LISTROOT="$WORK/list-controls"; mkdir -p "$LISTROOT/.dev/attention/archive" "$LISTROOT/.claude"
printf 'project: test\n' > "$LISTROOT/.claude/forge-project.yml"
printf '{"ask_id":"ask-open","role":"worker","mode":"session-scope"}\n' > "$LISTROOT/.dev/attention/ask-open.json"
printf '{"ask_id":"ask-closed","closed":{"via":"cli_dismiss"}}\n' > "$LISTROOT/.dev/attention/archive/ask-closed.json"
list_text=$("$FORGE" asks list --root "$LISTROOT")
{ printf '%s' "$list_text" | grep -q 'ask-open' && ! printf '%s' "$list_text" | grep -q 'ask-closed'; } \
  && ok "T-ASKS-LIST excludes archive" || bad "T-ASKS-LIST archive control"
EMPTYROOT="$WORK/list-empty"; mkdir -p "$EMPTYROOT/.dev/attention" "$EMPTYROOT/.claude"; printf 'project: test\n' > "$EMPTYROOT/.claude/forge-project.yml"
[ "$("$FORGE" asks list --root "$EMPTYROOT")" = 'no open questions' ] && ok "T-ASKS-LIST empty" || bad "T-ASKS-LIST empty"

echo "── T-ASK-FAILOPEN: preserve baseline rc and warning prefixes ──"
BASEKIT="$WORK/baseline-1768277"; mkdir -p "$BASEKIT/bin"
git -C "$ROOT" show 1768277:bin/forge > "$BASEKIT/bin/forge"; chmod +x "$BASEKIT/bin/forge"
failopen_run(){
  local binary="$1" root="$2" kind="$3" err="$4" rc=0
  case "$kind" in
    bridge)
      mkdir -p "$root/.dev/proposals/failopen"
      printf 'entries:\n  - timestamp: "2026-01-01T00:00:00Z"\n    stage: coding\n    to: codex-a\n    response: null\n' > "$root/.dev/proposals/failopen/forge-log.yml"
      TMUX_SESSION=forge-x FORGE_BRIDGE_BIN=/bin/false "$binary" ask --root "$root" --slug failopen --stage coding --worker codex-a 'which route' >/dev/null 2>"$err" || rc=$? ;;
    unwritable)
      mkdir -p "$root/.dev/attention"; chmod 500 "$root/.dev/attention"
      TMUX_SESSION=forge-x FORGE_BRIDGE_BIN=/bin/true "$binary" ask --root "$root" --session-scope 'which route' >/dev/null 2>"$err" || rc=$? ;;
    notmux)
      env -u TMUX_SESSION -u TMUX -u TMUX_PANE FORGE_BRIDGE_BIN=/bin/true "$binary" ask --root "$root" 'which route' >/dev/null 2>"$err" || rc=$? ;;
  esac
  printf '%s' "$rc"
}
for kind in bridge unwritable notmux; do
  broot="$WORK/failopen-base-$kind"; croot="$WORK/failopen-candidate-$kind"
  mkdir -p "$broot" "$croot"; git -C "$broot" init -q; git -C "$croot" init -q
  brc=$(failopen_run "$BASEKIT/bin/forge" "$broot" "$kind" "$WORK/failopen-base-$kind.err")
  crc=$(failopen_run "$FORGE" "$croot" "$kind" "$WORK/failopen-candidate-$kind.err")
  bprefix=$(sed -n '1,2p' "$WORK/failopen-base-$kind.err" | sed -E "s#$broot#<root>#g; s/ask-[A-Za-z0-9._-]+/<ask>/g")
  cprefix=$(sed -n '1,2p' "$WORK/failopen-candidate-$kind.err" | sed -E "s#$croot#<root>#g; s/ask-[A-Za-z0-9._-]+/<ask>/g")
  if [ "$kind" = unwritable ]; then
    bprefix=$(tail -1 "$WORK/failopen-base-$kind.err"; grep -o '^[A-Za-z]*Error' "$WORK/failopen-base-$kind.err")
    cprefix=$(tail -1 "$WORK/failopen-candidate-$kind.err"; grep -o '^[A-Za-z]*Error' "$WORK/failopen-candidate-$kind.err")
  fi
  { { [ "$kind" = unwritable ] || [ "$brc" -eq 0 ]; } \
    && [ "$crc" = "$brc" ] && [ "$cprefix" = "$bprefix" ]; } \
    && ok "T-ASK-FAILOPEN $kind" || bad "T-ASK-FAILOPEN $kind base=$brc candidate=$crc"
done
echo "═══ PASS: $PASS  FAIL: $FAIL ═══"; [ "$FAIL" -eq 0 ]
