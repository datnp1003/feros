#!/bin/sh
# tests/qemu/phasea.sh — Phase A (hardening) gates. Run ./scripts/build.sh first.
#
#   ./tests/qemu/phasea.sh conc   F8 concurrency: ROUNDS (default 5)
#                                rounds of CONC (default 4) simultaneous
#                                GET /api/hello via slirp hostfwd; every
#                                request must return 200. (Before the
#                                Phase A fix this wedged RX permanently:
#                                3/4 in round 0, then 0/4 — see PHASE-A.md.)
#   ./tests/qemu/phasea.sh ram    RAM above 1 GiB: boot with -m 2G and
#                                -m 4G; the serial log must report usable
#                                pages above 1 GiB and the F8 self-test
#                                must pass. See PHASE-A.md for limits.
#   ./tests/qemu/phasea.sh iso    GRUB/ISO boot: build build/feros.iso
#                                (scripts/make-iso.sh), boot QEMU from -cdrom,
#                                same F8 PASS + httpd curl + shell halt
#                                (exit 33) as the -kernel path.
#   ./tests/qemu/phasea.sh        all of the above, sequentially.
#
# Needs qemu-system-x86_64 + python3 + curl (conc/iso) and, for iso,
# grub-mkrescue + xorriso (scripts/make-iso.sh checks and reports).
set -e
cd "$(dirname "$0")/../.."

QEMU="${QEMU:-qemu-system-x86_64}"
if ! command -v "$QEMU" >/dev/null 2>&1; then
    echo "SKIP: $QEMU not installed (apt-get install -y qemu-system-x86)"
    exit 2
fi
if ! command -v python3 >/dev/null 2>&1; then
    echo "SKIP: python3 not installed (needed for the expect driver)"
    exit 2
fi

TMPDIR_PA=$(mktemp -d /tmp/feros-phasea.XXXXXX)
cleanup() { rm -rf "$TMPDIR_PA"; }
trap cleanup EXIT

cat > build/phasea-drive.py <<'PYEOF'
import argparse, os, select, subprocess, sys, time
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["conc", "ram", "iso"], required=True)
    ap.add_argument("--mem", default="128M")
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--conc", type=int, default=4)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    results = []
    def note(ok, name, detail=""):
        results.append(f"{'PASS' if ok else 'FAIL'} {name}"
                       + (f" — {detail}" if detail else ""))
    cmd = [QEMU, "-serial", "stdio", "-display", "none", "-no-reboot",
           "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
           "-m", a.mem,
           "-drive", "file=build/test-disk.img,if=virtio,format=raw",
           "-netdev", "user,id=n0,hostfwd=tcp::8080-10.0.2.15:80",
           "-device", "virtio-net-pci,netdev=n0,mac=52:54:00:12:34:56"]
    if a.mode == "iso":
        cmd += ["-cdrom", "build/feros.iso", "-boot", "d"]
    else:
        cmd += ["-kernel", "build/feros.elf"]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    buf = b""; t0 = time.time(); prompt = False
    try:
        while time.time() - t0 < 150:
            r, _, _ = select.select([p.stdout], [], [], 0.5)
            if r:
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    break
                buf += chunk
                if b"feros$ " in buf and b"HTTPD listening" in buf:
                    prompt = True
                    break
            if p.poll() is not None:
                break
        note(prompt, "shell prompt + HTTPD listening",
             f"boot_ms={int((time.time()-t0)*1000)}")
        note(b"F8 self-test: 3/3 passed" in buf, "F8 self-test 3/3")
        if a.mode == "ram":
            # The kernel prints e.g. "ram mapped_top=...MiB
            # free_pages=... above1g_free=..." (see PHASE-A.md).
            line = [l for l in buf.decode(errors="replace").splitlines()
                    if l.startswith("ram ")]
            note(bool(line), "ram report line", line[0] if line else "missing")
            if line:
                kv = dict(tok.split("=", 1) for tok in line[0].split()[1:]
                          if "=" in tok)
                above = int(kv.get("above1g_free", "0"))
                note(above > 0, "usable pages above 1 GiB",
                     f"above1g_free={above}")
        if prompt and a.mode in ("conc", "iso"):
            rounds = a.rounds if a.mode == "conc" else 1
            conc = a.conc if a.mode == "conc" else 4
            for rnd in range(rounds):
                procs = [subprocess.Popen(
                    ["curl", "-sS", "-m", "15", "-o", os.devnull,
                     "-w", "%{http_code}",
                     "http://127.0.0.1:8080/api/hello"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True) for _ in range(conc)]
                codes = [pr.communicate()[0].strip() for pr in procs]
                note(codes == ["200"] * conc,
                     f"round {rnd}: {conc} concurrent GET /api/hello",
                     f"codes={codes}")
        if prompt:
            p.stdin.write(b"halt\n"); p.stdin.flush()
        try:
            code = p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            code = None
        note(code == 33, "QEMU exit code 33", f"exit={code}")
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
            p.kill(); p.wait()
    with open(os.path.join(a.out, "boot.log"), "wb") as f:
        f.write(buf)
    with open(os.path.join(a.out, "results.txt"), "w") as f:
        f.write("\n".join(results) + "\n")
    print("\n".join(results))
    return 0 if all(r.startswith("PASS") for r in results) else 1

if __name__ == "__main__":
    sys.exit(main())
PYEOF

run_drive() {
    # run_drive <label> <mode> [extra driver args...]
    label=$1; mode=$2; shift 2
    echo "== $label =="
    python3 tools/mkferfs.py build/test-disk.img build/hello.elf >/dev/null
    set +e
    python3 build/phasea-drive.py --mode "$mode" --out "$TMPDIR_PA/$mode" "$@"
    rc=$?
    set -e
    if [ "$rc" -ne 0 ]; then
        echo "FAIL $label (driver exit $rc; boot log tail:)"
        tail -20 "$TMPDIR_PA/$mode/boot.log" || true
        exit 1
    fi
    echo "ok   $label"
}

MODE="${1:-all}"
case "$MODE" in
    conc)
        run_drive "concurrency (${ROUNDS:-5} rounds x ${CONC:-4})" conc \
            --rounds "${ROUNDS:-5}" --conc "${CONC:-4}"
        ;;
    ram)
        run_drive "RAM 2G" ram --mem 2G
        run_drive "RAM 4G" ram --mem 4G
        ;;
    iso)
        ./scripts/make-iso.sh
        run_drive "GRUB ISO boot (-cdrom)" iso
        ;;
    all)
        run_drive "concurrency (${ROUNDS:-5} rounds x ${CONC:-4})" conc \
            --rounds "${ROUNDS:-5}" --conc "${CONC:-4}"
        run_drive "RAM 2G" ram --mem 2G
        run_drive "RAM 4G" ram --mem 4G
        ./scripts/make-iso.sh
        run_drive "GRUB ISO boot (-cdrom)" iso
        ;;
    *)
        echo "usage: $0 [conc|ram|iso|all]" >&2
        exit 2
        ;;
esac
echo "All Phase A gates passed ($MODE)."
