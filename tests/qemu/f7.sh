#!/bin/sh
# tests/qemu/f7.sh — F7 networking gates: three boots, run sequentially
# (concurrent runs share build/test-disk.img and fail on QEMU's
# write lock; run ./scripts/build.sh first).
#
#   Boot A1 (slirp + host listeners): the guest's F7 self-test T5
#     runs /bin/nettest against a host listener (tests/host/hostlisten.py:
#     TCP 127.0.0.1:9000, UDP 127.0.0.1:9001) and exchanges
#     HELLO-FEROS/HOST-REPLY. Expected: "NET TCP OK" and the F7
#     self-test reporting 4/5 with QEMU exiting 1 — the T5 UDP
#     exchange times out because QEMU user networking drops guest
#     UDP datagrams in this environment (valid datagrams, verified
#     against the socket peer; slirp's own DNS proxy at 10.0.2.3:53
#     also stays silent — see F7.md). A failed self-test exits the
#     kernel at once, so this boot never reaches the shell.
#   Boot A2 (slirp + hostfwd, no listeners): the F7 self-test
#     skips the socket test (NET SKIP, 5/5), the shell runs
#     /bin/netlisten, and a host client (tests/host/hostecho.py) connects
#     via the slirp hostfwd tcp::9100-10.0.2.15:9100, sends
#     HOST-HELLO and verifies the byte-identical echo. Expected:
#     "NET LISTEN READY", "NET ECHO OK", "HOST ECHO OK", exit 33.
#   Boot B (socket peer + host-initiated probes): QEMU connects
#     its socket netdev to tests/host/hostpeer.py (the host 10.0.2.2),
#     which answers ARP, answers ICMP echo, serves TCP 9000 and
#     UDP 9001, then probes the guest (ARP request, ICMP echo
#     request, TCP connect to the guest's 9100 listen socket via
#     the shell-run /bin/netlisten). Expected: "F7 self-test:
#     5/5 passed", "NET TCP OK", "NET UDP OK", "NET LISTEN READY",
#     "NET ECHO OK", and in the peer log "ARP REPLY RECEIVED",
#     "ICMP ECHO REPLY RECEIVED", "HOST-INIT ECHO OK".
# Usage: ./tests/qemu/f7.sh
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
if ! command -v "$QEMU" >/dev/null 2>&1; then
    echo "SKIP: $QEMU not installed (see F0.md for the manual step)"
    exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "SKIP: python3 not installed (needed for the host peers)"
    exit 2
fi

TMPDIR_F7=$(mktemp -d /tmp/feros-f7.XXXXXX)
cleanup() {
    # Stop any host peer/listener still running.
    for P in "$TMPDIR_F7"/*.pid; do
        [ -f "$P" ] && kill "$(cat "$P")" 2>/dev/null || true
    done
    rm -rf "$TMPDIR_F7"
}
trap cleanup EXIT

check() {
    # check <file> <substring> <label>
    case "$(cat "$1")" in
        *"$2"*) echo "ok   $3" ;;
        *) echo "FAIL $3 (missing '$2' in $1)"; exit 1 ;;
    esac
}

# Boots A2 and B drive the shell through this expect-driver
# (build/f7drive.py): wait for the first "feros$ " prompt, send
# "netlisten", wait for "NET LISTEN READY" and the prompt to
# return (netlisten exits after the echo exchange), then send
# "halt" and report QEMU's exit code as __F7_EXIT__=<code>.
# A fixed sleep is not robust here: boot to the prompt takes
# ~14 s wall-clock on a loaded host (the F8 self-test waits ~1 s
# for httpd plus the 128 KiB httpd load), so the old
# "sleep 12; netlisten" sent the command before the prompt,
# where the shell's startup input flush (F6) discarded it.
cat > build/f7drive.py <<'PYEOF'
import argparse
import os
import select
import subprocess
import sys
import time

QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
ap = argparse.ArgumentParser()
ap.add_argument("--netdev", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
cmd = [QEMU, "-kernel", "build/feros.elf", "-serial", "stdio",
       "-display", "none", "-no-reboot",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04", "-m", "128M",
       "-drive", "file=build/test-disk.img,if=virtio,format=raw",
       "-netdev", a.netdev,
       "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""
code = 1
sent_netlisten = False
sent_halt = False
try:
    t0 = time.time()
    while time.time() - t0 < 120:
        r, _, _ = select.select([p.stdout], [], [], 0.5)
        if r:
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
        n = buf.count(b"feros$ ")
        if not sent_netlisten and n >= 1:
            p.stdin.write(b"netlisten\n")
            p.stdin.flush()
            sent_netlisten = True
        elif (sent_netlisten and not sent_halt
              and b"NET LISTEN READY" in buf and n >= 2):
            p.stdin.write(b"halt\n")
            p.stdin.flush()
            sent_halt = True
        if p.poll() is not None:
            break
    try:
        code = p.wait(timeout=30)
    except subprocess.TimeoutExpired:
        code = None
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
with open(a.out, "wb") as f:
    f.write(buf)
print(f"__F7_EXIT__={code}")
sys.exit(0 if code == 33 and sent_netlisten and sent_halt else 1)
PYEOF

echo "== Boot A1: slirp + host listeners (T5 TCP client) =="
python3 tools/mkferfs.py build/test-disk.img build/hello.elf
python3 tests/host/hostlisten.py > "$TMPDIR_F7/hostlisten.log" 2>&1 &
echo $! > "$TMPDIR_F7/hostlisten.pid"
sleep 1
set +e
OUT_A1=$(timeout 30 "$QEMU" -kernel build/feros.elf -serial stdio -display none -no-reboot \
    -device isa-debug-exit,iobase=0xf4,iosize=0x04 -m 128M \
    -drive file=build/test-disk.img,if=virtio,format=raw \
    -netdev user,id=n0 \
    -device virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56 2>&1)
CODE_A1=$?
set -e
echo "$OUT_A1" > "$TMPDIR_F7/boot-a1.log"
echo "QEMU exit code: $CODE_A1 (expected 1: the T5 UDP exchange times out on slirp)"
check "$TMPDIR_F7/boot-a1.log" "NET TCP OK" "Boot A1: guest TCP client exchanged HELLO-FEROS/HOST-REPLY"
check "$TMPDIR_F7/boot-a1.log" "F7 self-test: 4/5 passed" "Boot A1: F7 self-test 4/5 (UDP times out on slirp, see F7.md)"
check "$TMPDIR_F7/hostlisten.log" "tcp got b'HELLO-FEROS'" "Boot A1: host listener received HELLO-FEROS"
if [ "$CODE_A1" -ne 1 ]; then echo "FAIL Boot A1 exit code is $CODE_A1, expected 1"; exit 1; fi
echo "ok   Boot A1 exit code 1"
# Stop the listener now: Boot A2 expects no host listener, so its
# T5 must SKIP (a leftover listener would make T5 attempt the
# full exchange and fail the boot on the slirp UDP timeout).
kill "$(cat "$TMPDIR_F7/hostlisten.pid")" 2>/dev/null || true

echo "== Boot A2: slirp + hostfwd (guest listen server) =="
python3 tools/mkferfs.py build/test-disk.img build/hello.elf
python3 tests/host/hostecho.py > "$TMPDIR_F7/hostecho.log" 2>&1 &
echo $! > "$TMPDIR_F7/hostecho.pid"
set +e
python3 build/f7drive.py --netdev "user,id=n0,hostfwd=tcp::9100-10.0.2.15:9100" \
    --out "$TMPDIR_F7/boot-a2.log" > "$TMPDIR_F7/boot-a2.marker" 2> "$TMPDIR_F7/boot-a2.err"
DRV_A2=$?
set -e
CODE_A2=$(sed -n 's/.*__F7_EXIT__=//p' "$TMPDIR_F7/boot-a2.marker")
echo "QEMU exit code: $CODE_A2 (expected 33)"
if [ "$DRV_A2" -ne 0 ]; then
    echo "FAIL Boot A2 driver failed:"; cat "$TMPDIR_F7/boot-a2.err"; exit 1
fi
check "$TMPDIR_F7/boot-a2.log" "F7 self-test: 5/5 passed" "Boot A2: F7 self-test 5/5 passed (socket test skipped, no listener)"
check "$TMPDIR_F7/boot-a2.log" "NET LISTEN READY" "Boot A2: guest netlisten is listening on 9100"
check "$TMPDIR_F7/boot-a2.log" "NET ECHO OK" "Boot A2: guest netlisten echoed HOST-HELLO"
# The echo client retries until netlisten is up; wait for it to
# finish before checking its log.
for _ in $(seq 1 40); do
    kill -0 "$(cat "$TMPDIR_F7/hostecho.pid")" 2>/dev/null || break
    sleep 1
done
check "$TMPDIR_F7/hostecho.log" "HOST ECHO OK" "Boot A2: host client verified the byte-identical echo via hostfwd"
if [ "$CODE_A2" -ne 33 ]; then echo "FAIL Boot A2 exit code is $CODE_A2, expected 33"; exit 1; fi
echo "ok   Boot A2 exit code 33"

echo "== Boot B: socket peer + host-initiated probes =="
python3 tools/mkferfs.py build/test-disk.img build/hello.elf
python3 tests/host/hostpeer.py --hostinit --delay 12 --log "$TMPDIR_F7/peer.log" \
    > "$TMPDIR_F7/peer.out" 2>&1 &
echo $! > "$TMPDIR_F7/peer.pid"
sleep 1
set +e
python3 build/f7drive.py --netdev "socket,id=n0,connect=127.0.0.1:12345" \
    --out "$TMPDIR_F7/boot-b.log" > "$TMPDIR_F7/boot-b.marker" 2> "$TMPDIR_F7/boot-b.err"
DRV_B=$?
set -e
CODE_B=$(sed -n 's/.*__F7_EXIT__=//p' "$TMPDIR_F7/boot-b.marker")
echo "QEMU exit code: $CODE_B (expected 33)"
if [ "$DRV_B" -ne 0 ]; then
    echo "FAIL Boot B driver failed:"; cat "$TMPDIR_F7/boot-b.err"; exit 1
fi
check "$TMPDIR_F7/boot-b.log" "F7 self-test: 5/5 passed" "Boot B: F7 self-test 5/5 passed"
check "$TMPDIR_F7/boot-b.log" "NET TCP OK" "Boot B: guest TCP client exchanged HELLO-FEROS/HOST-REPLY"
check "$TMPDIR_F7/boot-b.log" "NET UDP OK" "Boot B: guest UDP client exchanged PING-UDP!/PONG-UDP!"
check "$TMPDIR_F7/boot-b.log" "NET LISTEN READY" "Boot B: guest netlisten is listening on 9100"
check "$TMPDIR_F7/boot-b.log" "NET ECHO OK" "Boot B: guest netlisten echoed HOST-HELLO"
check "$TMPDIR_F7/peer.log" "ARP REPLY RECEIVED" "Boot B: guest answered the host's ARP request"
check "$TMPDIR_F7/peer.log" "ICMP ECHO REPLY RECEIVED" "Boot B: guest answered the host's ping"
check "$TMPDIR_F7/peer.log" "HOST-INIT ECHO OK" "Boot B: host verified the byte-identical echo from the guest listen socket"
if [ "$CODE_B" -ne 33 ]; then echo "FAIL Boot B exit code is $CODE_B, expected 33"; exit 1; fi
echo "ok   Boot B exit code 33"

echo "All F7 gates passed."
