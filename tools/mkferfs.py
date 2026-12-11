#!/usr/bin/env python3
"""mkferfs.py — build a FerFS disk image for the FerOS F5 test.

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

  inode (64 bytes): type u8 @0, mode u8 @1, size u64 @8,
                    direct[10] u32 @16..56, indirect[2] u32 @56..64
  dirent (64 bytes): name[48] @0, inode u32 @48, kind u8 @52
  max file: 10*512 + 2*128*512 = 136,192 bytes

The image holds the FHS tree the kernel also creates at boot
(root, /bin, /etc, /home, /dev, /tmp) and installs the
ring-3 hello program (build/hello.elf) as /bin/hello, so the
kernel's ELF-loader test runs instead of skipping, plus the
F6 args program (build/args.elf) as /bin/args and a test file
/home/readme.txt for the shell's `cat`. /etc/version
is deliberately NOT created here: the kernel writes it on first
boot, proving the kernel-side write works on a pre-built image.

Usage: ./tools/mkferfs.py [image] [hello.elf] [args.elf] [nettest.elf]
       [dnstest.elf] [netlisten.elf] [httpd.elf] [httpd.conf] [wwwdir] [www2dir]
  defaults: build/test-disk.img, build/hello.elf, build/args.elf, build/nettest.elf,
  build/dnstest.elf, build/netlisten.elf, build/httpd.elf, rootfs/etc/httpd.conf,
  rootfs/www, rootfs/www2
Exit code 0 = image written.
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

# Superblock field offsets (u64, little-endian).
SB_TOTAL = 8
SB_INODES = 16
SB_ITABLE = 24
SB_ITABLE_SECTORS = 32
SB_BITMAP = 40
SB_BITMAP_SECTORS = 48
SB_DATA = 56
SB_VERSION = 64
SB_ROOT = 72


class Image:
    """A FerFS image under construction (bytearray + allocator)."""

    def __init__(self, total_sectors):
        self.total = total_sectors
        self.buf = bytearray(total_sectors * SECTOR)
        self.next_block = DATA_START   # next free data sector

    def alloc_block(self):
        """Allocate one data sector (zeroed). Returns its number."""
        sec = self.next_block
        if sec >= self.total:
            raise RuntimeError("mkferfs: image full")
        self.next_block += 1
        return sec

    def write_inode(self, ino, typ, size, direct, indirect=(0, 0)):
        """Write inode `ino` into the inode table."""
        off = (ITABLE_START * SECTOR) + ino * INODE_SIZE
        self.buf[off + 0] = typ
        self.buf[off + 1] = 3          # mode: simple owner read+write
        struct.pack_into("<Q", self.buf, off + 8, size)
        for i, s in enumerate(direct):
            struct.pack_into("<I", self.buf, off + 16 + i * 4, s)
        for i, s in enumerate(indirect):
            struct.pack_into("<I", self.buf, off + 56 + i * 4, s)

    def write_dirent(self, block, slot, name, ino, kind):
        """Write one dirent into directory data block `block`."""
        if len(name) > NAME_MAX:
            raise RuntimeError(f"mkferfs: name too long: {name}")
        off = block * SECTOR + slot * DIRENT_SIZE
        self.buf[off:off + NAME_MAX] = b"\x00" * NAME_MAX
        self.buf[off:off + len(name)] = name.encode()
        struct.pack_into("<I", self.buf, off + 48, ino)
        self.buf[off + 52] = kind

    def make_dir(self, ino, entries):
        """Create a directory inode with `entries` [(name, ino, kind)]."""
        block = self.alloc_block()
        for slot, (name, cino, kind) in enumerate(entries):
            self.write_dirent(block, slot, name, cino, kind)
        self.write_inode(ino, TYPE_DIR, SECTOR, [block])
        return block

    def make_file(self, ino, data):
        """Create a file inode holding `data` (direct + 2 indirect).

        Max file size: (10 + 2*128) * 512 = 136192 bytes, matching
        the kernel's FS_INDIRECT = 2 layout (F5).
        """
        direct = []
        indirect_blocks = [0, 0]
        indirect_entries = [[], []]
        nblocks = (len(data) + SECTOR - 1) // SECTOR
        if nblocks > 10 + 2 * 128:
            raise RuntimeError("mkferfs: file too large (max 136192 bytes)")
        for b in range(nblocks):
            sec = self.alloc_block()
            chunk = data[b * SECTOR:(b + 1) * SECTOR]
            self.buf[sec * SECTOR:sec * SECTOR + len(chunk)] = chunk
            if b < 10:
                direct.append(sec)
            else:
                indirect_entries[(b - 10) // 128].append(sec)
        for which in (0, 1):
            if indirect_entries[which]:
                ib = self.alloc_block()
                indirect_blocks[which] = ib
                for i, sec in enumerate(indirect_entries[which]):
                    struct.pack_into("<I", self.buf,
                                     ib * SECTOR + i * 4, sec)
        direct += [0] * (10 - len(direct))
        self.write_inode(ino, TYPE_FILE, len(data), direct,
                         (indirect_blocks[0], indirect_blocks[1]))

    def finish(self):
        """Superblock + bitmap (allocated and out-of-range bits set)."""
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
        # Bitmap: one bit per data sector; set every bit for a
        # sector that is allocated or past the end of the disk.
        nbits = self.total - DATA_START
        nbytes = (nbits + 7) // 8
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
    image_path = sys.argv[1] if len(sys.argv) > 1 else "build/test-disk.img"
    hello_path = sys.argv[2] if len(sys.argv) > 2 else "build/hello.elf"
    args_path = sys.argv[3] if len(sys.argv) > 3 else "build/args.elf"
    nettest_path = sys.argv[4] if len(sys.argv) > 4 else "build/nettest.elf"
    dnstest_path = sys.argv[5] if len(sys.argv) > 5 else "build/dnstest.elf"
    netlisten_path = sys.argv[6] if len(sys.argv) > 6 else "build/netlisten.elf"
    httpd_path = sys.argv[7] if len(sys.argv) > 7 else "build/httpd.elf"
    httpd_conf_path = sys.argv[8] if len(sys.argv) > 8 else "rootfs/etc/httpd.conf"
    www_dir = sys.argv[9] if len(sys.argv) > 9 else "rootfs/www"
    www2_dir = sys.argv[10] if len(sys.argv) > 10 else "rootfs/www2"
    for p in (hello_path, args_path, nettest_path, dnstest_path,
              netlisten_path, httpd_path, httpd_conf_path):
        if not os.path.exists(p):
            print(f"mkferfs: {p} missing — run ./scripts/build.sh first")
            return 1
    www_files = ["index.html", "style.css", "app.js", "data.json",
                 "hello.txt", "logo.png"]
    for name in www_files:
        p = os.path.join(www_dir, name)
        if not os.path.exists(p):
            print(f"mkferfs: {p} missing")
            return 1
    if not os.path.exists(os.path.join(www2_dir, "index.html")):
        print(f"mkferfs: {os.path.join(www2_dir, 'index.html')} missing")
        return 1
    with open(hello_path, "rb") as f:
        hello = f.read()
    with open(args_path, "rb") as f:
        args = f.read()
    with open(nettest_path, "rb") as f:
        nettest = f.read()
    with open(dnstest_path, "rb") as f:
        dnstest = f.read()
    with open(netlisten_path, "rb") as f:
        netlisten = f.read()
    with open(httpd_path, "rb") as f:
        httpd = f.read()
    with open(httpd_conf_path, "rb") as f:
        httpd_conf = f.read()
    www = {}
    for name in www_files:
        with open(os.path.join(www_dir, name), "rb") as f:
            www[name] = f.read()
    with open(os.path.join(www2_dir, "index.html"), "rb") as f:
        www2_index = f.read()
    readme = b"This file lives on the FerOS disk.\n"

    img = Image(TOTAL_SECTORS)
    # Inodes: 0 root, 1 /bin, 2 /etc, 3 /home, 4 /dev, 5 /tmp,
    # 6 /bin/hello, 7 /bin/args, 8 /home/readme.txt, 9 /bin/nettest,
    # 10 /bin/dnstest, 11 /bin/netlisten, 12 /etc/httpd.conf,
    # 13 /www, 14 /www/index.html, 15 /www/style.css, 16 /www/app.js,
    # 17 /www/data.json, 18 /www/hello.txt, 19 /www/logo.png,
    # 20 /bin/httpd, 21 /www2, 22 /www2/index.html.
    # Files are created first so their data blocks land after the
    # directory blocks in allocation order (the exact order does
    # not matter; the bitmap records it).
    img.make_file(6, hello)
    img.make_file(7, args)
    img.make_file(9, nettest)
    img.make_file(10, dnstest)
    img.make_file(11, netlisten)
    img.make_file(20, httpd)
    img.make_file(12, httpd_conf)
    img.make_file(14, www["index.html"])
    img.make_file(15, www["style.css"])
    img.make_file(16, www["app.js"])
    img.make_file(17, www["data.json"])
    img.make_file(18, www["hello.txt"])
    img.make_file(19, www["logo.png"])
    img.make_file(22, www2_index)
    img.make_file(8, readme)
    img.make_dir(1, [("hello", 6, TYPE_FILE), ("args", 7, TYPE_FILE),
                  ("nettest", 9, TYPE_FILE),
                  ("dnstest", 10, TYPE_FILE),
                  ("netlisten", 11, TYPE_FILE),
                  ("httpd", 20, TYPE_FILE)])  # /bin
    img.make_dir(2, [("httpd.conf", 12, TYPE_FILE)])  # /etc
    img.make_dir(3, [("readme.txt", 8, TYPE_FILE)])  # /home
    img.make_dir(4, [])                          # /dev
    img.make_dir(5, [])                          # /tmp
    img.make_dir(13, [("index.html", 14, TYPE_FILE),
                   ("style.css", 15, TYPE_FILE),
                   ("app.js", 16, TYPE_FILE),
                   ("data.json", 17, TYPE_FILE),
                   ("hello.txt", 18, TYPE_FILE),
                   ("logo.png", 19, TYPE_FILE)])  # /www
    img.make_dir(21, [("index.html", 22, TYPE_FILE)])  # /www2
    img.make_dir(0, [("bin", 1, TYPE_DIR), ("etc", 2, TYPE_DIR),
                     ("home", 3, TYPE_DIR), ("dev", 4, TYPE_DIR),
                     ("tmp", 5, TYPE_DIR), ("www", 13, TYPE_DIR),
                     ("www2", 21, TYPE_DIR)])      # root
    img.finish()
    with open(image_path, "wb") as f:
        f.write(img.buf)
    print(f"mkferfs: wrote {image_path} ({TOTAL_SECTORS} sectors, "
          f"{img.next_block - DATA_START} data blocks used, "
          f"/bin/hello {len(hello)} bytes, /bin/args {len(args)} bytes, "
          f"/bin/nettest {len(nettest)} bytes, "
          f"/bin/dnstest {len(dnstest)} bytes, "
          f"/bin/netlisten {len(netlisten)} bytes, "
          f"/bin/httpd {len(httpd)} bytes, "
          f"/etc/httpd.conf {len(httpd_conf)} bytes, "
          f"/www/logo.png {len(www['logo.png'])} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
