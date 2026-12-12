#!/usr/bin/env python3
"""phasec-drive.py — QEMU serial driver for the Phase C gates.

Usage: phasec-drive.py <scenario> --kernel K --disk D [--port N]
Scenarios: services, users, pkg, firewall, cron.
Prints PASS/FAIL lines and a summary; exit 0 iff all passed.
The full serial log is written to build/phasec-<scenario>.log.
"""
import argparse, os, select, socket, subprocess, sys, threading, time, urllib.request, urllib.error

QEMU = os.environ.get("QEMU", "qemu-system-x86_64")


class Guest:
    def __init__(self, kernel, disk, port, extra_fwd=None):
        fwd = f"user,id=n0,hostfwd=tcp::{port}-10.0.2.15:80"
        if extra_fwd:
            fwd += extra_fwd
        cmd = [QEMU, "-kernel", kernel, "-serial", "stdio",
               "-display", "none", "-no-reboot",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
               "-m", "512M",
               "-drive", f"file={disk},if=virtio,format=raw",
               "-netdev", fwd,
               "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        self.buf = b""
        self.port = port
        self.t0 = time.time()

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

    def wait_for(self, needle, timeout=90, whole=False, start=None):
        """Wait until needle (bytes) appears in new output
        (or anywhere with whole=True)."""
        if start is None:
            start = 0 if whole else len(self.buf)
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.buf[start:]:
                return True
            if not self.pump(0.5):
                break
        return needle in self.buf[start:]

    def wait_count(self, needle, count, timeout=60):
        end = time.time() + timeout
        while time.time() < end:
            if self.buf.count(needle) >= count:
                return True
            if not self.pump(0.5):
                break
        return self.buf.count(needle) >= count

    def mark(self):
        return len(self.buf)

    def since(self, mark):
        return self.buf[mark:]

    def send(self, line):
        self.p.stdin.write(line.encode() + b"\n")
        self.p.stdin.flush()

    def cmd(self, line, expect=None, timeout=30):
        m = self.mark()
        self.send(line)
        if expect is not None:
            ok = self.wait_for(expect.encode(), timeout)
            return ok, self.since(m)
        time.sleep(0.5)
        self.pump(0.5)
        return True, self.since(m)

    def curl(self, path="/", timeout=8):
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.port}{path}",
                    timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except Exception as e:
            return None, str(e).encode()

    def halt(self):
        try:
            self.send("halt")
        except BrokenPipeError:
            pass
        end = time.time() + 30
        while time.time() < end:
            if self.p.poll() is not None:
                break
            self.pump(0.5)
        if self.p.poll() is None:
            self.p.kill()
        return self.p.wait()


class Results:
    def __init__(self):
        self.items = []

    def note(self, ok, name, detail=""):
        self.items.append(ok)
        print(f"{'PASS' if ok else 'FAIL'} {name}"
              + (f" — {detail}" if detail else ""), flush=True)

    def summary(self, label):
        n = sum(1 for x in self.items if x)
        print(f"phasec-drive {label}: {n}/{len(self.items)} passed")
        return 0 if n == len(self.items) else 1


def boot_shell(g, r, httpd=True):
    ok = g.wait_for(b"feros$ ", 120)
    r.note(ok, "shell prompt", f"boot_ms={int((time.time()-g.t0)*1000)}")
    if httpd:
        ok = g.wait_for(b"HTTPD listening", 30, whole=True)
        r.note(ok, "httpd listening (supervised service)")
    return ok


def sc_services(a):
    r = Results()
    g = Guest(a.kernel, a.disk, a.port)
    boot_shell(g, r)
    # httpd runs as www (uid 80) via its declaration.
    r.note(b"service httpd started" in g.buf and b"uid=80" in g.buf,
           "httpd service started as uid=80")
    # crashy-always: exits 1 every 200ms; backoff 0.5,1,2,4,8s.
    ok = g.wait_count(b"service crashy-always started", 3, 60)
    r.note(ok, "crashy-always restarted >=2 times",
           f"starts={g.buf.count(b'service crashy-always started')}")
    ok = g.wait_for(b"service crashy-always exited code=1", 30)
    r.note(ok, "crashy-always exit logged with code=1")
    # crashy-never: exits 0 once, never restarted.
    r.note(g.buf.count(b"service crashy-never started") == 1,
           "crashy-never started exactly once",
           f"starts={g.buf.count(b'service crashy-never started')}")
    # crashy-fail: on-failure with code 3 restarts.
    ok = g.wait_count(b"service crashy-fail started", 2, 60)
    r.note(ok, "crashy-fail (on-failure, code 3) restarted",
           f"starts={g.buf.count(b'service crashy-fail started')}")
    # Logs readable via shell cat.
    ok, out = g.cmd("cat /var/log/crashy-always.log", "feros$ ")
    n = out.count(b"crashy run")
    r.note(ok and n >= 3, "cat crashy-always log shows runs", f"runs={n}")
    ok, out = g.cmd("cat /var/log/crashy-never.log", "feros$ ")
    n = out.count(b"crashy run")
    r.note(ok and n == 1, "cat crashy-never log shows exactly 1 run",
           f"runs={n}")
    ok, out = g.cmd("cat /var/log/httpd.log", "feros$ ")
    r.note(ok and b"HTTPD listening" in out,
           "cat httpd log shows listening line")
    code, _ = g.curl("/")
    r.note(code == 200, "curl GET / via supervised httpd", f"code={code}")
    rc = g.halt()
    r.note(rc == 33, "shell halt -> QEMU exit 33", f"exit={rc}")
    save_log(g, "services")
    return r.summary("services")


def save_log(g, name):
    os.makedirs("build", exist_ok=True)
    with open(f"build/phasec-{name}.log", "wb") as f:
        f.write(g.buf)



def sc_users(a):
    r = Results()
    # Boot 1: fresh disk, embedded root shell, create alice.
    g = Guest(a.kernel, a.disk, a.port)
    boot_shell(g, r)
    ok, out = g.cmd("useradd alice secret1", "feros$ ", 60)
    r.note(ok and b"useradd: created alice uid=1000" in out,
           "useradd alice uid=1000")
    ok, out = g.cmd("cat /etc/passwd", "feros$ ")
    r.note(ok and b"alice:x:1000:1000:/home/alice:/bin/sh" in out,
           "/etc/passwd has alice")
    ok, out = g.cmd("cat /etc/shadow", "feros$ ")
    r.note(ok and b"alice:$argon2id$v=19$m=8192,t=2,p=1$" in out
           and b"secret1" not in out and b"feros1" not in out,
           "/etc/shadow has Argon2id PHC hash, no plaintext")
    r.note(b"ARGON2ID RFC9106 vector PASS" in g.buf,
           "Argon2id RFC 9106 test vector passes at boot")
    rc = g.halt()
    r.note(rc == 33, "boot1 halt -> exit 33", f"exit={rc}")
    save_log(g, "users-boot1")
    # Boot 2: same disk, login prompt.
    g = Guest(a.kernel, a.disk, a.port)
    ok = g.wait_for(b"FerOS login: ", 120, whole=True)
    r.note(ok, "boot2 presents login prompt",
           f"boot_ms={int((time.time()-g.t0)*1000)}")
    g.send("alice")
    ok = g.wait_for(b"Password: ", 30)
    g.send("wrongpass")
    ok = g.wait_for(b"Login incorrect", 60)
    r.note(ok, "wrong password rejected")
    ok = g.wait_for(b"FerOS login: ", 30)
    g.send("alice")
    g.wait_for(b"Password: ", 30)
    t0 = time.time()
    g.send("secret1")
    ok = g.wait_for(b"Welcome, alice (uid=1000)", 60)
    r.note(ok, "correct password logs in",
           f"auth_ms={int((time.time()-t0)*1000)}")
    ok = g.wait_for(b"feros$ ", 30)
    r.note(ok, "user shell prompt")
    ok, out = g.cmd("id", "feros$ ")
    r.note(ok and b"uid=1000 gid=1000" in out, "id shows uid/gid 1000")
    ok, out = g.cmd("cat /etc/secret.txt", "feros$ ")
    r.note(ok and b"permission denied" in out
           and b"TOPSECRET" not in out,
           "alice cannot read root 0600 file")
    ok, out = g.cmd("cat /home/alice/note.txt", "feros$ ")
    r.note(ok and b"alice note" in out, "alice reads own file")
    ok, out = g.cmd("cat /etc/shadow", "feros$ ")
    r.note(ok and b"permission denied" in out
           and b"argon2id" not in out,
           "alice cannot read /etc/shadow")
    ok, out = g.cmd("halt", "feros$ ")
    r.note(ok and b"root only" in out, "alice cannot halt")
    # Change password, logout, login with the new one.
    g.send("passwd alice")
    ok = g.wait_for(b"Current password: ", 30)
    g.send("secret1")
    ok = g.wait_for(b"New password: ", 60)
    m = g.mark()
    g.send("secret2")
    ok = g.wait_for(b"passwd: password updated", 60, start=m)
    r.note(ok, "passwd changes own password")
    g.wait_for(b"feros$ ", 30, start=m)
    m = g.mark()
    g.send("logout")
    ok = g.wait_for(b"FerOS login: ", 30, start=m)
    r.note(ok, "logout returns to login prompt")
    g.send("alice")
    g.wait_for(b"Password: ", 30)
    g.send("secret1")
    ok = g.wait_for(b"Login incorrect", 60)
    r.note(ok, "old password no longer works")
    g.wait_for(b"FerOS login: ", 30)
    g.send("alice")
    g.wait_for(b"Password: ", 30)
    g.send("secret2")
    ok = g.wait_for(b"Welcome, alice (uid=1000)", 60)
    r.note(ok, "new password works")
    code, _ = g.curl("/")
    r.note(code == 200, "httpd still serving as www", f"code={code}")
    g.p.kill()
    g.p.wait()
    save_log(g, "users-boot2")
    return r.summary("users")



def sc_pkg(a):
    r = Results()
    g = Guest(a.kernel, a.disk, a.port)
    boot_shell(g, r)
    ok, out = g.cmd("ferra-pkg install /home/hello2-1.ferpkg", "feros$ ", 60)
    r.note(ok and b"installed hello2 1.0 (3 files)" in out,
           "install hello2 1.0")
    ok, out = g.cmd("hello2", "feros$ ", 30)
    r.note(ok and b"HELLO FROM DISK" in out, "run installed /bin/hello2")
    ok, out = g.cmd("cat /etc/hello2.txt", "feros$ ")
    r.note(ok and b"hello2 version 1" in out, "installed config v1")
    ok, out = g.cmd("ferra-pkg list", "feros$ ")
    r.note(ok and b"hello2" in out and b"1.0" in out,
           "list shows hello2 1.0")
    ok, out = g.cmd("ferra-pkg upgrade /home/hello2-2.ferpkg", "feros$ ", 60)
    r.note(ok and b"installed hello2 2.0 (2 files)" in out,
           "upgrade hello2 2.0")
    ok, out = g.cmd("cat /etc/hello2.txt", "feros$ ")
    r.note(ok and b"hello2 version 2" in out, "config upgraded to v2")
    ok, out = g.cmd("cat /etc/old.txt", "feros$ ")
    r.note(ok and b"old file" not in out,
           "stale file from v1 removed on upgrade")
    ok, out = g.cmd("ferra-pkg install /home/bad.ferpkg", "feros$ ", 60)
    r.note(ok and b"checksum mismatch" in out,
           "corrupt bundle rejected by checksum")
    ok, out = g.cmd("ferra-pkg remove hello2", "feros$ ", 60)
    r.note(ok and b"removed hello2 (2 files)" in out, "remove hello2")
    ok, out = g.cmd("cat /etc/hello2.txt", "feros$ ")
    r.note(ok and b"hello2 version" not in out,
           "removed package files gone")
    ok, out = g.cmd("ferra-pkg list", "feros$ ")
    r.note(ok and b"hello2" not in out, "list no longer shows hello2")
    rc = g.halt()
    r.note(rc == 33, "halt -> exit 33", f"exit={rc}")
    save_log(g, "pkg")
    return r.summary("pkg")


def start_echo_servers():
    """Host TCP/UDP echo for nettest (guest -> 10.0.2.2:9000/9001).
    Proves outbound traffic still works under the firewall."""
    def tcp():
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 9000)); srv.listen(4); srv.settimeout(120)
        try:
            while True:
                c, _ = srv.accept()
                data = c.recv(64)
                if data:
                    c.sendall(b"HOST-REPLY")
                c.close()
        except Exception:
            pass
    def udp():
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        srv.bind(("127.0.0.1", 9001)); srv.settimeout(120)
        try:
            while True:
                data, addr = srv.recvfrom(64)
                if data:
                    srv.sendto(b"PONG-UDP!", addr)
        except Exception:
            pass
    threading.Thread(target=tcp, daemon=True).start()
    threading.Thread(target=udp, daemon=True).start()


def sc_firewall(a):
    r = Results()
    g = Guest(a.kernel, a.disk, a.port)
    boot_shell(g, r)
    code, _ = g.curl("/")
    r.note(code == 200, "default deny + allow 80: curl 200", f"code={code}")
    ok, out = g.cmd("fw list", "feros$ ")
    r.note(ok and b"allow tcp 80" in out, "fw list shows allow tcp 80")
    ok, out = g.cmd("fw deny tcp 80", "feros$ ")
    r.note(ok and b"rules loaded" in out, "fw deny tcp 80 + reload")
    code, _ = g.curl("/", timeout=5)
    r.note(code is None, "deny 80: curl fails", f"code={code}")
    # Outbound still works: nettest does outbound TCP + UDP to
    # host echo servers while inbound 80 is denied.
    start_echo_servers()
    ok, out = g.cmd("nettest", "feros$ ", 60)
    # NB: slirp drops guest UDP on this host (F7.md), so the
    # UDP half of nettest cannot pass here; TCP OK is the
    # outbound proof.
    r.note(ok and b"NET TCP OK" in out,
           "outbound TCP still works (nettest)",
           out[-80:].decode(errors="replace").strip())
    ok, out = g.cmd("fw allow tcp 80", "feros$ ")
    r.note(ok and b"rules loaded" in out, "fw allow tcp 80 + reload")
    code, _ = g.curl("/")
    r.note(code == 200, "re-allow 80: curl 200 again", f"code={code}")
    rc = g.halt()
    r.note(rc == 33, "halt -> exit 33", f"exit={rc}")
    save_log(g, "firewall")
    return r.summary("firewall")


def sc_cron(a):
    r = Results()
    g = Guest(a.kernel, a.disk, a.port)
    boot_shell(g, r)
    r.note(b"service cron started" in g.buf, "cron service started")
    # Every-minute job appends via crashy? The gate crontab runs
    # /bin/hello (prints HELLO FROM DISK to cron log) and a
    # never-matching job. Wait up to 75 s for the minute tick.
    # Cron output goes to its log file, not the serial console:
    # poll the log via the shell.
    out = b""
    ok = False
    for _ in range(18):
        _ok, out = g.cmd("cat /var/log/cron.log", "feros$ ", 30)
        if b"cron: run hello as root" in out and b"HELLO FROM DISK" in out:
            ok = True
            break
        time.sleep(5)
    r.note(ok, "every-minute job ran within gate window")
    r.note(ok and b"cron: run hello as root" in out
           and b"HELLO FROM DISK" in out,
           "cron log shows job + output")
    r.note(b"neverjob" not in g.buf,
           "non-matching schedule did not run")
    rc = g.halt()
    r.note(rc == 33, "halt -> exit 33", f"exit={rc}")
    save_log(g, "cron")
    return r.summary("cron")


def sc_ab(a):
    """A/B kernel slots. The host script plays the bootloader:
    it reads /boot/boot.conf from the disk image, sets booted=
    to the slot it is about to boot, extracts that slot's ELF
    and boots it with QEMU -kernel. A real FerOS bootloader
    doing this selection does not exist yet (PHASE-C.md)."""
    r = Results()
    ksize = os.path.getsize(a.kernel)
    nchunks = (ksize + 130047) // 130048
    chunks = " ".join(f"/home/kb{i}" for i in range(nchunks))
    img = bytearray(open(a.disk, "rb").read())

    def boot_conf():
        # Locate /boot/boot.conf by walking FerFS (the kernel
        # chunks/slots also contain boot.conf-shaped strings).
        import struct
        def inode(n):
            off = 512 + n * 64
            return (img[off], struct.unpack_from("<Q", img, off + 8)[0],
                    struct.unpack_from("<10I", img, off + 16))
        def lookup(dir_ino, name):
            _t, size, direct = inode(dir_ino)
            for b in range(size // 512):
                sec = direct[b]
                for e in range(8):
                    off = sec * 512 + e * 64
                    nm = bytes(img[off:off+48]).split(b"\0")[0]
                    ino = struct.unpack_from("<I", img, off + 48)[0]
                    if ino and nm == name:
                        return ino
            return None
        boot = lookup(0, b"boot")
        conf = lookup(boot, b"boot.conf")
        _t, _s, direct = inode(conf)
        i = direct[0] * 512
        return i, bytes(img[i:i+25])

    def set_booted(slot):
        i, _ = boot_conf()
        img[i+16:i+17] = slot.encode()
        open(a.disk, "wb").write(img)

    def extract(slot, out):
        base = (16384 if slot == "a" else 18432) * 512
        open(out, "wb").write(img[base:base+ksize])
        return out

    g = Guest(a.kernel, a.disk, a.port)
    boot_shell(g, r)
    ok, out = g.cmd(f"ferra-pkg kernel-install a {chunks}", "feros$ ", 120)
    r.note(ok and b"slot a" in out, "kernel-install slot a",
           out[-80:].decode(errors="replace").strip())
    ok, out = g.cmd(f"ferra-pkg kernel-install b {chunks}", "feros$ ", 120)
    r.note(ok and b"slot b" in out, "kernel-install slot b",
           out[-80:].decode(errors="replace").strip())
    ok, out = g.cmd("ferra-pkg kernel-activate b", "feros$ ", 30)
    r.note(ok and b"active slot set" in out, "kernel-activate b")
    rc = g.halt()
    r.note(rc == 33, "boot1 halt -> exit 33", f"exit={rc}")
    img = bytearray(open(a.disk, "rb").read())
    _i, conf = boot_conf()
    r.note(conf.startswith(b"active=b"), "boot.conf active=b after activate",
           conf.decode(errors="replace").strip())

    set_booted("b")
    kb = extract("b", "build/phasec/kernel-b.elf")
    g = Guest(kb, a.disk, a.port)
    ok = g.wait_for(b"A/B: booted slot b (active=b)", 90, whole=True)
    r.note(ok, "slot B kernel boots and marks tries=0")
    boot_shell(g, r)
    ok, out = g.cmd("ferra-pkg kernel-fail-next", "feros$ ", 30)
    r.note(ok and b"next boot will fail" in out, "kernel-fail-next armed")
    rc = g.halt()
    r.note(rc == 33, "boot2 halt -> exit 33", f"exit={rc}")

    img = bytearray(open(a.disk, "rb").read())
    set_booted("b")
    g = Guest(kb, a.disk, a.port)
    ok = g.wait_for(b"A/B: simulated boot failure on slot b (tries=1)",
                    90, whole=True)
    r.note(ok, "failed boot on B increments tries")
    rc = g.halt()
    img = bytearray(open(a.disk, "rb").read())
    _i, conf = boot_conf()
    r.note(conf.startswith(b"active=b") and b"tries=1" in conf,
           "boot.conf shows active=b tries=1",
           conf.decode(errors="replace").strip())

    set_booted("a")
    ka = extract("a", "build/phasec/kernel-a.elf")
    g = Guest(ka, a.disk, a.port)
    ok = g.wait_for(b"A/B fallback: slot b failed, falling back to slot a",
                    90, whole=True)
    r.note(ok, "fallback boot on A resets active=a")
    boot_shell(g, r)
    ok, out = g.cmd("ferra-pkg kernel-status", "feros$ ", 30)
    r.note(ok and b"active=a" in out, "kernel-status active=a after fallback")
    rc = g.halt()
    r.note(rc == 33, "boot4 halt -> exit 33", f"exit={rc}")
    save_log(g, "ab")
    return r.summary("ab")



def sc_migrate(a):
    """Legacy feros1 shadow entries verify once and upgrade
    to Argon2id on successful login (disk seeded by
    phasec.sh gate_migrate: alice/secret1, root/rootpass1,
    both feros1)."""
    r = Results()
    g = Guest(a.kernel, a.disk, a.port)
    ok = g.wait_for(b"FerOS login: ", 120, whole=True)
    r.note(ok, "login prompt on legacy disk")
    r.note(b"ARGON2ID RFC9106 vector PASS" in g.buf,
           "Argon2id RFC 9106 test vector passes at boot")
    # Wrong password: rejected, no upgrade.
    g.send("alice")
    g.wait_for(b"Password: ", 30)
    g.send("wrongpass")
    ok = g.wait_for(b"Login incorrect", 60)
    r.note(ok and b"upgraded to argon2id" not in g.buf,
           "wrong legacy password rejected, no upgrade")
    # Correct legacy password: logs in and upgrades.
    g.wait_for(b"FerOS login: ", 30)
    g.send("alice")
    g.wait_for(b"Password: ", 30)
    t0 = time.time()
    g.send("secret1")
    ok = g.wait_for(b"Welcome, alice (uid=1000)", 90)
    r.note(ok, "legacy feros1 password still logs in",
           f"auth_ms={int((time.time()-t0)*1000)}")
    r.note(b"auth: feros1 entry upgraded to argon2id" in g.buf,
           "feros1 entry upgraded to Argon2id on login")
    g.wait_for(b"feros$ ", 30)
    m = g.mark()
    g.send("logout")
    ok = g.wait_for(b"FerOS login: ", 30, start=m)
    r.note(ok, "logout returns to login prompt")
    # Second login goes through the Argon2id path.
    g.send("alice")
    g.wait_for(b"Password: ", 30)
    t0 = time.time()
    g.send("secret1")
    ok = g.wait_for(b"Welcome, alice (uid=1000)", 90)
    r.note(ok, "upgraded Argon2id password logs in",
           f"auth_ms={int((time.time()-t0)*1000)}")
    g.wait_for(b"feros$ ", 30)
    m = g.mark()
    g.send("logout")
    g.wait_for(b"FerOS login: ", 30, start=m)
    # Root legacy entry upgrades too; root can then read
    # shadow and confirm no feros1 remains.
    g.send("root")
    g.wait_for(b"Password: ", 30)
    g.send("rootpass1")
    ok = g.wait_for(b"Welcome, root (uid=0)", 90)
    r.note(ok, "legacy root password logs in")
    g.wait_for(b"feros$ ", 30)
    ok, out = g.cmd("cat /etc/shadow", "feros# ")
    r.note(ok and out.count(b"$argon2id$v=19$m=8192,t=2,p=1$") == 2
           and b"feros1" not in out
           and b"secret1" not in out and b"rootpass1" not in out,
           "shadow fully migrated to Argon2id PHC, no plaintext")
    rc = g.halt()
    r.note(rc == 33, "halt -> QEMU exit 33", f"exit={rc}")
    save_log(g, "migrate")
    return r.summary("migrate")


SCENARIOS = {"services": sc_services, "users": sc_users,
             "migrate": sc_migrate, "pkg": sc_pkg, "firewall": sc_firewall, "cron": sc_cron, "ab": sc_ab}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", choices=sorted(SCENARIOS))
    ap.add_argument("--kernel", required=True)
    ap.add_argument("--disk", required=True)
    ap.add_argument("--port", type=int, default=18090)
    a = ap.parse_args()
    return SCENARIOS[a.scenario](a)


if __name__ == "__main__":
    sys.exit(main())
