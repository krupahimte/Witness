#!/usr/bin/env bash
# Witness one-command demo (Linux/macOS). Needs uv and git on PATH.
#   bash scripts/demo.sh [--no-serve] [--port 8765]
# No SIE calls and no credits. See scripts/demo.py for the steps.
set -euo pipefail
cd "$(dirname "$0")/.."
uv sync
exec uv run python scripts/demo.py "$@"
