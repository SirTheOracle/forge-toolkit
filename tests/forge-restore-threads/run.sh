#!/bin/bash
# forge-restore-threads fixture test. Fixture roots + HOME only, all under FORGE_TEST_SANDBOX;
# tmux, ps and git are never called (FORGE_TMUX_LIST seam). No real root is read or written.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
PY="$ROOT/web/backend/.venv/bin/python"; [ -x "$PY" ] || PY=python3
exec "$PY" "$ROOT/tests/forge-restore-threads/test_restore.py" "$ROOT"
