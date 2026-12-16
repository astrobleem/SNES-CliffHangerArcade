#!/usr/bin/env bash
# Build a playable set from a local Cliff Hanger framefile or video and audio.
set -euo pipefail
cd "$(dirname "$0")/.."
args=()
rom=1
for arg in "$@"; do
    case "$arg" in
        -h|--help)
            echo "Usage: bash tools/build_dist.sh [--skip-rom] [conversion options]"
            echo "For a partial build use tools/generate_msu_data_cliff.py directly."
            exec python3 tools/generate_msu_data_cliff.py --help ;;
        --skip-rom) rom=0 ;;
        --skip-package|--skip-audio|--chapter|--scene|--chapter=*|--scene=*)
            echo "Partial build requested. Run python3 tools/generate_msu_data_cliff.py directly." >&2
            exit 2 ;;
        *) args+=("$arg") ;;
    esac
done
if ((rom)); then
    make -j"${JOBS:-4}"
elif [[ ! -s distribution/CliffHangerArcade.sfc ]]; then
    echo "--skip-rom requires distribution/CliffHangerArcade.sfc" >&2
    exit 1
fi
python3 tools/generate_msu_data_cliff.py "${args[@]}"
python3 tools/verify_msu.py distribution/CliffHangerArcade.msu --require-complete --require-audio
python3 tools/generate_manifest.py distribution
