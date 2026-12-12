# FerOS first-time setup

Status: implemented 2026-12-12 (Dat approved). Release images
ship with **no usable passwords**: `root` and `www` are locked
(`!` in `/etc/shadow`) and there is no ordinary user. On first
boot, before sign-in (Desktop) or the login prompt (Server),
a setup wizard creates the root password and the first user.
It runs once; later boots go straight to sign-in/login.

## Trigger

Setup is needed when **both** hold:

- `/etc/setup.conf` has no `done=1` line, and
- the accounts are not already configured (an ordinary user
  with uid ≥ 1000 exists **and** root has a password).

So a completed setup never re-runs, a legacy disk where a user
was created by hand (`useradd` + `passwd`) does not suddenly
demand setup, and a half-finished setup (user created, root
still locked, no marker) re-runs — the apply step is
idempotent for an existing username. The kernel
(`setup_required` in `kernel/main.fer`) and the wizards'
shared core (`su_setup_needed` in `user/src/setup-core.fer`)
implement the same condition; keep them in sync.

## Front ends, one core

- **Server**: the kernel spawns `/bin/setup --session` as the
  console session leader. The console wizard prompts on
  serial/VGA with password echo off, then execs `/bin/login`
  and respawns it forever (the session leader must never
  exit). If applying fails it retries the wizard rather than
  dropping to a login nobody can pass.
- **Desktop**: the desktop shell shows a GUI wizard in the
  sign-in panel style (three steps: root password, first
  user, hostname/network/wallpaper), reusing the sign-in
  inputs/buttons/focus model. Passwords are masked. On
  completion it goes to sign-in with the username prefilled.
  The console `/bin/setup` waits in this edition ("complete
  it on the graphical screen, or press Enter here") so the
  two wizards never run at once; Enter takes over on the
  console (e.g. no GPU), and if the GUI finishes first the
  console side proceeds to the login prompt. The GUI likewise
  polls and switches to sign-in if the console completes
  setup.
- Both front ends call the same core
  (`user/src/setup-core.fer`, included into both programs by
  `tools/gen-user.py`): validation, account creation and
  config writes cannot drift.

`setup` can also be run by hand as root (wizard once, then
back to the shell) and `setup --check` reports whether setup
is needed (exit 0 = needed).

## Steps and validation

1. Root password + confirmation.
2. First username + password + confirmation. Username:
   `[a-z_][a-z0-9_-]*`, max 32, not `root`/`www`. Passwords:
   6–64 printable ASCII, no spaces (console/shell argument
   safety; documented limit).
3. Hostname (default `feros`; letters/digits/`-`, max 63),
   network (DHCP default, or static IPv4/netmask/gateway/
   DNS), and on Desktop a wallpaper choice (navy waves, the
   shipped asset, or flat navy — previewed live and honoured
   on later boots).

## What it writes

All as root, before any privilege drop:

- `/etc/passwd`: appends the first user
  (`uid = max(1000, max existing + 1)`, home `/home/<user>`,
  shell `/bin/sh`); creates the home directory owned by the
  user (0755).
- `/etc/shadow`: only via `SYS_SETPASS` — the kernel hashes
  with Argon2id (RFC 9106, PHC string format; see
  FEROS.md §10). Setup code never reads password hashes; the
  trigger check only tests that a usable `root:$argon2id$`
  line exists (a legacy `root:feros1:` line also counts and
  is upgraded on first login).
- `/etc/hostname`: the chosen hostname.
- Network: static writes `/etc/net.conf` + `/etc/resolv.conf`
  and applies the address immediately (`SYS_NETCFG` set +
  gratuitous ARP). DHCP records the choice and runs
  `/bin/dhcp` (10 s timeout), which applies and persists the
  lease; with no DHCP server the static defaults stay and the
  log says so. Note the kernel still boots with its compiled
  static defaults and does not re-read `/etc/net.conf` at
  boot (Phase D behaviour); a DHCP choice is re-applied by
  running `dhcp` again (cron can do this).
- `/etc/setup.conf`: `done=1` plus the choices
  (`hostname=`, `network=dhcp|static`,
  `wallpaper=waves|flat`, `user=`), written **last** so a
  crash mid-setup re-runs the wizard.

Passwords are never logged or echoed (console echo off, GUI
masked), and the front ends zero their password buffers after
applying.

## Recovery and limits

- If `/bin/setup` is not installed (minimal self-test images
  built by `tools/mkferfs.py` with a package subset), the
  kernel falls back to the previous behaviour: `/bin/login`
  when accounts exist, else the embedded root shell. That
  shell remains the documented recovery path; release
  editions (Server and Desktop) always include `setup`.
- Services (httpd/httpsd/sshd/…) start before setup, as
  before; with locked accounts password authentication is
  impossible until setup completes.
- No timezone/locale/keyboard-layout steps, no disk
  partitioning (the image is pre-built), no user full-name or
  sudo/group step (the first user is an ordinary user; root
  is separate). Sign-out still does not exist (DESKTOP-UI.md
  §3).
- Known pre-existing issue, not setup: a Server image idling
  at `-m 256M` kernel-page-faults seconds after boot on the
  pre-setup baseline too (`PAGE FAULT addr=0x7dd1000`); the
  edition gates run at 512M, which is unaffected. Root cause
  not investigated in this round.

## Gate

`tests/qemu/setup.sh [server|desktop|all]` builds both
editions, boots fresh image copies, drives the wizard
(console: mismatch re-prompt, static network, wrong-password
login rejection, alice + root logins, persisted
hostname/setup.conf/net.conf/passwd, `setup --check`;
GUI: masked fields, DHCP default, sign-in with the created
credentials), then reboots each disk and proves setup does
not reappear and the credentials still authenticate.
Screendumps/logs land in `build/setup-gate/`. Measured
2026-12-12: setup-server 54/54, setup-desktop 22/22,
desktop-ui 46/46 (with the wizard flow), boot gate green.
One bug found by the Desktop UI gate: setup file I/O must
retry on EAGAIN (-11) while httpsd/sshd hold the FS lock
writing certs/host keys during first boot; without the retry
the GUI wizard failed at `/etc/hostname` after the passwords
were already set. `su_read_file`/`su_write_file` in the shared
core retry for ~5 s. The Desktop UI gate
(`tests/qemu/desktop-ui.sh`) now completes the GUI wizard on
its fresh image instead of creating the user from the serial
shell. Component gates that build package subsets without
`setup` (Phase C/D) or minimal images (boot/F4–F8) keep the
recovery-shell behaviour by design; Phase B/E edition gates
boot fresh edition images and now meet the wizard first —
see their notes if they are re-run.
