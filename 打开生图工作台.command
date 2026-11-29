#!/bin/sh
cd "$(dirname "$0")" || exit 1
set -e
if [ ! -x .venv/bin/python ]; then
  python3.12 -m venv .venv || { echo "请先安装 Python 3.12，再重新打开工作台。"; read -r answer; exit 1; }
fi
.venv/bin/python -c 'import PIL' 2>/dev/null || .venv/bin/python -m pip install -r requirements-collection.txt
exec .venv/bin/python -m scripts.studio --open
