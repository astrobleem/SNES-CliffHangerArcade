#!/usr/bin/env bash
# Exercise the production extractor on the first interactive move.
set -euo pipefail
cd "$(dirname "$0")/.."
exec python3 tools/generate_msu_data_cliff.py --chapter csno_move02 --skip-package "$@"
