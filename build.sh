#!/bin/sh
# build.sh — build the FerOS F0 kernel image (build/feros.elf).
#
#   1. Ferra (v3.0) compiles kernel/main.fer freestanding to GNU asm
#      (build/kernel.s). No --boot: the Multiboot2 header lives in
#      kernel/boot.s, the only header in the image.
#   2. GNU as assembles the boot stub (build/boot.o) and the Ferra
#      asm (build/kernel.o).
#   3. GNU ld links them with kernel/linker.ld: stub first at
#      0x100000, entry = boot_entry.
#
# Usage: ./build.sh            (from the repo root)
#        ./build.sh check      (also run the structural checks)
set -e
cd "$(dirname "$0")"
FERRA="$HOME/workspace/work/ferra-lang/release/ferra-3.0.0-linux-x86_64"

mkdir -p build
"$FERRA" build kernel/main.fer --target freestanding-x86_64 --emit-asm --output build/kernel
as kernel/boot.s -o build/boot.o
as build/kernel.s -o build/kernel.o
ld -T kernel/linker.ld build/boot.o build/kernel.o -o build/feros.elf
echo "built build/feros.elf"

if [ "$1" = "check" ]; then
    ./check.sh
fi
