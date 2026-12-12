#!/bin/sh
# tests/qemu/phased.sh — Phase D (server completeness part 2) gates.
# See PHASE-D.md. Subcommands: dhcp dns ipv6 https ssh fail2ban acme all
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3 curl ssh openssl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
mkdir -p build/phased

gate() {  # scenario
    echo "== Phase D: $1 =="
    ./scripts/build.sh > build/phased/build.log 2>&1
    # Disk without the setup package: the full Server image
    # runs first-time setup on a fresh disk, so there is no
    # shell prompt for these gates to drive (same pattern as
    # tests/qemu/phasec.sh). Everything else from the Server
    # edition is installed.
    python3 tools/mkferfs.py \
        --packages shell,hello,args,nettest,dnstest,netlisten,httpd,sh,login,useradd,passwd,ferra-pkg,fw,cron,dhcp,resolve,v6test,httpsd,sshd,fail2ban,cryptotest \
        build/phased/phased.img > build/phased/mkferfs.log
    python3 tests/host/phased-drive.py "$1" \
        --kernel build/feros.elf --disk build/phased/phased.img --port 18099
}

case "${1:-all}" in
    dhcp|dns|ipv6|crypto|https|ssh|fail2ban|acme) gate "$1" ;;
    all) for g in dhcp dns ipv6 crypto https ssh fail2ban acme; do gate "$g"; done ;;
    *) echo "usage: $0 [dhcp|dns|ipv6|crypto|https|ssh|fail2ban|acme|all]" >&2; exit 2 ;;
esac
