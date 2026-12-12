#!/bin/sh
# tests/qemu/setup.sh — first-time setup gate (docs/SETUP.md).
# Builds both editions, boots fresh copies of each image, and
# drives the setup wizard (console on Server, GUI on Desktop)
# plus a reboot on the same disk proving setup does not
# reappear and the created credentials authenticate
# (tests/host/setup-drive.py). Dumps/logs land in build/setup-gate/.
# Usage: tests/qemu/setup.sh [server|desktop|all]
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
SCENARIO="${1:-all}"
mkdir -p build/setup-gate
python3 tools/gen-user.py > /dev/null
if [ "$SCENARIO" = "server" ] || [ "$SCENARIO" = "all" ]; then
    ./scripts/build.sh server > build/setup-gate/build-server.log 2>&1
    cp build/feros-server.img build/setup-gate/server.img
fi
if [ "$SCENARIO" = "desktop" ] || [ "$SCENARIO" = "all" ]; then
    ./scripts/build.sh desktop > build/setup-gate/build-desktop.log 2>&1
    cp build/desktop/feros-desktop.img build/setup-gate/desktop.img
fi
python3 tests/host/setup-drive.py "$SCENARIO"
