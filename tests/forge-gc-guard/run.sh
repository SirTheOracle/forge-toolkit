#!/bin/bash
# cc-thread-from-session-transcript G1 proof: under FORGE_TEST_SANDBOX, gc / dispatch / recover
# refuse (rc 65) any root, link, destination or truncation target that resolves outside the sandbox,
# and change nothing outside it. Every input is scratch: S (the sandbox) and D (decoys, outside S),
# stub bridge, stub launchctl, scratch HOME/registry/watch-roots/tmux seam/watch cache/recover state.
# Runs FIRST in tests/run.sh; prints GUARD PROOF OK. Any failure prints "FAIL: G.n" and exits 1.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
FORGE="$ROOT/bin/forge"
BASE_SHA=046d53b
USERSITE="$(python3 -c 'import site; print(site.getusersitepackages())')"
REALPY="$(python3 -c 'import sys; print(sys.executable)')"
S="$(mktemp -d "${TMPDIR:-/tmp}/fgg-s.XXXXXX")"; S="$(cd "$S" && pwd -P)"
D="$(mktemp -d "${TMPDIR:-/tmp}/fgg-d.XXXXXX")"; D="$(cd "$D" && pwd -P)"
DP="$(mktemp -d "${TMPDIR:-/tmp}/fgg-p.XXXXXX")"; DP="$(cd "$DP" && pwd -P)"   # case 18(i) decoy project
C="$(mktemp -d "${TMPDIR:-/tmp}/fgg-c.XXXXXX")"; C="$(cd "$C" && pwd -P)"     # D-copies for vector proofs
trap 'rm -rf "$S" "$D" "$DP" "$C"' EXIT
case "$D/" in "$S/"*) echo "FAIL: G.setup D inside S"; exit 1 ;; esac
fail(){ echo "FAIL: $1"; exit 1; }
OLD=202001010000

# ── scratch environment (exported for every run) ────────────────────────────────────────────
mkdir -p "$S/home" "$S/stubbin" "$S/wc"
: > "$S/reg-empty.yml"; : > "$S/wr-empty"; : > "$S/tmux-empty.tsv"
export HOME="$S/home" PYTHONPATH="$USERSITE" FORGE_TEST_SANDBOX="$S" FORGE_WATCH_TRIGGER=0
export FORGE_REGISTRY_FILE="$S/reg-empty.yml" FORGE_WATCH_ROOTS_FILE="$S/wr-empty"
export FORGE_TMUX_LIST="$S/tmux-empty.tsv" FORGE_WATCH_CACHE_DIR="$S/wc"
export FORGE_RECOVER_STATE_FILE="$S/recover-state.json" FORGE_RECOVER_TMUX_STATUS=no-server
export FORGE_RECOVER_VERIFY_SLEEP=0 FORGE_RECOVER_VERIFY_RETRIES=1
cat > "$S/stubbin/forge-bridge-stub" <<SH
#!/bin/bash
printf '%s\n' "\$*" >> "$S/bridge.log"
printf 'PWD=%s\n' "\$PWD" >> "$S/bridge.log"
touch "$S/bridge-called"
exit 0
SH
cat > "$S/stubbin/launchctl" <<SH
#!/bin/bash
touch "$S/launchctl-called"
exit 0
SH
chmod +x "$S/stubbin/forge-bridge-stub" "$S/stubbin/launchctl"
export FORGE_BRIDGE_BIN="$S/stubbin/forge-bridge-stub" PATH="$S/stubbin:$PATH"

# ── base binary (vector proofs only; missing object = FAIL) ──────────────────────────────────
mkdir -p "$S/base/bin"
git -C "$ROOT" show "$BASE_SHA:bin/forge" > "$S/base/bin/forge" 2>/dev/null || fail "G.setup base object $BASE_SHA:bin/forge missing"
chmod +x "$S/base/bin/forge"; ln -s "$ROOT/lib" "$S/base/lib"
BASE="$S/base/bin/forge"

# ── fixtures ─────────────────────────────────────────────────────────────────────────────────
aged(){ touch -t "$OLD" "$@"; }
mkdecoy(){   # a decoy root: git repo with aged status, a terminated dispatch, a payload, an expired ask
  local r="$1"; mkdir -p "$r/.dev/attention/payloads"; git -C "$r" init -q 2>/dev/null
  local a="$r/.dev/attention"
  echo '{}' > "$a/stop-old.json"
  echo '{"schema":"cc-dispatch/1","dispatch_id":"cc-x"}' > "$a/dispatch-cc-x.json"
  echo r > "$a/payloads/response.cc-x.txt"; echo m > "$a/payloads/misc.txt"
  printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20200101T000000Z-dexp","mode":"session-scope","session":"dec","emitted_at":"2020-01-01T00:00:00Z"}\n' > "$a/ask-20200101T000000Z-dexp.json"
  aged "$a/stop-old.json" "$a/dispatch-cc-x.json" "$a/payloads/response.cc-x.txt" "$a/payloads/misc.txt" "$a/ask-20200101T000000Z-dexp.json"
}
mkroot(){    # a sandbox root (not a git repo): one aged status file, one fresh
  local r="$1"; rm -rf "$r"; mkdir -p "$r/.dev/attention/payloads"
  echo '{}' > "$r/.dev/attention/stop-old.json"; aged "$r/.dev/attention/stop-old.json"
  echo '{}' > "$r/.dev/attention/stop-fresh.json"
}
mkbig(){ dd if=/dev/zero of="$1" bs=1048576 count=11 2>/dev/null; }
tgt(){ mkdir -p "$1"; echo '{}' > "$1/stop-old.json"; aged "$1/stop-old.json"; }

for n in repoA repoB repoC repoE "repoD "; do mkdecoy "$D/$n"; done
tgt "$D/devX/attention"; for n in attX archX turnsX payX tmpX cbX subX xX archY archZ cbarch cb; do tgt "$D/$n"; done
mkdir -p "$D/payY" "$D/wc"; mkbig "$D/wc/launchd.out"; mkbig "$D/big.log"; mkbig "$D/big2.log"
echo ev > "$D/ev.log"
for n in lockfile lockfile3 lockfile4 lockfile5 x; do echo "lock-bytes-$n" > "$D/$n"; done
# worktree vector (case 3): a sandbox primary with a linked worktree in D
mkdir -p "$S/prim"; git -C "$S/prim" init -q; echo p > "$S/prim/f"
git -C "$S/prim" add f; git -C "$S/prim" -c user.name=t -c user.email=t@t.invalid commit -qm p
git -C "$S/prim" worktree add -q "$D/wt" 2>/dev/null || fail "G.setup worktree add"
mkdir -p "$D/wt/.dev/attention"; echo '{}' > "$D/wt/.dev/attention/stop-old.json"; aged "$D/wt/.dev/attention/stop-old.json"

snapD(){ ( cd "$D" && find . -print | LC_ALL=C sort
           find . -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum
           find . -type l -print | LC_ALL=C sort | while IFS= read -r l; do printf '%s -> %s\n' "$l" "$(readlink "$l")"; done ); }
SNAP0="$(snapD)"
intact(){ [ "$(snapD)" = "$SNAP0" ] || fail "$1: decoy tree D changed"; }

# want <case> <rc> <stderr substring or -> <cmd...>
want(){ local c="$1" w="$2" why="$3"; shift 3; local rc=0
  "$@" >"$S/out" 2>"$S/err" || rc=$?
  [ "$rc" = "$w" ] || fail "$c: rc=$rc want $w: $(head -c 600 "$S/err")"
  [ "$why" = - ] || grep -qF -- "$why" "$S/err" || fail "$c: stderr lacks '$why': $(head -c 600 "$S/err")"; }
not65(){ local c="$1"; shift; local rc=0
  "$@" >"$S/out" 2>"$S/err" || rc=$?
  [ "$rc" != 65 ] || fail "$c: refused (65): $(head -c 600 "$S/err")"; }
nobridge(){ [ ! -e "$S/bridge-called" ] || fail "$1: bridge stub was called"; }
reset_bridge(){ rm -f "$S/bridge-called" "$S/bridge.log"; }
F(){ "$FORGE" "$@"; }
reg1(){ printf 'repos:\n  d:\n    path: "%s"\n' "$1" > "$S/reg1.yml"; }

# ── 1. registry decoy refused before any root is swept ───────────────────────────────────────
mkroot "$S/r1"; reg1 "$D/repoA"; printf '%s\n' "$S/r1" > "$S/wr1"
want G.1 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" env FORGE_REGISTRY_FILE="$S/reg1.yml" FORGE_WATCH_ROOTS_FILE="$S/wr1" "$FORGE" gc
grep -qF "$D/repoA" "$S/err" || fail "G.1: refusal does not name $D/repoA"
intact G.1; test -f "$S/r1/.dev/attention/stop-old.json" || fail "G.1: S/r1 swept before the refusal"

# ── 2. watch-roots decoy; tmux-seam decoy ────────────────────────────────────────────────────
printf '%s\n' "$D/repoB" > "$S/wr2"
want G.2a 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" env FORGE_WATCH_ROOTS_FILE="$S/wr2" "$FORGE" gc
grep -qF "$D/repoB" "$S/err" || fail "G.2a: refusal does not name repoB"; intact G.2a
printf 'x\t%s\n' "$D/repoC" > "$S/t2.tsv"
want G.2b 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" env FORGE_TMUX_LIST="$S/t2.tsv" "$FORGE" gc
grep -qF "$D/repoC" "$S/err" || fail "G.2b: refusal does not name repoC"; intact G.2b

# ── 3. worktree vector ───────────────────────────────────────────────────────────────────────
reg1 "$S/prim"
want G.3 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" env FORGE_REGISTRY_FILE="$S/reg1.yml" "$FORGE" gc
grep -qF "$D/wt" "$S/err" || fail "G.3: refusal does not name the worktree"; intact G.3

# ── 4. positive control ──────────────────────────────────────────────────────────────────────
mkroot "$S/r1"; mkroot "$S/r2"; printf '%s\n%s\n' "$S/r1" "$S/r2" > "$S/wr4"
want G.4 0 - env FORGE_WATCH_ROOTS_FILE="$S/wr4" "$FORGE" gc
for r in r1 r2; do
  test ! -f "$S/$r/.dev/attention/stop-old.json" || fail "G.4: aged status kept in $r"
  test -f "$S/$r/.dev/attention/stop-fresh.json" || fail "G.4: fresh status deleted in $r"
done

# ── 5. rooted decoy ──────────────────────────────────────────────────────────────────────────
want G.5 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" F gc --root "$D/repoA"; intact G.5

# ── 6. links under .dev ──────────────────────────────────────────────────────────────────────
expired_ask(){ printf '{"schema":"cc-attention/1","event":"ask","ask_id":"%s","mode":"session-scope","emitted_at":"2020-01-01T00:00:00Z"}\n' "$2" > "$1/$2.json"; aged "$1/$2.json"; }
n=0
plant(){   # plant <root> <rel> <target>: fresh S root, then the link
  local r="$1" rel="$2" t="$3"; mkroot "$r"
  case "$rel" in .dev) rm -rf "$r/.dev" ;; .dev/attention) rm -rf "$r/.dev/attention" ;; esac
  mkdir -p "$(dirname "$r/$rel")"; rm -rf "${r:?}/$rel"; ln -s "$t" "$r/$rel"; }
for spec in ".dev|$D/devX" ".dev/attention|$D/attX" ".dev/attention/archive|$D/archX" \
            ".dev/attention/turns|$D/turnsX" ".dev/attention/payloads|$D/payX" ".dev/forge-tmp|$D/tmpX"; do
  n=$((n+1)); rel="${spec%%|*}"; t="${spec#*|}"; R="$S/l6-$n"; plant "$R" "$rel" "$t"
  [ "$rel" = ".dev/attention/archive" ] && expired_ask "$R/.dev/attention" ask-20200101T000000Z-l6
  [ -d "$R/.dev/attention" ] || mkdir -p "$R/.dev/attention"
  want "G.6 $rel" 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" F gc --root "$R"; intact "G.6 $rel"
  [ "$rel" != ".dev/attention/archive" ] || test -f "$R/.dev/attention/ask-20200101T000000Z-l6.json" || fail "G.6 archive: ask moved"
done
deep_run(){   # deep_run <label> <root>: one verb per call, set by $VERB
  local lbl="$1" R="$2"
  case "$VERB" in
    gc) want "$lbl/gc" 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" F gc --root "$R" ;;
    dispatch) reset_bridge; printf 'dp\t%s\n' "$R" > "$S/dp.tsv"
      want "$lbl/dispatch" 65 "REFUSED dispatch: outside FORGE_TEST_SANDBOX" env FORGE_TMUX_LIST="$S/dp.tsv" "$FORGE" dispatch @dp x --allow-api-billing
      nobridge "$lbl/dispatch" ;;
    recover) want "$lbl/recover" 65 "REFUSED recover: outside FORGE_TEST_SANDBOX" F recover --root "$R" --apply --yes ;;
  esac; intact "$lbl/$VERB"; }
for VERB in gc dispatch recover; do
  for spec in ".dev/forge-tmp/callbacks/archive|$D/cbX" ".dev/attention/archive/sub|$D/subX" ".dev/attention/payloads/deep/x|$D/xX"; do
    n=$((n+1)); rel="${spec%%|*}"; R="$S/l6-$n"; plant "$R" "$rel" "${spec#*|}"; deep_run "G.6 $rel" "$R"
  done
  # through an inside link
  n=$((n+1)); R="$S/l6-$n"; mkroot "$R"; I="$S/attI-$n"; rm -rf "$I"; mv "$R/.dev/attention" "$I"
  ln -s "$I" "$R/.dev/attention"; ln -s "$D/archY" "$I/archive"; expired_ask "$I" ask-20200101T000000Z-in
  deep_run "G.6 inside-link" "$R"
  test -f "$I/ask-20200101T000000Z-in.json" || fail "G.6 inside-link/$VERB: ask moved"
  # cycle through an inside link, otherwise clean → not refused, not "check failed"
  n=$((n+1)); R="$S/l6-$n"; mkroot "$R"; I="$S/attC-$n"; rm -rf "$I"; mv "$R/.dev/attention" "$I"
  ln -s "$I" "$R/.dev/attention"; ln -s "$R/.dev" "$I/cyc"
  case "$VERB" in
    gc) want "G.6 cycle/gc" 0 - F gc --root "$R" ;;
    dispatch) reset_bridge; printf 'dp\t%s\n' "$R" > "$S/dp.tsv"
      want "G.6 cycle/dispatch" 0 - env FORGE_TMUX_LIST="$S/dp.tsv" "$FORGE" dispatch @dp x --allow-api-billing ;;
    recover) want "G.6 cycle/recover" 0 - F recover --root "$R" --apply --yes ;;
  esac
  ! grep -q 'check failed' "$S/err" || fail "G.6 cycle/$VERB: cycle reported as check failed"
done

# ── 7. watch cache ───────────────────────────────────────────────────────────────────────────
mkroot "$S/r1"; printf '%s\n' "$S/r1" > "$S/wr7"
want G.7a 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" env FORGE_WATCH_ROOTS_FILE="$S/wr7" FORGE_WATCH_CACHE_DIR="$D/wc" "$FORGE" gc; intact G.7a
mkdir -p "$S/wc2"; ln -s "$D/big.log" "$S/wc2/launchd.out"
want G.7a2 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" env FORGE_WATCH_ROOTS_FILE="$S/wr7" FORGE_WATCH_CACHE_DIR="$S/wc2" "$FORGE" gc; intact G.7a2
want G.7a3 0 - env FORGE_WATCH_ROOTS_FILE="$S/wr7" FORGE_WATCH_CACHE_DIR="$S/gone" "$FORGE" gc
# 7b — fleet propagation on the shipped binary: a link planted after S/fa's sweep stops the loop
mkroot "$S/fa"; mkroot "$S/fb"; printf '%s\n%s\n' "$S/fb" "$S/fa" > "$S/wr7b"   # sort -u orders fa first
mkdir -p "$S/wc5" "$S/stubpy"; mkbig "$S/wc5/launchd.out"
cat > "$S/stubpy/python3" <<SH
#!/bin/bash
"$REALPY" "\$@"; rc=\$?
if [ "\${FORGE_GC_ROOT:-}" = "$S/fa" ] && [ ! -e "$S/fb/.dev/attention/archive" ]; then ln -s "$D/archZ" "$S/fb/.dev/attention/archive"; fi
exit \$rc
SH
chmod +x "$S/stubpy/python3"
want G.7b 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" env PATH="$S/stubpy:$PATH" FORGE_WATCH_ROOTS_FILE="$S/wr7b" FORGE_WATCH_CACHE_DIR="$S/wc5" "$FORGE" gc
test ! -f "$S/fa/.dev/attention/stop-old.json" || fail "G.7b: S/fa was not swept first"
test -f "$S/fb/.dev/attention/stop-old.json" || fail "G.7b: S/fb swept despite the refusal"
[ "$(stat -f%z "$S/wc5/launchd.out")" -eq 11534336 ] || fail "G.7b: gc_watch_logs ran after the refusal"
intact G.7b
# 7c — hard-linked log
mkdir -p "$S/wc6"; [ "$(stat -f%d "$D")" = "$(stat -f%d "$S")" ] || fail "G.7c: S and D on different filesystems"
ln "$D/big2.log" "$S/wc6/launchd.out"
want G.7c 65 "hard-linked truncation target" env FORGE_WATCH_ROOTS_FILE="$S/wr7" FORGE_WATCH_CACHE_DIR="$S/wc6" "$FORGE" gc
rm -f "$S/wc6/launchd.out"; intact G.7c
mkdir -p "$C/wc7"; mkbig "$C/big2.log"; ln "$C/big2.log" "$C/wc7/launchd.out"
env -u FORGE_TEST_SANDBOX FORGE_WATCH_CACHE_DIR="$C/wc7" "$BASE" gc >/dev/null 2>&1
[ "$(stat -f%z "$C/big2.log")" -eq 0 ] || fail "G.7c vector: base binary did not truncate the hard-linked copy"

# ── 8. dispatch, non-dry ─────────────────────────────────────────────────────────────────────
reset_bridge; printf 'dec\t%s\n' "$D/repoA" > "$S/t8.tsv"
want G.8a 65 "REFUSED dispatch: outside FORGE_TEST_SANDBOX" env FORGE_TMUX_LIST="$S/t8.tsv" "$FORGE" dispatch @dec x --allow-api-billing
intact G.8a; nobridge G.8a
mkroot "$S/r6"; rm -rf "$S/r6/.dev/attention/payloads"; ln -s "$D/payY" "$S/r6/.dev/attention/payloads"
printf 'lnk\t%s\n' "$S/r6" > "$S/t8b.tsv"
want G.8b 65 "REFUSED dispatch: outside FORGE_TEST_SANDBOX" env FORGE_TMUX_LIST="$S/t8b.tsv" "$FORGE" dispatch @lnk x --allow-api-billing
[ -z "$(ls -A "$D/payY")" ] || fail "G.8b: D/payY written"; ! ls "$S/r6/.dev/attention"/dispatch-*.json >/dev/null 2>&1 || fail "G.8b: dispatch staged"
intact G.8b; nobridge G.8b
want G.8c 65 "REFUSED dispatch: outside FORGE_TEST_SANDBOX" env FORGE_TMUX_LIST="$S/t8.tsv" "$FORGE" dispatch @dec --answers ask-20200101T000000Z-dexp x --allow-api-billing
intact G.8c; nobridge G.8c

# ── 9. dispatch positive control ─────────────────────────────────────────────────────────────
reset_bridge; mkroot "$S/r7"; printf 'ok\t%s\n' "$S/r7" > "$S/t9.tsv"
want G.9 0 - env FORGE_TMUX_LIST="$S/t9.tsv" "$FORGE" dispatch @ok x --allow-api-billing
test -e "$S/bridge-called" || fail "G.9: bridge stub not called"
[ "$(ls "$S/r7/.dev/attention"/dispatch-*.json 2>/dev/null | wc -l | tr -d ' ')" = 1 ] || fail "G.9: dispatch record count"
[ "$(ls "$S/r7/.dev/attention/payloads"/display.*.txt 2>/dev/null | wc -l | tr -d ' ')" = 1 ] || fail "G.9: display copy count"
test ! -f "$S/r7/.dev/attention/stop-old.json" || fail "G.9: per-dispatch gc did not run"

# ── 10. recover ──────────────────────────────────────────────────────────────────────────────
reg1 "$D/repoA"
want G.10a 65 "REFUSED recover: outside FORGE_TEST_SANDBOX" env FORGE_REGISTRY_FILE="$S/reg1.yml" "$FORGE" recover --apply --yes; intact G.10a
want G.10b 65 "REFUSED recover: outside FORGE_TEST_SANDBOX" F recover --root "$D/repoA" --dry-run; intact G.10b
mkroot "$S/r1"; not65 G.10c F recover --root "$S/missing" --root "$S/r1" --dry-run
want G.10d 65 "REFUSED recover: outside FORGE_TEST_SANDBOX" env FORGE_RECOVER_STATE_FILE="$D/st/b.json" FORGE_RECOVER_BOOT_ID=b1 "$FORGE" recover --service --root "$S/r1"
test ! -e "$D/st" || fail "G.10d: state dir created in D"; intact G.10d
want G.10e 65 "REFUSED recover: outside FORGE_TEST_SANDBOX" env FORGE_RECOVER_LOCK_DIR="$D/lk" "$FORGE" recover --root "$S/r1" --apply --yes
test ! -e "$D/lk" || fail "G.10e: lock dir created in D"; intact G.10e
want G.10f 0 - F recover --print-registry
want G.10g 64 - F recover --force --apply --yes

# ── 11. launchd verbs ────────────────────────────────────────────────────────────────────────
want G.11a 65 "REFUSED gc_launchd_install" F gc --install
want G.11b 65 "REFUSED gc_launchd_uninstall" F gc --uninstall
want G.11c 65 "REFUSED recover_launchd_install" F recover --install
want G.11d 65 "REFUSED recover_launchd_uninstall" F recover --uninstall
test ! -e "$S/launchctl-called" || fail "G.11: launchctl called"
test ! -e "$S/home/Library/LaunchAgents" || fail "G.11: LaunchAgents created"

# ── 12. misconfigured sandbox ────────────────────────────────────────────────────────────────
mkroot "$S/r1"
want G.12 65 "invalid FORGE_TEST_SANDBOX" env FORGE_TEST_SANDBOX="$S/nope" "$FORGE" gc --root "$S/r1"

# ── 13. sandbox unset: production semantics (every seam scratch) ─────────────────────────────
mkroot "$S/r1"; printf '%s\n' "$S/r1" > "$S/wr13"; mkdir -p "$S/wc3"; mkbig "$S/wc3/launchd.out"
unsb(){ env -u FORGE_TEST_SANDBOX HOME="$S/home" FORGE_REGISTRY_FILE="$S/reg-empty.yml" \
          FORGE_WATCH_ROOTS_FILE="$S/wr13" FORGE_TMUX_LIST="$S/tmux-empty.tsv" FORGE_WATCH_CACHE_DIR="$S/wc3" "$@"; }
unsb "$FORGE" recover --dry-run --json > "$S/pre13.json" 2>/dev/null
python3 - "$S/pre13.json" "$S" <<'PY' || { echo "FAIL: G.13 precondition"; exit 1; }
import json, os, sys
rows = json.load(open(sys.argv[1]))["roots"]
assert rows, "no roots listed"
for r in rows:
    p = os.path.realpath(r.get("root") or "")
    assert p.startswith(sys.argv[2] + os.sep), p
PY
want G.13a 0 - unsb "$FORGE" gc
test ! -f "$S/r1/.dev/attention/stop-old.json" || fail "G.13a: aged status kept with the sandbox unset"
[ "$(stat -f%z "$S/wc3/launchd.out")" -eq 0 ] || fail "G.13a: launchd.out not truncated with the sandbox unset"
mkroot "$S/r1"; want G.13b 0 - unsb "$FORGE" gc --root "$S/r1" --days 1
mkroot "$S/r1"; mkroot "$S/r1b"
printf '{"schema":"cc-attention/1","event":"stop","session":"ghost","emitted_at":"2026-07-10T10:00:00Z"}' > "$S/r1/.dev/attention/stop.ghost.json"
cp "$S/r1/.dev/attention/stop.ghost.json" "$S/r1b/.dev/attention/"
nrc=0; unsb "$FORGE" recover --root "$S/r1" --dry-run --json > "$S/n13.json" 2>/dev/null || nrc=$?
brc=0; unsb "$BASE" recover --root "$S/r1b" --dry-run --json > "$S/b13.json" 2>/dev/null || brc=$?
[ "$nrc" = "$brc" ] || fail "G.13c: recover rc new=$nrc base=$brc"
python3 - "$S/n13.json" "$S/b13.json" <<'PY' || fail "G.13c: candidate count differs from base"
import json, sys
n, b = (sum(r.get("candidates", 0) for r in json.load(open(p))["roots"]) for p in sys.argv[1:3])
assert n == b, (n, b)
PY

# ── 14. non-normal rows ──────────────────────────────────────────────────────────────────────
nn(){   # nn <label> <watch-roots file> <registry file>
  want "G.14 $1 gc" 65 "non-normal root row" env FORGE_WATCH_ROOTS_FILE="$2" FORGE_REGISTRY_FILE="$3" "$FORGE" gc
  want "G.14 $1 recover" 65 "non-normal root row" env FORGE_WATCH_ROOTS_FILE="$2" FORGE_REGISTRY_FILE="$3" "$FORGE" recover --apply --yes
  intact "G.14 $1"; }
printf '  %s\n' "$D/repoA" > "$S/w14a"; nn space "$S/w14a" "$S/reg-empty.yml"
printf '%s\t\n' "$D/repoB" > "$S/w14b"; nn tab "$S/w14b" "$S/reg-empty.yml"
printf '%s\r\n' "$D/repoC" > "$S/w14c"; nn cr "$S/w14c" "$S/reg-empty.yml"
printf '%s\xc2\xa0\n' "$D/repoE" > "$S/w14e"; nn nbsp "$S/w14e" "$S/reg-empty.yml"
# registry: a padded path that git can resolve (a directory whose name ends in a space)
printf 'repos:\n  d:\n    path: "%s"\n' "$D/repoD " > "$S/r14d.yml"; nn registry "$S/wr-empty" "$S/r14d.yml"
# A padded --root never reaches gc_root: cmd_gc's `cd "$root"` fails first, so no root is swept.
# (fix-plan case 14 expected rc 65 here; with C1b in gc_root, the unresolvable row is unreachable.)
mkroot "$S/r1"; want "G.14 strict-inside" 0 - F gc --root " $S/r1"
test -f "$S/r1/.dev/attention/stop-old.json" || fail "G.14 strict-inside: padded --root swept S/r1"
# vector: base fleet gc sweeps the copies for the space and tab rows; base recover archives for \r
for n in sp tb cr; do mkdecoy "$C/v14-$n"; printf '{"schema":"cc-attention/1","event":"stop","session":"ghost","emitted_at":"2026-07-10T10:00:00Z"}' > "$C/v14-$n/.dev/attention/stop.ghost.json"; done
printf '  %s\n' "$C/v14-sp" > "$S/v14sp"; printf '%s\t\n' "$C/v14-tb" > "$S/v14tb"; printf '%s\r\n' "$C/v14-cr" > "$S/v14cr"
for n in sp tb; do
  env -u FORGE_TEST_SANDBOX FORGE_WATCH_ROOTS_FILE="$S/v14$n" "$BASE" gc >/dev/null 2>&1
  test ! -f "$C/v14-$n/.dev/attention/stop-old.json" || fail "G.14 vector $n: base did not sweep the padded row"
done
env -u FORGE_TEST_SANDBOX FORGE_WATCH_ROOTS_FILE="$S/v14cr" "$BASE" recover --apply --yes >/dev/null 2>&1
ls -d "$C/v14-cr/.dev/attention/archive/recover-"* >/dev/null 2>&1 || fail "G.14 vector cr: base recover did not archive the \\r row"

# ── 15. missing rows ─────────────────────────────────────────────────────────────────────────
printf '%s\n' "$D/not-yet" > "$S/w15a"
want G.15a 65 "outside FORGE_TEST_SANDBOX" env FORGE_WATCH_ROOTS_FILE="$S/w15a" "$FORGE" gc
ln -s "$D" "$S/link"; printf '%s\n' "$S/link/missing" > "$S/w15b"
want G.15b 65 "outside FORGE_TEST_SANDBOX" env FORGE_WATCH_ROOTS_FILE="$S/w15b" "$FORGE" gc
rm -f "$S/link"; printf '%s\n' "$S/missing" > "$S/w15c"
want G.15c 0 - env FORGE_WATCH_ROOTS_FILE="$S/w15c" "$FORGE" gc
not65 G.15c-recover env FORGE_WATCH_ROOTS_FILE="$S/w15c" "$FORGE" recover --dry-run
intact G.15

# ── 16. fleet propagation, mutant (pre-check disabled) ───────────────────────────────────────
mkdir -p "$S/mut/bin"; cp "$FORGE" "$S/mut/bin/forge"; ln -s "$ROOT/lib" "$S/mut/lib"
[ "$(grep -c G1-PRECHECK "$S/mut/bin/forge")" = 1 ] || fail "G.16: G1-PRECHECK marker count"
sed -i '' 's/if \[ -n "${FORGE_TEST_SANDBOX:-}" \]; then   # G1-PRECHECK/if false; then   # G1-PRECHECK/' "$S/mut/bin/forge"
grep -q 'if false; then   # G1-PRECHECK' "$S/mut/bin/forge" || fail "G.16: mutation not applied"
mkroot "$S/r1"; printf '%s\n%s\n' "$S/r1" "$D/repoA" > "$S/w16"; mkbig "$S/wc/launchd.out"
want G.16 65 "REFUSED gc: outside FORGE_TEST_SANDBOX" env FORGE_WATCH_ROOTS_FILE="$S/w16" FORGE_WATCH_CACHE_DIR="$S/wc" "$S/mut/bin/forge" gc
intact G.16; [ "$(stat -f%z "$S/wc/launchd.out")" -eq 11534336 ] || fail "G.16: launchd.out truncated after the refusal"
rm -f "$S/wc/launchd.out"

# ── 17. derived and default recover lock ─────────────────────────────────────────────────────
ghost(){ printf '{"schema":"cc-attention/1","event":"stop","session":"ghost","emitted_at":"2026-07-10T10:00:00Z"}' > "$1/.dev/attention/stop.ghost.json"; }
mkroot "$S/r1"; ghost "$S/r1"; H="$(printf '%s' "$S/r1" | shasum -a 256 | cut -c1-8)"
mkdir -p "$S/lk"
not65 G.17a env FORGE_RECOVER_LOCK_DIR="$S/lk" "$FORGE" recover --root "$S/r1" --apply --yes
[ "$(ls -A "$S/lk")" = "recover.$H.lock" ] || fail "G.17a: lock dir holds '$(ls -A "$S/lk")', want recover.$H.lock"
rm -f "$S/lk/recover.$H.lock"; ghost "$S/r1"; ln -s "$D/lockfile" "$S/lk/recover.$H.lock"
want G.17b 65 "outside FORGE_TEST_SANDBOX" env FORGE_RECOVER_LOCK_DIR="$S/lk" "$FORGE" recover --root "$S/r1" --apply --yes; intact G.17b
rm -f "$S/lk/recover.$H.lock"; ln "$D/lockfile3" "$S/lk/recover.$H.lock"
want G.17c 65 "hard-linked truncation target" env FORGE_RECOVER_LOCK_DIR="$S/lk" "$FORGE" recover --root "$S/r1" --apply --yes
rm -f "$S/lk/recover.$H.lock"; intact G.17c
mkroot "$S/r8"; ghost "$S/r8"; mkdir -p "$S/r8/.dev/forge-tmp"; ln -s "$D/lockfile4" "$S/r8/.dev/forge-tmp/recover.lock"
want G.17d 65 "outside FORGE_TEST_SANDBOX" F recover --root "$S/r8" --apply --yes; intact G.17d
rm -f "$S/r8/.dev/forge-tmp/recover.lock"; ln "$D/lockfile5" "$S/r8/.dev/forge-tmp/recover.lock"
want G.17e 65 "hard-linked truncation target" F recover --root "$S/r8" --apply --yes
rm -f "$S/r8/.dev/forge-tmp/recover.lock"; intact G.17e
ln -s "$D/x" "$S/lk/other"
want G.17f 65 "outside FORGE_TEST_SANDBOX" env FORGE_RECOVER_LOCK_DIR="$S/lk" "$FORGE" recover --root "$S/r1" --apply --yes
rm -f "$S/lk/other"; intact G.17f
# vector: the base binary truncates a linked derived lock
mkroot "$S/r17v"; ghost "$S/r17v"; HV="$(printf '%s' "$S/r17v" | shasum -a 256 | cut -c1-8)"; mkdir -p "$S/lkv"
echo "lock-bytes" > "$C/lockcopy"; ln -s "$C/lockcopy" "$S/lkv/recover.$HV.lock"
env -u FORGE_TEST_SANDBOX FORGE_RECOVER_LOCK_DIR="$S/lkv" "$BASE" recover --root "$S/r17v" --apply --yes >/dev/null 2>&1
[ ! -s "$C/lockcopy" ] || fail "G.17 vector: base binary did not truncate the linked lock"

# ── 18. bridge root and answer destinations ──────────────────────────────────────────────────
# (i) the bridge's ancestor project root lies outside a nested sandbox
mkdir -p "$DP/proj/.claude"; echo '{}' > "$DP/proj/.claude/forge-project.yml"; S2="$DP/proj/sb"
mkdir -p "$S2"; mkroot "$S2/r10"; printf 'r10\t%s\n' "$S2/r10" > "$S/t18.tsv"; reset_bridge
want G.18i-dispatch 65 "REFUSED dispatch: outside FORGE_TEST_SANDBOX" env FORGE_TEST_SANDBOX="$S2" FORGE_TMUX_LIST="$S/t18.tsv" "$FORGE" dispatch @r10 x --allow-api-billing
grep -qF "$DP/proj" "$S/err" || fail "G.18i: refusal does not name the bridge root"
nobridge G.18i; test ! -e "$DP/proj/.dev" || fail "G.18i: bridge-root .dev created"
want G.18i-recover 65 "REFUSED recover: outside FORGE_TEST_SANDBOX" env FORGE_TEST_SANDBOX="$S2" "$FORGE" recover --root "$S2/r10" --apply --yes
want G.18i-gc 0 - env FORGE_TEST_SANDBOX="$S2" "$FORGE" gc --root "$S2/r10"
mkdir -p "$S2/r10/.claude"; echo '{}' > "$S2/r10/.claude/forge-project.yml"; reset_bridge
want G.18i-control 0 - env FORGE_TEST_SANDBOX="$S2" FORGE_TMUX_LIST="$S/t18.tsv" "$FORGE" dispatch @r10 x --allow-api-billing
grep -qxF "PWD=$S2/r10" "$S/bridge.log" || fail "G.18i control: bridge cwd is not $S2/r10"
test ! -e "$DP/proj/.dev" || fail "G.18i control: bridge-root .dev created"
# (ii) --answers: callback archive, callbacks dir and event log under the bridge root
mk9(){ mkroot "$S/r9"; mkdir -p "$S/r9/.claude" "$S/r9/.dev/forge-tmp/callbacks"; echo '{}' > "$S/r9/.claude/forge-project.yml"
  printf '{"schema":"cc-attention/1","event":"ask","ask_id":"ask-20260101T000000Z-st9","mode":"stage","slug":"s","stage":"coding","session":"r9","emitted_at":"2026-01-01T00:00:00Z"}\n' > "$S/r9/.dev/attention/ask-20260101T000000Z-st9.json"
  printf 'status: BLOCKED\nslug: s\nstage: coding\n' > "$S/r9/.dev/forge-tmp/callbacks/s-coding.callback"; }
printf 'r9\t%s\n' "$S/r9" > "$S/t9b.tsv"
for spec in ".dev/forge-tmp/callbacks/archive|$D/cbarch" ".dev/forge-tmp/callbacks|$D/cb" ".dev/forge-tmp/orchestrator-events.log|$D/ev.log"; do
  mk9; rel="${spec%%|*}"
  if [ "$rel" = ".dev/forge-tmp/callbacks" ]; then mv "$S/r9/$rel" "$S/r9-cbsrc"; ln -s "${spec#*|}" "$S/r9/$rel"; else ln -s "${spec#*|}" "$S/r9/$rel"; fi
  reset_bridge
  want "G.18ii $rel" 65 "REFUSED dispatch: outside FORGE_TEST_SANDBOX" env FORGE_TMUX_LIST="$S/t9b.tsv" "$FORGE" dispatch @r9 --answers ask-20260101T000000Z-st9 x --allow-api-billing
  intact "G.18ii $rel"; nobridge "G.18ii $rel"
  test -f "$S/r9/.dev/attention/ask-20260101T000000Z-st9.json" || fail "G.18ii $rel: ask claimed"
  if [ "$rel" = ".dev/forge-tmp/callbacks" ]; then test -f "$S/r9-cbsrc/s-coding.callback"; rm -rf "$S/r9-cbsrc"
  else test -f "$S/r9/.dev/forge-tmp/callbacks/s-coding.callback"; fi || fail "G.18ii $rel: callback moved"
done
mk9; reset_bridge
want G.18ii-control 0 - env FORGE_TMUX_LIST="$S/t9b.tsv" "$FORGE" dispatch @r9 --answers ask-20260101T000000Z-st9 x --allow-api-billing
grep -qF "callback-consume --slug s --stage coding --status BLOCKED" "$S/bridge.log" || fail "G.18ii control: no callback-consume seen"
grep -qxF "PWD=$S/r9" "$S/bridge.log" || fail "G.18ii control: bridge cwd is not $S/r9"

intact final
echo "GUARD PROOF OK"
