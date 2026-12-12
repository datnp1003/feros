#!/usr/bin/env python3
"""phased-drive.py — QEMU serial driver for the Phase D gates.

Usage: phased-drive.py <scenario> --kernel K --disk D [--port N]
Scenarios: dhcp, dns, ipv6, https, ssh, fail2ban, acme.
Socket-peer scenarios run tests/host/hostpeer.py (full L2: DHCP/DNS/
IPv6 servers) because slirp drops guest UDP in this environment
(F7.md); slirp scenarios use hostfwd (HTTPS/SSH/ACME).
Prints PASS/FAIL lines and a summary; exit 0 iff all passed.
Serial log: build/phased-<scenario>.log, peer log alongside.
"""
import argparse, os, select, socket, subprocess, sys, threading, time
import urllib.request, urllib.error, ssl

QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
PEER_PORT = 12445

class Results:
    def __init__(self):
        self.items = []
    def note(self, ok, name, detail=""):
        self.items.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'} {name}"
              + (f" — {detail}" if detail else ""), flush=True)
    def summary(self, label):
        n = sum(1 for x in self.items if x)
        print(f"phased-drive {label}: {n}/{len(self.items)} passed")
        return 0 if n == len(self.items) and self.items else 1

class Guest:
    """mode='peer': socket netdev to hostpeer; mode='slirp': hostfwd list
    of (hostport, guestport). extra_qemu: extra argv list."""
    def __init__(self, kernel, disk, mode="peer", peer_args=(),
                 fwds=(), extra_qemu=(), peer_log=None):
        self.peer = None
        if mode == "peer":
            cmd = [sys.executable,
                   os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "hostpeer.py"), "--port",
                   str(PEER_PORT)] + list(peer_args)
            if peer_log:
                cmd += ["--log", peer_log]
            self.peer = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT)
            time.sleep(0.5)
            netdev = f"socket,id=n0,connect=127.0.0.1:{PEER_PORT}"
        else:
            netdev = "user,id=n0" + "".join(
                f",hostfwd=tcp::{h}-10.0.2.15:{g}" for h, g in fwds)
        cmd = [QEMU, "-kernel", kernel, "-serial", "stdio",
               "-display", "none", "-no-reboot",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
               "-m", "512M",
               "-drive", f"file={disk},if=virtio,format=raw",
               "-netdev", netdev,
               "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56",
               ] + list(extra_qemu)
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT)
        self.buf = b""
        self.t0 = time.time()
        self.peer_buf = b""
        if self.peer:
            threading.Thread(target=self._peer_reader, daemon=True).start()

    def _peer_reader(self):
        while True:
            chunk = os.read(self.peer.stdout.fileno(), 65536)
            if not chunk:
                return
            self.peer_buf += chunk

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

    def wait_for(self, needle, timeout=90, whole=False):
        start = 0 if whole else len(self.buf)
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.buf[start:]:
                return True
            if not self.pump(0.5):
                break
        return needle in self.buf[start:]

    def wait_peer(self, needle, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.peer_buf:
                return True
            time.sleep(0.2)
        return needle in self.peer_buf

    def mark(self):
        return len(self.buf)

    def since(self, mark):
        return self.buf[mark:]

    def send(self, line):
        try:
            self.p.stdin.write(line.encode() + b"\n")
            self.p.stdin.flush()
        except BrokenPipeError:
            pass

    def cmd(self, line, expect=None, timeout=60):
        m = self.mark()
        self.send(line)
        if expect is not None:
            ok = self.wait_for(expect.encode(), timeout)
            return ok, self.since(m)
        time.sleep(0.5)
        self.pump(0.5)
        return True, self.since(m)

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
        rc = self.p.wait()
        if self.peer:
            self.peer.terminate()
            try:
                self.peer.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.peer.kill()
        return rc

    def save_log(self, name):
        os.makedirs("build", exist_ok=True)
        with open(f"build/phased-{name}.log", "wb") as f:
            f.write(self.buf)
        if self.peer_buf:
            with open(f"build/phased-{name}-peer.log", "wb") as f:
                f.write(self.peer_buf)

def boot_shell(g, r, label="shell prompt"):
    ok = g.wait_for(b"feros$ ", 120)
    r.note(ok, label, f"boot_ms={int((time.time()-g.t0)*1000)}")
    return ok

def sc_dhcp(a):
    r = Results()
    # Boot 1: DHCP server on the socket peer.
    g = Guest(a.kernel, a.disk, "peer", ["--dhcp", "--dns"],
              peer_log="build/phased-dhcp-peer.log")
    boot_shell(g, r)
    ok, out = g.cmd("dhcp status", "source=static", 30)
    r.note(ok and b"ip=10.0.2.15" in out, "static config before DHCP")
    ok, out = g.cmd("dhcp 8", "DHCP configured", 60)
    r.note(ok and b"DHCP OFFER ip=10.0.2.99" in out
           and b"DHCP ACK ip=10.0.2.99" in out
           and b"gw=10.0.2.2" in out and b"dns=10.0.2.2" in out
           and b"lease=3600" in out, "DHCP lease applied", out[-200:].decode(errors="replace").replace("\r", ""))
    ok, out = g.cmd("dhcp status", "source=dhcp", 30)
    r.note(ok and b"ip=10.0.2.99" in out, "kernel config now DHCP lease")
    ok, out = g.cmd("cat /etc/resolv.conf", "nameserver 10.0.2.2", 30)
    r.note(ok, "/etc/resolv.conf written from lease")
    ok, out = g.cmd("cat /etc/net.conf", "ip 10.0.2.99", 30)
    r.note(ok, "/etc/net.conf written from lease")
    r.note(g.wait_peer(b"DHCP ACK sent", 10), "peer saw REQUEST and sent ACK")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33", f"rc={rc}")
    g.save_log("dhcp")
    # Boot 2: no DHCP server -> fallback to static.
    g = Guest(a.kernel, a.disk, "peer", ["--dns"],
              peer_log="build/phased-dhcp-fallback-peer.log")
    boot_shell(g, r, "shell prompt (fallback boot)")
    ok, out = g.cmd("dhcp 3", "source=static", 60)
    r.note(ok and b"DHCP timeout" in out and b"ip=10.0.2.15" in out,
           "no server: fallback to static config")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33 (fallback)", f"rc={rc}")
    g.save_log("dhcp-fallback")
    # Boot 3: slirp has a real DHCP server; broadcast DHCP works
    # there even though general guest UDP is dropped (F7.md).
    g = Guest(a.kernel, a.disk, "slirp", fwds=[(a.port, 80)])
    boot_shell(g, r, "shell prompt (slirp boot)")
    ok, out = g.cmd("dhcp 8", "DHCP configured", 60)
    r.note(ok and b"DHCP ACK ip=10.0.2.15" in out,
           "slirp DHCP server lease (10.0.2.15)")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33 (slirp)", f"rc={rc}")
    g.save_log("dhcp-slirp")
    return r.summary("dhcp")

def sc_dns(a):
    r = Results()
    g = Guest(a.kernel, a.disk, "peer", ["--dhcp", "--dns"],
              peer_log="build/phased-dns-peer.log")
    boot_shell(g, r)
    ok, out = g.cmd("dhcp 8", "DHCP configured", 60)
    r.note(ok, "DHCP first (nameserver from lease)")
    ok, out = g.cmd("resolve example.com", "via 10.0.2.2", 60)
    r.note(ok and b"ttl=60" in out and b"via 10.0.2.2" in out,
           "A record via DHCP nameserver")
    q1 = g.peer_buf.count(b"DNS-QUERY")
    ok, out = g.cmd("resolve example.com", "cached ttl=", 60)
    q2 = g.peer_buf.count(b"DNS-QUERY")
    r.note(ok and q1 == q2 and q1 >= 1,
           "second lookup from TTL cache (no new query)",
           f"queries {q1}->{q2}")
    ok, out = g.cmd("resolve example.com AAAA", "AAAA 2001:db8::1", 60)
    r.note(ok, "AAAA record parsed + formatted")
    ok, out = g.cmd("resolve short.example.com", "ttl=2", 60)
    r.note(ok, "short-TTL name resolves")
    time.sleep(10)  # guest clock dilates under TCG
    q1 = g.peer_buf.count(b"DNS-QUERY")
    ok, out = g.cmd("resolve short.example.com", "via 10.0.2.2", 60)
    q2 = g.peer_buf.count(b"DNS-QUERY")
    for _ in range(25):
        if q2 == q1 + 1:
            break
        time.sleep(0.2)
        q2 = g.peer_buf.count(b"DNS-QUERY")
    r.note(ok and b"cached" not in out and q2 == q1 + 1,
           "expired cache entry re-queried", f"queries {q1}->{q2}")
    ok, out = g.cmd("resolve --flush", "flushed", 30)
    r.note(ok, "cache flush")
    ok, out = g.cmd("cat /tmp/dns-cache.txt", "feros$ ", 30)
    r.note(ok, "cache file readable")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33", f"rc={rc}")
    g.save_log("dns")
    return r.summary("dns")

def sc_ipv6(a):
    r = Results()
    g = Guest(a.kernel, a.disk, "peer",
              ["--ipv6-probe", "--delay", "45"],
              peer_log="build/phased-ipv6-peer.log")
    boot_shell(g, r)
    g.cmd("fw allow udp 9111", "rules loaded", 30)
    g.cmd("fw allow tcp 9110", "rules loaded", 30)
    ok, out = g.cmd("v6test 45", "V6 done", 300)
    for line in [b"V6 link-local fe80::5054:ff:fe12:3456",
                 b"V6 UDP loopback OK", b"V6 TCP loopback OK",
                 b"V6 ICMP6 loopback OK", b"V6 UDP host OK",
                 b"V6 ICMP6 host OK", b"V6 UDP echo served",
                 b"V6 TCP echo served"]:
        r.note(line in out, line.decode())
    r.note(g.wait_peer(b"IPV6-PROBE: done na=True echo=True udp=True tcp_echo=True", 30),
           "peer probes: NA + echo reply + UDP + TCP echo")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33", f"rc={rc}")
    g.save_log("ipv6")
    return r.summary("ipv6")

def run_host(cmd, timeout=120, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, env=e)
        return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired as ex:
        return -1, (ex.stdout or b"") + (ex.stderr or b"") + b"<timeout>"

def curl_retry(url, tries=6, insecure=False):
    cmd = ["curl", "-s", "-m", "90", "-w", "\n%{http_code}"]
    if insecure:
        cmd.append("-k")
    cmd.append(url)
    out = b""
    for _ in range(tries):
        rc, out = run_host(cmd, 120)
        if rc == 0 and out.rstrip().endswith(b"200"):
            return True, out
        time.sleep(2)
    return False, out

def sc_crypto(a):
    r = Results()
    g = Guest(a.kernel, a.disk, "slirp", fwds=[(a.port, 80)])
    boot_shell(g, r)
    ok, out = g.cmd("cryptotest", "CRYPTO ALL OK", 240)
    for line in [b"CRYPTO sha256 OK", b"CRYPTO x25519-base OK",
                 b"CRYPTO x25519-shared OK",
                 b"CRYPTO chacha20-poly1305 OK",
                 b"CRYPTO chacha20-poly1305-tamper OK",
                 b"CRYPTO aes128-gcm OK", b"CRYPTO p256-base OK",
                 b"CRYPTO ecdsa-p256-sign OK", b"CRYPTO getrandom OK",
                 b"CRYPTO bigfile-200000 OK"]:
        r.note(line in out, line.decode())
    r.note(ok, "cryptotest all vectors + big file")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33", f"rc={rc}")
    g.save_log("crypto")
    return r.summary("crypto")

def sc_https(a):
    r = Results()
    g = Guest(a.kernel, a.disk, "slirp", fwds=[(18444, 443), (a.port, 80)],
              extra_qemu=["-cpu", "qemu64,+rdrand"])
    boot_shell(g, r)
    r.note(g.wait_for(b"HTTPS listening on 443", 240, whole=True),
           "httpsd listening on 443")
    r.note(b"HTTPS entropy=rdrand" in g.buf,
           "entropy source is RDRAND (+rdrand CPU)")
    r.note(b"HTTPS self-signed cert generated and stored" in g.buf,
           "self-signed cert generated + stored")
    ok, out = curl_retry("https://127.0.0.1:18444/", insecure=True)
    r.note(ok and b"FerOS HTTPS OK" in out,
           "curl -k https://127.0.0.1:18444/ 200",
           out[:120].decode(errors="replace"))
    # httpsd serves one connection per process; wait for the
    # supervisor restart to listen again before openssl.
    g.wait_for(b"HTTPS listening on 443", 240)
    rc, out = run_host(["bash", "-c",
                        "sleep 150 | openssl s_client -connect "
                        "127.0.0.1:18444 -servername localhost "
                        "2>/dev/null"], 180)
    r.note(b"TLSv1.3" in out, "openssl s_client TLSv1.3",
           [ln for ln in out.decode(errors="replace").splitlines()
            if "Cipher" in ln or "Protocol" in ln][:2].__repr__())
    r.note(b"CN = feros" in out or b"CN=feros" in out,
           "cert subject CN=feros")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33", f"rc={rc}")
    g.save_log("https")
    # Second boot on the same disk: cert/key loaded, not regenerated.
    g = Guest(a.kernel, a.disk, "slirp", fwds=[(18444, 443)],
              extra_qemu=["-cpu", "qemu64,+rdrand"])
    boot_shell(g, r, "shell prompt (second boot)")
    r.note(g.wait_for(b"HTTPS cert loaded", 240, whole=True),
           "cert loaded from disk on reboot")
    ok, out = curl_retry("https://127.0.0.1:18444/", insecure=True)
    r.note(ok and b"FerOS HTTPS OK" in out, "HTTPS works after reboot")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33 (second boot)", f"rc={rc}")
    g.save_log("https-reboot")
    return r.summary("https")

def ssh_cmd(port, password, remote, timeout=900):
    askpass = "/tmp/feros-askpass.sh"
    with open(askpass, "w") as f:
        f.write(f"#!/bin/sh\necho '{password}'\n")
    os.chmod(askpass, 0o700)
    env = {"SSH_ASKPASS": askpass, "SSH_ASKPASS_REQUIRE": "force",
           "DISPLAY": ":0"}
    cmd = ["ssh", "-o", "StrictHostKeyChecking=no",
           "-o", "UserKnownHostsFile=/tmp/feros-known-hosts",
           "-o", "PreferredAuthentications=password",
           "-o", "PubkeyAuthentication=no",
           "-o", "NumberOfPasswordPrompts=1",
           "-o", "ConnectTimeout=600",
           "-p", str(port), "alice@127.0.0.1", remote]
    return run_host(cmd, timeout, env)

def sc_ssh(a):
    r = Results()
    if os.path.exists("/tmp/feros-known-hosts"):
        os.unlink("/tmp/feros-known-hosts")
    g = Guest(a.kernel, a.disk, "slirp", fwds=[(18024, 22)],
              extra_qemu=["-cpu", "qemu64,+rdrand"])
    boot_shell(g, r)
    r.note(g.wait_for(b"SSHD listening on 22", 240, whole=True),
           "sshd listening on 22")
    g.wait_for(b"HTTPS listening on 443", 240, whole=True)
    ok, out = g.cmd("useradd alice secret1", "created alice", 180)
    r.note(ok and b"created alice" in out, "useradd alice")
    rc, out = ssh_cmd(18024, "secret1", "echo SSH-OK")
    r.note(rc == 0 and b"SSH-OK" in out, "ssh exec echo SSH-OK",
           out[:200].decode(errors="replace"))
    r.note(g.wait_for(b"SSHD auth OK", 30, whole=True),
           "guest logged SSH auth OK")
    # sshd exits after one session; supervisor restarts it.
    g.wait_for(b"SSHD listening on 22", 240)
    rc, out = ssh_cmd(18024, "secret1", "id")
    r.note(rc == 0 and b"uid=1000" in out, "ssh id shows uid=1000",
           out[:200].decode(errors="replace"))
    g.wait_for(b"SSHD listening on 22", 240)
    rc, out = ssh_cmd(18024, "wrongpass", "echo SHOULD-NOT")
    r.note(rc != 0 and b"SHOULD-NOT" not in out,
           "ssh wrong password rejected", f"rc={rc}")
    ok, out = g.cmd("cat /var/log/auth.log", "feros$ ", 30)
    r.note(b"ok 10.0.2.2 alice" in out and b"fail 10.0.2.2 alice" in out,
           "auth.log has ok + fail lines with source IP")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33", f"rc={rc}")
    g.save_log("ssh")
    return r.summary("ssh")

def sc_fail2ban(a):
    r = Results()
    if os.path.exists("/tmp/feros-known-hosts"):
        os.unlink("/tmp/feros-known-hosts")
    g = Guest(a.kernel, a.disk, "slirp", fwds=[(18025, 22)],
              extra_qemu=["-cpu", "qemu64,+rdrand"])
    boot_shell(g, r)
    r.note(g.wait_for(b"FAIL2BAN watching", 120, whole=True),
           "fail2ban daemon watching auth.log")
    ok, out = g.cmd("useradd alice secret1", "feros$ ", 120)
    r.note(ok and b"created alice" in out, "useradd alice")
    for i in range(3):
        g.wait_for(b"SSHD listening on 22", 90)
        rc, out = ssh_cmd(18025, "wrongpass", "echo SHOULD-NOT")
        r.note(rc != 0 and b"SHOULD-NOT" not in out,
               f"failed login {i + 1}/3", f"rc={rc}")
    r.note(g.wait_for(b"FAIL2BAN ban 10.0.2.2", 120, whole=True),
           "fail2ban banned 10.0.2.2 after 3 failures")
    ok, out = g.cmd("fw bans", "remaining=", 30)
    r.note(ok and b"ban 10.0.2.2" in out, "fw bans lists the ban")
    rc, out = ssh_cmd(18025, "secret1", "echo BLOCKED", timeout=45)
    r.note(rc != 0 and b"BLOCKED" not in out,
           "banned source cannot connect (correct password too)",
           f"rc={rc}")
    ok, out = g.cmd("fw unban 10.0.2.2", "unbanned", 30)
    r.note(ok, "fw unban 10.0.2.2")
    g.wait_for(b"SSHD listening on 22", 90)
    rc, out = ssh_cmd(18025, "secret1", "echo AFTER-UNBAN")
    r.note(rc == 0 and b"AFTER-UNBAN" in out,
           "ssh works again after unban",
           out[:200].decode(errors="replace"))
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33", f"rc={rc}")
    g.save_log("fail2ban")
    return r.summary("fail2ban")

def sc_acme(a):
    r = Results()
    g = Guest(a.kernel, a.disk, "slirp", fwds=[(18097, 80)])
    boot_shell(g, r)
    ok, out = curl_retry(
        "http://127.0.0.1:18097/.well-known/acme-challenge/test-token")
    r.note(ok and b"feros-acme-http01-test" in out,
           "ACME HTTP-01 challenge token served by httpd",
           out[:120].decode(errors="replace"))
    ok, out = curl_retry("http://127.0.0.1:18097/")
    r.note(ok, "httpd index still 200")
    rc = g.halt()
    r.note(rc == 33, "halt exits QEMU 33", f"rc={rc}")
    g.save_log("acme")
    return r.summary("acme")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario")
    ap.add_argument("--kernel", default="build/feros.elf")
    ap.add_argument("--disk", default="build/test-disk.img")
    ap.add_argument("--port", type=int, default=18099)
    a = ap.parse_args()
    fn = {"dhcp": sc_dhcp, "dns": sc_dns, "ipv6": sc_ipv6,
          "crypto": sc_crypto, "https": sc_https, "ssh": sc_ssh,
          "fail2ban": sc_fail2ban, "acme": sc_acme}.get(a.scenario)
    if fn is None:
        print(f"unknown scenario {a.scenario}")
        return 2
    return fn(a)

if __name__ == "__main__":
    sys.exit(main())
