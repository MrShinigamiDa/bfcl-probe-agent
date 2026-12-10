#!/usr/bin/env bash
# Install dependencies into the active (or given) Python and build the corpus.
#   PY=/path/to/python scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-python}"
"$PY" -m pip install -r requirements.txt
"$PY" -m pip install --no-deps -e vendor/bfcl
"$PY" -m pip install --no-deps -e .
[ -f .env ] || cp .env.example .env
"$PY" -m bfcl_probe.cli build-corpus
"$PY" -m pytest -q
