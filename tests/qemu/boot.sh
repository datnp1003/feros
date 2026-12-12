#!/bin/sh
# tests/qemu/boot.sh — boot build/feros.elf on QEMU and check the F5 gates.
#   Gate 1 (serial + self-tests): QEMU prints "Hello, FerOS" (F0
#     regression), "F1 self-test: 14/14 passed" (F1 regression),
#     "F2 self-test: 6/6 passed", the interleaved task output
#     "ABCABCABC" (three tasks printing in turn — round-robin, not
#     sequential runs), the measured "f2 ticks=... switches=...
#     sleep_ticks=..." line, "F3 self-test: 7/7 passed", the
#     ring-3 user programs' output ("USER A RING3 OK",
#     "USER A BADPTR OK", "USER B SPAWN OK", "USER C HELLO",
#     "USER B SLEEP OK"), the privileged-instruction fault line
#     "USER FAULT vec=13 task=6", the measured
#     "f3 user_faults=1 exits a/b/priv/c=0/0/141/0" line, "F4
#     self-test: 10/10 passed" with "f4 skipped=1" (the live-key
#     test is a SKIP here — no monitor input is sent; the
#     tests/qemu/f4.sh script sends a key and expects skipped=0),
#     "blk capacity=16384 sectors" (the 8 MiB virtio-blk drive),
#     "blk roundtrip OK", "USER DISK OK", "KBD NOKEY" (the
#     keyboard program's 2 s timeout), "F5 self-test: 12/12 passed"
#     with "f5 skipped=0" (the ELF-loader test runs here because
#     the disk image carries /bin/hello), "USER FILE OK" (the
#     ring-3 file round-trip), "HELLO FROM DISK" (the ELF-loaded
#     program), "PERSIST CREATED" (first boot on this image),
#     the measured "boot ticks=..." line, "F6 self-test: 3/3 passed"
#     (FS lock, argv page, slot reuse), "F7 self-test: 5/5 passed"
#     with "f7 skipped=1" (the socket test is a SKIP here — no host
#     listener is running; the strict socket gates live in
#     tests/qemu/f7.sh), "NET SKIP", "net ping gw OK" (the guest
#     ARPs and pings the slirp gateway 10.0.2.2), "shell started" and the
#     shell banner "FerOS shell (F6)", "F8 self-test: 3/3 passed"
#     with "f8 skipped=0" (httpd installed on the image, NIC up),
#     "httpd started", "HTTPD config port=80 root=/www" and
#     "HTTPD listening on 10.0.2.15:80 root=/www" (the F8 web
#     server is up before the shell prompt), and the page-fault
#     handler line "PAGE FAULT addr=0x0000000500000000 err=0",
#     then exits 0x21 (33) via the isa-debug-exit device (the test
#     harness exit; see kernel/main.fer test_exit). The kernel
#     boots into the shell after the self-tests, so this gate
#     pipes "halt" on stdin: the shell reads it from the serial
#     console, exits, and the kernel runs the page-fault test and
#     exits 33. Without that input the shell would wait at its
#     prompt until the timeout. The halt is sent by a Python
#     expect-driver that waits for the "feros$ " prompt first:
#     boot to the prompt takes ~13 s wall-clock on a loaded host
#     (the guest itself boots in ~3.5 s of timer ticks), so a
#     fixed sleep would send the line before the prompt, where
#     the shell's startup input flush (F6) discards it — and a
#     byte sent during the F4 keyboard window would count as a
#     live key and break the "f4 skipped=1" gate.
#     Any other exit code — 1 (a test failed) or 124 (timeout:
#     the kernel hung) — fails the gate.
#   Gate 2 (VGA): the QEMU monitor reads the VGA text buffer at
#     0xB8000; row 0 must spell "Hello, FerOS" (0x07 attribute, F0
#     regression), row 1 (0xB80A0) must spell "F1 PASS" (F1
#     regression), row 2 (0xB8140) must spell "F2 PASS" (F2
#     regression), row 3 (0xB81E0) must spell "F3 PASS", row 4
#     (0xB8280) must spell "F4 PASS", row 5 (0xB8320) must
#     spell "F5 PASS", row 6 (0xB83C0) must spell "F6 PASS",
#     row 7 (0xB8460) must spell "F7 PASS", and row 8 (0xB8500)
#     must spell "F8 PASS".
#   The boots use QEMU user networking (slirp) with a virtio-net
#   device (mac 52:54:00:12:34:56), so the F7 self-test can ARP
#   and ping the slirp gateway; without a NIC the F7 self-test
#   fails the boot.
# Usage: ./tests/qemu/boot.sh   (needs qemu-system-x86_64 + python3;
#   run ./scripts/build.sh first)
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
if ! command -v "$QEMU" >/dev/null 2>&1; then
    echo "SKIP: $QEMU not installed (see F0.md for the manual step)"
    exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "SKIP: python3 not installed (needed for tools/mkferfs.py)"
    exit 2
fi

# The 8 MiB test disk image, built by tools/mkferfs.py: a FerFS
# filesystem with the FHS tree and /bin/hello installed, so the
# ELF-loader test runs. Recreated on every run, so a previous
# run's writes cannot leak into the next one (the persistence
# across reboots is covered by tests/qemu/f5.sh instead).
# The image builder takes the remaining programs from their
# default paths (build/args.elf, build/nettest.elf,
# build/dnstest.elf, build/netlisten.elf, build/httpd.elf), so the F7 socket
# test runs from /bin/nettest and the F8 web server from /bin/httpd.
# Minimal self-test image: the default package subset has no
# setup/login, so the kernel uses the embedded recovery shell
# (first-time setup only intercepts edition images that ship
# /bin/setup — see docs/SETUP.md and tests/qemu/setup.sh).
python3 tools/mkferfs.py build/test-disk.img build/hello.elf

echo "== Gate 1: serial + F1/F2 self-tests =="
# Drive QEMU through a Python expect-driver (the tests/qemu/f6.sh
# pattern): wait for the "feros$ " prompt, then send one "halt".
# A fixed sleep is not robust here — boot to the prompt takes
# ~13 s wall-clock on a loaded host (the guest itself boots in
# ~3.5 s of timer ticks), and input sent before the prompt is
# discarded by the shell's startup flush (F6); worse, a byte
# sent during the F4 keyboard window would count as a live key
# and break the "f4 skipped=1" gate. The driver prints the
# transcript, then a __GATE1_EXIT__=<code> marker line.
cat > build/gate1drive.py <<'PYEOF'
import os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
CMD = [QEMU, "-kernel", "build/feros.elf", "-serial", "stdio",
       "-display", "none",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04", "-m", "128M",
       "-drive", "file=build/test-disk.img,if=virtio,format=raw",
       "-netdev", "user,id=n0", "-device",
       "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
p = subprocess.Popen(CMD, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""
t0 = time.time()
sent = False
while time.time() - t0 < 90:
    r, _, _ = select.select([p.stdout], [], [], 0.5)
    if r:
        chunk = os.read(p.stdout.fileno(), 65536)
        if not chunk:
            break
        buf += chunk
        if not sent and b"feros$ " in buf:
            p.stdin.write(b"halt\n")
            p.stdin.flush()
            sent = True
    if p.poll() is not None:
        while True:
            r, _, _ = select.select([p.stdout], [], [], 0.2)
            if not r:
                break
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
        break
try:
    p.wait(timeout=5)
except subprocess.TimeoutExpired:
    p.kill()
    p.wait()
sys.stdout.buffer.write(buf)
sys.stdout.flush()
print(f"\n__GATE1_EXIT__={p.returncode}")
PYEOF
set +e
GATE1=$(python3 build/gate1drive.py 2>&1)
CODE=$(printf '%s\n' "$GATE1" | sed -n 's/.*__GATE1_EXIT__=//p')
OUT=$(printf '%s\n' "$GATE1" | sed '/__GATE1_EXIT__=/d')
set -e
echo "QEMU exit code: $CODE (expected 33 = all tests passed)"
echo "QEMU stdout:"
echo "$OUT"
case "$OUT" in
    *"Hello, FerOS"*) echo "ok   serial printed Hello, FerOS" ;;
    *) echo "FAIL serial output missing Hello, FerOS"; exit 1 ;;
esac
case "$OUT" in
    *"F1 self-test: 14/14 passed"*) echo "ok   F1 self-test 14/14 passed" ;;
    *) echo "FAIL F1 self-test did not report 14/14 passed"; exit 1 ;;
esac
case "$OUT" in
    *"F2 self-test: 6/6 passed"*) echo "ok   F2 self-test 6/6 passed" ;;
    *) echo "FAIL F2 self-test did not report 6/6 passed"; exit 1 ;;
esac
case "$OUT" in
    *"ABCABCABC"*) echo "ok   tasks printed interleaved (ABCABCABC)" ;;
    *) echo "FAIL task output is not interleaved (no ABCABCABC)"; exit 1 ;;
esac
case "$OUT" in
    *"f2 ticks="*" switches="*" sleep_ticks="*)
        echo "ok   measured f2 ticks/switches/sleep_ticks line present" ;;
    *) echo "FAIL measured f2 ticks line missing"; exit 1 ;;
esac
case "$OUT" in
    *"PAGE FAULT addr=0x0000000500000000 err=0"*)
        echo "ok   page-fault handler fired with the expected address" ;;
    *) echo "FAIL page-fault handler line missing or wrong address"; exit 1 ;;
esac
case "$OUT" in
    *"F3 self-test: 7/7 passed"*) echo "ok   F3 self-test 7/7 passed" ;;
    *) echo "FAIL F3 self-test did not report 7/7 passed"; exit 1 ;;
esac
for LINE in "USER A RING3 OK" "USER A BADPTR OK" "USER A READ0 OK" \
            "USER B RING3 OK" "USER B YIELD OK" "USER B SPAWN OK" \
            "USER B SLEEP OK" "USER C RING3 OK" "USER C HELLO"; do
    case "$OUT" in
        *"$LINE"*) echo "ok   user program printed $LINE" ;;
        *) echo "FAIL user program output missing $LINE"; exit 1 ;;
    esac
done
case "$OUT" in
    *"USER FAULT vec=13 task=6"*)
        echo "ok   privileged instruction in ring 3 faulted into the kernel (#GP, task 6)" ;;
    *) echo "FAIL privileged-instruction fault line missing"; exit 1 ;;
esac
case "$OUT" in
    *"f3 user_faults=1 exits a/b/priv/c=0/0/141/0"*)
        echo "ok   measured f3 user_faults/exits line present" ;;
    *) echo "FAIL measured f3 user_faults line missing"; exit 1 ;;
esac
case "$OUT" in
    *"F4 self-test: 10/10 passed"*) echo "ok   F4 self-test 10/10 passed" ;;
    *) echo "FAIL F4 self-test did not report 10/10 passed"; exit 1 ;;
esac
case "$OUT" in
    *"f4 skipped=1"*)
        echo "ok   F4 skipped exactly 1 (the live-key test, no monitor input)" ;;
    *) echo "FAIL F4 skipped count is not 1"; exit 1 ;;
esac
case "$OUT" in
    *"f4 timer ticks=20"*" hz=100"*)
        echo "ok   measured f4 timer ticks=20 at 100 Hz" ;;
    *) echo "FAIL measured f4 timer ticks line missing"; exit 1 ;;
esac
for LINE in "blk capacity=16384 sectors" "blk roundtrip OK" \
            "USER DISK OK" "KBD NOKEY"; do
    case "$OUT" in
        *"$LINE"*) echo "ok   F4 output present: $LINE" ;;
        *) echo "FAIL F4 output missing: $LINE"; exit 1 ;;
    esac
done
case "$OUT" in
    *"F5 self-test: 12/12 passed"*) echo "ok   F5 self-test 12/12 passed" ;;
    *) echo "FAIL F5 self-test did not report 12/12 passed"; exit 1 ;;
esac
case "$OUT" in
    *"f5 skipped=0"*)
        echo "ok   F5 skipped exactly 0 (the ELF-loader test runs: /bin/hello present)" ;;
    *) echo "FAIL F5 skipped count is not 0"; exit 1 ;;
esac
for LINE in "USER FILE OK" "HELLO FROM DISK" "PERSIST CREATED"; do
    case "$OUT" in
        *"$LINE"*) echo "ok   F5 output present: $LINE" ;;
        *) echo "FAIL F5 output missing: $LINE"; exit 1 ;;
    esac
done
case "$OUT" in
    *"boot ticks="*)
        echo "ok   measured boot ticks line present" ;;
    *) echo "FAIL measured boot ticks line missing"; exit 1 ;;
esac
case "$OUT" in
    *"F6 self-test: 3/3 passed"*) echo "ok   F6 self-test 3/3 passed" ;;
    *) echo "FAIL F6 self-test did not report 3/3 passed"; exit 1 ;;
esac
for LINE in "shell started" "FerOS shell (F6)" "feros$ " "FerOS shell halted."; do
    case "$OUT" in
        *"$LINE"*) echo "ok   F6 shell output present: $LINE" ;;
        *) echo "FAIL F6 shell output missing: $LINE"; exit 1 ;;
    esac
done
case "$OUT" in
    *"F7 self-test: 5/5 passed"*) echo "ok   F7 self-test 5/5 passed" ;;
    *) echo "FAIL F7 self-test did not report 5/5 passed"; exit 1 ;;
esac
case "$OUT" in
    *"f7 skipped=1"*)
        echo "ok   F7 skipped exactly 1 (the socket test, no host listener)" ;;
    *) echo "FAIL F7 skipped count is not 1"; exit 1 ;;
esac
for LINE in "NET SKIP" "net ping gw OK"; do
    case "$OUT" in
        *"$LINE"*) echo "ok   F7 output present: $LINE" ;;
        *) echo "FAIL F7 output missing: $LINE"; exit 1 ;;
    esac
done
case "$OUT" in
    *"F8 self-test: 3/3 passed"*) echo "ok   F8 self-test 3/3 passed" ;;
    *) echo "FAIL F8 self-test did not report 3/3 passed"; exit 1 ;;
esac
case "$OUT" in
    *"ARGON2ID RFC9106 vector PASS"*) echo "ok   Argon2id RFC 9106 test vector passed" ;;
    *) echo "FAIL Argon2id RFC 9106 test vector line missing"; exit 1 ;;
esac
case "$OUT" in
    *"f8 skipped=0"*)
        echo "ok   F8 skipped exactly 0 (httpd installed, NIC up)" ;;
    *) echo "FAIL F8 skipped count is not 0"; exit 1 ;;
esac
for LINE in "httpd started" "HTTPD config port=80 root=/www" \
            "HTTPD listening on 10.0.2.15:80 root=/www"; do
    case "$OUT" in
        *"$LINE"*) echo "ok   F8 output present: $LINE" ;;
        *) echo "FAIL F8 output missing: $LINE"; exit 1 ;;
    esac
done
if [ "$CODE" -ne 33 ]; then echo "FAIL exit code is $CODE, expected 33"; exit 1; fi
echo "ok   exit code 33"

echo "== Gate 2: VGA text buffer via monitor =="
# Drive QEMU through a Python driver: wait for the F8 self-test
# line on the serial console (all VGA rows 0-8 are written by
# then), then dump the rows through the monitor unix socket.
# A fixed sleep schedule is not robust here — boot to F8 takes
# ~14 s wall-clock on a fast day and much longer on a loaded
# host, and the F8 row is written ~1 s after the F7 row, so a
# sleep that lands between them reads a blank row 8.
cat > build/gate2drive.py <<'PYEOF'
import os, select, socket, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
MON = "build/gate2mon.sock"
try:
    os.unlink(MON)
except FileNotFoundError:
    pass
CMD = [QEMU, "-kernel", "build/feros.elf", "-display", "none",
       "-serial", "stdio",
       "-monitor", f"unix:{MON},server,nowait",
       "-m", "128M",
       "-drive", "file=build/test-disk.img,if=virtio,format=raw",
       "-netdev", "user,id=n0", "-device",
       "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
p = subprocess.Popen(CMD, stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
out = b""
code = 0
try:
    buf = b""
    t0 = time.time()
    ready = False
    while time.time() - t0 < 120:
        r, _, _ = select.select([p.stdout], [], [], 0.5)
        if r:
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
            if b"F8 self-test: 3/3 passed" in buf:
                ready = True
                break
        if p.poll() is not None:
            break
    if not ready:
        print("GATE2: F8 self-test line not seen", file=sys.stderr)
        code = 1
    else:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(5)
        s.connect(MON)
        time.sleep(0.3)
        try:
            s.recv(65536)
        except socket.timeout:
            pass
        for addr in ["0xb8000", "0xb80a0", "0xb8140", "0xb81e0",
                     "0xb8280", "0xb8320", "0xb83c0", "0xb8460",
                     "0xb8500"]:
            n = 12 if addr == "0xb8000" else 8
            s.sendall(f"xp /{n}hx {addr}\n".encode())
            # Read until this row's dump line arrives (up to 5 s).
            marker = f"00000000000{addr[2:]}:".encode()
            deadline = time.time() + 5
            while time.time() < deadline:
                r, _, _ = select.select([s], [], [], 0.5)
                if not r:
                    continue
                try:
                    d = s.recv(65536)
                except socket.timeout:
                    break
                if not d:
                    break
                out += d
                if marker in out:
                    break
        s.sendall(b"quit\n")
        time.sleep(1.0)
        s.close()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            print("GATE2: QEMU did not quit", file=sys.stderr)
            code = 1
finally:
    # Never leave a QEMU behind: a stray holds the disk-image
    # write lock and breaks every later run.
    if p.poll() is None:
        p.kill()
        p.wait()
sys.stdout.buffer.write(out)
sys.exit(code)
PYEOF
set +e
python3 build/gate2drive.py > build/gate2mon.out 2> build/gate2mon.err
G2CODE=$?
set -e
MON_OUT=$(cat build/gate2mon.out)
if [ "$G2CODE" -ne 0 ]; then
    echo "FAIL Gate 2 driver failed (code $G2CODE):"
    cat build/gate2mon.err
    exit 1
fi
echo "$MON_OUT" | grep -E "0x00000000000b80|00000000000b80" || true
# Each row is checked against its OWN monitor dump line only:
# substring matching across the whole output is a false positive
# (e.g. row 3 "F3 FAIL" passed the old check because 'P'/'S'
# cells appear in other rows' dumps).
check_row() {
    # $1 = VGA address suffix (e.g. b81e0), $2 = expected text
    ROW=$(printf '%s\n' "$MON_OUT" | grep "00000000000$1:" || true)
    for CELL in $3; do
        case "$ROW" in
            *"$CELL"*) ;;
            *) echo "FAIL VGA row $2 cell 0x$CELL not found in: $ROW"; exit 1 ;;
        esac
    done
    echo "ok   VGA row $2 spells $2"
}
# Row 0, expected cells on the first dump line (0xb8000):
#   0x0748 0x0765 0x076c 0x076c 0x076f 0x072c 0x0720 0x0746
#   ("Hello, F" — the rest of "Hello, FerOS" is on the next line)
check_row b8000 "Hello, FerOS" "0748 0765 076c 076f 072c 0720 0746"
# Row 1, expected cells: 0x0746 0x0731 0x0720 0x0750 0x0741 0x0753
#   ("F1 PASS", attr 0x07)
check_row b80a0 "F1 PASS" "0746 0731 0720 0750 0741 0753"
# Row 2, expected cells: 0x0746 0x0732 0x0720 0x0750 0x0741 0x0753
#   ("F2 PASS", attr 0x07)
check_row b8140 "F2 PASS" "0746 0732 0720 0750 0741 0753"
# Row 3, expected cells: 0x0746 0x0733 0x0720 0x0750 0x0741 0x0753
#   ("F3 PASS", attr 0x07)
check_row b81e0 "F3 PASS" "0746 0733 0720 0750 0741 0753"
# Row 4, expected cells: 0x0746 0x0734 0x0720 0x0750 0x0741 0x0753
#   ("F4 PASS", attr 0x07)
check_row b8280 "F4 PASS" "0746 0734 0720 0750 0741 0753"
# Row 5, expected cells: 0x0746 0x0735 0x0720 0x0750 0x0741 0x0753
#   ("F5 PASS", attr 0x07)
check_row b8320 "F5 PASS" "0746 0735 0720 0750 0741 0753"
# Row 6, expected cells: 0x0746 0x0736 0x0720 0x0750 0x0741 0x0753
#   ("F6 PASS", attr 0x07)
check_row b83c0 "F6 PASS" "0746 0736 0720 0750 0741 0753"
# Row 7, expected cells: 0x0746 0x0737 0x0720 0x0750 0x0741 0x0753
#   ("F7 PASS", attr 0x07)
check_row b8460 "F7 PASS" "0746 0737 0720 0750 0741 0753"
# Row 8, expected cells: 0x0746 0x0738 0x0720 0x0750 0x0741 0x0753
#   ("F8 PASS", attr 0x07)
check_row b8500 "F8 PASS" "0746 0738 0720 0750 0741 0753"
echo "All QEMU gates passed."
