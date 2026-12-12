#!/bin/sh
# tests/qemu/phasec.sh — Phase C (server completeness) gates.
# See PHASE-C.md. Subcommands: services users migrate pkg firewall cron ab all
set -e
cd "$(dirname "$0")/../.."
QEMU="${QEMU:-qemu-system-x86_64}"
for tool in "$QEMU" python3 curl; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "SKIP: $tool not installed"; exit 2
    fi
done
FERRA="${FERRA:-$HOME/workspace/work/ferra-lang/release/ferra-4.5.0-linux-x86_64}"
mkdir -p build/phasec

build_pkg() {  # name — build user/<name>.fer to build/<name>.elf
    "$FERRA" build "user/$1.fer" --target freestanding-x86_64 \
        --emit-asm --output "build/$1" > "build/$1-build.log" 2>&1
    as "build/$1.s" -o "build/$1.o"
    ld -T "user/$1-gnu.ld" "build/$1.o" -o "build/$1.elf" 2>/dev/null
}

gate_services() {
    echo "== Phase C services: supervision + restart policies + logs =="
    ./scripts/build.sh > build/phasec/build.log 2>&1
    build_pkg crashy
    printf 'name=crashy-always\ncommand=/bin/crashy 1 200\nrestart=always\nlog=/var/log/crashy-always.log\nuser=root\n' > build/phasec/crashy-always.svc
    printf 'name=crashy-never\ncommand=/bin/crashy 0 200\nrestart=never\nlog=/var/log/crashy-never.log\nuser=root\n' > build/phasec/crashy-never.svc
    printf 'name=crashy-fail\ncommand=/bin/crashy 3 200\nrestart=on-failure\nlog=/var/log/crashy-fail.log\nuser=root\n' > build/phasec/crashy-fail.svc
    python3 tools/mkferfs.py \
        --packages shell,hello,args,nettest,dnstest,netlisten,httpd,crashy \
        --extra /etc/services/crashy-always.svc=build/phasec/crashy-always.svc \
        --extra /etc/services/crashy-never.svc=build/phasec/crashy-never.svc \
        --extra /etc/services/crashy-fail.svc=build/phasec/crashy-fail.svc \
        build/phasec/services.img > build/phasec/mkferfs.log
    python3 tests/host/phasec-drive.py services \
        --kernel build/feros.elf --disk build/phasec/services.img --port 18090
}

gate_users() {
    echo "== Phase C users: useradd, login, permissions =="
    ./scripts/build.sh > build/phasec/build.log 2>&1
    printf 'TOPSECRET\n' > build/phasec/secret.txt
    printf 'alice note\n' > build/phasec/note.txt
    python3 tools/mkferfs.py \
        --packages shell,hello,args,nettest,dnstest,netlisten,httpd,sh,login,useradd,passwd,ferra-pkg,fw,cron \
        --extra /etc/secret.txt=build/phasec/secret.txt:0:0:600 \
        --extra /home/alice/note.txt=build/phasec/note.txt:1000:1000:600 \
        build/phasec/users.img > build/phasec/mkferfs.log
    python3 tests/host/phasec-drive.py users \
        --kernel build/feros.elf --disk build/phasec/users.img --port 18091
}


gate_migrate() {
    echo "== Argon2id migration: legacy feros1 shadow upgrades on login =="
    ./scripts/build.sh > build/phasec/build.log 2>&1
    # Seed a pre-Argon2id disk: alice/secret1 and
    # root/rootpass1 as feros1 (salted iterated SHA-256,
    # 20000 iterations, fixed salts for reproducibility).
    python3 - <<'PYEOF'
import hashlib
def feros1(pw, salt):
    h = hashlib.sha256(salt + pw).digest()
    for _ in range(19999):
        h = hashlib.sha256(h + salt).digest()
    return h.hex()
salt_a = bytes(range(16))
salt_r = bytes(range(16, 32))
with open("build/phasec/migrate-passwd", "w") as f:
    f.write("root:x:0:0:/root:/bin/sh\n")
    f.write("www:x:80:80:/www:/bin/sh\n")
    f.write("alice:x:1000:1000:/home/alice:/bin/sh\n")
with open("build/phasec/migrate-shadow", "w") as f:
    f.write(f"root:feros1:20000:{salt_r.hex()}:{feros1(b'rootpass1', salt_r)}\n")
    f.write("www:!:0:0\n")
    f.write(f"alice:feros1:20000:{salt_a.hex()}:{feros1(b'secret1', salt_a)}\n")
PYEOF
    python3 tools/mkferfs.py \
        --packages shell,hello,args,nettest,dnstest,netlisten,httpd,sh,login,useradd,passwd,ferra-pkg,fw,cron \
        --extra /etc/passwd=build/phasec/migrate-passwd \
        --extra /etc/shadow=build/phasec/migrate-shadow:0:0:600 \
        build/phasec/migrate.img > build/phasec/mkferfs.log
    python3 tests/host/phasec-drive.py migrate \
        --kernel build/feros.elf --disk build/phasec/migrate.img --port 18096
}

gate_pkg() {
    echo "== Phase C pkg: install/upgrade/remove/list + checksum =="
    ./scripts/build.sh > build/phasec/build.log 2>&1
    printf 'hello2 version 1\n' > build/phasec/hello2-v1.txt
    printf 'hello2 version 2\n' > build/phasec/hello2-v2.txt
    printf 'old file\n' > build/phasec/old.txt
    python3 tools/mkferpkg.py hello2 1.0 build/phasec/hello2-1.ferpkg \
        /bin/hello2=build/hello.elf:755:0:0 \
        /etc/hello2.txt=build/phasec/hello2-v1.txt:644:0:0 \
        /etc/old.txt=build/phasec/old.txt:644:0:0
    python3 tools/mkferpkg.py hello2 2.0 build/phasec/hello2-2.ferpkg \
        /bin/hello2=build/hello.elf:755:0:0 \
        /etc/hello2.txt=build/phasec/hello2-v2.txt:644:0:0
    cp build/phasec/hello2-1.ferpkg build/phasec/bad.ferpkg
    printf 'X' | dd of=build/phasec/bad.ferpkg bs=1 seek=400 conv=notrunc 2>/dev/null
    python3 tools/mkferfs.py \
        --packages shell,hello,args,nettest,dnstest,netlisten,httpd,sh,login,useradd,passwd,ferra-pkg,fw,cron \
        --extra /home/hello2-1.ferpkg=build/phasec/hello2-1.ferpkg \
        --extra /home/hello2-2.ferpkg=build/phasec/hello2-2.ferpkg \
        --extra /home/bad.ferpkg=build/phasec/bad.ferpkg \
        build/phasec/pkg.img > build/phasec/mkferfs.log
    python3 tests/host/phasec-drive.py pkg \
        --kernel build/feros.elf --disk build/phasec/pkg.img --port 18092
}

gate_firewall() {
    echo "== Phase C firewall: default deny, deny/re-allow 80, outbound =="
    ./scripts/build.sh > build/phasec/build.log 2>&1
    python3 tools/mkferfs.py \
        --packages shell,hello,args,nettest,dnstest,netlisten,httpd,sh,login,useradd,passwd,ferra-pkg,fw,cron \
        build/phasec/firewall.img > build/phasec/mkferfs.log
    python3 tests/host/phasec-drive.py firewall \
        --kernel build/feros.elf --disk build/phasec/firewall.img --port 18093
}

gate_cron() {
    echo "== Phase C cron: every-minute job, non-matching job =="
    ./scripts/build.sh > build/phasec/build.log 2>&1
    printf '* * * * * root hello\n0 0 31 2 * root neverjob\n' > build/phasec/crontab
    python3 tools/mkferfs.py \
        --packages shell,hello,args,nettest,dnstest,netlisten,httpd,sh,login,useradd,passwd,ferra-pkg,fw,cron \
        --extra /etc/crontab=build/phasec/crontab \
        build/phasec/cron.img > build/phasec/mkferfs.log
    python3 tests/host/phasec-drive.py cron \
        --kernel build/feros.elf --disk build/phasec/cron.img --port 18094
}

gate_ab() {
    echo "== Phase C A/B: kernel slots, activate, fail, fallback =="
    ./scripts/build.sh > build/phasec/build.log 2>&1
    python3 tools/split-kernel.py build/feros.elf build/phasec/kb
    extras=""
    i=0
    while [ -f "build/phasec/kb$i" ]; do
        extras="$extras --extra /home/kb$i=build/phasec/kb$i"
        i=$((i+1))
    done
    python3 tools/mkferfs.py --slots \
        --packages shell,hello,args,nettest,dnstest,netlisten,httpd,sh,login,useradd,passwd,ferra-pkg,fw,cron \
        $extras \
        build/phasec/ab.img > build/phasec/mkferfs.log
    python3 tests/host/phasec-drive.py ab \
        --kernel build/feros.elf --disk build/phasec/ab.img --port 18095
}

case "${1:-all}" in
    services) gate_services ;;
    users) gate_users ;;
    migrate) gate_migrate ;;
    pkg) gate_pkg ;;
    firewall) gate_firewall ;;
    cron) gate_cron ;;
    ab) gate_ab ;;
    all) gate_services; gate_users; gate_migrate; gate_pkg; gate_firewall; gate_cron; gate_ab ;;
    *) echo "usage: $0 [services|users|migrate|pkg|firewall|cron|ab|all]"; exit 2 ;;
esac
echo "Phase C gate (${1:-all}): PASS"
