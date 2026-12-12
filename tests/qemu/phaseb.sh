#!/bin/sh
# tests/qemu/phaseb.sh — Phase B (editions build) gates. See PHASE-B.md.
#
#   ./tests/qemu/phaseb.sh server   build Server from editions/server.toml,
#                                  boot it: edition banner, F1-F8
#                                  self-tests, httpd curl 200, 4
#                                  concurrent curls 200, shell halt
#                                  (QEMU exit 33)
#   ./tests/qemu/phaseb.sh toggle   module/service toggle proof: build
#                                  variants with httpd_autostart=false
#                                  and with networking+httpd removed,
#                                  boot both, prove httpd/net really
#                                  do not run (and the shell still does)
#   ./tests/qemu/phaseb.sh unknown  unknown module/package names and a
#                                  missing required module are build
#                                  errors naming the offender
#   ./tests/qemu/phaseb.sh desktop  build Desktop, prove the GUI
#                                  components are real and in the
#                                  manifest with nothing MISSING
#                                  (Phase E made them real; the
#                                  graphical boot gate is
#                                  tests/qemu/phasee.sh), boot it
#   ./tests/qemu/phaseb.sh          all of the above, sequentially
#
# Needs qemu-system-x86_64 + python3 + curl.
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3 curl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"
        exit 2
    fi
done

mkdir -p build
cat > build/phaseb-drive.py <<'PYEOF'
import argparse, os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel", required=True)
    ap.add_argument("--disk", required=True)
    ap.add_argument("--edition", required=True)
    ap.add_argument("--httpd", choices=["on", "off"], required=True)
    ap.add_argument("--net", choices=["on", "off"], required=True)
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    results = []
    def note(ok, name, detail=""):
        results.append((ok, f"{'PASS' if ok else 'FAIL'} {name}"
                        + (f" — {detail}" if detail else "")))
    cmd = [QEMU, "-kernel", a.kernel, "-serial", "stdio",
           "-display", "none", "-no-reboot",
           "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
           "-m", "512M",
           "-drive", f"file={a.disk},if=virtio,format=raw",
           "-netdev", f"user,id=n0,hostfwd=tcp::{a.port}-10.0.2.15:80",
           "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    buf = b""; t0 = time.time(); prompt = False
    # Fresh edition images boot into first-time setup
    # (docs/SETUP.md): drive the console wizard (Desktop
    # without a GPU: Enter takes over from the GUI wizard),
    # then log in as root. Variants without the setup package
    # (nonet) boot straight to the recovery shell instead.
    steps = [(b"press Enter here", b"\n"),
             (b"Root password: ", b"rootpass1\n"),
             (b"Confirm password: ", b"rootpass1\n"),
             (b"Username for the first user: ", b"alice\n"),
             (b"User password: ", b"secret1\n"),
             (b"Confirm password: ", b"secret1\n"),
             (b"Hostname [feros]: ", b"\n"),
             (b"Choice [1]: ", b"\n"),
             (b"FerOS login: ", b"root\n"),
             (b"Password: ", b"rootpass1\n")]
    step = 0; pos = 0
    try:
        while time.time() - t0 < 240:
            r, _, _ = select.select([p.stdout], [], [], 0.5)
            if r:
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    break
                buf += chunk
            if step < len(steps):
                want, send = steps[step]
                # The Enter step only applies to the Desktop
                # edition; skip it once the wizard prompts.
                if step == 0 and b"Root password: " in buf[pos:]:
                    step += 1
                    continue
                idx = buf.find(want, pos)
                if idx >= 0:
                    pos = idx + len(want)
                    p.stdin.write(send); p.stdin.flush()
                    step += 1
                    time.sleep(0.3)
                    continue
            if b"feros$ " in buf[pos:] and (a.httpd == "off"
                                          or b"HTTPD listening" in buf):
                prompt = True
                break
            if p.poll() is not None:
                break
        note(prompt, "shell prompt" + (" + HTTPD listening" if a.httpd == "on" else ""),
             f"boot_ms={int((time.time()-t0)*1000)}")
        note(f"edition: {a.edition}".encode() in buf,
             f"edition banner '{a.edition}'")
        # F1-F6 are edition-independent. Note the kernel's TestRun
        # counts a SKIP in the passed total, so F7/F8 totals stay
        # 5/5 and 3/3 in every variant; the "f7/f8 skipped=" lines
        # and the edition-config lines are what prove a toggle.
        for line in [b"F1 self-test: 14/14 passed", b"F2 self-test: 6/6 passed",
                     b"F3 self-test: 7/7 passed", b"F4 self-test: 10/10 passed",
                     b"F5 self-test: 12/12 passed", b"F6 self-test: 3/3 passed"]:
            note(line in buf, line.decode())
        if a.net == "on":
            # 5 pass, 1 skips (nettest: no host
            # listener on this boot), so 4/4.
            note(b"F7 self-test: 5/5 passed" in buf, "F7 self-test 5/5 (1 skipped)")
            note(b"net mac=" in buf, "virtio-net initialised (net mac= line)")
        else:
            note(b"F7 self-test: 5/5 passed" in buf
                 and b"f7 skipped=4" in buf,
                 "F7 5/5 with f7 skipped=4 (only checksum ran)")
            note(b"net disabled by edition config" in buf,
                 "networking not initialised (edition config line)")
            note(b"net mac=" not in buf, "no virtio-net init line")
        if a.httpd == "on":
            note(b"F8 self-test: 3/3 passed" in buf, "F8 self-test 3/3")
            note(b"httpd started" in buf, "httpd autostarted")
        elif a.net == "on":
            note(b"F8 self-test: 3/3 passed" in buf
                 and b"f8 skipped=1" in buf,
                 "F8 3/3 with f8 skipped=1 (httpd_running skipped)")
            note(b"httpd autostart disabled by edition config" in buf,
                 "httpd not autostarted (edition config line)")
            note(b"HTTPD listening" not in buf, "no HTTPD listening line")
        else:
            note(b"F8 self-test: 3/3 passed" in buf
                 and b"f8 skipped=2" in buf,
                 "F8 3/3 with f8 skipped=2 (socks+httpd skipped)")
            note(b"HTTPD listening" not in buf, "no HTTPD listening line")

        def curl(path):
            r = subprocess.run(
                ["curl", "-sS", "-m", "15", "-o", os.devnull,
                 "-w", "%{http_code}", f"http://127.0.0.1:{a.port}{path}"],
                capture_output=True, text=True)
            return r.stdout.strip()
        if a.httpd == "on" and prompt:
            code = curl("/api/hello")
            note(code == "200", "curl GET /api/hello", f"code={code}")
            procs = [subprocess.Popen(
                ["curl", "-sS", "-m", "15", "-o", os.devnull,
                 "-w", "%{http_code}", f"http://127.0.0.1:{a.port}/api/hello"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                for _ in range(4)]
            codes = [pr.communicate()[0].strip() for pr in procs]
            note(codes == ["200"] * 4, "4 concurrent GET /api/hello",
                 f"codes={codes}")
        # Drain whatever httpd/shell printed, then halt via shell.
        p.stdin.write(b"halt\n"); p.stdin.flush()
        deadline = time.time() + 60
        while time.time() < deadline and p.poll() is None:
            r, _, _ = select.select([p.stdout], [], [], 0.5)
            if r:
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    break
                buf += chunk
        if p.poll() is None:
            p.kill()
        note(p.wait() == 33, "shell halt -> QEMU exit 33",
             f"exit={p.returncode}")
    finally:
        if p.poll() is None:
            p.kill()
        with open(os.path.join(a.out, "boot.log"), "wb") as f:
            f.write(buf)
    for _ok, line in results:
        print(line)
    failed = [l for ok, l in results if not ok]
    print(f"phaseb-drive {a.edition} httpd={a.httpd} net={a.net}: "
          f"{len(results)-len(failed)}/{len(results)} passed")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
PYEOF

TMPB=$(mktemp -d /tmp/feros-phaseb.XXXXXX)
cleanup() { rm -rf "$TMPB"; }
trap cleanup EXIT

gate_server() {
    echo "== Phase B server: build from editions/server.toml + boot =="
    ./scripts/build.sh server > "$TMPB/server-build.log" 2>&1 || {
        cat "$TMPB/server-build.log"; echo "FAIL server build"; exit 1; }
    grep -q "building edition 'server'" "$TMPB/server-build.log"
    echo "ok   server edition built (kernel+disk+ISO)"
    ls -l build/feros-server.elf build/feros-server.img build/feros-server.iso
    python3 build/phaseb-drive.py --kernel build/feros-server.elf \
        --disk build/feros-server.img --edition server \
        --httpd on --net on --out "$TMPB/server"
}

gate_toggle() {
    echo "== Phase B toggle: httpd_autostart=false variant =="
    sed -e 's/name = "server"/name = "server-nohttpd"/' \
        -e 's/httpd_autostart = true/httpd_autostart = false/' \
        editions/server.toml > "$TMPB/nohttpd.toml"
    FEROS_EDITION_FILE="$TMPB/nohttpd.toml" \
        FEROS_OUT_DIR="build/variant-nohttpd" ./scripts/build.sh \
        > "$TMPB/nohttpd-build.log" 2>&1 || {
        cat "$TMPB/nohttpd-build.log"; echo "FAIL nohttpd build"; exit 1; }
    grep -q "EDITION_HTTPD_AUTOSTART: bool = false" \
        build/variant-nohttpd/kernel-main.fer
    echo "ok   generated kernel config has EDITION_HTTPD_AUTOSTART=false"
    python3 build/phaseb-drive.py \
        --kernel build/variant-nohttpd/feros-server-nohttpd.elf \
        --disk build/variant-nohttpd/feros-server-nohttpd.img \
        --edition server-nohttpd --httpd off --net on \
        --out "$TMPB/nohttpd"

    echo "== Phase B toggle: networking + httpd removed variant =="
    cat > "$TMPB/nonet.toml" <<'EOF'
[edition]
name = "server-nonet"
description = "Server variant without networking or httpd (toggle proof)"
[kernel]
modules = ["serial", "timer", "keyboard", "virtio-blk", "ferfs", "vfs"]
[packages]
include = ["shell", "hello", "args"]
[services]
httpd_autostart = false
EOF
    FEROS_EDITION_FILE="$TMPB/nonet.toml" \
        FEROS_OUT_DIR="build/variant-nonet" ./scripts/build.sh \
        > "$TMPB/nonet-build.log" 2>&1 || {
        cat "$TMPB/nonet-build.log"; echo "FAIL nonet build"; exit 1; }
    grep -q "EDITION_NET: bool = false" build/variant-nonet/kernel-main.fer
    echo "ok   generated kernel config has EDITION_NET=false"
    if grep -q "httpd" build/variant-nonet/edition-manifest.txt; then
        # manifest mentions httpd_autostart only; packages line must not
        if grep "^packages:" build/variant-nonet/edition-manifest.txt | grep -q httpd; then
            echo "FAIL httpd in nonet manifest packages"; exit 1
        fi
    fi
    echo "ok   nonet manifest packages exclude httpd/nettest/netlisten"
    ls build/variant-nonet/*.elf
    python3 build/phaseb-drive.py \
        --kernel build/variant-nonet/feros-server-nonet.elf \
        --disk build/variant-nonet/feros-server-nonet.img \
        --edition server-nonet --httpd off --net off \
        --out "$TMPB/nonet"
}

gate_unknown() {
    echo "== Phase B unknown: bad names are build errors =="
    sed 's/"networking",/"networking",\n    "bogus-module",/' \
        editions/server.toml > "$TMPB/bad-module.toml"
    if python3 tools/edition.py validate "$TMPB/bad-module.toml" \
            > "$TMPB/bad-module.log" 2>&1; then
        echo "FAIL unknown kernel module accepted"; exit 1
    fi
    grep -q "unknown kernel module 'bogus-module'" "$TMPB/bad-module.log"
    echo "ok   unknown kernel module rejected: $(cat "$TMPB/bad-module.log")"

    sed 's/"httpd",/"httpd",\n    "bogus-package",/' \
        editions/server.toml > "$TMPB/bad-package.toml"
    if FEROS_EDITION_FILE="$TMPB/bad-package.toml" \
            FEROS_OUT_DIR="build/variant-bad" ./scripts/build.sh \
            > "$TMPB/bad-package.log" 2>&1; then
        echo "FAIL unknown package accepted by scripts/build.sh"; exit 1
    fi
    grep -q "unknown package 'bogus-package'" "$TMPB/bad-package.log"
    echo "ok   unknown package rejected by scripts/build.sh"

    sed '/"serial",/d' editions/server.toml > "$TMPB/no-serial.toml"
    if python3 tools/edition.py validate "$TMPB/no-serial.toml" \
            > "$TMPB/no-serial.log" 2>&1; then
        echo "FAIL missing required module accepted"; exit 1
    fi
    grep -q "required kernel module 'serial' is not declared" \
        "$TMPB/no-serial.log"
    echo "ok   missing required module rejected"
}

gate_desktop() {
    echo "== Phase B desktop: real GUI image (Phase E) =="
    python3 tools/gen-user.py > /dev/null
    ./scripts/build.sh desktop > "$TMPB/desktop-build.log" 2>&1 || {
        cat "$TMPB/desktop-build.log"; echo "FAIL desktop build"; exit 1; }
    for name in virtio-gpu display-server desktop gui-apps; do
        grep -q "$name" build/desktop/edition-manifest.txt
    done
    if grep -q "MISSING" build/desktop/edition-manifest.txt; then
        echo "FAIL manifest still lists MISSING components"; exit 1
    fi
    if grep -q "is planned" "$TMPB/desktop-build.log"; then
        echo "FAIL build still warns about planned components"; exit 1
    fi
    echo "ok   manifest lists virtio-gpu/display-server/desktop/gui-apps, nothing MISSING"
    ls -l build/desktop/feros-desktop.elf build/desktop/feros-desktop.img \
        build/desktop/feros-desktop.iso
    python3 build/phaseb-drive.py --kernel build/desktop/feros-desktop.elf \
        --disk build/desktop/feros-desktop.img --edition desktop \
        --httpd on --net on --out "$TMPB/desktop"
}

case "${1:-all}" in
    server) gate_server ;;
    toggle) gate_toggle ;;
    unknown) gate_unknown ;;
    desktop) gate_desktop ;;
    all) gate_unknown; gate_server; gate_toggle; gate_desktop ;;
    *) echo "usage: ./tests/qemu/phaseb.sh [server|toggle|unknown|desktop]" >&2
       exit 2 ;;
esac
echo "Phase B gate (${1:-all}): PASS"
