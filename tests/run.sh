#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
for suite in \
  tests/forge-gc-guard/run.sh \
  tests/forge-gc-retention/run.sh \
  tests/codex-policy-smoke/run.sh \
  tests/forge-orchestrator/run.sh \
  tests/forge-broker/run.sh \
  tests/forge-worktree/run.sh \
  tests/forge-fix-runner/run.sh \
  tests/forge-start/run.sh \
  tests/forge-end/run.sh \
  tests/forge-end-repair/run.sh \
  tests/forge-bridge/run.sh \
  tests/forge-cc/run.sh \
  tests/forge-cc/spawn.sh \
  tests/forge-watch/run.sh \
  tests/forge-infra-lock/run.sh \
  tests/forge-recover/run.sh \
  tests/forge-restore-threads/run.sh \
  tests/forge-sync-main/run.sh \
  tests/forge-web/run.sh \
  tests/forge-web/docs.sh \
  tests/fresh-install/run.sh \
  tests/adversarial-skills/run.sh; do
  echo "== $suite =="; bash "$ROOT/$suite"
done
