#!/bin/sh
# scripts/build.sh — build the FerOS F2 kernel image (build/feros.elf).
#
#   1. Ferra (v3.1) compiles kernel/main.fer freestanding to GNU asm
#      (build/kernel.s). Built with --boot multiboot2 so the generated
#      _start saves %rbx (the Multiboot2 info / PVH start_info pointer)
#      to __ferra_boot_info (V3.1.md §6.2); the boot stub jumps to
#      _start as its 64-bit half (F1 decision, see F1.md). The Ferra
#      --boot header is a second, inert Multiboot2 header in the
#      image; the stub's header stays first (see kernel/boot.s).
#   2. GNU as assembles the boot stub (build/boot.o), the F2 interrupt
#      stubs (build/isr.o), and the Ferra asm (build/kernel.o).
#   3. GNU ld links them with kernel/linker.ld: stub first at
#      0x100000, entry = boot_entry.
#
# Ferra-link note (F2): `ferra build --emit-asm` also runs its own
# `as` + `ld` to produce build/kernel (which this script discards;
# only build/kernel.s is used). That internal link cannot resolve
# the three symbols that live in assembly — `isr_0` and
# `sched_state_ptr` (kernel/isr.s) and `gdt` (kernel/boot.s, F3) —
# so it fails with "undefined reference" AFTER emitting
# build/kernel.s. That failure is expected and tolerated here, but
# ONLY when (a) a fresh build/kernel.s was emitted and (b) the only
# undefined references are those three known symbols. Any other
# failure — a Ferra compile error, a stale .s, an assembly error,
# or any other undefined symbol — aborts the build. The real link
# is step 3 (GNU ld, with build/isr.o and build/boot.o), which
# resolves all three; a genuinely missing symbol fails there
# instead.
#
# Usage: ./scripts/build.sh            (from the repo root)
#        ./scripts/build.sh check      (also run the structural checks)
set -e
cd "$(dirname "$0")/.."
FERRA="${FERRA:-$HOME/workspace/work/ferra-lang/release/ferra-3.1.0-linux-x86_64}"

mkdir -p build
set +e
"$FERRA" build kernel/main.fer --target freestanding-x86_64 --boot multiboot2 --emit-asm --output build/kernel > build/ferra-build.log 2>&1
FERRA_CODE=$?
set -e
if [ "$FERRA_CODE" -ne 0 ]; then
    # Tolerate only the known Ferra-internal link failure (see above).
    if [ ! -f build/kernel.s ] || [ build/kernel.s -ot kernel/main.fer ]; then
        echo "Ferra build failed (no fresh asm output):"
        cat build/ferra-build.log
        exit 1
    fi
    UNDEF=$(grep -o "undefined reference to \`[^']*'" build/ferra-build.log \
        | sed "s/.*\`//;s/'//" | sort -u | tr '\n' ' ')
    if [ "$UNDEF" != "gdt isr_0 sched_state_ptr " ]; then
        echo "Ferra build failed (unexpected undefined references: $UNDEF):"
        cat build/ferra-build.log
        exit 1
    fi
    echo "note: Ferra's own link step cannot resolve isr.s symbols (expected); linking with GNU ld below"
fi
as kernel/boot.s -o build/boot.o
as kernel/isr.s -o build/isr.o
as build/kernel.s -o build/kernel.o
ld -T kernel/linker.ld build/boot.o build/kernel.o build/isr.o -o build/feros.elf
echo "built build/feros.elf"

# F5: the ring-3 hello program for the ELF-loader test
# (user/hello.fer). Built like the kernel: Ferra emits GNU asm
# (--emit-asm, because `int` is rejected by the direct emitter),
# then GNU as + ld with user/hello-gnu.ld place the single
# PT_LOAD at USER_LOAD_BASE (0x2000000). Ferra's own link step
# also produces build/hello, but at the kernel's address
# (0x100000) — the wrong load address for a user program — so
# it is ignored here; build/hello.elf is the image
# tools/mkferfs.py installs as /bin/hello.
set +e
"$FERRA" build user/hello.fer --target freestanding-x86_64 --emit-asm --output build/hello > build/hello-build.log 2>&1
HELLO_CODE=$?
set -e
if [ "$HELLO_CODE" -ne 0 ] || [ ! -f build/hello.s ] || [ build/hello.s -ot user/hello.fer ]; then
    echo "Ferra hello build failed:"
    cat build/hello-build.log
    exit 1
fi
as build/hello.s -o build/hello.o
ld -T user/hello-gnu.ld build/hello.o -o build/hello.elf
HELLO_ENTRY=$(readelf -h build/hello.elf | awk '/Entry point/ {print $NF}')
if [ "$HELLO_ENTRY" != "0x2000000" ]; then
    echo "hello.elf entry is $HELLO_ENTRY, expected 0x2000000"
    exit 1
fi
echo "built build/hello.elf (entry $HELLO_ENTRY)"

# F6: the ring-3 args program (user/args.fer) — prints its argv
# from the F6 argv page. Built exactly like hello.elf above.
set +e
"$FERRA" build user/args.fer --target freestanding-x86_64 --emit-asm --output build/args > build/args-build.log 2>&1
ARGS_CODE=$?
set -e
if [ "$ARGS_CODE" -ne 0 ] || [ ! -f build/args.s ] || [ build/args.s -ot user/args.fer ]; then
    echo "Ferra args build failed:"
    cat build/args-build.log
    exit 1
fi
as build/args.s -o build/args.o
ld -T user/args-gnu.ld build/args.o -o build/args.elf
ARGS_ENTRY=$(readelf -h build/args.elf | awk '/Entry point/ {print $NF}')
if [ "$ARGS_ENTRY" != "0x2000000" ]; then
    echo "args.elf entry is $ARGS_ENTRY, expected 0x2000000"
    exit 1
fi
echo "built build/args.elf (entry $ARGS_ENTRY)"

# F7: the ring-3 socket test program (user/nettest.fer) — the
# client half of the socket gates. Built exactly like hello.elf
# above; tools/mkferfs.py installs it as /bin/nettest.
set +e
"$FERRA" build user/nettest.fer --target freestanding-x86_64 --emit-asm --output build/nettest > build/nettest-build.log 2>&1
NETTEST_CODE=$?
set -e
if [ "$NETTEST_CODE" -ne 0 ] || [ ! -f build/nettest.s ] || [ build/nettest.s -ot user/nettest.fer ]; then
    echo "Ferra nettest build failed:"
    cat build/nettest-build.log
    exit 1
fi
as build/nettest.s -o build/nettest.o
ld -T user/nettest-gnu.ld build/nettest.o -o build/nettest.elf
NETTEST_ENTRY=$(readelf -h build/nettest.elf | awk '/Entry point/ {print $NF}')
if [ "$NETTEST_ENTRY" != "0x2000000" ]; then
    echo "nettest.elf entry is $NETTEST_ENTRY, expected 0x2000000"
    exit 1
fi
echo "built build/nettest.elf (entry $NETTEST_ENTRY)"

# F7 diagnostic: the ring-3 DNS query program (user/dnstest.fer).
# Built like nettest.elf; tools/mkferfs.py installs it as
# /bin/dnstest. Used to test whether slirp forwards guest UDP.
set +e
"$FERRA" build user/dnstest.fer --target freestanding-x86_64 --emit-asm --output build/dnstest > build/dnstest-build.log 2>&1
DNSTEST_CODE=$?
set -e
if [ "$DNSTEST_CODE" -ne 0 ] || [ ! -f build/dnstest.s ] || [ build/dnstest.s -ot user/dnstest.fer ]; then
    echo "Ferra dnstest build failed:"
    cat build/dnstest-build.log
    exit 1
fi
as build/dnstest.s -o build/dnstest.o
ld -T user/dnstest-gnu.ld build/dnstest.o -o build/dnstest.elf
DNSTEST_ENTRY=$(readelf -h build/dnstest.elf | awk '/Entry point/ {print $NF}')
if [ "$DNSTEST_ENTRY" != "0x2000000" ]; then
    echo "dnstest.elf entry is $DNSTEST_ENTRY, expected 0x2000000"
    exit 1
fi
echo "built build/dnstest.elf (entry $DNSTEST_ENTRY)"

# F7: the ring-3 TCP listen server (user/netlisten.fer) — the
# server half of the listen gate. Built like nettest.elf;
# tools/mkferfs.py installs it as /bin/netlisten.
set +e
"$FERRA" build user/netlisten.fer --target freestanding-x86_64 --emit-asm --output build/netlisten > build/netlisten-build.log 2>&1
NETLISTEN_CODE=$?
set -e
if [ "$NETLISTEN_CODE" -ne 0 ] || [ ! -f build/netlisten.s ] || [ build/netlisten.s -ot user/netlisten.fer ]; then
    echo "Ferra netlisten build failed:"
    cat build/netlisten-build.log
    exit 1
fi
as build/netlisten.s -o build/netlisten.o
ld -T user/netlisten-gnu.ld build/netlisten.o -o build/netlisten.elf
NETLISTEN_ENTRY=$(readelf -h build/netlisten.elf | awk '/Entry point/ {print $NF}')
if [ "$NETLISTEN_ENTRY" != "0x2000000" ]; then
    echo "netlisten.elf entry is $NETLISTEN_ENTRY, expected 0x2000000"
    exit 1
fi
echo "built build/netlisten.elf (entry $NETLISTEN_ENTRY)"

# F8: the ring-3 web server (user/httpd.fer) — the HTTP server
# that runs on FerOS. Built like netlisten.elf;
# tools/mkferfs.py installs it as /bin/httpd.
set +e
"$FERRA" build user/httpd.fer --target freestanding-x86_64 --emit-asm --output build/httpd > build/httpd-build.log 2>&1
HTTPD_CODE=$?
set -e
if [ "$HTTPD_CODE" -ne 0 ] || [ ! -f build/httpd.s ] || [ build/httpd.s -ot user/httpd.fer ]; then
    echo "Ferra httpd build failed:"
    cat build/httpd-build.log
    exit 1
fi
as build/httpd.s -o build/httpd.o
ld -T user/httpd-gnu.ld build/httpd.o -o build/httpd.elf
# Strip the symbol table: httpd.elf is near the FerFS max file
# size (136192 bytes) and the loader only reads PT_LOAD segments,
# so .symtab/.strtab are dead weight on disk.
strip build/httpd.elf
HTTPD_ENTRY=$(readelf -h build/httpd.elf | awk '/Entry point/ {print $NF}')
if [ "$HTTPD_ENTRY" != "0x2000000" ]; then
    echo "httpd.elf entry is $HTTPD_ENTRY, expected 0x2000000"
    exit 1
fi
echo "built build/httpd.elf (entry $HTTPD_ENTRY)"

if [ "$1" = "check" ]; then
    ./scripts/check.sh
fi
