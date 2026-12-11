#!/bin/sh
# tests/qemu/f4.sh — the F4 gates that need extra QEMU devices:
#   * a virtio-blk drive (disk probe + kernel/user round-trips)
#   * the QEMU monitor (sendkey -> PS/2 keyboard live test)
# The plain tests/qemu/boot.sh gate covers the same kernel with no
# monitor input, so the live-key test is a SKIP there (2 s
# timeout); this script is the one that proves a keypress
# reaches a user program through the driver. Both scripts
# expect "F4 self-test: 10/10 passed".
# Usage: ./tests/qemu/f4.sh   (needs qemu-system-x86_64 + python3;
#   run ./scripts/build.sh first)
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
if ! command -v "$QEMU" >/dev/null 2>&1; then
    echo "SKIP: $QEMU not installed (see F0.md for the manual step)"
    exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "SKIP: python3 not installed (needed for the monitor sendkey)"
    exit 2
fi

# The 8 MiB test disk image (zeroed; the kernel's round-trip
# tests write sectors 16/17, which start as zero). Recreated
# on every run so a previous run's pattern cannot leak into
# the next one.
dd if=/dev/zero of=build/test-disk.img bs=1M count=8 2>/dev/null

# The driver (build/f4drive.py) boots QEMU, sends `sendkey a`
# on the monitor every ~0.5 s until the keyboard program
# reports the key ("KBD KEY a") or 10 s pass, waits for the
# "feros$ " prompt, sends "halt", and saves the serial
# transcript to build/f4-boot.log. A fixed sleep for the halt
# is not robust: boot to the prompt takes ~5 s on a fast day
# but much longer on a loaded host, and a line sent before the
# prompt is discarded by the shell's startup input flush (F6).
# The key must land while the ring-3 keyboard program is
# polling (up to 2 s guest time), so it is sent repeatedly, not
# once — and it must STOP once the key lands: keys sent
# afterwards would sit in the keyboard ring and prefix the
# shell's first command line (the shell reads the keyboard
# ring before the serial ring).
cat > build/f4drive.py <<'PYEOF'
import os, select, socket, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
MON = "build/feros-mon"
try:
    os.unlink(MON)
except FileNotFoundError:
    pass
cmd = [QEMU, "-kernel", "build/feros.elf", "-serial", "stdio",
       "-display", "none",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04", "-m", "128M",
       "-drive", "file=build/test-disk.img,if=virtio,format=raw",
       "-monitor", f"unix:{MON},server,nowait"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""
code = 1
sent_halt = False
key_done = False
mon = None
t0 = time.time()
try:
    while time.time() - t0 < 120:
        if mon is None:
            try:
                mon = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                mon.connect(MON)
                mon.settimeout(0.5)
                try:
                    mon.recv(4096)  # greeting
                except OSError:
                    pass
            except OSError:
                mon = None
        r, _, _ = select.select([p.stdout], [], [], 0.2)
        if r:
            chunk = os.read(p.stdout.fileno(), 65536)
            if not chunk:
                break
            buf += chunk
            if b"KBD KEY a" in buf:
                key_done = True
            if not sent_halt and b"feros$ " in buf:
                p.stdin.write(b"halt\n")
                p.stdin.flush()
                sent_halt = True
        if mon is not None and not key_done and time.time() - t0 < 10:
            try:
                mon.sendall(b"sendkey a\n")
                try:
                    mon.recv(4096)
                except OSError:
                    pass
            except OSError:
                pass
            time.sleep(0.3)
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
    if mon is not None:
        mon.close()
    if p.poll() is None:
        p.kill()
        p.wait()
with open("build/f4-boot.log", "wb") as f:
    f.write(buf)
print(f"__F4_EXIT__={code}")
sys.exit(0 if code == 33 else 1)
PYEOF

echo "== F4 gate: virtio-blk drive + monitor sendkey =="
set +e
python3 build/f4drive.py > build/f4.marker 2> build/f4.err
DRV=$?
set -e
CODE=$(sed -n 's/.*__F4_EXIT__=//p' build/f4.marker)
if [ "$DRV" -ne 0 ]; then
    echo "FAIL F4 driver failed:"; cat build/f4.err; exit 1
fi
OUT=$(cat build/f4-boot.log)
echo "QEMU exit code: $CODE (expected 33 = all tests passed)"
echo "QEMU stdout:"
echo "$OUT"
for LINE in "blk capacity=16384 sectors" "blk roundtrip OK" \
            "USER DISK OK" "KBD KEY a" \
            "F4 self-test: 10/10 passed" "f4 skipped=0"; do
    case "$OUT" in
        *"$LINE"*) echo "ok   $LINE" ;;
        *) echo "FAIL missing: $LINE"; exit 1 ;;
    esac
done
if [ "$CODE" -ne 33 ]; then echo "FAIL exit code is $CODE, expected 33"; exit 1; fi
echo "ok   exit code 33"
echo "All F4 gates passed."
