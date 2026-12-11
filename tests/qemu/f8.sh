#!/bin/sh
# tests/qemu/f8.sh — F8 web server gates: two boots, run sequentially
# (concurrent runs share build/test-disk.img and fail on QEMU's
# write lock; run ./scripts/build.sh first).
#
#   Boot 1 (default config, hostfwd 8080->80): the guest boots with
#     the mkfs image (/etc/httpd.conf: port 80, root /www) and the
#     host curls the server via slirp hostfwd tcp::8080-10.0.2.15:80:
#       GET /             -> 200 text/html, body contains "Hello, FerOS"
#       GET /api/hello   -> 200 application/json, valid JSON
#                            {"message":"Hello from FerOS","version":"0.8.0"}
#       GET /hello.txt   -> 200 text/plain
#       GET /style.css   -> 200 text/css
#       GET /app.js      -> 200 application/javascript
#       GET /data.json   -> 200 application/json
#       GET /logo.png    -> 200 image/png, byte-identical to
#                            rootfs/www/logo.png (7028 bytes: exercises
#                            the multi-chunk send path)
#       GET /nope.txt    -> 404
#       POST /api/echo {"name":"Dat"} -> 200 {"hello":"Dat"}
#       GET /api/echo/Dat -> 200 {"hello":"Dat"}
#       4 simultaneous GET /api/hello -> all 200
#     The transcript must show the request log lines
#     ("GET / 200", "POST /api/echo 200", "GET /nope.txt 404").
#     Boot time to "HTTPD listening" and curl latencies are recorded.
#   Boot 2 (alt config, hostfwd 8081->8081): the image is rebuilt
#     with tests/qemu/httpd-alt.conf (port 8081, root /www2); GET /
#     must return 200 with the www2 body ("WWW2 root"), and the
#     transcript must show "HTTPD config port=8081 root=/www2".
#     This proves the config file is honoured (port AND root).
# Usage: ./tests/qemu/f8.sh   (needs qemu-system-x86_64 + python3 + curl)
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
if ! command -v "$QEMU" >/dev/null 2>&1; then
    echo "SKIP: $QEMU not installed (see F0.md for the manual step)"
    exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "SKIP: python3 not installed (needed for the expect driver)"
    exit 2
fi
if ! command -v curl >/dev/null 2>&1; then
    echo "SKIP: curl not installed"
    exit 2
fi

TMPDIR_F8=$(mktemp -d /tmp/feros-f8.XXXXXX)
cleanup() {
    rm -rf "$TMPDIR_F8"
}
trap cleanup EXIT

check() {
    # check <file> <substring> <label>
    case "$(cat "$1")" in
        *"$2"*) echo "ok   $3" ;;
        *) echo "FAIL $3 (missing '$2' in $1)"; exit 1 ;;
    esac
}

check_results() {
    # check_results <results-file> <label>: no FAIL line allowed.
    if grep -q "^FAIL" "$1"; then
        echo "FAIL $2:"
        cat "$1"
        exit 1
    fi
    echo "ok   $2"
}

# The driver (build/f8drive.py) boots QEMU, waits for the
# "HTTPD listening" line, runs the curl suite for the boot mode,
# sends "halt" at the shell prompt, and writes boot.log (the
# serial transcript) and results.txt (one PASS/FAIL line per
# check, plus BOOT_MS/EXIT measurements). It exits non-zero if
# any check fails or QEMU does not exit 33.
cat > build/f8drive.py <<'PYEOF'
import argparse
import json
import os
import select
import subprocess
import sys
import time

QEMU = os.environ.get("QEMU", "qemu-system-x86_64")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--host-port", type=int, required=True)
    ap.add_argument("--guest-port", type=int, required=True)
    ap.add_argument("--mode", choices=["full", "config"], required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    results = []

    def note(ok, name, detail=""):
        results.append(f"{'PASS' if ok else 'FAIL'} {name}"
                       + (f" — {detail}" if detail else ""))

    cmd = [QEMU, "-kernel", "build/feros.elf", "-serial", "stdio",
           "-display", "none", "-no-reboot",
           "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
           "-m", "128M",
           "-drive", f"file={a.image},if=virtio,format=raw",
           "-netdev", "user,id=n0,"
           f"hostfwd=tcp::{a.host_port}-10.0.2.15:{a.guest_port}",
           "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    buf = b""
    t0 = time.time()
    boot_ms = None
    prompt_at = None
    try:
        # Wait for httpd to listen, then for the shell prompt.
        while time.time() - t0 < 120:
            r, _, _ = select.select([p.stdout], [], [], 0.5)
            if r:
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    break
                buf += chunk
                if boot_ms is None and b"HTTPD listening" in buf:
                    boot_ms = int((time.time() - t0) * 1000)
                if b"feros$ " in buf:
                    prompt_at = time.time()
                    break
            if p.poll() is not None:
                break
        if boot_ms is None:
            note(False, "httpd listening", "no 'HTTPD listening' line")
        else:
            note(True, "httpd listening", f"boot_ms={boot_ms}")
        if prompt_at is None:
            note(False, "shell prompt", "no 'feros$ ' prompt")
        else:
            results.append(f"BOOT_MS={boot_ms}")
            results.append(f"PROMPT_MS={int((prompt_at - t0) * 1000)}")

        def curl(method, path, data=None):
            body_path = os.path.join(a.out, "curl-body.bin")
            c = ["curl", "-sS", "-m", "15", "-o", body_path,
                 "-w", "%{http_code}|%{content_type}|%{time_total}",
                 "-X", method,
                 f"http://127.0.0.1:{a.host_port}{path}"]
            if data is not None:
                c += ["-H", "Content-Type: application/json",
                      "--data", data]
            r = subprocess.run(c, capture_output=True, text=True,
                               timeout=20)
            parts = r.stdout.strip().split("|")
            code = int(parts[0]) if parts and parts[0].isdigit() else 0
            ctype = parts[1] if len(parts) > 1 else ""
            total = float(parts[2]) if len(parts) > 2 else -1
            with open(body_path, "rb") as f:
                body = f.read()
            return code, ctype, total, body

        def get(path, want_code, want_ctype=None, want_body=None,
                want_json=None):
            code, ctype, total, body = curl("GET", path)
            ok = code == want_code
            detail = f"status={code} ctype={ctype} t={total:.3f}s"
            if want_ctype is not None and ctype.split(";")[0] != want_ctype:
                ok = False
                detail += f" want-ctype={want_ctype}"
            if want_body is not None and want_body not in body:
                ok = False
                detail += " body-mismatch"
            if want_json is not None:
                try:
                    got = json.loads(body.decode())
                    if got != want_json:
                        ok = False
                        detail += f" json={got}"
                except Exception as e:
                    ok = False
                    detail += f" bad-json={e}"
            note(ok, f"GET {path} -> {want_code}", detail)

        if boot_ms is not None and prompt_at is not None:
            if a.mode == "full":
                get("/", 200, "text/html", b"Hello, FerOS")
                get("/api/hello", 200, "application/json", None,
                    {"message": "Hello from FerOS", "version": "0.8.0"})
                get("/hello.txt", 200, "text/plain",
                    b"Hello from a static file on FerOS.")
                get("/style.css", 200, "text/css", b"font-family")
                get("/app.js", 200, "application/javascript",
                    b"/api/hello")
                get("/data.json", 200, "application/json", None,
                    {"server": "FerOS", "version": "0.8.0",
                     "phase": "F8"})
                code, ctype, total, body = curl("GET", "/logo.png")
                with open("rootfs/www/logo.png", "rb") as f:
                    want_png = f.read()
                note(code == 200 and ctype.split(";")[0] == "image/png"
                     and body == want_png,
                     "GET /logo.png -> 200",
                     f"status={code} ctype={ctype} t={total:.3f}s "
                     f"bytes={len(body)} want={len(want_png)}")
                get("/nope.txt", 404, "text/html", b"404 Not Found")
                code, ctype, total, body = curl(
                    "POST", "/api/echo", '{"name":"Dat"}')
                try:
                    got = json.loads(body.decode())
                except Exception:
                    got = None
                note(code == 200 and got == {"hello": "Dat"},
                     'POST /api/echo {"name":"Dat"} -> 200',
                     f"status={code} ctype={ctype} t={total:.3f}s "
                     f"body={body!r}")
                get("/api/echo/Dat", 200, "application/json", None,
                    {"hello": "Dat"})
                # 4 simultaneous requests: all must return 200.
                procs = []
                for i in range(4):
                    procs.append(subprocess.Popen(
                        ["curl", "-sS", "-m", "15", "-o", os.devnull,
                         "-w", "%{http_code}",
                         f"http://127.0.0.1:{a.host_port}/api/hello"],
                        stdout=subprocess.PIPE, text=True))
                codes = [pr.communicate()[0].strip() for pr in procs]
                note(codes == ["200"] * 4,
                     "4 concurrent GET /api/hello -> all 200",
                     f"codes={codes}")
            else:  # config mode: only the alternate root matters.
                get("/", 200, "text/html", b"WWW2 root")

        # Halt the guest (the shell is at its prompt) and wait
        # for the page-fault test to exit QEMU with code 33.
        if prompt_at is not None:
            p.stdin.write(b"halt\n")
            p.stdin.flush()
        try:
            code = p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            code = None
        results.append(f"EXIT={code}")
        note(code == 33, "QEMU exit code 33", f"exit={code}")
        # Drain any remaining transcript.
        while True:
            r, _, _ = select.select([p.stdout], [], [], 0.2)
            if not r:
                break
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    with open(os.path.join(a.out, "boot.log"), "wb") as f:
        f.write(buf)
    if a.mode == "full":
        for line in ("GET / 200", "POST /api/echo 200",
                     "GET /nope.txt 404"):
            note(line.encode() in buf, f"log line '{line}'")
    with open(os.path.join(a.out, "results.txt"), "w") as f:
        f.write("\n".join(results) + "\n")
    print("\n".join(results))
    return 0 if all(r.startswith("PASS") or r.startswith("BOOT_MS")
                    or r.startswith("PROMPT_MS") or r.startswith("EXIT")
                    for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
PYEOF

echo "== Boot 1: default config (port 80, root /www), curl via hostfwd 8080 =="
python3 tools/mkferfs.py build/test-disk.img build/hello.elf
set +e
python3 build/f8drive.py --image build/test-disk.img --host-port 8080 \
    --guest-port 80 --mode full --out "$TMPDIR_F8/boot1" \
    > "$TMPDIR_F8/boot1.stdout" 2>&1
DRV1=$?
set -e
cat "$TMPDIR_F8/boot1.stdout"
check "$TMPDIR_F8/boot1/boot.log" "F8 self-test: 3/3 passed" \
    "Boot 1: F8 self-test 3/3 passed"
check "$TMPDIR_F8/boot1/boot.log" "HTTPD listening on 10.0.2.15:80 root=/www" \
    "Boot 1: httpd listening on 10.0.2.15:80 root=/www"
check_results "$TMPDIR_F8/boot1/results.txt" \
    "Boot 1: all curl gates passed"
if [ "$DRV1" -ne 0 ]; then echo "FAIL Boot 1 driver exit code $DRV1"; exit 1; fi
echo "ok   Boot 1 driver exit code 0"

echo "== Boot 2: alt config (port 8081, root /www2), curl via hostfwd 8081 =="
python3 tools/mkferfs.py build/test-disk.img build/hello.elf build/args.elf \
    build/nettest.elf build/dnstest.elf build/netlisten.elf build/httpd.elf \
    tests/qemu/httpd-alt.conf
set +e
python3 build/f8drive.py --image build/test-disk.img --host-port 8081 \
    --guest-port 8081 --mode config --out "$TMPDIR_F8/boot2" \
    > "$TMPDIR_F8/boot2.stdout" 2>&1
DRV2=$?
set -e
cat "$TMPDIR_F8/boot2.stdout"
check "$TMPDIR_F8/boot2/boot.log" "HTTPD config port=8081 root=/www2" \
    "Boot 2: config honoured (port=8081 root=/www2)"
check "$TMPDIR_F8/boot2/boot.log" "HTTPD listening on 10.0.2.15:8081 root=/www2" \
    "Boot 2: httpd listening on 10.0.2.15:8081 root=/www2"
check_results "$TMPDIR_F8/boot2/results.txt" \
    "Boot 2: alt-root curl gate passed"
if [ "$DRV2" -ne 0 ]; then echo "FAIL Boot 2 driver exit code $DRV2"; exit 1; fi
echo "ok   Boot 2 driver exit code 0"

echo "All F8 gates passed."
