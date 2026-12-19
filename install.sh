#!/bin/bash
# install.sh — Install the forge toolkit
#
# What it does:
#   1. Symlinks bin/ scripts to ~/bin/
#   2. Copies skills/ to ~/.claude/skills/ (Claude Code)
#   3. Copies codex-skills/ to ~/.codex/skills/ (Codex)
#   4. Prints instructions for hooks setup
#
# Usage:
#   ./install.sh [--claude-only|--with-codex]
#   ./install.sh --check      # check bootstrap prerequisites without writing
#   ./install.sh --uninstall  # remove owned assets

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN_DIR="$HOME/bin"
CLAUDE_SKILLS_DIR="$HOME/.claude/skills"
CODEX_SKILLS_DIR="$HOME/.codex/skills"
SETTINGS_FILE="$HOME/.claude/settings.json"
FORGE_VENV="$HOME/.local/share/forge/venv"
FORGE_CONFIG_DIR="${FORGE_CONFIG_DIR:-$HOME/.config/forge}"
MANAGED_POLICY_DIR="$FORGE_CONFIG_DIR/managed/codex-v1"

SKILL_NAMES=(
    forge-orchestrator forge-coder forge-fix-runner fix-coder
    adversarial-proposal adversarial-lite adversarial-implementation
    adversarial-qa adversarial-verify docs-refresh proposal-reviewer command-center
    fix-reproducer adversarial-investigate adversarial-fix-plan
    fix-plan-reviewer adversarial-fix-qa
)

# Operator files symlinked into ~/.claude (same anti-drift pattern as bins):
# "<repo-relative-src>:<dst-under-$HOME/.claude>"
OPERATOR_FILES=(
    "commands/forge.md:commands/forge.md"
    "commands/forge-orchestrator.md:commands/forge-orchestrator.md"
    "commands/forge-status.md:commands/forge-status.md"
    "agents/forge-orchestrator.md:agents/forge-orchestrator.md"
)

# Single bin manifest (was duplicated across install/uninstall/drift).
BIN_SCRIPTS=(forge-bridge forge-start forge-dispatch-review forge-dispatch-pr-review
             forge-stall-install-regex forge-watch forge forge-cc-hook forge-broker
             forge-git-request forge-sync-main forge-web forge-orchestrator-host forge-orchestrator-package)
# Legacy bin symlinks resolve libraries in this source tree. P3's copied
# candidate package must copy this same declared inventory, not glob imports.
LIB_FILES=(lib/forge_orchestrator.py lib/forge_assets.py lib/forge_ask.py lib/forge_end.py lib/forge_install.py
           lib/forge_runtime.py lib/forge_native.py lib/forge_python_entry.py lib/forge_sha256sum.py lib/forge_git_entry.py
           lib/forge_panes.py lib/forge_pane_probe.py lib/forge_initiative.py lib/forge_prompt_screen.py
           lib/forge_doctor.py lib/forge_scrub.py lib/forge_routing.py lib/forge_author.py lib/forge_handoff.py)
MANAGED_POLICY_FILES=(codex-forge.config.toml codex-forge-runtime.json idle-prompts.yml forge-routing.json)
PANE_FILES=(claude-statusline.sh claude-pane-settings.json)

# Stage prompt templates. bin/forge-bridge renders $FORGE_PROMPTS_DIR/<stage>.txt for
# every dispatch, so these ARE the pipeline's stage vocabulary — yet until now they were
# untracked, machine-local and unmanaged by this installer, exactly the defect class the
# five missing fix-pipeline skills were (#77 prerequisite).
FORGE_PROMPTS_DIR="$FORGE_CONFIG_DIR/prompts"
# A DECLARED array, not a glob over prompts/*.txt, for the same reason SKILL_NAMES is one:
# a glob cannot report a prompt that ships NOWHERE. It is blind to a missing prompt BY
# CONSTRUCTION, which is how 29 stage prompts stayed untracked while --check-drift
# reported green.
PROMPT_NAMES=(
    _ask_escalation _constraint_check _git_ident _scope_diff_check _unchanged_flow_sweep
    coding coding-author qa-fix-author fix-code fix-code-author fix-investigate fix-investigate-solo
    fix-plan fix-plan-review fix-plan-revise fix-plan-solo fix-qa fix-qa-retry
    fix-reproduce fix-scout impl-review implementation incorporate
    proposal proposal-lite qa qa-fix qa-retry review verify
)
# EXCLUSION 1 — synthetic. `_preamble` is NOT a file and must never become one:
# bin/forge-bridge's resolve_include special-cases the name and returns text rendered by
# _render_preamble from .claude/forge-project.yml, never touching disk. A real
# _preamble.txt would shadow it and silently change all 25 prompts that include it.
# `_operator_constraints` joins it for the SAME reason and one more: it is rendered PER
# SLUG from .dev/proposals/<slug>/constraints.yml, so a real _operator_constraints.txt
# would not merely shadow a synthetic — it would substitute STALE, SLUG-BLIND text for
# live operator constraints in every carrier prompt. It must never appear in
# PROMPT_NAMES and must never exist on disk. T-CC6 is the trap.
# Keep this array on ONE line and paren-free: T-PROMPT-INVENTORY parses it with
# `^NAME=\(([^)]*)\)`, and a paren in the body degrades three checks to a vacuous pass.
SYNTHETIC_PROMPTS=(_preamble _operator_constraints _qa_completion _handoff _handoff_resume _integrate)
# EXCLUSION 2 — quarantined, and for an unrelated reason; do not conflate it with the
# line above. env-fix and qa-live-retry are not project-agnostic templates: they bake one
# private project's plaintext login, database UUIDs, schema, API routes, migration
# filenames, commit SHAs and infra names into the prompt body. This repo is PUBLIC and a
# credential committed here is NOT undone by `git revert`, so they are deliberately not
# vendored and are excluded from the present-but-undeclared drift direction (which would
# otherwise report them forever). Tracked as #79 — reference it, do not redact them here:
# the fix is moving that material into forge-project.yml and reaching it through the
# synthetic _preamble, the way every other prompt already does.
UNVENDORABLE_PROMPTS=(env-fix qa-live-retry)

CODEX_SKILL_NAMES=(forge-orchestrator forge-coder fix-coder adversarial-proposal
    adversarial-lite adversarial-implementation adversarial-qa adversarial-verify
    docs-refresh proposal-reviewer fix-plan-reviewer adversarial-fix-plan adversarial-investigate)
DIGEST_NAMES=(proposal proposal-lite review incorporate implementation impl-review
    coding coding-author qa qa-retry qa-fix qa-fix-author verify fix-reproduce fix-investigate
    fix-investigate-solo fix-plan fix-plan-solo fix-plan-review fix-plan-revise
    fix-code-author fix-code fix-qa fix-qa-retry fix-scout)
FORGE_DIGESTS_DIR="$FORGE_CONFIG_DIR/digests"
owned() {
    "$PYTHON_BIN" "$SCRIPT_DIR/lib/forge_install.py" "$1" "$2" "$3" "$FORGE_CONFIG_DIR/install-ownership.json"
}

if [ "${1:-}" = "--stage-candidate" ]; then
    shift
    exec python3 "$SCRIPT_DIR/bin/forge-orchestrator-package" stage "$@"
fi

PYTHON_BIN="$(command -v python3 || true)"
if [ -x "$FORGE_VENV/bin/python3" ]; then PYTHON_BIN="$FORGE_VENV/bin/python3"; fi

doctor() {
    # Guard the system shim first: with no CLT it may request GUI installation.
    if ! xcode-select -p >/dev/null 2>&1 || [ ! -x /usr/bin/python3 ] ||
            ! /usr/bin/python3 -I -c '' >/dev/null 2>&1; then
        printf '%s\n' 'CHECK xcode-clt missing fix="xcode-select --install"'
        return 1
    fi
    /usr/bin/python3 -I "$SCRIPT_DIR/lib/forge_doctor.py" "$@"
}

case "${1:-}" in
    --check) shift; doctor "$@"; exit ;;
    --check-installed) shift; doctor --installed "$@"; exit ;;
    --print-installed-inventory)
        exec "$PYTHON_BIN" "$SCRIPT_DIR/lib/forge_install.py" inventory "$SCRIPT_DIR" "$FORGE_CONFIG_DIR" "$HOME"
        ;;
esac

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
NC='\033[0m'

info()  { printf "${CYAN}%s${NC}\n" "$1"; }
ok()    { printf "${GREEN}%s${NC}\n" "$1"; }
warn()  { printf "${YELLOW}%s${NC}\n" "$1"; }
err()   { printf "${RED}%s${NC}\n" "$1"; }

# ── Drift check (read-only) ────────────────────────────────
# Reports every divergence between the repo and the installed state without
# touching anything. Exit 0 = fully converged, exit 1 = drift found.

if [ "${1:-}" = "--refresh-routing-assets" ]; then
    owned refresh "$SCRIPT_DIR/skills/forge-orchestrator" "$CLAUDE_SKILLS_DIR/forge-orchestrator"
    owned refresh "$SCRIPT_DIR/skills/forge-fix-runner" "$CLAUDE_SKILLS_DIR/forge-fix-runner"
    if [ -d "$HOME/.codex" ]; then
        for skill in forge-orchestrator fix-plan-reviewer; do
            owned refresh "$SCRIPT_DIR/codex-skills/$skill" "$CODEX_SKILLS_DIR/$skill"
        done
    fi
    for name in forge-routing.json codex-forge-runtime.json; do
        owned refresh "$SCRIPT_DIR/config/$name" "$MANAGED_POLICY_DIR/$name"
    done
    owned refresh "$SCRIPT_DIR/config/orchestrator-assets.json" "$FORGE_CONFIG_DIR/orchestrator-assets.json"
    for name in "${PROMPT_NAMES[@]}"; do
        owned refresh "$SCRIPT_DIR/prompts/$name.txt" "$FORGE_PROMPTS_DIR/$name.txt"
    done
    for name in "${DIGEST_NAMES[@]}"; do
        owned refresh "$SCRIPT_DIR/digests/$name.txt" "$FORGE_DIGESTS_DIR/$name.txt"
    done
    owned retire prompts/coding-fix.txt "$FORGE_PROMPTS_DIR/coding-fix.txt"
    owned retire digests/coding-fix.txt "$FORGE_DIGESTS_DIR/coding-fix.txt"
    exec "$0" --check-drift
fi

if [ "${1:-}" = "--check-drift" ]; then
    info "Checking repo ↔ installed drift (read-only)..."
    DRIFT=0
    python3 "$SCRIPT_DIR/lib/forge_assets.py" check || DRIFT=1

    for name in "${DIGEST_NAMES[@]}"; do
        if ! cmp -s "$SCRIPT_DIR/digests/$name.txt" "$FORGE_DIGESTS_DIR/$name.txt"; then
            err "  digests/$name.txt — missing or DIFFERS"; DRIFT=1
        fi
    done
    for dst in "$FORGE_DIGESTS_DIR"/*.txt; do
        [ -e "$dst" ] || continue
        name="$(basename "$dst" .txt)"
        case " ${DIGEST_NAMES[*]} " in *" $name "*) ;; *) err "  undeclared digest: $name"; DRIFT=1 ;; esac
    done

    for library in "${LIB_FILES[@]}"; do
        if [ ! -f "$SCRIPT_DIR/$library" ] || [ -L "$SCRIPT_DIR/$library" ]; then
            err "  $library - declared library missing or symlinked"; DRIFT=1
        fi
    done
    for library in "$SCRIPT_DIR"/lib/*.py; do
        [ -e "$library" ] || continue
        case " ${LIB_FILES[*]} " in
            *" lib/$(basename "$library") "*) ;;
            *) err "  lib/$(basename "$library") - present but undeclared"; DRIFT=1 ;;
        esac
    done

    for script in "${BIN_SCRIPTS[@]}"; do
        src="$SCRIPT_DIR/bin/$script"; dst="$BIN_DIR/$script"
        if [ -L "$dst" ] && [ "$(readlink "$dst")" = "$src" ]; then
            ok "  bin/$script — linked"
        elif [ -L "$dst" ]; then
            err "  bin/$script — symlink points elsewhere: $(readlink "$dst")"; DRIFT=1
        elif [ -f "$dst" ]; then
            if cmp -s "$src" "$dst"; then warn "  bin/$script — regular file (byte-identical; re-run install to converge)"; DRIFT=1
            else err "  bin/$script — regular file, CONTENT DIFFERS"; DRIFT=1; fi
        else
            err "  bin/$script — not installed"; DRIFT=1
        fi
    done

    # FORWARD: walk the DECLARED inventory, not the shipped directories. A glob over
    # skills/*/ cannot report a skill that ships NOWHERE — it is blind to a missing skill
    # BY CONSTRUCTION, which is how five fix-pipeline skills stayed absent from this repo
    # while --check-drift reported green.
    for skill_name in "${SKILL_NAMES[@]}"; do
        skill_dir="$SCRIPT_DIR/skills/$skill_name"; dst="$CLAUDE_SKILLS_DIR/$skill_name"
        if [ ! -d "$skill_dir" ]; then err "  skills/$skill_name — DECLARED in SKILL_NAMES but no source directory in the repo"; DRIFT=1
        elif [ ! -d "$dst" ]; then err "  skills/$skill_name — not installed (claude)"; DRIFT=1
        elif diff -rq --exclude=.DS_Store "$skill_dir" "$dst" >/dev/null 2>&1; then ok "  skills/$skill_name — identical (claude)"
        else err "  skills/$skill_name — DIFFERS from installed (claude):"; diff -rq --exclude=.DS_Store "$skill_dir" "$dst" 2>&1 | sed 's/^/      /' || true; DRIFT=1; fi
    done
    # REVERSE: a skills/ directory absent from SKILL_NAMES still INSTALLS (that loop is a
    # glob) but never UNINSTALLS, because both uninstall loops walk SKILL_NAMES — a silent
    # one-way door. The forward half above cannot see it.
    for skill_dir in "$SCRIPT_DIR"/skills/*/; do
        [ -d "$skill_dir" ] || continue
        skill_name="$(basename "$skill_dir")"
        case " ${SKILL_NAMES[*]} " in
            *" $skill_name "*) ;;
            *) err "  skills/$skill_name — present in the repo but NOT declared in SKILL_NAMES (it would install and never uninstall)"; DRIFT=1 ;;
        esac
    done
    if [ -d "$HOME/.codex" ]; then
        for skill_name in "${CODEX_SKILL_NAMES[@]}"; do
            skill_dir="$SCRIPT_DIR/codex-skills/$skill_name"; dst="$CODEX_SKILLS_DIR/$skill_name"
            if [ ! -d "$skill_dir" ]; then err "  codex-skills/$skill_name — DECLARED but absent from source"; DRIFT=1
            elif [ ! -d "$dst" ]; then err "  codex-skills/$skill_name — not installed (codex)"; DRIFT=1
            elif diff -rq --exclude=.DS_Store "$skill_dir" "$dst" >/dev/null 2>&1; then ok "  codex-skills/$skill_name — identical (codex)"
            else err "  codex-skills/$skill_name — DIFFERS from installed (codex):"; diff -rq --exclude=.DS_Store "$skill_dir" "$dst" 2>&1 | sed 's/^/      /' || true; DRIFT=1; fi
        done
    fi

    for pair in "${OPERATOR_FILES[@]}"; do
        src="$SCRIPT_DIR/${pair%%:*}"; dst="$HOME/.claude/${pair##*:}"
        if [ -L "$dst" ] && [ "$(readlink "$dst")" = "$src" ]; then ok "  ${pair##*:} — linked"
        elif [ -e "$dst" ]; then err "  ${pair##*:} — not a toolkit symlink"; DRIFT=1
        else err "  ${pair##*:} — not installed"; DRIFT=1; fi
    done

    for managed in "${MANAGED_POLICY_FILES[@]}"; do
        src="$SCRIPT_DIR/config/$managed"; dst="$MANAGED_POLICY_DIR/$managed"
        if [ ! -f "$dst" ]; then
            err "  managed/codex-v1/$managed — not installed"; DRIFT=1
        elif cmp -s "$src" "$dst"; then
            ok "  managed/codex-v1/$managed — identical"
        else
            err "  managed/codex-v1/$managed — DIFFERS from repository source"; DRIFT=1
        fi
    done
    for pane_file in "${PANE_FILES[@]}"; do
        if cmp -s "$SCRIPT_DIR/config/$pane_file" "$FORGE_CONFIG_DIR/$pane_file"; then
            ok "  $pane_file — identical"
        else
            err "  $pane_file — missing or DIFFERS"; DRIFT=1
        fi
    done
    if [ ! -f "$FORGE_CONFIG_DIR/idle-prompts.yml" ]; then
        err "  idle-prompts.yml — runtime classifier not installed"; DRIFT=1
    elif cmp -s "$MANAGED_POLICY_DIR/idle-prompts.yml" "$FORGE_CONFIG_DIR/idle-prompts.yml"; then
        ok "  idle-prompts.yml — runtime classifier converged"
    else
        err "  idle-prompts.yml — operator override differs from managed classifier"; DRIFT=1
    fi

    # FORWARD · declared-but-absent. Walk PROMPT_NAMES, not a glob — same reason as the
    # SKILL_NAMES loop above.
    for prompt_name in "${PROMPT_NAMES[@]}"; do
        src="$SCRIPT_DIR/prompts/$prompt_name.txt"; dst="$FORGE_PROMPTS_DIR/$prompt_name.txt"
        if [ ! -f "$src" ]; then
            err "  prompts/$prompt_name.txt — DECLARED in PROMPT_NAMES but no source file in the repo"; DRIFT=1
        elif [ ! -f "$dst" ]; then
            err "  prompts/$prompt_name.txt — not installed"; DRIFT=1
        elif cmp -s "$src" "$dst"; then
            ok "  prompts/$prompt_name.txt — identical"
        else
            err "  prompts/$prompt_name.txt — DIFFERS from repository source"; DRIFT=1
        fi
    done
    # REVERSE (repo): a prompts/*.txt absent from PROMPT_NAMES would install (if the
    # install loop globbed) and never uninstall — the same silent one-way door the skills
    # reverse half guards. Here it is stricter: an undeclared file never installs at all,
    # so it is dead weight that no drift direction would otherwise mention.
    for src in "$SCRIPT_DIR"/prompts/*.txt; do
        [ -f "$src" ] || continue
        prompt_name="$(basename "$src" .txt)"
        case " ${PROMPT_NAMES[*]} " in
            *" $prompt_name "*) ;;
            *) err "  prompts/$prompt_name.txt — present in the repo but NOT declared in PROMPT_NAMES (it would never install and never uninstall)"; DRIFT=1 ;;
        esac
    done
    # REVERSE (live) · present-but-undeclared. THE direction a glob-based check misses,
    # and the one that matters: a .txt sitting in the live prompts directory that this
    # repo does not track is a stage whose prompt cannot be reviewed, shipped or
    # drift-checked. Both exclusion lists are honoured here BY NAME, for the two separate
    # reasons documented at their declarations.
    if [ -d "$FORGE_PROMPTS_DIR" ]; then
        for dst in "$FORGE_PROMPTS_DIR"/*.txt; do
            [ -f "$dst" ] || continue
            prompt_name="$(basename "$dst" .txt)"
            case " ${PROMPT_NAMES[*]} " in *" $prompt_name "*) continue ;; esac
            case " ${SYNTHETIC_PROMPTS[*]} " in
                *" $prompt_name "*) err "  prompts/$prompt_name.txt — shadows a synthetic include"; DRIFT=1; continue ;;
            esac
            # Silently, not as a warning: reporting these two on every run forever is the
            # exact noise the exclusion exists to remove. The reason lives at the
            # UNVENDORABLE_PROMPTS declaration, where a reader who wonders why they are
            # missing from prompts/ will look.
            case " ${UNVENDORABLE_PROMPTS[*]} " in *" $prompt_name "*) continue ;; esac
            err "  prompts/$prompt_name.txt — present in the live prompts directory but NOT tracked in prompts/ (add it to prompts/ and PROMPT_NAMES)"; DRIFT=1
        done
    fi

    echo ""
    if [ "$DRIFT" -eq 0 ]; then ok "No drift — repo and installed state converged."; exit 0
    else err "Drift found (see above). Existing assets are preserved; reconcile explicitly or stage a distinct candidate."; exit 1; fi
fi

# ── Uninstall ──────────────────────────────────────────────

if [ "${1:-}" = "--uninstall" ]; then
    # A legacy native session can reread these paths after compaction. Refuse
    # real-home uninstall while native clients are live; isolated HOME fixtures
    # own no running user clients and remain independently uninstallable.
    python3 - "$HOME" <<'PY'
import os, pathlib, pwd, subprocess, sys
if pathlib.Path(sys.argv[1]).resolve() == pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir).resolve():
    result = subprocess.run(['/usr/bin/pgrep', '-x', 'claude|codex'], capture_output=True)
    if result.returncode == 0:
        raise SystemExit('UNINSTALL_REFUSED: native Claude/Codex clients are live; leave legacy discovery intact until they exit.')
    if result.returncode != 1:
        raise SystemExit('UNINSTALL_REFUSED: could not establish that native clients are stopped.')
PY
    info "Uninstalling forge toolkit..."

    # No ambient launchd or candidate discovery assets are owned by this installer.
    for script in "${BIN_SCRIPTS[@]}"; do
        owned remove "$SCRIPT_DIR/bin/$script" "$BIN_DIR/$script"
    done
    for skill in "${SKILL_NAMES[@]}"; do
        owned remove "$SCRIPT_DIR/skills/$skill" "$CLAUDE_SKILLS_DIR/$skill"
    done
    for skill in "${CODEX_SKILL_NAMES[@]}"; do
        owned remove "$SCRIPT_DIR/codex-skills/$skill" "$CODEX_SKILLS_DIR/$skill"
    done
    for pair in "${OPERATOR_FILES[@]}"; do
        owned remove "$SCRIPT_DIR/${pair%%:*}" "$HOME/.claude/${pair##*:}"
    done
    for managed in "${MANAGED_POLICY_FILES[@]}"; do
        owned remove "$SCRIPT_DIR/config/$managed" "$MANAGED_POLICY_DIR/$managed"
    done
    owned remove "$SCRIPT_DIR/config/idle-prompts.yml" "$FORGE_CONFIG_DIR/idle-prompts.yml"
    owned remove "$SCRIPT_DIR/config/orchestrator-assets.json" "$FORGE_CONFIG_DIR/orchestrator-assets.json"
    for name in "${PROMPT_NAMES[@]}"; do
        owned remove "$SCRIPT_DIR/prompts/$name.txt" "$FORGE_PROMPTS_DIR/$name.txt"
    done
    for name in "${DIGEST_NAMES[@]}"; do
        owned remove "$SCRIPT_DIR/digests/$name.txt" "$FORGE_DIGESTS_DIR/$name.txt"
    done

    for pane_file in "${PANE_FILES[@]}"; do
        owned remove "$SCRIPT_DIR/config/$pane_file" "$FORGE_CONFIG_DIR/$pane_file"
    done
    owned remove "$SCRIPT_DIR/install.sh" "$FORGE_CONFIG_DIR/install.json"
    "$PYTHON_BIN" "$SCRIPT_DIR/lib/forge_install.py" remove-app "$HOME"
    "$PYTHON_BIN" - "$FORGE_VENV" <<'PYCODE'
from pathlib import Path
import shutil
import sys
venv = Path(sys.argv[1])
if (venv / ".forge-managed").is_file() and not venv.is_symlink():
    if not any(part.is_symlink() for part in venv.parents):
        shutil.rmtree(venv)
PYCODE

    warn ""
    warn "Manual cleanup needed:"
    warn "  1. Remove the PostToolUse hook from ~/.claude/settings.json"
    warn "  2. Remove git post-commit hooks from your projects"
    ok ""
    ok "Uninstall complete."
    exit 0
fi

# ── Install ────────────────────────────────────────────────

mode_arg=()
mode=""
skip_checks=0
skip_cc=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --claude-only|--with-codex)
            [ "${#mode_arg[@]}" -eq 0 ] || { err "Install mode specified twice"; exit 2; }
            mode_arg=("$1")
            ;;
        --skip-checks) skip_checks=1 ;;
        --skip-command-center) skip_cc=1 ;;
        *) err "Unknown install option: $1"; exit 2 ;;
    esac
    shift
done
doctor_args=("${mode_arg[@]+"${mode_arg[@]}"}")
if [ "$skip_cc" -eq 1 ]; then doctor_args+=(--skip-command-center); fi
if [ "$skip_checks" -eq 0 ]; then
    if preflight="$(doctor "${doctor_args[@]+"${doctor_args[@]}"}")"; then
        printf '%s\n' "$preflight"
    else
        printf '%s\n' "$preflight" >&2
        exit 1
    fi
    mode="$(sed -n 's/^DOCTOR mode=\([^ ]*\).*/\1/p' <<< "$preflight")"
    [ "$mode" = "claude-only" ] || [ "$mode" = "claude+codex" ] || { err "Doctor did not resolve an install mode"; exit 1; }
    PYTHON_BIN=/opt/homebrew/bin/python3
else
    case "${mode_arg[0]:-}" in
        --with-codex) mode=claude+codex ;;
        --claude-only) mode=claude-only ;;
        *) if [ -d "$HOME/.codex" ]; then mode=claude+codex; else mode=claude-only; fi ;;
    esac
fi

echo ""
info "Installing forge toolkit ($mode)..."
for library in "${LIB_FILES[@]}"; do
    if [ ! -f "$SCRIPT_DIR/$library" ] || [ -L "$SCRIPT_DIR/$library" ]; then
        err "Required library missing or symlinked: $library"
        exit 1
    fi
done
echo ""

# Validate the whole declared closure before any installation mutation.
"$PYTHON_BIN" "$SCRIPT_DIR/lib/forge_assets.py" check
if [ "$skip_checks" -eq 0 ]; then
    /opt/homebrew/bin/python3 -I - "$FORGE_VENV" <<'PYCODE'
import fcntl
import os
from pathlib import Path
import subprocess
import sys

venv = Path(sys.argv[1])
if any(part.is_symlink() for part in (venv, *venv.parents)):
    raise SystemExit("INSTALL_REFUSED: symlinked Forge venv")
venv.parent.mkdir(parents=True, exist_ok=True)
with os.fdopen(os.open(venv.parent / "venv.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "w") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    marker = venv / ".forge-managed"
    if venv.exists() and not marker.is_file():
        raise SystemExit("INSTALL_REFUSED: pre-existing unowned Forge venv")
    venv.mkdir(exist_ok=True)
    marker.touch()
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
    subprocess.run([str(venv / "bin/python3"), "-m", "pip", "install", "PyYAML"], check=True)
PYCODE
    PYTHON_BIN="$FORGE_VENV/bin/python3"
fi
for script in "${BIN_SCRIPTS[@]}"; do
    owned link "$SCRIPT_DIR/bin/$script" "$BIN_DIR/$script"
done
for skill in "${SKILL_NAMES[@]}"; do
    owned copy "$SCRIPT_DIR/skills/$skill" "$CLAUDE_SKILLS_DIR/$skill"
done
if [ -d "$HOME/.codex" ]; then
    for skill in "${CODEX_SKILL_NAMES[@]}"; do
        owned copy "$SCRIPT_DIR/codex-skills/$skill" "$CODEX_SKILLS_DIR/$skill"
    done
fi
for pair in "${OPERATOR_FILES[@]}"; do
    owned link "$SCRIPT_DIR/${pair%%:*}" "$HOME/.claude/${pair##*:}"
done
for managed in "${MANAGED_POLICY_FILES[@]}"; do
    owned copy "$SCRIPT_DIR/config/$managed" "$MANAGED_POLICY_DIR/$managed"
done
owned copy "$SCRIPT_DIR/config/idle-prompts.yml" "$FORGE_CONFIG_DIR/idle-prompts.yml"
owned copy "$SCRIPT_DIR/config/orchestrator-assets.json" "$FORGE_CONFIG_DIR/orchestrator-assets.json"
for pane_file in "${PANE_FILES[@]}"; do
    owned copy "$SCRIPT_DIR/config/$pane_file" "$FORGE_CONFIG_DIR/$pane_file"
done
owned retire prompts/coding-fix.txt "$FORGE_PROMPTS_DIR/coding-fix.txt"
owned retire digests/coding-fix.txt "$FORGE_DIGESTS_DIR/coding-fix.txt"
for name in "${PROMPT_NAMES[@]}"; do
    owned copy "$SCRIPT_DIR/prompts/$name.txt" "$FORGE_PROMPTS_DIR/$name.txt"
done
for name in "${DIGEST_NAMES[@]}"; do
    owned copy "$SCRIPT_DIR/digests/$name.txt" "$FORGE_DIGESTS_DIR/$name.txt"
done

# Worker context-hygiene reset-capability seed (worker-context-hygiene). Copy the
# fail-closed seed to the runtime path only if the operator has none; never clobber.
_rcf="${FORGE_RESET_CAPABILITY_FILE:-$HOME/.config/forge/reset-capability.yml}"
if [ ! -f "$_rcf" ]; then
    mkdir -p "$(dirname "$_rcf")"
    cp "$SCRIPT_DIR/config/reset-capability.yml" "$_rcf"
    echo "installed fail-closed reset-capability seed -> $_rcf (prove it with forge-bridge reset-prove --record)"
fi

# ── Step 4: Hooks config ─────────────────────────────────

info "Step 4: Claude Code hooks setup"
echo ""

if [ "$mode" = "claude+codex" ]; then
    if [ -f "$SETTINGS_FILE" ]; then
        if grep -q "forge-dispatch-pr-review" "$SETTINGS_FILE" 2>/dev/null; then
            ok "  PostToolUse hook already configured in settings.json"
        else
            warn "  You already have a ~/.claude/settings.json."
            warn "  Merge the following into your settings.json 'hooks' section:"
            echo ""
            cat "$SCRIPT_DIR/config/claude-hooks.json"
            echo ""
        fi
    else
        warn "  No ~/.claude/settings.json found."
        warn "  Create one or add the hooks section from config/claude-hooks.json"
    fi
fi

echo ""

if [ "$skip_cc" -eq 1 ]; then
    warn "WARN Command Center install skipped"
else
    bash "$SCRIPT_DIR/desktop/install-command-center.sh"
fi

scope=partial
missing=checks-skipped
if [ "$skip_checks" -eq 0 ]; then
    doctor_args=(--installed --mode "$mode")
    if [ "$skip_cc" -eq 1 ]; then doctor_args+=(--skip-command-center); fi
    if postflight="$(doctor "${doctor_args[@]}")"; then
        printf '%s\n' "$postflight"
    else
        printf '%s\n' "$postflight" >&2
        exit 1
    fi
    scope="$(sed -n 's/^DOCTOR mode=[^ ]* scope=\([^ ]*\).*/\1/p' <<< "$postflight")"
    missing="$(sed -n 's/^DOCTOR .* missing=\([^ ]*\).*/\1/p' <<< "$postflight")"
fi


if [ "$skip_cc" -eq 1 ]; then
    scope=partial
    case ",$missing," in *,command-center,*) ;; *) missing="${missing:+$missing,}command-center" ;; esac
fi

plugin=forge-board.5s.sh
if plugin_dir="$(defaults read com.ameba.SwiftBar PluginDirectory 2>/dev/null)" && [ -n "$plugin_dir" ]; then
    dest="$plugin_dir/$plugin"
    if [ -L "$dest" ] && [ "$(readlink "$dest")" = "$SCRIPT_DIR/swiftbar/$plugin" ]; then
        echo "swiftbar link ok"
    else
        [ ! -L "$dest" ] || printf 'swiftbar current target=%s\n' "$(readlink "$dest")"
        printf 'ln -sfn %q %q\n' "$SCRIPT_DIR/swiftbar/$plugin" "$dest"
    fi
elif [ -d /Applications/SwiftBar.app ] || [ -d "$HOME/Applications/SwiftBar.app" ]; then
    echo "launch SwiftBar once and choose a plugin folder, then re-run"
fi

record_source="$(mktemp "${TMPDIR:-/tmp}/forge-install-record.XXXXXXXX")"
trap 'unlink "$record_source"' EXIT
"$PYTHON_BIN" - "$mode" "$SCRIPT_DIR" "$scope" > "$record_source" <<'PYCODE'
import json
import sys
mode, checkout, scope = sys.argv[1:]
print(json.dumps(dict(schema="forge-install/1", mode=mode, checkout=checkout, scope=scope)))
PYCODE
owned record "$record_source" "$FORGE_CONFIG_DIR/install.json"
printf 'INSTALL scope=%s' "$scope"
if [ "$scope" = partial ]; then printf ' missing=%s' "$missing"; fi
printf '\n'

info "Quick start:"
echo "  forge register .         # Register from your project root"
echo "  forge-start              # Launch a forge tmux session"
echo "  forge-bridge reset-prove --worker claude-opus --record  # Run in pane 0"
echo "  forge-bridge help        # See all forge-bridge commands"
echo "  forge-bridge context     # Show current forge context"
echo "  forge-watch status       # One-shot scan for blocked pipelines"
echo "  forge-watch install      # Enable background blocked-on-you notifications"
echo "  forge gc --install       # Enable the daily attention-GC launchd backstop"
echo ""
info "Ambient surface + hardened ring (operator-gated live steps):"
echo "  brew install terminal-notifier    # verifiable ring (osascript is the fallback)"
echo "  forge-watch selftest              # fire one real notification, then --confirm <id>"
echo ""
info "Skills available (Claude Code + Codex):"
echo "  /adversarial-proposal    # 4-round adversarial planning (Opus)"
echo "  /adversarial-lite        # 2-round lite planning (Sonnet + Opus)"
echo "  /adversarial-implementation  # Implementation from plan"
echo "  /adversarial-qa          # Adversarial QA testing"
echo "  /adversarial-verify      # Verification of QA findings"
echo "  /docs-refresh            # Living documentation refresh"
echo "  /proposal-reviewer       # Independent proposal review (Claude or Codex)"
echo ""
