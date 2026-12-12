#!/bin/sh
# tests/qemu/desktop-ui.sh — Desktop UI gate (docs/DESKTOP-UI.md).
# Builds the Desktop edition and drives the GUI in QEMU:
# sign-in failure/success, launcher, Files + error modal,
# Terminal shell session, Settings values
# (tests/host/desktop-ui-drive.py, screendump pixel probes +
# QMP input injection). Dumps land in build/desktop-ui/.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/desktop-ui
python3 tools/gen-user.py > /dev/null
./scripts/build.sh desktop > build/desktop-ui/build-desktop.log 2>&1
python3 tests/host/desktop-ui-drive.py \
    build/desktop/feros-desktop.elf \
    build/desktop/feros-desktop.img
