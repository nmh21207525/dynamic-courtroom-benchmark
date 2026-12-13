#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -x .venv/bin/python ]]; then python3 -m venv .venv; fi
.venv/bin/python -m pip install -r requirements.txt
printf '%s\n' '环境准备完成。离线检查：bash run_006.sh all --mock --foreground' '真实运行：bash run_006.sh all --transport codex_cli'
