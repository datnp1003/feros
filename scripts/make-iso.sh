#!/bin/sh
# scripts/make-iso.sh — build a GRUB-bootable CD image
# (Phase A task 3, see PHASE-A.md; Phase B: per-edition paths).
#
# Layout inside the ISO:
#   /boot/feros.elf        the kernel (scripts/build.sh output, Multiboot2)
#   /boot/grub/grub.cfg    boot/grub/grub.cfg (multiboot2 entry)
# grub-mkrescue adds the BIOS El Torito boot image (i386-pc) and
# the GRUB modules. This is a BIOS/Multiboot2 ISO; UEFI boot is
# not included yet (no grub-efi image, no EFI stub in the kernel).
#
# Usage: ./scripts/make-iso.sh [kernel.elf] [out.iso]
#   defaults: build/feros.elf -> build/feros.iso (legacy Server paths).
#   Edition builds pass e.g. build/desktop/feros-desktop.elf
#   build/desktop/feros-desktop.iso.
# Needs: grub-mkrescue (grub-common + grub-pc-bin) and xorriso.
#   apt-get install -y grub-pc-bin grub-common xorriso
set -e
cd "$(dirname "$0")/.."

if ! command -v grub-mkrescue >/dev/null 2>&1; then
    echo "FAIL: grub-mkrescue not installed (apt-get install -y grub-pc-bin grub-common xorriso)" >&2
    exit 2
fi
if ! command -v xorriso >/dev/null 2>&1; then
    echo "FAIL: xorriso not installed (apt-get install -y xorriso)" >&2
    exit 2
fi
KERNEL_ELF="${1:-build/feros.elf}"
OUT_ISO="${2:-build/feros.iso}"
if [ ! -f "$KERNEL_ELF" ]; then
    echo "FAIL: $KERNEL_ELF missing — run ./scripts/build.sh first" >&2
    exit 2
fi
OUT_DIR=$(dirname "$OUT_ISO")
mkdir -p "$OUT_DIR"
rm -rf "$OUT_DIR/iso"
mkdir -p "$OUT_DIR/iso/boot/grub"
cp "$KERNEL_ELF" "$OUT_DIR/iso/boot/feros.elf"
cp boot/grub/grub.cfg "$OUT_DIR/iso/boot/grub/grub.cfg"
grub-mkrescue -o "$OUT_ISO" "$OUT_DIR/iso" 2>"$OUT_DIR/mkrescue.log"
echo "built $OUT_ISO ($(wc -c < "$OUT_ISO") bytes)"
