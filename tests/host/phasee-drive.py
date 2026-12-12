#!/usr/bin/env python3
"""phasee-drive.py — QEMU driver for the Phase E (Desktop) gates.

Usage: phasee-drive.py <scenario> [--kernel K] [--disk D]
Scenarios: gpu input shm pipe desktop edition
Boots the Desktop edition with virtio-gpu-pci + virtio-tablet-pci
(-vga none, so the virtio-gpu scanout is the only console),
drives the serial shell, injects input through the QEMU monitor
(mouse_move/mouse_button/sendkey), and verifies the screen with
monitor screendump PPM pixel probes. Prints PASS/FAIL lines and a
summary; exit 0 iff all passed. Serial log + dumps land in
build/phasee/.
"""
import argparse, json, os, select, socket, subprocess, sys, time

QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
OUT = "build/phasee"

class Results:
    def __init__(self):
        self.items = []
    def note(self, ok, name, detail=""):
        self.items.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'} {name}"
              + (f" — {detail}" if detail else ""), flush=True)
    def summary(self, label):
        n = sum(1 for x in self.items if x)
        print(f"phasee-drive {label}: {n}/{len(self.items)} passed")
        return 0 if n == len(self.items) and self.items else 1

def read_ppm(path):
    with open(path, "rb") as f:
        data = f.read()
    # P6 header: magic, width, height, maxval, single whitespace.
    parts = []
    i = 0
    while len(parts) < 4:
        while i < len(data) and data[i:i+1].isspace():
            i += 1
        if data[i:i+1] == b"#":
            while i < len(data) and data[i:i+1] != b"\n":
                i += 1
            continue
        j = i
        while j < len(data) and not data[j:j+1].isspace():
            j += 1
        parts.append(data[i:j])
        i = j
    i += 1
    assert parts[0] == b"P6", parts
    w, h = int(parts[1]), int(parts[2])
    px = data[i:i + w * h * 3]
    assert len(px) == w * h * 3, (len(px), w, h)
    return w, h, px

def pixel(ppm, x, y):
    w, h, px = ppm
    o = (y * w + x) * 3
    return tuple(px[o:o + 3])

class Guest:
    def __init__(self, kernel, disk, tag, extra=()):
        os.makedirs(OUT, exist_ok=True)
        self.mon_path = os.path.abspath(f"{OUT}/mon-{tag}.sock")
        self.qmp_path = os.path.abspath(f"{OUT}/qmp-{tag}.sock")
        if os.path.exists(self.qmp_path):
            os.unlink(self.qmp_path)
        if os.path.exists(self.mon_path):
            os.unlink(self.mon_path)
        cmd = [QEMU, "-kernel", kernel, "-serial", "stdio",
               "-display", "none", "-vga", "none", "-no-reboot",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
               "-m", "512M",
               "-drive", f"file={disk},if=virtio,format=raw",
               "-netdev", "user,id=n0",
               "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56",
               "-device", "virtio-gpu-pci",
               "-device", "virtio-tablet-pci",
               "-monitor", f"unix:{self.mon_path},server,nowait",
               "-qmp", f"unix:{self.qmp_path},server,nowait",
               ] + list(extra)
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        self.buf = b""
        self.pos = 0
        self.mon = None
        for _ in range(50):
            try:
                self.mon = socket.socket(socket.AF_UNIX)
                self.mon.connect(self.mon_path)
                break
            except OSError:
                time.sleep(0.1)
        if self.mon:
            self.mon.settimeout(5)
            self._mon_drain()
        self.qmp = None
        for _ in range(50):
            try:
                self.qmp = socket.socket(socket.AF_UNIX)
                self.qmp.connect(self.qmp_path)
                break
            except OSError:
                time.sleep(0.1)
        if self.qmp:
            self.qmp_file = self.qmp.makefile("rwb")
            self.qmp_file.readline()  # greeting
            self.qmp_cmd({"execute": "qmp_capabilities"})

    def qmp_cmd(self, obj):
        self.qmp_file.write((json.dumps(obj) + "\n").encode())
        self.qmp_file.flush()
        return self.qmp_file.readline()

    def mouse_abs(self, x, y):
        """Absolute move to framebuffer pixel (x, y) via QMP
        input-send-event (axis values 0..32767)."""
        self.qmp_cmd({"execute": "input-send-event", "arguments": {
            "events": [
                {"type": "abs", "data": {"axis": "x",
                 "value": x * 32768 // 1024}},
                {"type": "abs", "data": {"axis": "y",
                 "value": y * 32768 // 768}},
            ]}})

    def mouse_button_qmp(self, down):
        self.qmp_cmd({"execute": "input-send-event", "arguments": {
            "events": [{"type": "btn", "data": {
                "button": "left", "down": down}}]}})

    def _mon_drain(self):
        self.mon.settimeout(0.3)
        try:
            while self.mon.recv(65536):
                pass
        except OSError:
            pass
        self.mon.settimeout(5)

    def monitor(self, cmd):
        self.mon.sendall((cmd + "\n").encode())
        time.sleep(0.15)
        self._mon_drain()

    def monitor_cmd(self, cmd):
        self._mon_drain()
        self.mon.sendall((cmd + "\n").encode())
        time.sleep(0.4)
        self.mon.settimeout(0.5)
        out = b""
        try:
            while True:
                chunk = self.mon.recv(65536)
                if not chunk:
                    break
                out += chunk
        except OSError:
            pass
        self.mon.settimeout(5)
        return out.decode(errors="replace")

    def screendump(self, name):
        path = os.path.abspath(f"{OUT}/{name}.ppm")
        if os.path.exists(path):
            os.unlink(path)
        self.monitor(f"screendump {path}")
        for _ in range(30):
            if os.path.exists(path) and os.path.getsize(path) > 1000:
                time.sleep(0.1)
                return read_ppm(path)
            time.sleep(0.1)
        raise RuntimeError(f"screendump {name} produced no file")

    def pump(self, timeout):
        end = time.time() + timeout
        while time.time() < end:
            r, _, _ = select.select([self.p.stdout], [], [], 0.25)
            if r:
                chunk = os.read(self.p.stdout.fileno(), 65536)
                if not chunk:
                    return False
                self.buf += chunk
                return True
            if self.p.poll() is not None:
                return False
        return True

    def wait_for(self, text, timeout=60):
        """Wait until `text` appears at/after the consumed position."""
        end = time.time() + timeout
        needle = text.encode()
        while time.time() < end:
            idx = self.buf.find(needle, self.pos)
            if idx >= 0:
                self.pos = idx + len(needle)
                return True
            if not self.pump(1):
                break
        return False

    def send(self, line):
        self.p.stdin.write((line + "\n").encode())
        self.p.stdin.flush()

    def log_tail(self, n=3000):
        return self.buf[-n:].decode(errors="replace")

    def close(self, tag):
        with open(f"{OUT}/{tag}.log", "wb") as f:
            f.write(self.buf)
        try:
            self.send("halt")
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()
        if self.mon:
            self.mon.close()

def boot(r, g, tag):
    ok = g.wait_for("edition: desktop", 30)
    r.note(ok, "boot edition desktop")
    ok = g.wait_for("gpu virtio-gpu", 30)
    r.note(ok, "kernel virtio-gpu init", "" if ok else g.log_tail(800))
    # "shell started" can interleave with service logs on the
    # serial line; accept the shell banner too.
    ok = g.wait_for("shell started", 60) or b"FerOS shell (F6)" in g.buf
    r.note(ok, "shell started")
    time.sleep(1)
    return ok


def type_text(g, text):
    keymap = {"-": "minus", ".": "dot", " ": "spc", "_": "shift-minus"}
    for ch in text:
        g.monitor(f"sendkey {keymap.get(ch, ch)}")
        time.sleep(0.12)
    time.sleep(0.5)

def press(g, name):
    g.monitor(f"sendkey {name}")
    time.sleep(0.5)

def complete_gui_setup(r, g):
    """Fresh Desktop image: drive the first-time setup wizard
    (docs/SETUP.md) to the sign-in screen. Creates
    root/rootpass1 and alice/secret1, DHCP default."""
    r.note(g.wait_for("desktop: setup screen up", 180),
           "setup screen up on fresh image")
    type_text(g, "rootpass1"); press(g, "tab")
    type_text(g, "rootpass1"); press(g, "ret")
    time.sleep(1)
    type_text(g, "alice"); press(g, "tab")
    type_text(g, "secret1"); press(g, "tab")
    type_text(g, "secret1"); press(g, "ret")
    time.sleep(1)
    for _ in range(4):
        press(g, "tab")
    press(g, "ret")
    r.note(g.wait_for("desktop: sign-in screen up", 180),
           "desktop shell sign-in screen")
    r.note(b"setup complete user=alice" in g.buf,
           "GUI setup complete")

def serial_login_root(r, g):
    """After setup the console session leader is /bin/login."""
    r.note(g.wait_for("FerOS login: ", 60), "console login prompt")
    g.send("root")
    r.note(g.wait_for("Password: ", 30), "console password prompt")
    g.send("rootpass1")
    r.note(g.wait_for("Welcome, root (uid=0)", 60),
           "console login as root")
    r.note(g.wait_for("feros$ ", 30), "console shell prompt")

def scenario_gpu(r, kernel, disk):
    g = Guest(kernel, disk, "gpu")
    try:
        if not boot(r, g, "gpu"):
            return
        # Kernel boot pattern: rust bar, navy field, steel band,
        # white markers (gpu_draw_pattern).
        ppm = g.screendump("gpu-kernel-pattern")
        r.note((ppm[0], ppm[1]) == (1024, 768), "screendump 1024x768",
               f"{ppm[0]}x{ppm[1]}")
        r.note(pixel(ppm, 512, 32) == (200, 90, 46), "kernel pattern top bar rust",
               str(pixel(ppm, 512, 32)))
        r.note(pixel(ppm, 512, 384) == (14, 26, 43), "kernel pattern field navy",
               str(pixel(ppm, 512, 384)))
        r.note(pixel(ppm, 512, 736) == (34, 52, 74), "kernel pattern bottom steel",
               str(pixel(ppm, 512, 736)))
        r.note(pixel(ppm, 16, 80) == (255, 255, 255), "kernel pattern marker white",
               str(pixel(ppm, 16, 80)))
        # Ring-3 drawing via SYS_GPU map + flush.
        g.send("guitest fb")
        ok = g.wait_for("GUITEST fb flushed 0", 30)
        r.note(ok, "guitest fb flushed", "" if ok else g.log_tail(800))
        ppm = g.screendump("gpu-guitest")
        r.note(pixel(ppm, 50, 50) == (255, 0, 255), "guitest magenta square",
               str(pixel(ppm, 50, 50)))
        r.note(pixel(ppm, 512, 384) == (0, 160, 0), "guitest green field",
               str(pixel(ppm, 512, 384)))
        r.note(pixel(ppm, 512, 720) == (0, 0, 200), "guitest blue band",
               str(pixel(ppm, 512, 720)))
        r.note(g.wait_for("GUITEST fb done", 15), "guitest fb done")
    finally:
        g.close("gpu")

def scenario_input(r, kernel, disk):
    g = Guest(kernel, disk, "input")
    try:
        if not boot(r, g, "input"):
            return
        r.note(b"input virtio-tablet" in g.buf, "kernel virtio-tablet init")
        g.send("guitest input")
        r.note(g.wait_for("GUITEST input claimed", 30), "guitest input claimed")
        # Select the virtio tablet as the monitor mouse device
        # (default is the PS/2 mouse, which FerOS has no driver
        # for), then mouse_move takes pixel coords for absolute
        # devices in QEMU 8.2 HMP.
        mice = g.monitor_cmd("info mice")
        print("info mice:", mice.replace("\r", " ").strip()[:300])
        for line in mice.splitlines():
            if "Tablet" in line or "tablet" in line:
                idx = line.strip().lstrip("* ").split(":")[0].strip()
                if idx.isdigit():
                    g.monitor(f"mouse_set {idx}")
                break
        for (mx, my) in [(256, 192), (384, 288), (512, 384)]:
            g.mouse_abs(mx, my)
            time.sleep(0.6)
        g.mouse_button_qmp(True)
        time.sleep(0.5)
        g.mouse_button_qmp(False)
        time.sleep(0.5)
        g.monitor("sendkey x")
        ok = g.wait_for("GUITEST input done", 30)
        r.note(ok, "guitest input done", "" if ok else g.log_tail(1200))
        log = g.buf.decode(errors="replace")
        r.note("GUITEST button down 512 384" in log,
               "button down at 512,384",
               [l for l in log.splitlines() if "button" in l][:2].__repr__())
        r.note("GUITEST key 120" in log, "PS/2 key x rerouted (120)")
        r.note("down=1 up=1 key=1" in log, "down/up/key all seen")
        moves = [l for l in log.splitlines() if "GUITEST move" in l]
        r.note(len(moves) >= 1, "move events received", repr(moves[:4]))
    finally:
        g.close("input")

def scenario_shm(r, kernel, disk):
    g = Guest(kernel, disk, "shm")
    try:
        if not boot(r, g, "shm"):
            return
        g.send("guitest shm")
        ok = g.wait_for("GUITEST shm OK", 60)
        r.note(ok, "shm exchange OK", "" if ok else g.log_tail(1500))
        log = g.buf.decode(errors="replace")
        r.note("shm-child map denied" in log and "uid=1000" in log,
               "wrong-uid map denied")
        r.note("GUITEST shm wrong-uid child exit=3" in log,
               "wrong-uid child exit 3")
        r.note("reply=555444333" in log, "child reply word read by parent")
        r.note("GUITEST shm destroyed 0" in log, "shm destroyed")
    finally:
        g.close("shm")

def scenario_pipe(r, kernel, disk):
    g = Guest(kernel, disk, "pipe")
    try:
        if not boot(r, g, "pipe"):
            return
        g.send("guitest pipe")
        ok = g.wait_for("GUITEST pipe OK", 60)
        r.note(ok, "pipe exchange OK", "" if ok else g.log_tail(1500))
        log = g.buf.decode(errors="replace")
        r.note("got=ping-from-child" in log, "child ping received")
        r.note("reply=pong" in log, "parent pong received by child")
        r.note("eof=0" in log, "EOF after child close")
        r.note("send_after_close=-32" in log, "EPIPE on send after close")
    finally:
        g.close("pipe")

def click(g, x, y):
    g.mouse_abs(x, y)
    time.sleep(0.4)
    g.mouse_button_qmp(True)
    time.sleep(0.4)
    g.mouse_button_qmp(False)
    time.sleep(0.6)

def scenario_desktop(r, kernel, disk):
    # Desktop UI round: the shell boots to the sign-in panel
    # (docs/DESKTOP-UI.md) after first-time setup on a fresh
    # image (docs/SETUP.md); gui-apps is no longer
    # auto-launched. Full GUI flow is gated by
    # tests/qemu/desktop-ui.sh; this scenario keeps the
    # Phase E restart proof.
    import re
    g = Guest(kernel, disk, "desktop")
    try:
        if not boot(r, g, "desktop"):
            return
        r.note(b"display-server: ready" in g.buf, "display server ready")
        m = re.search(rb"service display-server started task=(\d+)", g.buf)
        r.note(m is not None, "display-server service task known",
               m.group(1).decode() if m else "")
        ds_task = int(m.group(1)) if m else 0
        complete_gui_setup(r, g)
        ppm = None
        for _ in range(45):
            time.sleep(2)
            ppm = g.screendump("desktop-1")
            if pixel(ppm, 330, 214) == (34, 52, 74):
                break
        r.note(pixel(ppm, 330, 214) == (34, 52, 74), "sign-in panel colour",
               str(pixel(ppm, 330, 214)))
        r.note(pixel(ppm, 60, 60) == (7, 19, 38), "desktop wallpaper",
               str(pixel(ppm, 60, 60)))
        r.note(pixel(ppm, 360, 466) == (46, 74, 104),
               "sign-in button colour", str(pixel(ppm, 360, 466)))
        r.note(b"gui-apps: window up" not in g.buf,
               "gui-apps not auto-launched")
        # Kill the display server: supervisor must restart it and
        # the shell must return to the sign-in screen. The
        # console is at the login prompt after setup.
        serial_login_root(r, g)
        g.send(f"guitest kill {ds_task}")
        r.note(g.wait_for("service display-server exited", 30),
               "display server exit noticed")
        r.note(g.wait_for("restarts=1", 30), "display server restarted")
        r.note(g.wait_for("desktop: sign-in screen up", 180),
               "sign-in back after restart")
        ppm3 = None
        for _ in range(45):
            time.sleep(2)
            ppm3 = g.screendump("desktop-3-restarted")
            if pixel(ppm3, 330, 214) == (34, 52, 74):
                break
        r.note(pixel(ppm3, 330, 214) == (34, 52, 74),
               "sign-in panel back after restart",
               str(pixel(ppm3, 330, 214)))
    finally:
        g.close("desktop")

def scenario_edition(r, kernel, disk):
    """Desktop edition is real: manifest has no MISSING, the image
    contains the GUI packages, and it boots to a graphical desktop
    alongside the Server services."""
    g = Guest(kernel, disk, "edition")
    try:
        if not boot(r, g, "edition"):
            return
        complete_gui_setup(r, g)
        ppm = None
        for _ in range(45):
            time.sleep(2)
            ppm = g.screendump("edition-desktop")
            if pixel(ppm, 330, 214) == (34, 52, 74):
                break
        r.note(pixel(ppm, 330, 214) == (34, 52, 74),
               "sign-in panel on screen", str(pixel(ppm, 330, 214)))
        r.note(pixel(ppm, 60, 60) == (7, 19, 38),
               "desktop background on screen", str(pixel(ppm, 60, 60)))
        # Server services still run in the Desktop edition.
        log = g.buf.decode(errors="replace")
        r.note("service httpd started" in log, "httpd service running")
        r.note("service display-server started" in log,
               "display-server service running")
        serial_login_root(r, g)
        g.send("cat /etc/edition")
        r.note(g.wait_for("packages:", 30), "/etc/edition readable")
        time.sleep(2)
        g.pump(1)
        log = g.buf.decode(errors="replace")
        r.note("virtio-gpu" in log and "display-server" in log
               and "gui-apps" in log,
               "manifest lists GUI components")
        r.note("MISSING" not in log, "manifest has no MISSING")
        g.send("ls /bin")
        time.sleep(3)
        g.pump(1)
        log = g.buf.decode(errors="replace")
        r.note("display-server" in log and "desktop" in log,
               "/bin contains GUI programs")
    finally:
        g.close("edition")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("--kernel", default="build/desktop/feros-desktop.elf")
    ap.add_argument("--disk", default="build/desktop/feros-desktop.img")
    a = ap.parse_args()
    r = Results()
    fn = {"gpu": scenario_gpu, "input": scenario_input, "shm": scenario_shm, "pipe": scenario_pipe, "desktop": scenario_desktop, "edition": scenario_edition}.get(a.scenario)
    if fn is None:
        print(f"unknown scenario {a.scenario}")
        return 2
    fn(r, a.kernel, a.disk)
    return r.summary(a.scenario)

if __name__ == "__main__":
    sys.exit(main())
