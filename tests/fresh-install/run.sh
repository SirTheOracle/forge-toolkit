#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
export LANG=en_US.UTF-8
exec python3 "$ROOT/tests/fresh-install/test_install.py" "$@"
