#!/usr/bin/env python3
"""mkferfs.py — build a FerFS disk image for FerOS.

Writes an 8 MiB (16384-sector) FerFS image mirroring exactly the
on-disk layout the kernel's fs_format produces (see F5.md and
kernel/main.fer, the FS_* constants):

  sector 0      superblock: magic "FERFS001", geometry, version 1
  sectors 1-15  inode table (120 inodes x 64 bytes)
  sectors 16-17 reserved scratch (the F4 raw-sector tests use
                these; never allocated)
  sectors 18-21 free-space bitmap (bit i <-> sector DATA+i;
                out-of-range bits set, so a clear bit is always
                a usable sector)
  sectors 22-31 unused padding
  sectors 32+   data blocks

  inode (64 bytes): type u8 @0, legacy mode u8 @1, uid u16 @2,
                    gid u16 @4, mode u16 @6 (rwxrwxrwx, Phase C),
                    size u64 @8, direct[10] u32 @16..56,
                    indirect[2] u32 @56..64
  dirent (64 bytes): name[48] @0, inode u32 @48, kind u8 @52
  max file: 10*512 + 2*128*512 = 136,192 bytes
  directory: 8 dirents per 512-byte block, size = blocks*512

The image holds the FHS tree (/, /bin, /etc, /etc/services, /home,
/dev, /tmp, /var, /var/log, /var/lib/ferra-pkg, plus /www + /www2
with httpd), the declared /bin packages (build/<name>.elf), the
Phase C default config (/etc/passwd, /etc/shadow 0600,
/etc/firewall, /etc/crontab, /etc/services/*.svc for httpd/cron),
and /home/readme.txt. /etc/version is deliberately NOT created
here: the kernel writes it on first boot.

Usage: ./tools/mkferfs.py [--packages a,b,c] [--edition-manifest FILE]
       [--extra GUEST_PATH=HOST_FILE[:UID:GID:MODE_OCTAL]]...
       [--builddir DIR]
       [image] [hello.elf] [args.elf] [nettest.elf]
       [dnstest.elf] [netlisten.elf] [httpd.elf] [httpd.conf] [wwwdir] [www2dir]
  Positional paths are the pre-Phase-C interface and still work;
  packages without a positional path are read from
  <builddir>/<name>.elf (default build/). --extra installs an
  arbitrary host file at a guest path (parent directories are
  created), replacing any default file at that path — the Phase C
  QEMU gates use it for service declarations, crontabs and
  package bundles. Exit code 0 = image written.
"""
import os
import struct
import sys

SECTOR = 512
TOTAL_SECTORS = 16384            # 8 MiB
INODE_COUNT = 120
ITABLE_START = 1
ITABLE_SECTORS = 15
BITMAP_START = 18
BITMAP_SECTORS = 4
DATA_START = 32
INODE_SIZE = 64
DIRENT_SIZE = 64
NAME_MAX = 48
TYPE_FILE = 1
TYPE_DIR = 2

SB_TOTAL = 8
SB_INODES = 16
SB_ITABLE = 24
SB_ITABLE_SECTORS = 32
SB_BITMAP = 40
SB_BITMAP_SECTORS = 48
SB_DATA = 56
SB_VERSION = 64
SB_ROOT = 72

# Phase C default account/config files. root and www are locked
# ("!" in shadow = no password login) and there is no
# /etc/setup.conf, so an edition image with the setup package
# runs first-time setup on first boot (docs/SETUP.md); images
# without it keep the recovery-shell/login behaviour.
# www (uid/gid 80) runs httpd.
DEFAULT_PASSWD = (b"root:x:0:0:/root:/bin/sh\n"
                  b"www:x:80:80:/www:/bin/sh\n")
DEFAULT_SHADOW = b"root:!:0:0\nwww:!:0:0\n"
# Default-deny inbound; only httpd's port is open. Reloaded at
# runtime with /bin/fw (SYS_FW_RELOAD) — see PHASE-C.md.
DEFAULT_FIREWALL = b"# FerOS firewall: default deny inbound\nallow tcp 80\n"
DEFAULT_CRONTAB = b"# minute hour dom month dow user command\n"
# Phase D: static network defaults (DHCP overwrites both files).
DEFAULT_RESOLV = b"nameserver 10.0.2.3\n"
DEFAULT_NETCONF = b"ip 10.0.2.15\nmask 255.255.255.0\ngw 10.0.2.2\ndns 10.0.2.3\nlease 0\n"
HTTPD_SVC = (b"name=httpd\ncommand=/bin/httpd\nrestart=always\n"
             b"log=/var/log/httpd.log\nuser=www\nconsole=tee\n")
CRON_SVC = (b"name=cron\ncommand=/bin/cron\nrestart=always\n"
            b"log=/var/log/cron.log\nuser=root\n")
# Phase D services. httpsd runs as www (owns /etc/https for
# its key/cert); sshd and fail2ban run as root (shadow access,
# privilege drop, kernel bans).
HTTPSD_SVC = (b"name=httpsd\ncommand=/bin/httpsd\nrestart=always\n"
              b"log=/var/log/httpsd.log\nuser=www\nconsole=tee\n")
SSHD_SVC = (b"name=sshd\ncommand=/bin/sshd\nrestart=always\n"
            b"log=/var/log/sshd.log\nuser=root\nconsole=tee\n")
FAIL2BAN_SVC = (b"name=fail2ban\ncommand=/bin/fail2ban\nrestart=always\n"
                b"log=/var/log/fail2ban-svc.log\nuser=root\nconsole=tee\n")
# Phase E display server: root (framebuffer/input claims are
# root-only), supervised with restart; it execs the desktop
# shell and gui-apps clients itself.
DISPLAY_SVC = (b"name=display-server\ncommand=/bin/display-server\n"
               b"restart=always\nlog=/var/log/display-server.log\n"
               b"user=root\nconsole=tee\n")
DEFAULT_FAIL2BAN = b"maxretry=3\nfindtime=600\nbantime=600\n"


class Image:
    """A FerFS image under construction (bytearray + allocator)."""

    def __init__(self, total_sectors):
        self.total = total_sectors
        self.buf = bytearray(total_sectors * SECTOR)
        self.next_block = DATA_START

    def alloc_block(self):
        sec = self.next_block
        if sec >= self.total:
            raise RuntimeError("mkferfs: image full")
        self.next_block += 1
        return sec

    def write_inode(self, ino, typ, size, direct, indirect=(0, 0),
                    uid=0, gid=0, mode=0o644):
        off = (ITABLE_START * SECTOR) + ino * INODE_SIZE
        self.buf[off + 0] = typ
        self.buf[off + 1] = 3          # legacy mode: owner read+write
        struct.pack_into("<H", self.buf, off + 2, uid)
        struct.pack_into("<H", self.buf, off + 4, gid)
        struct.pack_into("<H", self.buf, off + 6, mode)
        struct.pack_into("<Q", self.buf, off + 8, size)
        for i, s in enumerate(direct):
            struct.pack_into("<I", self.buf, off + 16 + i * 4, s)
        for i, s in enumerate(indirect):
            struct.pack_into("<I", self.buf, off + 56 + i * 4, s)

    def write_dirent(self, block, slot, name, ino, kind):
        encoded = name.encode()
        if len(encoded) > NAME_MAX:
            raise RuntimeError(f"mkferfs: name too long: {name}")
        off = block * SECTOR + slot * DIRENT_SIZE
        self.buf[off:off + NAME_MAX] = b"\x00" * NAME_MAX
        # Byte length, not character count: a UTF-8 name
        # (e.g. the Vietnamese sample) assigned with a
        # character-length slice would grow the image.
        self.buf[off:off + len(encoded)] = encoded
        struct.pack_into("<I", self.buf, off + 48, ino)
        self.buf[off + 52] = kind

    def make_dir(self, ino, entries, uid=0, gid=0, mode=0o755):
        # Directories span as many 512-byte blocks as needed
        # (8 dirents each); the kernel scans by inode size.
        per = SECTOR // DIRENT_SIZE
        nblocks = max(1, (len(entries) + per - 1) // per)
        if nblocks > 10:
            raise RuntimeError(f"mkferfs: directory inode {ino} too big")
        blocks = [self.alloc_block() for _ in range(nblocks)]
        for slot, (name, cino, kind) in enumerate(entries):
            self.write_dirent(blocks[slot // per], slot % per,
                              name, cino, kind)
        self.write_inode(ino, TYPE_DIR, SECTOR * nblocks, blocks,
                         uid=uid, gid=gid, mode=mode)
        return blocks[0]

    def make_file(self, ino, data, uid=0, gid=0, mode=0o644):
        # Layout: 10 direct blocks, indirect[0] = 128 entries,
        # indirect[1] = 128 entries. Phase D chained extension:
        # when a file needs more than 10+128+128 blocks,
        # indirect[1] entry 127 points to a chain block instead
        # of data; each chain block holds 127 data entries and
        # entry 127 points to the next chain block (0 = last).
        # Files that fit the old layout are byte-identical to
        # before. Max: 10+128+127+8*127 = 1281 blocks
        # (655872 bytes).
        nblocks = (len(data) + SECTOR - 1) // SECTOR
        if nblocks > 10 + 128 + 127 + 8 * 127:
            raise RuntimeError("mkferfs: file too large (max 655872 bytes)")
        secs = []
        for b in range(nblocks):
            sec = self.alloc_block()
            chunk = data[b * SECTOR:(b + 1) * SECTOR]
            self.buf[sec * SECTOR:sec * SECTOR + len(chunk)] = chunk
            secs.append(sec)
        direct = secs[:10] + [0] * (10 - min(10, len(secs)))
        rest = secs[10:]
        indirect_blocks = [0, 0]
        if rest:
            ib = self.alloc_block()
            indirect_blocks[0] = ib
            for i, sec in enumerate(rest[:128]):
                struct.pack_into("<I", self.buf, ib * SECTOR + i * 4, sec)
            rest = rest[128:]
        if rest:
            ib = self.alloc_block()
            indirect_blocks[1] = ib
            if len(rest) <= 127:
                for i, sec in enumerate(rest):
                    struct.pack_into("<I", self.buf,
                                     ib * SECTOR + i * 4, sec)
            else:
                for i, sec in enumerate(rest[:127]):
                    struct.pack_into("<I", self.buf,
                                     ib * SECTOR + i * 4, sec)
                rest = rest[127:]
                prev_chain_entry_off = ib * SECTOR + 127 * 4
                while rest:
                    chain = self.alloc_block()
                    struct.pack_into("<I", self.buf,
                                     prev_chain_entry_off, chain)
                    for i, sec in enumerate(rest[:127]):
                        struct.pack_into("<I", self.buf,
                                         chain * SECTOR + i * 4, sec)
                    rest = rest[127:]
                    prev_chain_entry_off = chain * SECTOR + 127 * 4
        self.write_inode(ino, TYPE_FILE, len(data), direct,
                         (indirect_blocks[0], indirect_blocks[1]),
                         uid=uid, gid=gid, mode=mode)

    def finish(self):
        sb = 0
        self.buf[sb:sb + 8] = b"FERFS001"
        struct.pack_into("<Q", self.buf, sb + SB_TOTAL, self.total)
        struct.pack_into("<Q", self.buf, sb + SB_INODES, INODE_COUNT)
        struct.pack_into("<Q", self.buf, sb + SB_ITABLE, ITABLE_START)
        struct.pack_into("<Q", self.buf, sb + SB_ITABLE_SECTORS, ITABLE_SECTORS)
        struct.pack_into("<Q", self.buf, sb + SB_BITMAP, BITMAP_START)
        struct.pack_into("<Q", self.buf, sb + SB_BITMAP_SECTORS, BITMAP_SECTORS)
        struct.pack_into("<Q", self.buf, sb + SB_DATA, DATA_START)
        struct.pack_into("<Q", self.buf, sb + SB_VERSION, 1)
        struct.pack_into("<Q", self.buf, sb + SB_ROOT, 0)
        nbits = self.total - DATA_START
        bitmap = bytearray(BITMAP_SECTORS * SECTOR)
        for bit in range(nbits):
            sec = DATA_START + bit
            if sec < self.next_block:
                bitmap[bit // 8] |= 1 << (bit % 8)
        for bit in range(nbits, BITMAP_SECTORS * SECTOR * 8):
            bitmap[bit // 8] |= 1 << (bit % 8)
        base = BITMAP_START * SECTOR
        self.buf[base:base + len(bitmap)] = bitmap


def main():
    argv = sys.argv[1:]
    packages = None
    manifest_path = None
    extras = []
    builddir = "build"
    slots = False
    pos = []
    i = 0
    while i < len(argv):
        if argv[i] == "--packages" and i + 1 < len(argv):
            packages = [p for p in argv[i + 1].split(",") if p]
            i += 2
        elif argv[i] == "--edition-manifest" and i + 1 < len(argv):
            manifest_path = argv[i + 1]
            i += 2
        elif argv[i] == "--extra" and i + 1 < len(argv):
            extras.append(argv[i + 1])
            i += 2
        elif argv[i] == "--slots":
            slots = True
            i += 1
        elif argv[i] == "--builddir" and i + 1 < len(argv):
            builddir = argv[i + 1]
            i += 2
        elif argv[i].startswith("--"):
            print(f"mkferfs: unknown option {argv[i]}")
            return 1
        else:
            pos.append(argv[i])
            i += 1
    if packages is None:
        packages = ["hello", "args", "nettest", "dnstest",
                    "netlisten", "httpd"]
    packages = [p for p in packages if p != "shell"]

    def arg(n, default):
        return pos[n] if len(pos) > n else default

    image_path = arg(0, "build/test-disk.img")
    elf_paths = {
        "hello": arg(1, "build/hello.elf"),
        "args": arg(2, "build/args.elf"),
        "nettest": arg(3, "build/nettest.elf"),
        "dnstest": arg(4, "build/dnstest.elf"),
        "netlisten": arg(5, "build/netlisten.elf"),
        "httpd": arg(6, "build/httpd.elf"),
    }
    httpd_conf_path = arg(7, "rootfs/etc/httpd.conf")
    www_dir = arg(8, "rootfs/www")
    www2_dir = arg(9, "rootfs/www2")

    # Tree model: dirs = {path: (uid, gid, mode)},
    # files = {path: (data, uid, gid, mode)}. Paths are absolute
    # guest paths without trailing slash; "/" is the root.
    dirs = {"/": (0, 0, 0o755)}
    files = {}

    def ensure_dir(path, uid=0, gid=0, mode=0o755):
        if path in ("", "/"):
            return
        parent = path.rsplit("/", 1)[0] or "/"
        ensure_dir(parent)
        if path not in dirs:
            dirs[path] = (uid, gid, mode)

    def add_file(path, data, uid=0, gid=0, mode=0o644):
        ensure_dir(path.rsplit("/", 1)[0] or "/")
        files[path] = (data, uid, gid, mode)

    for d in ("/bin", "/etc", "/etc/services", "/home", "/dev",
              "/tmp", "/var", "/var/log", "/var/lib",
              "/var/lib/ferra-pkg", "/boot"):
        ensure_dir(d)
    # /tmp world-writable (sticky bit not modelled); /var/log
    # root-owned, group-readable for service logs.
    dirs["/tmp"] = (0, 0, 0o777)
    dirs["/var/log"] = (0, 0, 0o750)

    pkg_sizes = {}
    for p in packages:
        path = elf_paths.get(p, os.path.join(builddir, f"{p}.elf"))
        if not os.path.exists(path):
            print(f"mkferfs: {path} missing — run ./scripts/build.sh first")
            return 1
        with open(path, "rb") as f:
            data = f.read()
        pkg_sizes[p] = len(data)
        add_file(f"/bin/{p}", data, 0, 0, 0o755)
    if "httpd" in packages:
        if not os.path.exists(httpd_conf_path):
            print(f"mkferfs: {httpd_conf_path} missing")
            return 1
        with open(httpd_conf_path, "rb") as f:
            conf = f.read()
        add_file("/etc/httpd.conf", conf)
        # The default firewall allows the httpd port from the
        # config (default deny otherwise, Phase C).
        for line in conf.decode(errors="replace").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] == "port" and parts[1].isdigit():
                globals()["DEFAULT_FIREWALL"] = (
                    b"# FerOS firewall: default deny inbound\nallow tcp "
                    + parts[1].encode() + b"\n")
        add_file("/etc/services/httpd.svc", HTTPD_SVC)
        for name in ["index.html", "style.css", "app.js", "data.json",
                     "hello.txt", "logo.png"]:
            p = os.path.join(www_dir, name)
            if not os.path.exists(p):
                print(f"mkferfs: {p} missing")
                return 1
            with open(p, "rb") as f:
                add_file(f"/www/{name}", f.read(), 80, 80, 0o644)
        p = os.path.join(www2_dir, "index.html")
        if not os.path.exists(p):
            print(f"mkferfs: {p} missing")
            return 1
        with open(p, "rb") as f:
            add_file("/www2/index.html", f.read(), 80, 80, 0o644)
    if "cron" in packages:
        add_file("/etc/services/cron.svc", CRON_SVC)
    if "httpsd" in packages:
        add_file("/etc/services/httpsd.svc", HTTPSD_SVC)
        ensure_dir("/etc/https", 80, 80, 0o700)
    if "sshd" in packages:
        add_file("/etc/services/sshd.svc", SSHD_SVC)
        ensure_dir("/etc/ssh", 0, 0, 0o700)
    if "display-server" in packages:
        add_file("/etc/services/display-server.svc", DISPLAY_SVC)
    if "desktop" in packages:
        # Desktop assets (wallpaper + icons) from rootfs/share/feros.
        share_dir = os.path.join(os.path.dirname(
            os.path.abspath(www_dir)), "share", "feros")
        ensure_dir("/share", 0, 0, 0o755)
        ensure_dir("/share/feros", 0, 0, 0o755)
        if os.path.isdir(share_dir):
            for name in sorted(os.listdir(share_dir)):
                with open(os.path.join(share_dir, name), "rb") as f:
                    add_file(f"/share/feros/{name}", f.read(),
                             0, 0, 0o644)
    if "fail2ban" in packages:
        add_file("/etc/services/fail2ban.svc", FAIL2BAN_SVC)
        add_file("/etc/fail2ban.conf", DEFAULT_FAIL2BAN)
    if "httpd" in packages:
        # ACME HTTP-01 challenge tokens are served from here.
        ensure_dir("/www/.well-known", 80, 80, 0o755)
        ensure_dir("/www/.well-known/acme-challenge", 80, 80, 0o755)
        add_file("/www/.well-known/acme-challenge/test-token",
                 b"feros-acme-http01-test\n", 80, 80, 0o644)
    if manifest_path is not None:
        if not os.path.exists(manifest_path):
            print(f"mkferfs: {manifest_path} missing")
            return 1
        with open(manifest_path, "rb") as f:
            add_file("/etc/edition", f.read())
    # Phase C defaults (always present; --extra can replace).
    add_file("/etc/passwd", DEFAULT_PASSWD, 0, 0, 0o644)
    add_file("/etc/shadow", DEFAULT_SHADOW, 0, 0, 0o600)
    fw = DEFAULT_FIREWALL
    if "httpsd" in packages:
        fw += b"allow tcp 443\n"
    if "sshd" in packages:
        fw += b"allow tcp 22\n"
    add_file("/etc/firewall", fw, 0, 0, 0o644)
    add_file("/var/log/auth.log", b"", 0, 0, 0o600)
    add_file("/etc/crontab", DEFAULT_CRONTAB, 0, 0, 0o644)
    add_file("/etc/resolv.conf", DEFAULT_RESOLV, 0, 0, 0o644)
    add_file("/etc/net.conf", DEFAULT_NETCONF, 0, 0, 0o644)
    add_file("/home/readme.txt", b"This file lives on the FerOS disk.\n")
    # Vietnamese rendering sample: a UTF-8 filename + content in
    # /home, so Files shows precomposed diacritics out of the box
    # (rendering only; no Telex/VNI input method yet -- see
    # docs/DESKTOP-UI.md).  NFC, like the Inter atlas charset.
    add_file("/home/Ti\u1ebfng Vi\u1ec7t.txt",
             ("Ti\u1ebfng Vi\u1ec7t tr\u00ean FerOS: "
              "\u0111\u1ee7 d\u1ea5u, \u01b0\u01a1\u00e2\u00ea\u00f4"
              "\u0111.\n"
              "UTF-8 rendering sample (no input method yet).\n"
              ).encode("utf-8"))
    # A/B boot state, fixed 128 bytes (see PHASE-C.md).
    boot_conf = b"active=a\nbooted=a\ntries=0\n"
    boot_conf += b"#" * (128 - len(boot_conf))
    add_file("/boot/boot.conf", boot_conf)

    for spec in extras:
        # GUEST=HOST[:UID:GID:MODE]
        if "=" not in spec:
            print(f"mkferfs: --extra wants GUEST=HOST[:UID:GID:MODE], "
                  f"got {spec}")
            return 1
        guest, rest = spec.split("=", 1)
        parts = rest.rsplit(":", 3)
        uid, gid, mode = 0, 0, 0o644
        host = rest
        if len(parts) == 4 and all(x.isdigit() for x in parts[1:]):
            host = parts[0]
            uid, gid = int(parts[1]), int(parts[2])
            mode = int(parts[3], 8)
        if not guest.startswith("/"):
            print(f"mkferfs: --extra guest path must be absolute: {guest}")
            return 1
        if not os.path.exists(host):
            print(f"mkferfs: --extra host file missing: {host}")
            return 1
        with open(host, "rb") as f:
            add_file(guest, f.read(), uid, gid, mode)

    # Assign inodes: root 0, then directories, then files.
    dir_paths = sorted(dirs, key=lambda p: (p.count("/"), p))
    dir_ino = {"/": 0}
    next_ino = 1
    for d in dir_paths:
        if d == "/":
            continue
        dir_ino[d] = next_ino
        next_ino += 1
    file_ino = {}
    for path in sorted(files):
        file_ino[path] = next_ino
        next_ino += 1
    if next_ino > INODE_COUNT:
        print(f"mkferfs: too many files ({next_ino} inodes > {INODE_COUNT})")
        return 1

    img = Image(TOTAL_SECTORS)
    for path, (data, uid, gid, mode) in files.items():
        img.make_file(file_ino[path], data, uid, gid, mode)
    for d in dir_paths:
        entries = []
        for sub in dir_paths:
            if sub != d and (sub.rsplit("/", 1)[0] or "/") == d:
                entries.append((sub.rsplit("/", 1)[1],
                                dir_ino[sub], TYPE_DIR))
        for path in sorted(files):
            if (path.rsplit("/", 1)[0] or "/") == d:
                entries.append((path.rsplit("/", 1)[1],
                                file_ino[path], TYPE_FILE))
        uid, gid, mode = dirs[d]
        try:
            img.make_dir(dir_ino[d], entries, uid, gid, mode)
        except RuntimeError as e:
            print(f"mkferfs: {e} (directory {d})")
            return 1
    img.finish()
    with open(image_path, "wb") as f:
        f.write(img.buf)
        if slots:
            # A/B kernel slots after the FerFS volume: slot A at
            # sector 16384, slot B at 18432, 2048 sectors each.
            f.write(b"\x00" * (4096 * SECTOR))
    sizes = ", ".join(f"/bin/{p} {pkg_sizes[p]} bytes" for p in packages)
    print(f"mkferfs: wrote {image_path} ({TOTAL_SECTORS} sectors, "
          f"{img.next_block - DATA_START} data blocks used, "
          f"packages: {','.join(packages) if packages else '(none)'}"
          + (f", {sizes}" if sizes else "") + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
