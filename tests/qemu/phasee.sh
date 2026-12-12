#!/bin/sh
# tests/qemu/phasee.sh — Phase E (Desktop unblock) gates.
# See PHASE-E.md. Subcommands: gpu input shm pipe desktop edition all
# Boots the Desktop edition with virtio-gpu + virtio-tablet and
# verifies the screen by QEMU monitor screendump pixel probes
# (tests/host/phasee-drive.py).
#
# The gpu/input/shm/pipe scenarios exercise the kernel syscalls
# directly through guitest, so they boot a variant declaration
# without the display-server/desktop/gui-apps packages (the real
# display server would claim the framebuffer and input first).
# The desktop/edition scenarios boot the real Desktop edition.
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/phasee
python3 tools/gen-user.py > /dev/null

gate() {  # scenario
    echo "== Phase E: $1 =="
    case "$1" in
        desktop|edition)
            ./scripts/build.sh desktop > build/phasee/build-desktop.log 2>&1
            python3 tests/host/phasee-drive.py "$1" \
                --kernel build/desktop/feros-desktop.elf \
                --disk build/desktop/feros-desktop.img
            ;;
        *)
            grep -v '"display-server",\|"desktop",\|"gui-apps",' \
                editions/desktop.toml > build/phasee/desktop-test.toml
            FEROS_EDITION_FILE=build/phasee/desktop-test.toml \
            FEROS_OUT_DIR=build/phasee-test \
                ./scripts/build.sh desktop > build/phasee/build-test.log 2>&1
            python3 tests/host/phasee-drive.py "$1" \
                --kernel build/phasee-test/feros-desktop.elf \
                --disk build/phasee-test/feros-desktop.img
            ;;
    esac
}

case "${1:-all}" in
    gpu|input|shm|pipe|desktop|edition) gate "$1" ;;
    all) for g in gpu input shm pipe desktop edition; do gate "$g"; done ;;
    *) echo "usage: $0 [gpu|input|shm|pipe|desktop|edition|all]" >&2; exit 2 ;;
esac
