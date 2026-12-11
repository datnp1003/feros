#!/bin/sh
# tests/qemu/f6.sh — the F6 interactive shell gates.
#
#   Gate 1 (serial session): boot build/feros.elf with the mkfs
#     disk image and drive the shell through the serial console
#     (stdin/stdout pipes — the input path is serial, not the PS/2
#     keyboard; the keyboard path is already proven by
#     tests/qemu/f4.sh, and the shell reads both through fd 0).
#     A Python expect-driver waits for the "feros$ " prompt, then
#     sends one command at a time and checks the output segment
#     before the next prompt:
#       echo hello          -> "hello"
#       ls /bin             -> "hello" and "args"
#       cat /home/readme.txt -> "This file lives on the FerOS disk."
#       cat /etc/version    -> "FerOS 0.8.0 (F8)"
#       hello               -> "HELLO FROM DISK" (bare name = /bin/hello)
#       /bin/args foo bar   -> "ARGS 3: /bin/args foo bar"
#       nosuchcmd           -> "nosuchcmd: not found", shell stays alive
#       help                -> "Commands:"
#       halt                -> shell exits, kernel runs the page-fault
#                              test and exits 33
#     The driver also re-checks the F0–F5 serial gates in the same
#     transcript (F1 14/14, F2 6/6, F3 7/7, F4 10/10 with
#     f4 skipped=1, F5 12/12 with f5 skipped=0, "HELLO FROM DISK",
#     "PERSIST CREATED", the page-fault line) and prints the
#     measured boot time to the shell prompt.
#   Gate 2 (VGA) is covered by tests/qemu/boot.sh (row 6 "F6 PASS").
# Usage: ./tests/qemu/f6.sh   (needs qemu-system-x86_64 + python3;
#   run ./scripts/build.sh first)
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

# The 8 MiB test disk image, built by tools/mkferfs.py: FerFS
# with the FHS tree, /bin/hello, /bin/args, /home/readme.txt.
python3 tools/mkferfs.py build/test-disk.img build/hello.elf build/args.elf

cat > build/f6drive.py <<'PYEOF'
import os
import select
import subprocess
import sys
import time

QEMU = os.environ.get("QEMU", "qemu-system-x86_64")
CMD = [QEMU, "-kernel", "build/feros.elf", "-serial", "stdio",
       "-display", "none",
       "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
       "-m", "128M",
       "-drive", "file=build/test-disk.img,if=virtio,format=raw"]
PROMPT = b"feros$ "
FAILS = []


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


class Driver:
    def __init__(self):
        self.proc = subprocess.Popen(CMD, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT)
        self.buf = b""
        self.start = time.time()

    def elapsed(self):
        return time.time() - self.start

    def _pump_once(self, timeout):
        r, _, _ = select.select([self.proc.stdout], [], [], timeout)
        if not r:
            return False
        chunk = os.read(self.proc.stdout.fileno(), 4096)
        if not chunk:
            return False
        self.buf += chunk
        return True

    def wait_for(self, needle, timeout, start=0):
        """Wait until needle appears in the transcript at/after
        start. Returns its index, or -1 on timeout/exit."""
        end = time.time() + timeout
        while True:
            idx = self.buf.find(needle, start)
            if idx >= 0:
                return idx
            if self.proc.poll() is not None:
                # Process exited: drain what is left, then give up.
                while self._pump_once(0.2):
                    pass
                return self.buf.find(needle, start)
            if time.time() > end:
                return -1
            self._pump_once(0.2)

    def drain(self):
        """Read everything QEMU printed up to its exit (and the
        pipe's EOF) into the transcript. Needed after the last
        command: the prompt wait stops reading as soon as the
        prompt appears, and the halt/page-fault lines only arrive
        after QEMU exits."""
        while True:
            r, _, _ = select.select([self.proc.stdout], [], [], 1.0)
            if not r:
                if self.proc.poll() is not None:
                    break
                continue
            chunk = os.read(self.proc.stdout.fileno(), 4096)
            if not chunk:
                break
            self.buf += chunk

    def send(self, line):
        self.proc.stdin.write((line + "\n").encode())
        self.proc.stdin.flush()

    def run_command(self, cmd, expected):
        """Send one command, wait for the next prompt, and check
        the output segment between the prompts holds each
        expected line (exact line match after stripping \\r)."""
        pos = len(self.buf)
        self.send(cmd)
        idx = self.wait_for(PROMPT, 10, start=pos)
        if idx < 0:
            check(f"shell responds to {cmd!r}", False,
                  "no prompt after the command")
            return False
        seg = self.buf[pos:idx].decode(errors="replace")
        lines = [ln.strip("\r").strip() for ln in seg.split("\n")]
        ok = True
        for want in expected:
            if want not in lines:
                check(f"{cmd!r} prints {want!r}", False,
                      f"segment lines: {lines}")
                ok = False
        if ok:
            check(f"{cmd!r} prints {expected[0]!r}"
                  + (" (+ more)" if len(expected) > 1 else ""), True)
        return ok


def main():
    d = Driver()
    idx = d.wait_for(PROMPT, 25)
    if idx < 0:
        print("FAIL no shell prompt within 25 s")
        print("--- transcript so far ---")
        print(d.buf.decode(errors="replace"))
        return 1
    t_prompt = d.elapsed()
    print(f"boot to shell prompt: {t_prompt:.2f} s")
    check("shell prompt appears", True, f"{t_prompt:.2f} s")

    d.run_command("echo hello", ["hello"])
    d.run_command("ls /bin", ["hello", "args"])
    d.run_command("cat /home/readme.txt",
                  ["This file lives on the FerOS disk."])
    d.run_command("cat /etc/version", ["FerOS 0.8.0 (F8)"])
    d.run_command("hello", ["HELLO FROM DISK"])
    d.run_command("/bin/args foo bar", ["ARGS 3: /bin/args foo bar"])
    # A nonexistent command must print an error and leave the
    # shell alive (the next prompt is the proof).
    d.run_command("nosuchcmd", ["nosuchcmd: not found"])
    d.run_command("help", ["Commands:"])

    d.send("halt")
    try:
        code = d.proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        d.proc.kill()
        check("QEMU exits after halt", False, "still running after 10 s")
        code = None
    d.drain()
    t_total = d.elapsed()
    print(f"total wall time to exit: {t_total:.2f} s")
    if code is not None:
        check("QEMU exit code 33 after halt", code == 33, f"got {code}")

    out = d.buf.decode(errors="replace")
    print("--- full transcript ---")
    print(out)
    for line in ("F1 self-test: 14/14 passed",
                 "F2 self-test: 6/6 passed",
                 "F3 self-test: 7/7 passed",
                 "F4 self-test: 10/10 passed",
                 "f4 skipped=1",
                 "F5 self-test: 12/12 passed",
                 "f5 skipped=0",
                 "F6 self-test: 3/3 passed",
                 "USER FILE OK",
                 "HELLO FROM DISK",
                 "PERSIST CREATED",
                 "FerOS shell halted.",
                 "PAGE FAULT addr=0x0000000050000000 err=0"):
        check(f"transcript has {line!r}", line in out)
    if FAILS:
        print(f"FAILED: {len(FAILS)} check(s): {', '.join(FAILS)}")
        return 1
    print("All F6 gates passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
PYEOF

echo "== F6 gate: interactive shell session over serial =="
python3 build/f6drive.py
