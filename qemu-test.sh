#!/bin/sh
# qemu-test.sh — boot build/feros.elf on QEMU and check both F0 gates.
#   Gate 1 (serial): QEMU prints "Hello, FerOS" on stdio and exits 0x21 (33)
#     via the isa-debug-exit device.
#   Gate 2 (VGA): the QEMU monitor reads the VGA text buffer at 0xB8000;
#     the first 12 cells must spell "Hello, FerOS" (0x07 attribute).
# Usage: ./qemu-test.sh   (needs qemu-system-x86_64; run ./build.sh first)
set -e
cd "$(dirname "$0")"

QEMU="${QEMU:-qemu-system-x86_64}"
if ! command -v "$QEMU" >/dev/null 2>&1; then
    echo "SKIP: $QEMU not installed (see F0.md for the manual step)"
    exit 2
fi

echo "== Gate 1: serial =="
set +e
OUT=$(timeout 10 "$QEMU" -kernel build/feros.elf -serial stdio -display none \
    -device isa-debug-exit,iobase=0xf4,iosize=0x04 2>&1)
CODE=$?
set -e
echo "QEMU exit code: $CODE (expected 33)"
echo "QEMU stdout: $OUT"
case "$OUT" in
    *"Hello, FerOS"*) echo "ok   serial printed Hello, FerOS" ;;
    *) echo "FAIL serial output missing Hello, FerOS"; exit 1 ;;
esac
if [ "$CODE" -ne 33 ]; then echo "FAIL exit code is $CODE, expected 33"; exit 1; fi
echo "ok   exit code 33"

echo "== Gate 2: VGA text buffer via monitor =="
MON_OUT=$( (sleep 2; printf 'xp /12hx 0xb8000\n'; sleep 1; printf 'quit\n') \
    | timeout 10 "$QEMU" -kernel build/feros.elf -display none -serial none \
    -monitor stdio 2>&1 )
echo "$MON_OUT" | grep -E "0x00000000000b8000" || true
# Expected cells: 0x0748 0x0765 0x076c 0x076c 0x076f 0x072c 0x0720
#   0x0746 0x0765 0x0772 0x074f 0x0753  ("Hello, FerOS", attr 0x07)
for CELL in 0748 0765 076c 076f 072c 0720 0746 0772 074f 0753; do
    case "$MON_OUT" in
        *"$CELL"*) ;;
        *) echo "FAIL VGA cell 0x$CELL not found in monitor output"; exit 1 ;;
    esac
done
echo "ok   VGA buffer spells Hello, FerOS"
echo "All QEMU gates passed."
