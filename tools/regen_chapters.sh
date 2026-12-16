#!/usr/bin/env bash
# Rebuild assembly tables from XML, retaining extracted audio and video.
set -euo pipefail
cd "$(dirname "$0")/.."
make -B -j"${JOBS:-4}" chapters
