# FerOS

A server-first operating system written in [Ferra](https://github.com/datnp1003/ferra).

## Status

Design only. The full design lives in [FEROS.md](FEROS.md) — 10 module groups
(M1–M10) across 4 layers, a module dependency/impact map, and a phased roadmap
(F0–F8, then user management, UI, and GPU after F8).

FerOS needs Ferra v3.0 (freestanding mode, raw pointers, inline asm,
`volatile`) before the first kernel code (phase F0) can be written.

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
