# FerOS Phase B — editions build (Server / Desktop declarations)

> Status: **done and verified on QEMU, 2026-12-11.** Phase B
> implements the FEROS.md §17 decision (Dat, 2026-12-11): one
> source tree, each edition a declaration file
> (`editions/server.toml`, `editions/desktop.toml`) listing kernel
> modules + user-space packages, and a build that assembles that
> edition's kernel ELF + FerFS disk + ISO from the declaration.
> The Desktop GUI does **not** exist yet (Phase E) — see
> "Desktop: honest contents" below. Numbers are measured in this
> run (QEMU TCG, `-m 128M`, Ferra 4.5.0 pin from Phase A).
> Nothing was pushed to GitHub.

## Declaration format

```toml
[edition]
name = "server"                 # [a-z0-9][a-z0-9-]*; used in artifact names + boot banner
description = "FerOS Server: ..."

[kernel]
modules = ["serial", "timer", "keyboard", "virtio-blk", "ferfs",
           "vfs", "virtio-net", "networking"]

[packages]
include = ["shell", "hello", "args", "nettest", "dnstest",
           "netlisten", "httpd"]

[services]
httpd_autostart = true          # start /bin/httpd at boot
```

`editions/desktop.toml` is the same plus the planned GUI
components (`virtio-gpu` module; `display-server`, `desktop`,
`gui-apps` packages). A new edition is a new declaration file —
no new kernel code (§17).

## Registry and validation (`tools/edition.py`)

Every name is validated against a registry in `tools/edition.py`
before anything is built. Statuses:

| status | meaning |
|---|---|
| `required` | every edition must declare it; omission is a build error |
| `optional` | implemented; may be omitted, and then it is genuinely not built/run |
| `planned` | in §17 but **not implemented** (Phase E); declaring it warns, installs nothing, and is listed `MISSING` in `/etc/edition` |

Kernel modules: `serial`, `timer`, `keyboard`, `virtio-blk`,
`ferfs`, `vfs` (required); `virtio-net`, `networking` (optional;
`networking` requires `virtio-net`); `virtio-gpu` (planned).

Packages: `shell` (required, kernel-embedded init, no disk file);
`hello`, `args`, `nettest`, `dnstest`, `netlisten`, `httpd`
(optional; the net packages and `httpd` require `networking`;
`httpd` also installs `/etc/httpd.conf`, `/www/*`, `/www2/*`);
`display-server`, `desktop`, `gui-apps` (planned, with their
Phase E dependency chain declared).

Build errors (exit 1, offender named): unknown module/package,
duplicate name, missing required component, unmet dependency,
`httpd_autostart = true` without the `httpd` package or the
`networking` module, malformed TOML, unknown section.

## How the declaration affects the build (the mechanism)

1. **Generated kernel config.** `tools/edition.py generate-kernel`
   copies `kernel/main.fer` to `<out>/kernel-main.fer`, rewriting
   exactly three config constants declared in the kernel source:
   `EDITION_NAME`, `EDITION_NET`, `EDITION_HTTPD_AUTOSTART`
   (defaults in `kernel/main.fer` are the Server values, so
   compiling it directly is unchanged). Ferra compiles the
   generated source. The kernel prints `edition: <name>` at boot;
   `EDITION_NET = false` means `net_init` is never called
   (`net disabled by edition config` on serial, F7 network tests
   skip); `EDITION_HTTPD_AUTOSTART = false` means `/bin/httpd` is
   not loaded at boot even if installed
   (`httpd autostart disabled by edition config`).
2. **Declared packages only.** `scripts/build.sh` builds only the declared
   `user/*.fer` programs, and `tools/mkferfs.py --packages …`
   installs only those into the FerFS image, plus `/etc/edition`
   (the manifest: edition, modules, packages, autostart, and any
   `MISSING` planned components).
3. **Per-edition artifacts.** `<out>/feros-<edition>.elf`,
   `feros-<edition>.img` (8 MiB FerFS), `feros-<edition>.iso`
   (GRUB, via `scripts/make-iso.sh <elf> <iso>`; skipped with a warning if
   grub-mkrescue/xorriso are absent), plus `edition.toml` (the
   declaration as built) and `edition-manifest.txt`.

Honest limitation: the kernel is still the F0–F8 monolith
(`kernel/main.fer`, ~10k lines). Module selection gates
initialisation/execution via the generated constants; it does not
remove a disabled module's code from the image, and no dead-code
elimination is claimed — measured: server, desktop, no-httpd and
no-net kernel ELFs are all exactly 416,712 bytes. Splitting the
monolith so unselected modules are not compiled in at all is
future work (it is not needed for §17's declaration model, and
the toggle proof below shows the selection is real, not
decorative). Loadable runtime modules remain later work (§17).

## How to build each edition

```sh
./scripts/build.sh              # Server (default) -> build/feros-server.{elf,img,iso}
                        #   + legacy build/feros.elf, build/test-disk.img,
                        #     build/feros.iso (scripts/check.sh / qemu gates)
./scripts/build.sh server       # same, explicit
./scripts/build.sh desktop      # Desktop -> build/desktop/feros-desktop.{elf,img,iso}
                        #   (Server system + stub manifest; NO GUI — below)
./scripts/build.sh check        # Server + structural checks (scripts/check.sh)
# Variant from any declaration file (used by the toggle gate):
FEROS_EDITION_FILE=my.toml FEROS_OUT_DIR=build/my ./scripts/build.sh
python3 tools/edition.py validate editions/server.toml   # validate only
./tests/qemu/phaseb.sh   # all Phase B gates (server|toggle|unknown|desktop)
```

## Desktop: honest contents

`./scripts/build.sh desktop` succeeds and produces
`build/desktop/feros-desktop.elf` (416,712 bytes),
`feros-desktop.img` (8,388,608 bytes) and `feros-desktop.iso`
(5,539,840 bytes) — the same sizes as Server, because today the
Desktop image **is** the Server system (same 8 kernel modules,
same 7 packages, httpd autostart) plus a stub marker: the build
prints one warning per planned component, and `/etc/edition` in
the image ends with

```
MISSING (planned, Phase E, not in this image): virtio-gpu display-server desktop gui-apps
```

There is no GPU driver, no display server, no desktop, and no
GUI app in the image, and the boot banner (`edition: desktop`)
plus the manifest say exactly that. It boots and serves httpd
like Server (gate below), which proves the declaration pipeline
end-to-end for a second edition; it must not be described or
released as a GUI desktop.

Left for Phase E: virtio-gpu driver (framebuffer first, §12),
display server/compositor in user space, desktop shell, GUI apps
— at which point those registry entries flip from `planned` to
`optional` and the same declaration builds a real Desktop image.
Also still open from earlier phases and unchanged here: UEFI
boot, real-hardware boot (Dat's manual step), user management,
package manager (§16).

## Gates (measured 2026-12-11)

`./tests/qemu/phaseb.sh` (all): **PASS** in 41.7 s wall-clock.

- **unknown** (3/3): `bogus-module` rejected
  (`unknown kernel module 'bogus-module' (known kernel modules: …)`),
  `bogus-package` rejected by `scripts/build.sh` itself, and removing
  `serial` rejected (`required kernel module 'serial' is not declared`).
- **server** (15/15 driver checks): built from
  `editions/server.toml` (elf 416,712 B, img 8,388,608 B, iso
  5,539,840 B), boot to shell prompt + `HTTPD listening` in
  12,448 ms, banner `edition: server`, F1 14/14, F2 6/6, F3 7/7,
  F4 10/10, F5 12/12, F6 3/3, F7 5/5 (1 skipped: nettest, no host
  listener on this boot), F8 3/3, `curl GET /api/hello` 200,
  4 concurrent `GET /api/hello` all 200, shell `halt` → QEMU
  exit 33.
- **toggle** (14/14 + 14/14): (a) `httpd_autostart = false`
  variant — generated config verified to contain
  `EDITION_HTTPD_AUTOSTART: bool = false`; boot shows
  `httpd autostart disabled by edition config`, no
  `HTTPD listening`, `f8 skipped=1`, F1–F7 unchanged, shell halt
  exit 33, boot 7,072 ms. (b) networking + httpd removed variant
  (modules without `virtio-net`/`networking`, packages only
  `shell,hello,args`) — `EDITION_NET: bool = false` in the
  generated config, only `hello.elf`/`args.elf` built (no
  httpd/nettest/netlisten artifacts), manifest packages exclude
  them; boot shows `net disabled by edition config`, no
  `net mac=` line, `f7 skipped=4` (only the checksum unit test
  ran), `f8 skipped=2`, no `HTTPD listening`, F1–F6 unchanged,
  shell halt exit 33, boot 3,922 ms. (Note: the kernel's
  `TestRun` counts a SKIP in the passed total, so F7/F8 still
  print 5/5 and 3/3; the `skipped=` counts and config lines are
  the toggle evidence.)
- **desktop** (15/15 driver checks): build warns for all 4
  planned components, manifest lists all 4 `MISSING`, image boots
  as Server+stub (banner `edition: desktop`, F1–F8 same counts
  as server, curl 200, 4 concurrent 200, halt exit 33, boot
  12,879 ms).

Existing gates on the default Server build, re-run this phase:

- `./scripts/build.sh check` / `./scripts/check.sh`: **154/154** structural checks.
- `./tests/qemu/boot.sh`: **all QEMU gates passed** (F1–F8 self-tests,
  VGA rows F1–F8 PASS, exit 33).
- `./tests/qemu/f8.sh`: **all F8 gates passed** (both boots;
  4 concurrent 200 in boot 1).
- `./tests/qemu/phasea.sh conc`: **PASS**, 5 rounds × 4
  simultaneous requests, 20/20 HTTP 200.

## Commits (local only, not pushed)

- `759218d` Phase B: edition declarations + registry/validator +
  kernel EDITION_* config hooks
- `89562a3` Phase B: edition-aware build (generated kernel config,
  declared packages only, disk+ISO per edition)
- `15abfca` Phase B: QEMU gate (server boot+curl+concurrency,
  toggle proof, unknown-name errors, desktop honesty)
- (this doc + README status update in the following commit)
