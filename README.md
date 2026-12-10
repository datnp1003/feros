# FerOS

A server-first operating system written in [Ferra](https://github.com/datnp1003/ferra).

## Status

Design + F0 done. The full design lives in [FEROS.md](FEROS.md) — 10 module groups
(M1–M10) across 4 layers, a module dependency/impact map, and a phased roadmap
(F0–F8, then user management, UI, and GPU after F8).

**F0 (2026-12-10): the first kernel boots on QEMU.** `kernel/main.fer`
prints "Hello, FerOS" to serial and VGA; `kernel/boot.s` is the 32-bit
Multiboot2/PVH stub that switches to long mode. Details, decisions
(V3.0.md §10 Q1), and measured gates: [F0.md](F0.md).

FerOS needs Ferra v3.0 (freestanding mode, raw pointers, inline asm,
`volatile`) — released as Ferra 3.0.0.

## Build and boot (F0)

```sh
./build.sh check   # Ferra 3.0.0 -> build/feros.elf, structural checks
./qemu-test.sh     # needs qemu-system-x86_64: serial + VGA gates
```

Requires the Ferra 3.0.0 binary at
`../ferra-lang/release/ferra-3.0.0-linux-x86_64` and GNU `as`/`ld`.
QEMU: `apt-get install -y qemu-system-x86`.

## Design at a glance

- **Server first, monolithic kernel** (ring 0 / ring 3), UEFI or Multiboot boot,
  x86-64 ELF64 only, QEMU + virtio first
- **4 layers:** applications → system services → kernel → drivers & hardware
- **Filesystem:** Linux/FHS-like tree (`/bin`, `/etc`, `/tmp` on ramdisk,
  `/home`, `/dev`); single-user first, user management after F8
- **UI:** user space (ring 3), never in the kernel; Wayland-style merged
  display server + compositor; GPU driver in two steps (framebuffer, then
  2D/3D acceleration via virtio-gpu). CUDA is out of scope.
- **Limits:** 64 MB for kernel + shell, no swap at first, single CPU first

## License

TBD.
