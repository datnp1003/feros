# FerOS Phase A — hardening (post-F8)

> Status: **done and verified on QEMU, 2026-12-11.** Phase A hardens the F0–F8
> server before any new feature work: (1) the F8 concurrent-request
> connection drops, (2) RAM above 1 GiB, (3) a GRUB/ISO boot path
> tested in QEMU. Each task has its own QEMU gate
> (`tests/qemu/phasea.sh conc|ram|iso`) and its own local commit.
> Numbers below are measured in this run, on QEMU 8.2.2
> (`qemu-system-x86_64`, TCG, `-m 128M` unless stated), Ferra
> 4.5.0 from task 1's compiler-pin switch on, 3.1.0 before it. Real-hardware boot remains Dat's manual
> step; nothing here claims it.

## Task 1 — F8 concurrent-request drops: root cause and fix

### Reproduction (unmodified HEAD 593fbcb)

- `./tests/qemu/f8.sh`: all single-request gates pass, then
  `FAIL 4 concurrent GET /api/hello — codes=['200','200','200','000']`
  (the 000 is a curl 15 s timeout, 0 bytes received).
- A dedicated driver (4 simultaneous `GET /api/hello`, repeated
  rounds in one boot, QEMU `filter-dump` pcap) showed it is worse
  than one dropped connection: round 0 was 3/4, and **every later
  round was 0/4** — RX was wedged permanently, while the shell
  still answered `halt` (QEMU exit 33). New SYNs appeared in the
  pcap (slirp retransmitting) but the guest never transmitted
  again.

### Root cause (from the pcap + kernel counters)

The guest had **8 virtio-net RX buffers**, and `net_rx_process`
re-armed each descriptor on the available ring **without ever
notifying (kicking) the RX queue**. QEMU's virtio-net stops
delivering frames once it finds no available RX buffer and does
not resume until the guest kicks the queue.

A 4-connection burst is exactly the trigger: 4 SYN → 4 SYN+ACK →
4 ACK + 4 GET arrive within ~1 ms, while the guest's main-context
`net_poll` runs at most every timer tick (and far slower in wall
time under TCG with syscall spin loops). The 8 ACK/GET frames
filled all 8 RX buffers; the next frame found none, QEMU stopped
the queue, and the guest's re-armed buffers were never seen by
the device again. Temporary serial diagnostics confirmed the
wedge state: `busy=0`, `net_poll` iterations still increasing,
RX queue head==tail, `rx_used=14`/`rx_count=14` frozen (boot 3 +
4 SYN + 7 of the burst; the 8th burst frame was never delivered),
the 4th connection's socket stuck ESTABLISHED with its GET
unprocessed, and all later SYNs undelivered. Sequential requests
never filled all 8 buffers between polls, which is why F8's
single-request gates always passed and the concurrent gate was
flaky (it depended on poll timing).

### Fixes (kernel/main.fer, user/httpd.fer)

1. **Kick the RX queue after re-arming** (`net_rx_process` writes
   the queue-notify register for queue 0 when it re-armed at
   least one descriptor). This is the root-cause fix.
2. **RX buffers 8 → 32** (`NET_RX_BUFS`; 16 pages, RX queue in
   the driver page grows to 32 entries, head/tail move to words
   464/465), so a burst has headroom between polls.
3. **SYN_RCVD payload fall-through**: when the final ACK also
   carries data (coalesced ACK+request, or the bare ACK was lost
   and only the request segment arrives), the payload was dropped
   and only recovered by the peer's retransmit timer. It now
   falls through to the ESTABLISHED handling.
4. **FIN sequence check**: an in-sequence FIN advances `RCV_NXT`;
   a retransmitted/out-of-order FIN no longer drifts it.
5. **Close keeps the socket until ACKed** (new `TCP_FIN_WAIT`
   state): `sock_close` on an established socket sends FIN and
   keeps the slot until the peer ACKs the FIN and any unacked
   data before it, retransmitting data/FIN once a second, up to
   5 times, then freeing the slot. The old code freed the slot
   immediately after staging the FIN, so a lost response segment
   could never be retransmitted — the peer held the FIN and hung
   until its own timeout. Cost: a closed slot lingers until the
   FIN ACK is processed (normally the next poll; ~5 s worst case
   if the peer vanished).
6. **SYN_RCVD timeout**: a half-open child resends SYN+ACK once a
   second and frees its slot after 5 retries (it used to leak
   the slot forever if the peer vanished mid-handshake).
7. **httpd slot-buffer off-by-one**: the per-connection buffer
   was `SH_BASE + 4096 + slot*4096 + 4096`, one page too far —
   slot 6 landed one page past the 8-page shared region, on a
   kernel-only page, so the 7th concurrent connection could
   never be served. Now page `1 + slot`, as documented in F8.md.
8. **httpd accept retry**: a full slot table or a failed handler
   spawn (previous round's threads still exiting/being reaped)
   is retried for ~2 s instead of closing the accepted
   connection at once (back-to-back 7-connection bursts were
   answered with an empty reply).

### Measured gates (task 1)

| Gate | Result |
|---|---|
| Reproduction on HEAD 593fbcb | F8 script: 3/4 concurrent (one `000`); driver: round 0 3/4, rounds 1–2 0/4, RX wedged |
| `./tests/qemu/phasea.sh conc` (5 rounds × 4 simultaneous) | **5/5 consecutive runs pass** (100/100 requests 200, each run a fresh boot) |
| 7 simultaneous (max: 1 listen + 7 children), back-to-back rounds | 3 rounds × 7, all 200 (before fix 7: round 0 7/7, then empty replies) |
| `./tests/qemu/f8.sh` | All gates pass, incl. 4 concurrent all 200, Boot 2 alt config, exit 33 (30.6 s) |
| `./tests/qemu/boot.sh` | All QEMU gates pass (F1–F8 self-tests, VGA rows, exit 33) |
| `./scripts/build.sh check` / `./scripts/check.sh` | 154 structural checks pass; httpd.elf 129,144 bytes (FerFS cap 136,192) |

Still a documented limit: 8 sockets total (1 listen + 7
children). An 8th simultaneous connection gets no child slot;
its SYN is dropped and the peer retransmits until a slot frees
or it gives up. Raising the socket table is future work.

### Compiler pin: Ferra 3.1.0 → 4.5.0

`scripts/build.sh` pinned the Ferra 3.1.0 binary. Phase A tested the
4.5.0 binary (`ferra-4.5.0-linux-x86_64`): it builds the kernel
and all user programs, `./scripts/build.sh check` passes 154/154
(httpd.elf 129,184 bytes), and `tests/qemu/boot.sh`,
`tests/qemu/f8.sh`, and `tests/qemu/phasea.sh conc` all pass on
the 4.5.0-built image. The pin is therefore switched to 4.5.0.
The kernel source still targets the 3.1 freestanding feature
set; no 4.x language features are used yet.

## Task 2 — RAM above 1 GiB

### What limited it

`MAX_MAP` capped the identity map (and therefore the PMM) at
1 GiB, `pt_init` built a single PD of 4 KiB tables, and two
test addresses assumed nothing above 1 GiB was mapped
(`TEST_MAP_ADDR` 0x40000000, `PF_TEST_ADDR` 0x50000000 — both
are real RAM on a >1 GiB machine).

### Change (kernel/main.fer, kernel/boot.s comment, test scripts)

- `MAX_MAP` 1 GiB → **16 GiB**. The PMM bitmap, `mapped_top`,
  and free-page accounting now cover all usable RAM up to the
  cap; RAM above 16 GiB is ignored (not mapped, not allocated).
- `pt_init` builds a **hybrid identity map**: 4 KiB pages below
  1 GiB (unchanged — every remapped/guard/user region lives
  there), **2 MiB large pages above 1 GiB**, one PD per GiB.
  Nothing above 1 GiB is ever remapped or user-mapped, so 4 KiB
  granularity there would cost 512 PT pages per GiB for nothing.
  `pt_walk`/`page_is_user` already handled large-page PDEs;
  `pt_unmap` refuses them (leaf slot 0).
- Page-table pages are allocated while the boot stub's 1 GiB
  map is still active, so they must land below 1 GiB. The
  next-fit hint is reset before allocating them (the F1
  alloc-all test leaves it near the top of RAM — this was a
  real failure on the first 4G boot: `pt_init_ok` FAIL), and
  every table page is checked `< 1 GiB`, failing `pt_init`
  cleanly instead of faulting.
- `TEST_MAP_ADDR` → 16 GiB and `PF_TEST_ADDR` → 20 GiB, both
  outside the identity map at any supported RAM size;
  `tests/qemu/boot.sh`/`tests/qemu/f6.sh` page-fault expectations
  updated to match.
- The heap OOM self-test now requests 16 GiB (the old 1 GiB
  request would succeed on a >1 GiB machine).
- Boot prints a `ram mapped_top_mib=… total_pages=…
  free_pages=… above1g_free=…` report, and the F1 page-table
  test now also reserves the first free page at/above 1 GiB,
  writes/reads a pattern through its large-page identity
  address, checks the PDE, and frees it (folded into the
  existing test, so F1 stays 14/14).

### Measured gates (task 2)

| Gate | Result |
|---|---|
| `./tests/qemu/phasea.sh ram`, `-m 2G` | PASS: `mapped_top_mib=2047 total_pages=524253 free_pages=519268 above1g_free=262109`; above-1-GiB test page 0x40000000 written/read back; F8 3/3, httpd listening, exit 33 |
| `./tests/qemu/phasea.sh ram`, `-m 4G` | PASS: `mapped_top_mib=5120 total_pages=1310720 free_pages=1043556 above1g_free=786397` (mapped_top includes the 3–4 GiB PCI hole; only usable regions are free in the PMM); F8 3/3, exit 33 |
| 128M regression | `tests/qemu/boot.sh` all gates pass; `tests/qemu/f8.sh` all pass; `tests/qemu/phasea.sh conc` pass; `scripts/check.sh` 154/154 |

Honest limits: tested up to `-m 4G` on this host (the 16 GiB
cap is by construction — PDPT/bitmap scale — but **not**
boot-tested above 4G). The identity map also covers the PCI
hole as present supervisor pages; the PMM never allocates
non-usable pages, so they are never touched. Driver DMA
buffers are allocated early from low memory; there is no
explicit <4 GiB DMA constraint enforcement yet.

## Task 3 — GRUB/ISO boot

### What was built

| File | What it is |
|---|---|
| `boot/grub/grub.cfg` | GRUB config: `timeout=0`, one entry, `multiboot2 /boot/feros.elf`. |
| `scripts/make-iso.sh` | Builds `build/feros.iso` with `grub-mkrescue` (checks for grub-mkrescue/xorriso and `build/feros.elf`, reports the apt line when missing). ISO layout: `/boot/feros.elf` + `/boot/grub/grub.cfg` + GRUB's BIOS El Torito image. |

No kernel change was needed: the stub's Multiboot2 header
(kernel/boot.s) and the Multiboot2 branch of `parse_boot_mem`
were already in place from F0/F1, waiting for exactly this
test. GRUB loads the ELF segments, jumps to `boot_entry` with
the Multiboot2 magic/info pointer, and the stub treats it
exactly like the PVH entry QEMU `-kernel` uses. Tools on this
host: grub-mkrescue (GRUB) 2.12-1ubuntu7.3, xorriso 1.5.6,
grub-pc-bin (i386-pc). Install line:
`apt-get install -y grub-pc-bin grub-common xorriso`
(QEMU itself: `apt-get install -y qemu-system-x86`, 8.2.2 —
it was missing after a cell restart and was reinstalled for
this phase, as in F8).

### Measured gates (task 3)

| Gate | Result |
|---|---|
| `./scripts/make-iso.sh` | `build/feros.iso` built, 5,539,840 bytes |
| `./tests/qemu/phasea.sh iso` (`-cdrom build/feros.iso -boot d`, virtio disk + slirp hostfwd) | PASS: shell prompt + HTTPD listening (boot 13,663 ms), F8 self-test 3/3, 4 concurrent `GET /api/hello` all 200, `halt` → QEMU exit 33 |
| ISO boot transcript (128M) | F1 14/14, F2 6/6, F3 7/7, F4 10/10, F5 12/12, F6 3/3, F7 5/5, F8 3/3 — same counts as the `-kernel` path; `ram mapped_top_mib=127 … above1g_free=0` (Multiboot2 memory map parsed) |
| ISO boot with `-m 2G` | Same ram numbers as `-kernel` 2G: `mapped_top_mib=2047 above1g_free=262109`, above-1-GiB test page OK, F1 14/14, F8 3/3 |

Honest limits: this is a **BIOS** El Torito ISO (i386-pc GRUB).
UEFI boot is not included — no EFI GRUB image and no EFI stub
in the kernel; a UEFI-only machine will not boot this ISO yet.
The ISO carries only the kernel: the FerFS disk image
(`/bin/httpd`, `/www`, …) is still a separate virtio drive, so
booting the ISO alone gives a kernel whose F5/F8 tests skip the
disk-backed parts. **Real-hardware boot remains Dat's manual
step** — everything above is QEMU only, and real SATA/NVMe/NIC
drivers do not exist yet (virtio only).

## Phase A summary

| Task | Gate | Result |
|---|---|---|
| 1. Concurrent-request drops | `tests/qemu/phasea.sh conc` | 5/5 consecutive runs, 100/100 HTTP 200; F8 + main gates pass |
| Compiler pin 3.1.0 → 4.5.0 | build/check + tests/qemu/boot.sh + F8 + conc | All pass on 4.5.0-built image |
| 2. RAM above 1 GiB | `tests/qemu/phasea.sh ram` | PASS at 2G and 4G (above1g_free 262,109 / 786,397 pages) |
| 3. GRUB/ISO boot | `tests/qemu/phasea.sh iso` | PASS: F8 3/3 + curl + exit 33 from `-cdrom` |

Open after Phase A (not done here): UEFI boot, ISO carrying
the FerFS image, socket table > 8, DMA <4 GiB enforcement,
boot-testing RAM above 4G, real-hardware boot/drivers, and
the F8 carry-overs (per-process address spaces, unlink, …).
