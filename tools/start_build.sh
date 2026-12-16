#!/bin/bash
# Start build in background with logging

set -euo pipefail
cd "$(dirname "$0")/.."

# Clean first
make clean

# Start build in the checkout in background
# Use disown to prevent process from being killed when script exits
make -j"${JOBS:-4}" > build.log 2>&1 &
BUILD_PID=$!
disown $BUILD_PID

echo $BUILD_PID > build.pid
echo "Build started with PID: $BUILD_PID"
echo "Monitor progress with: tail -f build.log"
echo "Check status with: ps -p $BUILD_PID"
