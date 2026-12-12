#!/usr/bin/env python3
"""setup-drive.py — QEMU gate for first-time setup (2026-12-12).

Scenarios:
  server   Fresh Server image boots into the console wizard
           (/bin/setup as session leader): root password
           (mismatch re-prompt), first user, hostname, static
           network; then login as the new user (wrong password
           rejected first) and as root. Reboot on the same disk
           goes straight to login — setup does not reappear —
           and the created credentials still authenticate.
  desktop  Fresh Desktop image boots into the GUI wizard
           (sign-in panel style, DHCP default); completing it
           lands on sign-in with the username prefilled and the
           new credentials sign in. Reboot goes straight to
           sign-in, no setup screen.

Passwords must never appear in the serial transcript (echo
off on console, masked + unlogged in the GUI).
Dumps/logs land in build/setup-gate/. Exit 0 iff all checks pass.
"""
import importlib.util, os, select, subprocess, sys, time

spec = importlib.util.spec_from_file_location(
    "phasee_drive",
    os.path.join(os.path.dirname(__file__), "phasee-drive.py"))
pe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe)
pe.OUT = "build/setup-gate"
Results, Guest, pixel = pe.Results, pe.Guest, pe.pixel
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
WINDOW = (34, 52, 74)
TASKBAR = (10, 20, 32)
WHITE = (255, 255, 255)
TEXT = (232, 238, 244)


class SerialGuest:
    """Server-edition guest: serial console only, 512M (the
    edition-gate RAM size; 256M idle-crashes on the baseline
    too — pre-existing, see docs/SETUP.md)."""

    def __init__(self, kernel, disk, tag):
        os.makedirs("build/setup-gate", exist_ok=True)
        cmd = [QEMU, "-kernel", kernel, "-serial", "stdio",
               "-display", "none", "-no-reboot",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
               "-m", "512M",
               "-drive", f"file={disk},if=virtio,format=raw",
               "-netdev", "user,id=n0",
               "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        self.buf = b""
        self.pos = 0
        self.tag = tag

    def wait_for(self, text, timeout=120):
        end = time.time() + timeout
        needle = text.encode()
        while time.time() < end:
            idx = self.buf.find(needle, self.pos)
            if idx >= 0:
                self.pos = idx + len(needle)
                return True
            r, _, _ = select.select([self.p.stdout], [], [], 0.5)
            if r:
                chunk = os.read(self.p.stdout.fileno(), 65536)
                if not chunk:
                    break
                self.buf += chunk
            if self.p.poll() is not None:
                break
        return False

    def send(self, line):
        self.p.stdin.write((line + "\n").encode())
        self.p.stdin.flush()
        time.sleep(0.3)

    def close(self):
        with open(f"build/setup-gate/{self.tag}.log", "wb") as f:
            f.write(self.buf)
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()


def server_login(r, g, user, password, welcome):
    r.note(g.wait_for("FerOS login: "), f"login prompt for {user}")
    g.send(user)
    r.note(g.wait_for("Password: "), f"password prompt for {user}")
    g.send(password)
    r.note(g.wait_for(welcome), f"login as {user}", welcome)


def scenario_server(r, kernel, disk):
    # Boot 1: fresh image -> console setup wizard.
    g = SerialGuest(kernel, disk, "server-boot1")
    try:
        r.note(g.wait_for("setup required: starting /bin/setup"),
               "kernel starts /bin/setup on fresh image")
        r.note(g.wait_for("FerOS first-time setup"),
               "console wizard banner")
        r.note(g.wait_for("Root password: "), "root password prompt")
        g.send("rootpass1")
        r.note(g.wait_for("Confirm password: "), "root confirm prompt")
        g.send("rootpassX")
        r.note(g.wait_for("passwords do not match"),
               "mismatched root password re-prompts")
        r.note(g.wait_for("Root password: "), "root password re-prompt")
        g.send("rootpass1")
        r.note(g.wait_for("Confirm password: "), "root confirm again")
        g.send("rootpass1")
        r.note(g.wait_for("Username for the first user: "),
               "username prompt")
        g.send("alice")
        r.note(g.wait_for("User password: "), "user password prompt")
        g.send("secret1")
        r.note(g.wait_for("Confirm password: "), "user confirm prompt")
        g.send("secret1")
        r.note(g.wait_for("Hostname [feros]: "), "hostname prompt")
        g.send("feros-box")
        r.note(g.wait_for("Choice [1]: "), "network choice prompt")
        g.send("2")
        r.note(g.wait_for("IP address: "), "static IP prompt")
        g.send("10.0.2.15")
        r.note(g.wait_for("Netmask: "), "netmask prompt")
        g.send("255.255.255.0")
        r.note(g.wait_for("Gateway: "), "gateway prompt")
        g.send("10.0.2.2")
        r.note(g.wait_for("DNS server: "), "DNS prompt")
        g.send("10.0.2.3")
        # Service logs can interleave into the complete line
        # on the serial console; wait for the login prompt,
        # then check the line's fragments arrived.
        r.note(g.wait_for("FerOS login: ", 180),
               "login prompt after setup")
        r.note(b"setup: complete user=alice" in g.buf
               or b"complete user=alice" in g.buf,
               "setup complete (static)")
        # Wrong password first, then the created user.
        g.send("alice")
        r.note(g.wait_for("Password: "), "alice password prompt")
        g.send("wrong1")
        r.note(g.wait_for("Login incorrect"),
               "wrong password rejected")
        server_login(r, g, "alice", "secret1",
                     "Welcome, alice (uid=1000)")
        r.note(g.wait_for("feros$ "), "alice shell prompt")
        g.send("id")
        r.note(g.wait_for("uid=1000"), "alice uid=1000")
        r.note(g.wait_for("feros$ "), "prompt after id")
        g.send("cat /etc/hostname")
        r.note(g.wait_for("feros-box"), "hostname persisted")
        r.note(g.wait_for("feros$ "), "prompt after hostname")
        g.send("cat /etc/setup.conf")
        r.note(g.wait_for("done=1"), "setup.conf done=1")
        r.note(g.wait_for("network=static"), "setup.conf network")
        r.note(g.wait_for("feros$ "), "prompt after setup.conf")
        g.send("cat /etc/net.conf")
        r.note(g.wait_for("ip 10.0.2.15"), "net.conf static IP")
        r.note(g.wait_for("feros$ "), "prompt after net.conf")
        g.send("cat /etc/passwd")
        r.note(g.wait_for("alice:x:1000:1000:/home/alice:/bin/sh"),
               "passwd entry for alice")
        r.note(g.wait_for("feros$ "), "prompt after passwd")
        g.send("setup --check")
        r.note(g.wait_for("setup: not needed"),
               "setup --check reports complete")
        r.note(g.wait_for("feros$ "), "prompt after check")
        g.send("exit")
        server_login(r, g, "root", "rootpass1",
                     "Welcome, root (uid=0)")
        r.note(g.wait_for("feros# "), "root shell prompt")
        r.note(b"rootpass1" not in g.buf and b"secret1" not in g.buf,
               "passwords never echoed/logged (boot 1)")
        g.send("halt")
        try:
            code = g.p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            code = None
        r.note(code == 33, "halt exits QEMU 33", str(code))
    finally:
        g.close()

    # Boot 2: same disk -> login directly, no setup.
    g = SerialGuest(kernel, disk, "server-boot2")
    try:
        r.note(g.wait_for("login required: starting /bin/login"),
               "reboot starts /bin/login")
        r.note(g.wait_for("FerOS login: "), "reboot login prompt")
        r.note(b"FerOS first-time setup" not in g.buf,
               "setup does not reappear on reboot")
        g.send("alice")
        r.note(g.wait_for("Password: "), "reboot password prompt")
        g.send("secret1")
        r.note(g.wait_for("Welcome, alice (uid=1000)"),
               "created credentials authenticate on reboot")
        r.note(g.wait_for("feros$ "), "reboot shell prompt")
        g.send("exit")
        server_login(r, g, "root", "rootpass1",
                     "Welcome, root (uid=0)")
        r.note(g.wait_for("feros# "), "reboot root prompt")
        g.send("halt")
        try:
            code = g.p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            code = None
        r.note(code == 33, "reboot halt exits QEMU 33", str(code))
    finally:
        g.close()


KEYMAP = {"/": "slash", "-": "minus", ".": "dot", " ": "spc",
          "_": "shift-minus"}


def type_text(g, text):
    for ch in text:
        g.monitor(f"sendkey {KEYMAP.get(ch, ch)}")
        time.sleep(0.12)
    time.sleep(0.5)


def key(g, name):
    g.monitor(f"sendkey {name}")
    time.sleep(0.5)


def region_count(ppm, x0, y0, x1, y1, colour):
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if pixel(ppm, x, y) == colour:
                n += 1
    return n


def region_bright(ppm, x0, y0, x1, y1):
    # Anti-aliased Inter glyphs may have no pixel at the exact
    # foreground colour (e.g. '*' at 13px peaks below full alpha),
    # so text-presence probes count bright pixels instead.
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if sum(pixel(ppm, x, y)) > 400:
                n += 1
    return n


def wait_ppm(g, name, pred, timeout=40):
    ppm = None
    end = time.time() + timeout
    while time.time() < end:
        ppm = g.screendump(name)
        if pred(ppm):
            return ppm
        time.sleep(1)
    return ppm


def gui_sign_in(r, g, password, label):
    type_text(g, password)
    key(g, "ret")
    r.note(g.wait_for("desktop: signed in user=alice uid=1000", 120),
           f"{label}: sign-in as alice")
    ppm = wait_ppm(g, f"setup-{label}-desktop",
                   lambda p: pixel(p, 512, 750) == TASKBAR)
    r.note(pixel(ppm, 512, 750) == TASKBAR,
           f"{label}: taskbar after sign-in")


def scenario_desktop(r, kernel, disk):
    # Boot 1: fresh image -> GUI setup wizard.
    g = Guest(kernel, disk, "setup-desktop1")
    try:
        r.note(g.wait_for("edition: desktop", 30), "boot desktop")
        r.note(g.wait_for("desktop: setup screen up", 180),
               "GUI setup screen up on fresh image")
        ppm = g.screendump("setup-01-wizard")
        r.note(pixel(ppm, 740, 120) == WINDOW, "setup panel colour",
               str(pixel(ppm, 740, 120)))
        r.note(pixel(ppm, 512, 750) != TASKBAR,
               "no taskbar during setup")
        r.note(pixel(ppm, 287, 195) == WHITE,
               "root password field focused",
               str(pixel(ppm, 287, 195)))
        # Step 1: root password + confirm, Enter = Next.
        type_text(g, "rootpass1")
        key(g, "tab")
        type_text(g, "rootpass1")
        ppm = g.screendump("setup-02-masked")
        stars = region_bright(ppm, 294, 196, 420, 216)
        r.note(stars > 5, "root password masked", f"{stars}px")
        key(g, "ret")
        ppm = wait_ppm(g, "setup-03-user",
                       lambda p: pixel(p, 287, 195) == WHITE)
        r.note(pixel(ppm, 287, 195) == WHITE,
               "step 2 username focused")
        # Step 2: first user.
        type_text(g, "alice")
        key(g, "tab")
        type_text(g, "secret1")
        key(g, "tab")
        type_text(g, "secret1")
        key(g, "ret")
        ppm = wait_ppm(g, "setup-04-system",
                       lambda p: pixel(p, 287, 193) == WHITE)
        r.note(pixel(ppm, 287, 193) == WHITE,
               "step 3 hostname focused")
        # Step 3: hostname prefilled "feros", DHCP default.
        # Tab: hostname -> network -> wallpaper -> back -> next.
        for _ in range(4):
            key(g, "tab")
        ppm = wait_ppm(g, "setup-05-finish-focus",
                       lambda p: pixel(p, 524, 622) == WHITE, timeout=60)
        r.note(pixel(ppm, 524, 622) == WHITE,
               "FINISH button focused", str(pixel(ppm, 524, 622)))
        key(g, "ret")
        r.note(g.wait_for("desktop: sign-in screen up", 180),
               "sign-in screen after setup")
        r.note(b"setup complete user=alice" in g.buf,
               "GUI setup complete (DHCP)")
        r.note(b"setup dhcp" in g.buf, "DHCP attempted after setup")
        ppm = wait_ppm(g, "setup-06-signin",
                       lambda p: pixel(p, 330, 214) == WINDOW)
        r.note(pixel(ppm, 330, 214) == WINDOW, "sign-in panel shown")
        prefill = region_bright(ppm, 352, 334, 460, 354)
        r.note(prefill > 5, "username prefilled on sign-in",
               f"{prefill}px")
        r.note(b"rootpass1" not in g.buf and b"secret1" not in g.buf,
               "passwords never logged (GUI)")
        gui_sign_in(r, g, "secret1", "boot1")
    finally:
        with open("build/setup-gate/setup-desktop1.log", "wb") as f:
            f.write(g.buf)
        if g.p.poll() is None:
            g.p.kill()
            g.p.wait()

    # Boot 2: same disk -> sign-in directly, no setup.
    g = Guest(kernel, disk, "setup-desktop2")
    try:
        r.note(g.wait_for("desktop: sign-in screen up", 180),
               "reboot goes straight to sign-in")
        r.note(b"desktop: setup screen up" not in g.buf,
               "GUI setup does not reappear on reboot")
        ppm = g.screendump("setup-07-reboot-signin")
        r.note(pixel(ppm, 330, 214) == WINDOW,
               "reboot sign-in panel")
        type_text(g, "alice")
        key(g, "tab")
        gui_sign_in(r, g, "secret1", "boot2")
    finally:
        with open("build/setup-gate/setup-desktop2.log", "wb") as f:
            f.write(g.buf)
        if g.p.poll() is None:
            g.p.kill()
            g.p.wait()


def main():
    scenario = sys.argv[1] if len(sys.argv) > 1 else "all"
    r = Results()
    if scenario in ("server", "all"):
        scenario_server(r, "build/feros-server.elf",
                        "build/setup-gate/server.img")
    if scenario in ("desktop", "all"):
        scenario_desktop(r, "build/desktop/feros-desktop.elf",
                         "build/setup-gate/desktop.img")
    return r.summary(f"setup-{scenario}")


if __name__ == "__main__":
    sys.exit(main())
