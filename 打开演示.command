#!/bin/bash
set -eu
cd -- "$(dirname -- "$0")"

if [[ -x .venv/bin/python ]]; then
    DEMO_PYTHON=.venv/bin/python
elif command -v python3.12 >/dev/null 2>&1; then
    DEMO_PYTHON=python3.12
elif command -v python3 >/dev/null 2>&1; then
    DEMO_PYTHON=python3
else
    open demo/index.html
    exit 0
fi

exec "$DEMO_PYTHON" -m scripts.demo --open "$@"
