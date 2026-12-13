#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
LEGAL_PYTHON="${PYTHON_BIN:-.venv/bin/python}"
if [[ ! -x "$LEGAL_PYTHON" ]]; then LEGAL_PYTHON=python3; fi
LEGAL_COMMAND="${1:-all}"
if [[ $# -gt 0 ]]; then shift; fi
exec "$LEGAL_PYTHON" -u run_case.py "$LEGAL_COMMAND" --case 005 "$@"
