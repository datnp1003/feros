# FerOS

A server-first operating system written in [Ferra](https://github.com/datnp1003/ferra).

## Status

Design + F0 + F1 + F2 + F3 + F4 + F5 + F6 + F7 + F8 + Phase A hardening + Phase B editions build + Phase C server completeness + Phase D server completeness part 2 + Phase E Desktop unblock done (see [PHASE-D.md](docs/phases/PHASE-D.md) / [PHASE-E.md](docs/phases/PHASE-E.md) for honest subsets). The full design lives in [FEROS.md](docs/FEROS.md) — 10 module groups
(M1–M10) across 4 layers, a module dependency/impact map, and a phased roadmap
(F0–F8, then user management, UI, and GPU after F8).

**F0 (2026-12-10): the first kernel boots on QEMU.** `kernel/main.fer`
prints "Hello, FerOS" to serial and VGA; `kernel/boot.s` is the 32-bit
Multiboot2/PVH stub that switches to long mode. Details, decisions
(V3.0.md §10 Q1), and measured gates: [F0.md](docs/phases/F0.md).

**F1 (2026-12-10): memory management (M2).** Physical page allocator
(bitmap over the bootloader memory map), 4 KiB page tables (replacing
the stub's 2 MiB map), slab kernel heap with double-free detection and
page reclamation, and a 14-test boot self-test (14/14 pass, QEMU exit
33). The generated Ferra `_start` is now wired in as the 64-bit half
of the entry path. Details, decisions, Ferra 3.1.0 quirks found, and
measured gates: [F1.md](docs/phases/F1.md).

**F2 (2026-12-10): scheduler (M3).** IDT with assembly interrupt
stubs + a Ferra handler, 8259 PIC remap, PIT timer at ~100 Hz
(divisor 11932), preemptive round-robin scheduler over a task table
with per-task kernel stacks (guard page each) and fabricated interrupt
frames, `yield` (`int 129`) and `sleep` (wake tick), and a page-fault
handler that prints CR2 and exits cleanly. Three test tasks print
`ABC` in turn (interleaved, not sequential), a 100 ms sleep advances
the tick counter by exactly 10, 46 context switches observed, and the
page-fault handler fires on the unmapped 0x50000000 — 6/6 scheduler
tests pass, QEMU exit 33, boot 775–824 ms. All tasks share the one
kernel address space (no CR3 switch until user processes in F5).
Details, decisions, Ferra 3.1.0 quirks found, and measured gates:
[F2.md](docs/phases/F2.md).

**F3 (2026-12-10): syscalls (M4).** `int 0x80` ABI (exit/read/write/spawn/yield/sleep, negative-errno returns), ring-3 user programs with their own user stacks and a TSS (`rsp0`) kernel stack per task, user-pointer validation by page-table walk (a bad pointer returns -14, never a kernel crash), deferred spawn (the interrupt handler never allocates), and ring-3 fault isolation (a privileged `cli` in ring 3 faults with #GP and kills only that task, exit 141). Two user programs write via syscall and exit 0, a third is spawned via syscall, and the reaped stacks return the free-page count exactly to baseline — 7/7 F3 tests pass, QEMU exit 33, boot 886–959 ms. F1 14/14 and F2 6/6 re-run with no regression; VGA row 3 `F3 PASS`. Details, decisions, Ferra 3.1.0 quirks found, and measured gates: [F3.md](docs/phases/F3.md).

**F4 (2026-12-10): drivers (M5).** Common driver interface (`init`/`read`/`write`/`interrupt`) over a flat driver state page: interrupt-driven serial (COM1, IRQ4, 256-byte ring buffer, MCR loopback self-test), the PIT timer formalised as a driver (100 Hz, 20 ticks measured in ~200 ms), a PS/2 keyboard driver (8042, IRQ1, scancode set 1 → ASCII with shift/caps, key-event queue readable via `read` fd 0 — a monitor `sendkey a` reaches a ring-3 program as `KBD KEY a`), and a virtio-blk driver (PCI discovery, legacy virtqueue with geometry computed from the reported queue size, polled completion; 8 MiB test drive reads 16384 sectors). Two new syscalls: 6 `disk_read` / 7 `disk_write` (1–8 sectors, user-pointer validated). A kernel-side and a ring-3 sector round-trip both come back byte-identical — 10/10 F4 tests pass, QEMU exit 33, boot 3.15–3.31 s (the 2 s keyboard-program wait dominates). F1 14/14, F2 6/6, and F3 7/7 re-run with no regression; VGA row 4 `F4 PASS`. Details, decisions, the two bugs found while building it (virtqueue geometry, driver-state/task-slot collision), Ferra 3.1.0 quirks found, and measured gates: [F4.md](docs/phases/F4.md).

**F5 (2026-12-10): filesystem (M6).** FerFS — a simple on-disk filesystem (superblock `FERFS001`, 120-inode table, free-space bitmap, 10 direct + 2 indirect blocks, max file 136,192 bytes) with a virtio-blk disk backend and a ramdisk backend — a VFS layer (longest-prefix mounts, path walk, global fd table), devfs (`/dev/console`, `/dev/serial`, `/dev/disk`), the FHS tree at boot (`/bin`, `/etc`, `/tmp` on ramdisk, `/home`, `/dev`), and a minimal ELF64 loader (single PT_LOAD at 0x2000000, no CR3 switch yet). Four new syscalls: 8 `open` / 9 `close` / 10 `mkdir` / 11 `list`; the syscall ABI is now frozen. A kernel-side and a ring-3 file round-trip both come back byte-identical (ramdisk and disk), the disk content survives a reboot (`PERSIST CREATED` then `PERSIST OK` on the same image), and the loader runs `/bin/hello` from disk (`HELLO FROM DISK`) — 12/12 F5 tests pass, QEMU exit 33, boot 3.49–3.59 s. F1 14/14, F2 6/6, F3 7/7, and F4 10/10 re-run with no regression; VGA row 5 `F5 PASS`. Also fixes the F4 `blk_rw` poll-deadline flake (1M → 50M iterations). Details, decisions, the bugs found while building it (VFS component-buffer clobbering, mount-point ordering), Ferra 3.1.0 quirks found, and measured gates: [F5.md](docs/phases/F5.md).

**F6 (2026-12-10): shell (M9).** The shell as the `init` process (PID 1, ring 3, spawned by the kernel at boot): line input with echo/backspace from the console (keyboard ring, then serial ring), built-ins `echo`, `ls`, `cat`, `help`, `halt`/`exit`, bare names resolving under `/bin`, and external programs via two new syscalls — 12 `exec` and 13 `wait` (both deferred to main, F3 D5 pattern) — with arguments passed on a fixed argv page at 0x2200000 (argc, pointers, strings; max 8 args). A filesystem lock (`VFS_LOCK`, try-lock, EAGAIN on contention) closes the F5 open item, and task-slot reuse (`sched_free_slot`, `MAX_TASKS` 12 → 16) closes the F5 D6 open item. The shell survives a bad command (`nosuchcmd: not found`, prompt again). An expect-style driver proves the interactive session over serial: `echo hello`, `ls /bin` → `hello` + `args`, `cat /home/readme.txt`, `hello` → `HELLO FROM DISK`, `/bin/args foo bar` → `ARGS 3: /bin/args foo bar`, `halt` → QEMU exit 33; boot to the shell prompt 3.9–4.6 s. 3/3 F6 tests pass; F1 14/14, F2 6/6, F3 7/7, F4 10/10, and F5 12/12 re-run with no regression; VGA row 6 `F6 PASS`. Details, decisions, the bugs found while building it (stale `VFS_RES_ISDIR`, NOEXEC-for-ENOENT, the blank-disk slot-reuse hang, the 7200-byte shell frame overflowing the 8 KiB user stack), and measured gates: [F6.md](docs/phases/F6.md).

**F7 (2026-12-10): networking (M7).** A virtio-net driver (PCI discovery, two virtqueues, MAC from config, link status; RX polled only, IRQ masked) and a minimal TCP/IP stack — Ethernet, ARP with an 8-entry cache, IPv4, ICMP echo, UDP, and a minimal TCP (client connect + send/receive, listen/accept; retransmit once per second, up to 5 times) — exposed through seven new syscalls, 14 `socket` / 15 `connect` / 16 `send` / 17 `recv` / 18 `listen` / 19 `accept` / 20 `sock_close` (max 4 sockets). The guest is statically addressed 10.0.2.15/24, gateway 10.0.2.2, and runs on QEMU user networking (slirp) and on a socket netdev against a Python peer. Verified byte-identically both ways: a guest TCP client exchanges `HELLO-FEROS`/`HOST-REPLY` with a host listener, a guest UDP client exchanges `PING-UDP!`/`PONG-UDP!` with the peer, a guest listen server on 9100 echoes `HOST-HELLO` back to a host client (over slirp `hostfwd` and over the peer), and the guest answers host ARP requests and pings. Two real bugs found while building it: the handler-context RX chain (~12.6 KiB of Ferra frames) overflowed the 8 KiB kernel stack and triple-faulted the first socket test — fixed by splitting RX into a shallow collect (handler-safe) plus a deep process (main context only) and 4-page kernel stacks — and ARP replies were silently dropped because the receive path called the locking ARP sender while already holding `NET_BUSY`. One environment limitation is documented, not worked around: QEMU user networking drops guest UDP datagrams on this host (valid datagrams, verified against the peer; slirp's own DNS proxy also stays silent), so the UDP gate runs on the socket peer. 5/5 F7 tests pass; F1 14/14, F2 6/6, F3 7/7, F4 10/10, F5 12/12, and F6 3/3 re-run with no regression; VGA row 7 `F7 PASS`; boot to the shell prompt 6.9 s. Details, decisions, the socket API, the bugs found while building it, and measured gates: [F7.md](docs/phases/F7.md).

**F8 (2026-12-10): web server (M7 + M9).** A complete web server running ON FerOS — `/bin/httpd`, a ring-3 program started at boot before the shell, serving on 10.0.2.15 with QEMU host forwarding so the host can curl it. Static files from the F5 filesystem with MIME types (`.html`, `.css`, `.js`, `.json`, `.txt`, `.png`), routing with path parameters (`/api/echo/{name}`), JSON request/response (`POST /api/echo` echoes the `"name"` from the request body), thread-per-connection on the F2 scheduler, request logging with millisecond timing, and a config file `/etc/httpd.conf` (`port`, `root`; defaults 80, `/www`). Sockets raised 4 → 8 (1 listen + 7 children), one new syscall 21 `ticks`, a kernel task auto-reaper so finished handler threads do not leak task slots, and an 8-page kernel-provided shared region for httpd's state (Ferra has no `static`). Verified from the host with curl: `GET /` 200, `/api/hello` 200 valid JSON, five static files 200 with correct `Content-Type` (`/logo.png` byte-identical, 7,028 bytes over the multi-chunk send path), 404 for a missing path, 4 simultaneous requests all 200, the request log in the transcript, and the config honoured on both axes (port 8081 + root `/www2` in a second boot). TLS, reverse proxy, load balancing, HTTP/2, and caching are explicitly out of scope. 3/3 F8 tests pass; F1 14/14, F2 6/6, F3 7/7, F4 10/10, F5 12/12, F6 3/3, and F7 5/5 re-run with no regression; VGA row 8 `F8 PASS`; boot to `HTTPD listening` 7.2–7.4 s wall-clock, request latency 0.37–0.72 s (1.20 s for the 7 KiB PNG) on this TCG host. Details, decisions, the routing/MIME/config tables, the bugs found while building it, and measured gates: [F8.md](docs/phases/F8.md).

**Phase A (2026-12-11): hardening.** The F8 concurrent-request
drops are fixed — root cause was virtio-net RX: 8 RX buffers
re-armed without ever kicking the RX queue, so one 4-connection
burst filled every buffer, QEMU stopped delivering frames, and
RX wedged permanently (round 0: 3/4, later rounds 0/4). Fixes:
RX queue kick, RX buffers 8 → 32, SYN_RCVD payload fall-through,
in-sequence FIN check, `sock_close` keeps the slot in
`TCP_FIN_WAIT` until FIN+data are ACKed, SYN_RCVD timeout, an
httpd slot-buffer off-by-one, and httpd accept retry. Gate:
5/5 consecutive runs of 5 rounds × 4 simultaneous requests,
100/100 HTTP 200. RAM above 1 GiB is mapped (4 KiB pages below
1 GiB, 2 MiB large pages above, cap 16 GiB; verified at `-m 2G`
and `-m 4G`, 262,109 / 786,397 free pages above 1 GiB). A
GRUB/ISO boot path is tested in QEMU (`scripts/make-iso.sh` →
`build/feros.iso`, BIOS El Torito + Multiboot2; same F1–F8
self-test counts, httpd curl, exit 33 from `-cdrom`; UEFI and
real hardware are not done yet). The Ferra pin moved
3.1.0 → 4.5.0 after build/boot gates passed on the 4.5.0 image.
Details, root-cause evidence, and measured gates:
[PHASE-A.md](docs/phases/PHASE-A.md).

**Phase B (2026-12-11): editions build (§17).** One source tree,
each edition a declaration: `editions/server.toml` and
`editions/desktop.toml` list kernel modules + user-space
packages, validated against a registry in `tools/edition.py`
(unknown names are build errors). `./scripts/build.sh` (Server, default)
and `./scripts/build.sh desktop` generate the kernel config constants
(`EDITION_NAME`/`EDITION_NET`/`EDITION_HTTPD_AUTOSTART`) from the
declaration, build only the declared packages, and assemble
kernel ELF + FerFS disk (with `/etc/edition` manifest) + GRUB ISO
per edition. Toggle proof in QEMU: `httpd_autostart = false` and
a no-networking variant both boot with httpd/net genuinely not
running and the shell intact. (At Phase B time Desktop was
honestly Server + stub manifest with the GUI components
`planned`/`MISSING`; Phase E below made them real.) Gates:
Phase B gate all PASS (server
15/15, toggle 14/14+14/14, unknown 3/3, desktop 15/15),
scripts/check.sh 154/154, tests/qemu/boot.sh, tests/qemu/f8.sh and Phase A conc
(20/20 HTTP 200) re-run green. Details: [PHASE-B.md](docs/phases/PHASE-B.md).

**Phase C (2026-12-11): server completeness part 1.** Per-process
address spaces (CR3 switch per task) as the foundation, then:
daemon supervision from `/etc/services/*.svc` (restart policies
always/on-failure/never, backoff capped at 8 s, logs in
`/var/log`; httpd runs as user `www`, uid 80, and the Phase B
`httpd_autostart` toggle still works); user management
(uid/gid per process, `/etc/passwd` + `/etc/shadow`, login
prompt when users exist, embedded root shell as the documented
recovery path, per-file owner/group/mode enforced in the VFS;
passwords use `feros1` salted iterated SHA-256, 20,000
iterations — explicitly **not Argon2id yet**); `ferra-pkg`
install/upgrade/remove/list from local `.ferpkg` bundles with
checksums and an installed database, plus A/B kernel slots
with activation, failure counting, and fallback bookkeeping
(boot-time slot selection still needs a bootloader — the gate's
host script plays that role); a default-deny firewall
(`/etc/firewall`, `/bin/fw`, reload without reboot); and a cron
daemon (`/etc/crontab`, jobs run as the named user, CMOS RTC
clock, no NTP yet). Gates: services 12/12, users 20/20, pkg
14/14, firewall 10/10, cron 7/7, A/B 19/19; scripts/check.sh 154/154,
tests/qemu/boot.sh, tests/qemu/f8.sh, Phase A conc (20/20), and
Phase B all re-run green. Details and honest limits:
[PHASE-C.md](docs/phases/PHASE-C.md).

**Phase D (2026-12-11): server completeness part 2.** DHCP
client (lease applied, static fallback; slirp DHCP works,
gate 14/14), DNS resolver with TTL cache (peer gate 10/10;
slirp DNS still blocked by the F7 guest-UDP drop), IPv6
link-local + ::1 with ICMPv6/ND and UDP/TCP (peer gate
11/11), freestanding crypto extracted from Ferra
`packages/crypto` (vectors + 200,000-byte FerFS chained-
indirect file, gate 13/13), HTTPS via `/bin/httpsd` (TLS 1.3
X25519 + ChaCha20-Poly1305, self-signed P-256 cert stored on
disk, curl/openssl gate 12/12), SSH server subset
(curve25519 + ECDSA host key + aes128-ctr + hmac-sha2-256, password auth,
built-in shell), ACME HTTP-01 challenge responder only
(full client blocked, documented), and a fail2ban equivalent
(auth-log watcher + kernel ban list + `fw bans|ban|unban`).
Details, environment limits, and honest subsets:
[PHASE-D.md](docs/phases/PHASE-D.md).

**Phase E (2026-12-12): Desktop unblock.** Modern-virtio
transport in the kernel; virtio-gpu framebuffer driver (fixed
1024×768, SYS_GPU claim/map/flush, kernel boot pattern);
virtio-input tablet + PS/2 keyboard reroute (SYS_INPUT);
shared-memory (SYS_SHM, uid permissions) and named-pipe
(SYS_PIPE) syscalls plus SYS_KILL; a ring-3 display
server/compositor (supervised service, V4.3 §1 protocol over
the named pipe `display`, Welcome carries a trailing shm id,
one window per client, focus border + software cursor); the
desktop shell client is the Ferra ui-demo widget tree rendered
with the vendored `packages/ui` toolkit, plus a second
gui-apps client window. The Desktop edition is real: full
Server set + GUI packages, nothing MISSING, boots to a
graphical desktop with virtio-gpu/tablet and to the shell
without them. Gates: gpu 13/13, input 10/10, shm 8/8, pipe
8/8, desktop 19/19 (screendump probes, QMP clicks routed to
both clients, display-server kill → supervisor restart),
edition 12/12. Honest limits: no 3D acceleration/CUDA, fixed
resolution, CPU full-screen compositing (slow under TCG),
theme files/PNG icons not shipped, an intermittent
exec-entry fault not yet root-caused. Details:
[PHASE-E.md](docs/phases/PHASE-E.md).

FerOS needs Ferra freestanding mode (raw pointers, inline asm,
`volatile`, from Ferra v3.1); it is built with the Ferra 4.5.0
binary since Phase A.

## Build and boot (Phase B editions; Phase A gates below)

```sh
./scripts/build.sh           # Server edition from editions/server.toml ->
                     # build/feros-server.{elf,img,iso} + legacy paths
./scripts/build.sh desktop   # Desktop edition -> build/desktop/feros-desktop.{elf,img,iso}
                     # (Server + virtio-gpu/display-server/desktop/gui-apps)
./scripts/build.sh check     # Server edition + structural checks (169 checks)
./tests/qemu/phaseb.sh  # Phase B gates: server|toggle|unknown|desktop
./tests/qemu/phasec.sh all  # Phase C gates: services|users|pkg|firewall|cron|ab
./tests/qemu/phased.sh all  # Phase D gates: dhcp|dns|ipv6|crypto|https|ssh|fail2ban|acme
./tests/qemu/phasee.sh all  # Phase E gates: gpu|input|shm|pipe|desktop|edition
./tests/qemu/boot.sh     # needs qemu-system-x86_64 + python3: serial self-test + VGA gates
./tests/qemu/f4.sh  # needs qemu-system-x86_64 + python3: virtio-blk drive
                   # + monitor sendkey (the live keyboard test)
./tests/qemu/f5.sh  # needs qemu-system-x86_64 + python3: boots twice on one
                   # disk image (the persistence gate)
./tests/qemu/f6.sh  # needs qemu-system-x86_64 + python3: the interactive
                   # shell session over serial (echo/ls/cat/hello/args/halt)
./tests/qemu/f7.sh  # needs qemu-system-x86_64 + python3: networking gates —
                   # slirp TCP client + hostfwd listen server, then the
                   # socket peer (TCP + UDP + host-initiated probes)
./tests/qemu/f8.sh  # needs qemu-system-x86_64 + python3 + curl: the web
                   # server gates — curl via slirp hostfwd (default
                   # config, then port 8081 + root /www2)
./tests/qemu/phasea.sh conc  # Phase A: 5 rounds x 4 simultaneous curls
./tests/qemu/phasea.sh ram   # Phase A: boot -m 2G and -m 4G, RAM report
./scripts/make-iso.sh      # needs grub-mkrescue + xorriso: build/feros.iso
./tests/qemu/phasea.sh iso   # Phase A: GRUB ISO boot from -cdrom
./tests/qemu/phasea.sh       # all Phase A gates, sequentially
```

Requires GNU `as`/`ld` and the Ferra 4.5.0 binary (default
`$HOME/workspace/work/ferra-lang/release/ferra-4.5.0-linux-x86_64`;
override with `FERRA=/path/to/ferra ./scripts/build.sh`).
QEMU: `apt-get install -y qemu-system-x86`.
ISO: `apt-get install -y grub-pc-bin grub-common xorriso`.

## Repository layout

```
kernel/        kernel source (main.fer), boot + ISR stubs, linker script
user/          ring-3 programs + linker scripts (src/ holds the
               hand-written bodies tools/gen-user.py expands)
rootfs/        files installed into the disk image: etc/httpd.conf, www/, www2/
editions/      edition declarations (server.toml, desktop.toml)
boot/          GRUB configuration for the ISO
scripts/       build.sh (build an edition), check.sh (structural ELF
               checks), make-iso.sh (GRUB ISO)
tests/qemu/    QEMU gate scripts: boot.sh (F1-F8 self-test + VGA),
               f4.sh ... f8.sh, phasea.sh ... phasee.sh, httpd-alt.conf
tests/host/    host-side peers and QEMU drivers used by the gates
               (hostecho/hostlisten/hostpeer, phasec/phased/phasee-drive)
tools/         build-time tools: mkferfs.py / mkferpkg.py (disk image
               and package builders), edition.py, gen-*.py /
               gen_*.py (generated sources), prelude.fer, ...
docs/          FEROS.md (design) and phases/F0-F8.md,
               phases/PHASE-A.md ... PHASE-E.md (per-phase decisions
               + measured gates)
```

## Design at a glance

- **Server first, monolithic kernel** (ring 0 / ring 3), UEFI or Multiboot boot,
  x86-64 ELF64 only, QEMU + virtio first
- **4 layers:** applications → system services → kernel → drivers & hardware
- **Filesystem:** Linux/FHS-like tree (`/bin`, `/etc`, `/tmp` on ramdisk,
  `/home`, `/dev`, `/var/log`, `/boot`); user management since Phase C (§10)
- **UI:** user space (ring 3), never in the kernel; Wayland-style merged
  display server + compositor; GPU driver in two steps (framebuffer, then
  2D/3D acceleration via virtio-gpu). CUDA is out of scope.
- **Limits:** 64 MB for kernel + shell, no swap at first, single CPU first

## License

TBD.
