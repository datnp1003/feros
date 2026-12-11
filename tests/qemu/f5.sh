#!/bin/sh
# tests/qemu/f5.sh — the F5 persistence gate: the disk content must
# survive a reboot. The disk image is built ONCE with
# tools/mkferfs.py (FHS tree + /bin/hello), then the kernel boots
# twice on the SAME image (never rebuilt between boots):
#   Boot 1: the kernel creates /home/persist.txt ("PERSIST
#     CREATED"), writes /home/dtest.txt and /etc/version, and
#     loads /bin/hello ("HELLO FROM DISK"). Expects
#     "F5 self-test: 12/12 passed", "f5 skipped=0", exit 33.
#   Boot 2: the same image, now with the files from boot 1. The
#     kernel must mount the existing FerFS superblock (no
#     "root disk formatted" line), verify the marker
#     ("PERSIST OK", not "PERSIST CREATED"), and pass the same
#     12/12 tests. Expects exit 33.
# This is the test that proves the on-disk filesystem is real:
# a ramdisk-only implementation would print PERSIST CREATED on
# both boots. The two boots run sequentially on one image file;
# never run them concurrently (QEMU takes a write lock on the
# image — see F5.md).
# Usage: ./tests/qemu/f5.sh   (needs qemu-system-x86_64 + python3;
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

# Build the disk image once. It is NOT rebuilt between the two
# boots — that is the point of the test.
python3 tools/mkferfs.py build/f5-disk.img build/hello.elf

# Each boot is driven by an expect-driver (build/f5drive.py):
# wait for the "feros$ " prompt, send "halt", save the serial
# transcript to the output file, print __F5_EXIT__=<code>. A
# fixed sleep is not robust here: boot to the prompt takes
# ~14 s wall-clock on a loaded host (the F8 self-test waits
# ~1 s for httpd plus the 128 KiB httpd load), so the old
# "sleep 6; halt" sent the line before the prompt, where the
# shell's startup input flush (F6) discarded it, and the 15 s
# timeout killed QEMU first (exit 124).
cat > build/f5drive.py <<'PYEOF'
import os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
out_path = sys.argv[1]
cmd = [QEMU, "-kernel", "build/feros.elf", "-serial", "stdio",
       "-display", "none",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04", "-m", "128M",
       "-drive", "file=build/f5-disk.img,if=virtio,format=raw"]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
buf = b""
code = 1
sent = False
try:
    t0 = time.time()
    while time.time() - t0 < 120:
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
with open(out_path, "wb") as f:
    f.write(buf)
print(f"__F5_EXIT__={code}")
sys.exit(0 if code == 33 else 1)
PYEOF

boot_once() {
    # $1 = boot number (for messages), $2 = output file
    set +e
    python3 build/f5drive.py "$2" > "$2.marker" 2> "$2.err"
    DRV=$?
    set -e
    CODE=$(sed -n 's/.*__F5_EXIT__=//p' "$2.marker")
    echo "Boot $1: QEMU exit code: $CODE (expected 33)"
    if [ "$DRV" -ne 0 ]; then
        echo "FAIL boot $1 driver failed:"; cat "$2.err"; exit 1
    fi
    if [ "$CODE" -ne 33 ]; then echo "FAIL boot $1 exit code is $CODE, expected 33"; exit 1; fi
    echo "ok   boot $1 exit code 33"
}

echo "== Boot 1: fresh image (expect PERSIST CREATED) =="
boot_once 1 build/f5-boot1.log
OUT1=$(cat build/f5-boot1.log)
for LINE in "F5 self-test: 12/12 passed" "f5 skipped=0" \
            "USER FILE OK" "HELLO FROM DISK" "PERSIST CREATED"; do
    case "$OUT1" in
        *"$LINE"*) echo "ok   boot 1: $LINE" ;;
        *) echo "FAIL boot 1 missing: $LINE"; exit 1 ;;
    esac
done

echo "== Boot 2: same image (expect PERSIST OK, no reformat) =="
boot_once 2 build/f5-boot2.log
OUT2=$(cat build/f5-boot2.log)
for LINE in "F5 self-test: 12/12 passed" "f5 skipped=0" \
            "USER FILE OK" "HELLO FROM DISK" "PERSIST OK"; do
    case "$OUT2" in
        *"$LINE"*) echo "ok   boot 2: $LINE" ;;
        *) echo "FAIL boot 2 missing: $LINE"; exit 1 ;;
    esac
done
case "$OUT2" in
    *"PERSIST CREATED"*) echo "FAIL boot 2 printed PERSIST CREATED (marker did not survive)"; exit 1 ;;
    *) echo "ok   boot 2 did not re-create the marker" ;;
esac
case "$OUT2" in
    *"root disk formatted"*) echo "FAIL boot 2 reformatted the disk (superblock not recognised)"; exit 1 ;;
    *) echo "ok   boot 2 mounted the existing filesystem (no reformat)" ;;
esac
echo "All F5 persistence gates passed."
