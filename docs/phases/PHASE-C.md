# Phase C — Server completeness part 1

Phase C turns the single-user F8 server into a small multi-user
server: daemon supervision, user management with login, a package
manager with A/B kernel slots, a firewall, and cron. Everything
below was verified in QEMU (`./tests/qemu/phasec.sh <gate>`) on
2026-12-11; numbers are measured, not estimated.

## Foundation: per-process address spaces

Before Phase C every ELF program shared one load region at
`0x2000000`, so a second `exec` overwrote the first program's
image (httpd included). Daemons, login tools, and cron cannot
work that way, so Phase C first adds per-process page tables:

- Each ELF-loaded process gets a cloned PML4/PDPT/PD. Kernel
  entries are copied (supervisor-only); the user load region and
  the argv page get private page tables; other page tables are
  copied on demand (`pt_ensure_private`, e.g. for user stacks).
- The scheduler switches CR3 per task. Threads spawned with
  `SYS_SPAWN` share the caller's address space, uid/gid, process
  id, and log redirect.
- Every page a process owns is recorded in a two-page load list
  (capacity 1020 pages) so reaping frees exactly what was
  allocated; freeing is deferred while handler threads still
  share the address space.
- File descriptors and sockets are owned by process id; threads
  share them, other processes cannot use them. Process exit
  closes its fds and sockets (this is what lets a restarted
  daemon rebind its port).
- `wait` is per-task: login waits for the shell while the shell
  waits for a command and cron waits for a job. The old single
  global wait slot returned EAGAIN for nested waits.
- Kernel stacks grew 4 → 8 pages (28 KiB usable): the deep
  VFS call chain in `open` → create → directory-append →
  block-alloc overflowed 12 KiB and triple-faulted.

Honest limits: a user stack's identity VA must stay below 1 GiB
for the private-PT path (true for current PMM allocation, not a
general guarantee); copied page tables can go stale relative to
later kernel PT changes in the same PD (supervisor-only stale
mappings are mostly harmless); images near the 2 MiB load-region
cap can exceed the load list and fail cleanly.

## 1. Daemon supervision

Init (kernel main loop) reads `/etc/services/*.svc` declarations:

```ini
name=httpd
command=/bin/httpd
restart=always          # always | on-failure | never
log=/var/log/httpd.log
user=www
console=tee             # optional: also mirror stdout/stderr to serial
enabled=true            # optional
```

- Up to 8 services. Bare command names resolve under `/bin`;
  up to 8 argv tokens. Unknown users disable the service with a
  serial message.
- stdout/stderr go to the log file (opened append, mode 0640,
  root:service-gid). `/var/log` was added to the tree for this.
  If a log write hits VFS-lock contention it is buffered in a
  1 KiB per-service kernel ring and flushed by init; overflow
  drops bytes. (Blocking would deadlock: the syscall handler
  runs with interrupts off.)
- Restart backoff: 0.5 s, doubling, capped at 8 s; reset after
  the service runs more than 60 s.
- Serial lines: `service <name> started task=<id> uid=<uid>
  restarts=<n>` and `service <name> exited code=<n> restarts=<n>`.
- httpd migrated to `/etc/services/httpd.svc` (user `www`,
  uid/gid 80, `console=tee` so existing gates still see its
  serial log). The Phase B `httpd_autostart` edition toggle
  still works: `false` disables the declaration (or the
  synthetic fallback service when no declaration exists) and
  prints `httpd autostart disabled by edition config`.

Gate (`services`, 12/12): boot to shell prompt 13,413 ms; httpd
supervised as uid 80 and answering curl 200; `crashy-always`
(exit 1) started 3 times, `crashy-fail` (on-failure, exit 3)
started 3 times, `crashy-never` (exit 0) started exactly once;
`cat` of the three log files shows 3 / 3 / 1 runs; halt exits
QEMU with code 33.

## 2. User management

- Per-process uid/gid. Root is 0, `www` is 80, ordinary users
  start at 1000. `/etc/passwd` (0644) and `/etc/shadow` (0600,
  root-owned) ship with locked `root`/`www` entries (`!`).
- FerFS inodes now carry uid/gid (u16 each) and a 9-bit mode in
  previously spare inode bytes. Legacy images with mode 0 are
  treated as root-owned 0777. VFS checks read/write/execute on
  open, directory search on path walk, parent write+execute on
  create/mkdir/unlink; root bypasses. `/dev/disk` and the raw
  disk syscalls are root-only.
- Tools: `/bin/login`, `/bin/useradd <name> <password>` (root
  only; creates `/home/<name>`), `/bin/passwd`, and `/bin/sh`
  (builtins `echo ls cat id whoami help exit logout halt`;
  prompt `feros#` for root, `feros$` otherwise).
- Login flow: if any passwd uid is >= 1000 or root has a
  password, boot starts `/bin/login` as session leader; it
  prompts, authenticates, drops privileges, execs `/bin/sh`,
  and prompts again on logout. Recovery path: a disk with no
  ordinary users and no root password boots straight to the
  embedded root shell (documented single-user mode).
- Setuid exists only through login: `SYS_AUTH` verifies a
  password in kernel main context and arms a one-shot
  authenticated uid; `SYS_SETUID` for a non-root caller accepts
  only that uid and consumes it. There are no setuid binaries.
  After dropping privileges, login cannot regain root.

### Password hashing: Argon2id (replaced `feros1`, 2026-12-12)

Phase C originally shipped `feros1` (salted iterated SHA-256,
20,000 iterations) because Argon2id needs Blake2b, memory-hard
block filling with data-dependent and data-independent
addressing, lanes/slices, and test-vector verification. That
work is now done: Argon2id v=19 is implemented in pure Ferra
in the kernel (`kernel/main.fer`, Blake2b core included,
written from RFC 9106), and every password path goes through
it because they all funnel into the kernel: setup
(`SYS_SETPASS`), console login and desktop sign-in
(`SYS_AUTH`), `passwd`, `useradd`, and SSH password auth
(`SYS_AUTH` from sshd).

- Parameters: **m = 8192 KiB, t = 2, p = 1**, 16-byte salt,
  32-byte tag. Shadow line (PHC string format, base64
  without padding):
  `name:$argon2id$v=19$m=8192,t=2,p=1$<salt>$<tag>`.
- Honest parameter limit: this is **below** the RFC 9106
  second recommended profile (64 MiB, t = 3, p = 4) and the
  OWASP floor (~19 MiB, t = 2). FerOS is single-CPU (extra
  lanes would only serialise) and is gated under QEMU TCG,
  where the naive Ferra codegen is slow: m = 16 MiB, t = 3
  measured 1449 guest ticks / ~56 s wall-clock for one hash
  on the TCG gate host, which breaks SSH and desktop
  sign-in usability. At m = 8 MiB, t = 2 one hash measured
  457 guest ticks / ~19 s wall-clock under TCG (useradd
  timing run, 2026-12-12). It is still memory-hard (8 MiB
  per guess, vs. the non-memory-hard `feros1`), and the
  parameters are stored per entry, so m can be raised on
  real hardware without invalidating existing entries.
  Stored parameters are honoured on verify within bounds
  (m 8..32768 KiB, t 1..10, p 1..4, m·t ≤ 131072).
- Memory: allocated from the PMM in 64 KiB chunks (not one
  contiguous run, not the desktop/user heap), zeroed before
  freeing. Lanes fill sequentially (correct Argon2
  semantics, no parallelism).
- Salt: 16 bytes from the same source as `SYS_GETRANDOM`
  (`kernel_fill_random`: RDRAND when the CPU exposes it,
  otherwise the documented xorshift64 fallback seeded from
  RTC/ticks/MAC — weak entropy on CPUs without RDRAND,
  unchanged from Phase D).
- Verification: the RFC 9106 §5.3 Argon2id test vector
  (including secret/AD inputs, m = 32 KiB, t = 3, p = 4)
  and Blake2b-512("abc") run at every boot
  (`ARGON2ID RFC9106 vector PASS` on serial; failure is
  fatal). Tag comparison is constant-time; unknown/locked/
  malformed entries burn a full production Argon2id verify;
  password buffers are zeroed after use in the kernel and
  in login/passwd/useradd/sshd/setup/desktop.
- Migration: legacy `feros1` entries still verify (the
  SHA-256 code is kept for that only) and are **upgraded to
  Argon2id on successful login** with a fresh salt; a failed
  upgrade write does not block the login and is retried next
  time. No new `feros1` hashes are written. Gate:
  `tests/qemu/phasec.sh migrate` seeds a pre-Argon2id disk
  (alice + root as `feros1`) and proves wrong-password
  rejection without upgrade, legacy login + upgrade, Argon2id
  re-login, root upgrade, and a fully migrated shadow.
- Each hash logs `argon2id m=8192 t=2 p=1 ticks=N` to serial
  (parameters/duration only) so TCG timing stays measurable.

Gate (`users`, two boots): `useradd alice` assigns uid/gid
1000; shadow contains `alice:$argon2id$v=19$m=8192,t=2,p=1$`
and not the plaintext; second boot presents the login
prompt; wrong password rejected, correct password logs in;
alice cannot read a root-owned 0600 file or `/etc/shadow`,
can read her own 0600 file, cannot halt; `passwd` changes
her password; after logout the old password fails and the
new one works; httpd keeps serving as `www` (curl 200)
throughout. (Historical Phase C run, with `feros1`: users
20/20, one authentication 13,879 ms under TCG.)
Gate (`migrate`): see migration bullet above.

## 3. Package manager `ferra-pkg`

Bundle format (`.ferpkg`, built by `tools/mkferpkg.py`):

```text
FERPKG1
name=<name>
version=<version>
file=<path> <mode-octal> <uid> <gid> <size> <sha256hex>
...
data
<raw file bytes concatenated in manifest order>
```

- 1–8 files. The checksum is SHA-256 chained over 1024-byte
  chunks (`h = SHA256(chunk0)`, then `h = SHA256(h || chunk)`).
  All sizes and checksums are verified before anything is
  written; a corrupt bundle is rejected untouched.
- `install` / `upgrade` (same path) / `remove` / `list` from
  local files only; no network registry yet. Root only except
  `list`/`kernel-status`.
- Installed database: `/var/lib/ferra-pkg/<name>.db` records
  name, version, and every owned file. Upgrade removes stale
  files owned by the previous version; remove unlinks exactly
  the owned files plus the db entry.
- Limits: the whole bundle is read into heap scratch, so a
  bundle is at most **24,000 bytes**; larger packages need
  streaming install (not implemented). No dependency solving,
  no signatures yet.

Gate (`pkg`, 14/14): install `hello2 1.0` (program + config +
extra file), run `/bin/hello2`, `list` shows it, upgrade to
2.0 (config updated, stale file removed), a bundle with one
flipped byte is rejected by checksum, remove deletes the files
and the db entry, halt exits 33.

### A/B kernel slots

- Disk layout: the FerFS volume is the first 16,384 sectors
  (8 MiB). With `mkferfs.py --slots`, slot A sits at sector
  16,384 and slot B at sector 18,432, 1 MiB each (the kernel
  ELF is ~550 KB). The kernel mounts only the first 16,384
  sectors as FerFS on a larger disk.
- `ferra-pkg kernel-install <a|b> <chunk>...` writes a kernel
  ELF into a slot from chunk files (a whole kernel exceeds the
  136,192-byte FerFS file limit; chunks are 130,048 bytes =
  254 sectors so no padding lands between chunks —
  `tools/split-kernel.py` makes them).
- `/boot/boot.conf` is a fixed 128 bytes:
  `active=<a|b>`, `booted=<a|b>`, `tries=<n>`, `#` padding, so
  it can be rewritten in place. `kernel-activate`,
  `kernel-status`, and `kernel-fail-next` (arms a simulated
  failed boot) manage it.
- At boot the kernel reads boot.conf: a fail-next marker is
  consumed, `tries` increments, and boot stops; if
  `booted != active` and `tries >= 1` it prints the fallback
  line and resets `active=booted, tries=0`; otherwise it
  records a good boot (`tries=0`).

Gate (`ab`, 19/19, four boots): install the 549,576-byte kernel
(5 chunks) into both slots, activate B, boot B (host extracts
the slot ELF and boots it with QEMU `-kernel`), arm
fail-next, boot B again (simulated failure, `tries=1` in
boot.conf), then boot A and observe
`A/B fallback: slot b failed, falling back to slot a` with
`kernel-status` showing `active=a`.

**What is missing:** no FerOS bootloader reads boot.conf or
selects a slot. GRUB cannot read FerFS, and the ISO kernel is
fixed. In the gate the host script plays the bootloader (reads
boot.conf from the image, sets `booted=`, extracts and boots
the slot). The slot storage, activation state machine, failure
counting, and fallback bookkeeping in the kernel are real and
demonstrated; boot-time slot *selection* needs bootloader work
(a FerFS-reading boot stub or a raw-sector boot.conf mirror)
and is not done.

## 4. Firewall

- Rules in `/etc/firewall`: `allow|deny tcp|udp <port>`, `#`
  comments. First match wins; no match means **deny inbound**.
  The shipped default is `allow tcp <httpd port>` (mkferfs
  takes the port from `/etc/httpd.conf`).
- Enforcement in the kernel packet path: a bare TCP SYN to a
  listening socket is silently dropped (no SYN+ACK, no RST)
  unless allowed; inbound UDP to a service port (< 32768)
  needs an allow rule, while replies to ephemeral outbound
  ports (>= 49152, e.g. DNS) always pass. ICMP echo is
  allowed. Established and outbound connections are unaffected.
  There is no stateful connection tracking beyond the existing
  socket table.
- `/bin/fw list|allow|deny|reload` edits the file (new rules
  are prepended, so the latest command wins) and reloads via
  syscall without rebooting. Mutating commands are root-only.
  Rules load at boot before services start; before the first
  load everything is allowed so early self-tests are not
  broken.

Gate (`firewall`, 10/10): default deny + allow 80 → curl 200;
`fw deny tcp 80` → curl fails; outbound TCP still works
(`nettest` reports `NET TCP OK` against a host echo server;
the UDP half cannot pass on this host because slirp drops
guest UDP, documented in F7.md); `fw allow tcp 80` → curl 200
again; halt exits 33.

## 5. Cron

- `/etc/crontab`: `minute hour day-of-month month day-of-week
  user command...`. Fields support `*`, single numbers, lists
  (`1,15,30`), ranges (`9-17`), and combinations (`1,10-12`).
  Day-of-week 0 is Sunday.
- `/bin/cron` runs as a supervised service
  (`/etc/services/cron.svc`, restart always, log
  `/var/log/cron.log`). It re-reads the crontab every check
  (5 s), fires once per matching minute, executes the job as
  the named user via the root-only exec-as syscall, waits for
  it, and logs `cron: run <cmd> as <user> uid=<uid>`, the job
  output (inherited log redirect), and `cron: done code=<n>`.
- Clock: the kernel reads the CMOS RTC once at boot (ports
  0x70/0x71, BCD, UTC as QEMU presents it) and `SYS_TIME`
  returns RTC epoch + elapsed ticks/100. There is no NTP and
  no RTC re-read; if the RTC is absent/invalid, time is
  seconds since boot and cron schedules are meaningless.

Gate (`cron`, 7/7): crontab `* * * * * root hello` plus a
never-matching `0 0 31 2 * root neverjob`; the every-minute
job ran within the gate window, `/var/log/cron.log` shows the
run line and `HELLO FROM DISK`, the non-matching job never
ran, halt exits 33.

## Edition registry

`tools/edition.py` gained `crashy` (test daemon), `sh`,
`login` (requires `sh`), `useradd`, `passwd`, `ferra-pkg`,
`fw` (requires `networking`), and `cron`. The Server edition
declares all of them except `crashy` (14 packages; validation:
`edition 'server' OK: 8 kernel modules, 14 packages`).
Desktop does not declare the Phase C packages yet.

## Existing gates after Phase C

- `./scripts/check.sh`: 154/154 structural checks pass;
  `httpd.elf` 129,184 bytes (limit 136,192).
- `./tests/qemu/boot.sh`: all QEMU gates pass, exit 33, VGA rows ok.
- `./tests/qemu/f8.sh`: boot 1 httpd listening at 8,030 ms,
  prompt 13,333 ms, all curl checks pass; boot 2 alt config
  (port 8081, root `/www2`) passes — mkferfs now writes the
  firewall allow rule for the configured httpd port.
- `./tests/qemu/phasea.sh conc`: 5 rounds × 4 concurrent
  requests, 20/20 HTTP 200, exit 33.
- `./tests/qemu/phaseb.sh`: PASS, including desktop 15/15 and
  the `httpd_autostart` toggle.

## Known limits / open items

- Argon2id not implemented (see §2 above); weak salt entropy.
- Auth is slow under QEMU TCG (~13.9 s measured).
- A/B boot selection needs a bootloader; host-script
  demonstration only.
- Package bundles capped at 24,000 bytes; no registry, no
  signatures, no dependency solving.
- Firewall is first-match port/proto only; no stateful
  tracking, no rate limiting, ICMP always allowed.
- Cron has no NTP, no `@reboot`/aliases, jobs run serially.
- Service log ring is 1 KiB per service; overflow drops bytes.
- Per-process page-table limits listed in the foundation
  section.
- Desktop edition does not include the Phase C packages yet.
