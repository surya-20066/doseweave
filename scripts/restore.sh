#!/usr/bin/env bash
set -euo pipefail

INCLUDE_RESEARCH=0
SENSITIVE_BACKUP=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --include-research) INCLUDE_RESEARCH=1; shift ;;
    --sensitive-backup) SENSITIVE_BACKUP="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

echo "=== DoseWeave AI Automated Recovery (POSIX) ==="

git lfs install
git lfs pull

if [[ ! -d ".venv" ]]; then
  python3 -m venv .venv
fi

PY="./.venv/bin/python"
"$PY" -m pip install --upgrade pip
"$PY" -m pip install -r requirements-lock.txt

npm ci --prefix maps

if [[ -n "$SENSITIVE_BACKUP" ]]; then
  "$PY" scripts/restore_sensitive.py -i "$SENSITIVE_BACKUP"
fi

if [[ "$INCLUDE_RESEARCH" -eq 1 ]]; then
  "$PY" scripts/setup_runtime.py --include-research
else
  "$PY" scripts/setup_runtime.py
fi

echo "[OK] Recovery complete. Run Streamlit with: ./.venv/bin/python -m streamlit run app.py"
