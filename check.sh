#!/usr/bin/env python3
"""check.sh (python) — structural verification of build/feros.elf (F0).

Checks (no execution, no QEMU — the V3.0.md §9.2 structural gate):
  1. ELF64, x86-64, entry == boot_entry symbol, no INTERP.
  2. .text starts at 0x100000; first bytes are the Multiboot2 header:
     magic 0xE85250D6, arch 0, length 24, checksum sums to 0 (mod 2^32),
     end tag (type 0, size 8).
  3. PVH ELF note (QEMU -kernel requires it): a PT_NOTE program
     header covering a .note.Xen section with namesz=4, descsz=4,
     type 18 (XEN_ELFNOTE_PHYS32_ENTRY), name "Xen", desc == boot_entry.
  4. No `syscall` instruction in the disassembly (no Linux syscall
     in a freestanding image) and no `int 0x80`.
Usage: ./check.sh   (from the repo root; build first with ./build.sh)
Exit code 0 = all checks pass.
"""
import re
import struct
import subprocess
import sys

ELF = "build/feros.elf"


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"FAIL: command failed: {' '.join(cmd)}\n{r.stderr}")
        sys.exit(1)
    return r.stdout


def main():
    fails = []

    def check(name, ok, detail=""):
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))
        if not ok:
            fails.append(name)

    # 1. ELF header
    hdr = run(["readelf", "-h", ELF])
    check("ELF64 x86-64 EXEC", "Class:                             ELF64" in hdr
          and "Machine:                           Advanced Micro Devices X86-64" in hdr
          and "Type:                              EXEC" in hdr)
    ph = run(["readelf", "-l", ELF])
    check("no INTERP segment", "INTERP" not in ph)
    entry = int([l for l in hdr.splitlines() if "Entry point" in l][0].split()[-1], 16)

    syms = {}
    for line in run(["readelf", "-s", ELF]).splitlines():
        parts = line.split()
        if len(parts) >= 8 and parts[3] in ("FUNC", "NOTYPE", "OBJECT"):
            try:
                syms[parts[7]] = int(parts[1], 16)
            except ValueError:
                pass
    check("entry == boot_entry", entry == syms.get("boot_entry", -1),
          f"entry=0x{entry:x} boot_entry=0x{syms.get('boot_entry', 0):x}")
    for s in ("boot_entry", "main", "_start", "__ferra_boot_info",
              "__ferra_stack_top", "__ferra_heap_start", "__ferra_heap_end"):
        check(f"symbol {s} present", s in syms,
              f"0x{syms[s]:x}" if s in syms else "missing")

    # 2. Multiboot2 header at the start of .text
    secs = {}
    for line in run(["readelf", "-S", ELF]).splitlines():
        m = re.match(r"\s*\[\s*\d+\]\s+(\.\S+)\s+(\S+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)", line)
        if m:
            secs[m.group(1)] = (int(m.group(3), 16), int(m.group(4), 16), 0)
    text_addr, text_off, _ = secs[".text"]
    check(".text at 0x100000", text_addr == 0x100000, f"0x{text_addr:x}")
    with open(ELF, "rb") as f:
        f.seek(text_off)
        mb = f.read(24)
    magic, arch, length, cksum = struct.unpack("<IIII", mb[:16])
    etype, eflags, esize = struct.unpack("<HHI", mb[16:24])
    check("Multiboot2 magic 0xE85250D6", magic == 0xE85250D6, f"0x{magic:08x}")
    check("Multiboot2 arch 0, length 24", arch == 0 and length == 24,
          f"arch={arch} length={length}")
    check("Multiboot2 checksum sums to 0",
          (magic + arch + length + cksum) & 0xFFFFFFFF == 0)
    check("Multiboot2 end tag (type 0, size 8)",
          etype == 0 and eflags == 0 and esize == 8)

    # 3. PVH ELF note (QEMU -kernel requires it): PT_NOTE present,
    #    Xen note type 18, desc == boot_entry.
    ph = run(["readelf", "-l", ELF])
    check("PT_NOTE program header present", "NOTE" in ph)
    note_sec = secs.get(".note.Xen")
    if note_sec is None:
        check(".note.Xen section present", False, "missing")
    else:
        _, note_off, _ = note_sec
        with open(ELF, "rb") as f:
            f.seek(note_off)
            nb = f.read(16)
            namesz, descsz, ntype = struct.unpack("<III", nb[:12])
            name = nb[12:16]
            desc = struct.unpack("<I", f.read(4))[0]
        check("PVH note namesz=4 descsz=4 type=18 name=Xen",
              namesz == 4 and descsz == 4 and ntype == 18 and name == b"Xen\0",
              f"namesz={namesz} descsz={descsz} type={ntype} name={name!r}")
        check("PVH note entry == boot_entry", desc == syms.get("boot_entry", -1),
              f"0x{desc:x}")

    # 4. No Linux syscall in the code
    dis = run(["objdump", "-d", ELF])
    check("no `syscall` instruction in .text", "syscall" not in dis)
    check("no `int $0x80` in .text", "int    $0x80" not in dis)

    print()
    if fails:
        print(f"FAILED: {len(fails)} check(s): {', '.join(fails)}")
        sys.exit(1)
    print("All structural checks passed.")
    print(f"Image: entry=0x{entry:x} boot_entry=0x{syms['boot_entry']:x} "
          f"main=0x{syms['main']:x} _start=0x{syms['_start']:x} "
          f"stack_top=0x{syms['__ferra_stack_top']:x}")


if __name__ == "__main__":
    main()
