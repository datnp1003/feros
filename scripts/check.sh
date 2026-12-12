#!/usr/bin/env python3
"""scripts/check.sh (python) — structural verification of build/feros.elf (F4).

Checks (no execution, no QEMU — the V3.1.md §9.2 structural gate):
  1. ELF64, x86-64, entry == boot_entry symbol, no INTERP.
  2. .text starts at 0x100000; first bytes are the Multiboot2 header:
     magic 0xE85250D6, arch 0, length 24, checksum sums to 0 (mod 2^32),
     end tag (type 0, size 8).
  3. PVH ELF note (QEMU -kernel requires it): a PT_NOTE program
     header covering a .note.Xen section with namesz=4, descsz=4,
     type 18 (XEN_ELFNOTE_PHYS32_ENTRY), name "Xen", desc == boot_entry.
  4. No `syscall` instruction in the disassembly (no Linux syscall
     in a freestanding image); `int $0x80` IS present (F3: the
     syscall instruction, vector 128).
  5. F1: the stub's 64-bit half jumps to the generated Ferra _start
     (the _start wiring decision, F1.md), and the image contains
     exactly two Multiboot2 headers — the stub's (first, length 24)
     and the Ferra --boot one (length 60, inert under both boot
     paths, see kernel/boot.s).
  6. F2: the interrupt stubs and handler exist (isr_0/isr_32/isr_129/
     isr_common/sched_state_ptr/irq_handler/task_trampoline), the
     stub block has the 16-byte stride the Ferra side relies on
     (isr_1 - isr_0 == 16, isr_129 - isr_0 == 49*16), and the
     disassembly contains `lidt`, `sti`, `iretq`, and the yield
     `int $0x81`.
  7. F3: the syscall stub (isr_128, 48*16 from isr_0), the user
     GDT entries (`gdt` symbol), the syscall `int $0x80`, and the
     user-program / syscall-wrapper symbols exist.
  8. F4: the driver IRQ stubs (isr_33 keyboard, isr_36 serial,
     33*16 and 36*16 from isr_0), the driver symbols (serial /
     keyboard / virtio-blk / disk syscalls / timer), the new
     ring-3 programs (user_prog_kbd, user_prog_disk), and the
     16/32-bit port I/O in the disassembly (PCI config space,
     virtio queue registers).
  9. F5: the filesystem / VFS / ELF-loader symbols (FerFS,
     VFS open/read/write/mkdir/list, file syscalls, the new
     ring-3 file program), and the hello program image
     (build/hello.elf: single PT_LOAD at 0x2000000).
Usage: ./scripts/check.sh   (build first with ./scripts/build.sh)
Exit code 0 = all checks pass.
"""
import os
import re
import struct
import subprocess
import sys

os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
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

    # 4. No Linux syscall in the code (F3: `int $0x80` is the
    # syscall instruction and IS expected now — see section 7).
    dis = run(["objdump", "-d", ELF])
    # The real `syscall` instruction is bytes 0f 05; symbol names
    # such as <do_syscall> contain the substring but are not the
    # instruction, so match the instruction encoding, not the text.
    check("no `syscall` instruction in .text",
          re.search(r"[0-9a-f]+:\t0f 05\s+syscall", dis) is None)

    # 5. F1: the stub's 64-bit half jumps to the generated _start
    # (objdump annotates the jump target with the symbol name).
    check("stub 64-bit half jumps to _start",
          re.search(r"jmp\s+[0-9a-f]+\s+<_start>", dis) is not None)
    # Exactly two Multiboot2 headers in the image: the stub's (first,
    # length 24) and the Ferra --boot one (length 60). A third would
    # mean a stray header; one would mean --boot was forgotten.
    with open(ELF, "rb") as f:
        blob = f.read()
    mb_count = blob.count(struct.pack("<I", 0xE85250D6))
    check("two Multiboot2 headers in image (stub + Ferra --boot)",
          mb_count == 2, f"found {mb_count}")

    # 6. F2: interrupt stubs, handler, and scheduler symbols.
    for s in ("isr_0", "isr_32", "isr_129", "isr_common",
              "sched_state_ptr", "irq_handler", "task_trampoline"):
        check(f"symbol {s} present", s in syms,
              f"0x{syms[s]:x}" if s in syms else "missing")
    # The stub block stride the Ferra side relies on
    # (kernel/main.fer isr_stub_addr): every stub is 16 bytes after
    # the previous one; isr_128 is the 49th stub (index 48) and
    # isr_129 the 50th (index 49).
    check("stub stride isr_1 - isr_0 == 16",
          syms.get("isr_1", -1) - syms.get("isr_0", 0) == 16,
          f"isr_0=0x{syms.get('isr_0', 0):x} isr_1=0x{syms.get('isr_1', 0):x}")
    check("stub stride isr_128 - isr_0 == 48*16",
          syms.get("isr_128", -1) - syms.get("isr_0", 0) == 768,
          f"isr_128=0x{syms.get('isr_128', 0):x}")
    check("stub stride isr_129 - isr_0 == 49*16",
          syms.get("isr_129", -1) - syms.get("isr_0", 0) == 784,
          f"isr_129=0x{syms.get('isr_129', 0):x}")
    # The IDT load, interrupt enable, return-from-interrupt, and
    # the yield software interrupt must be present in the code.
    check("`lidt` present in disassembly", "lidt" in dis)
    check("`sti` present in disassembly",
          re.search(r"\bsti\b", dis) is not None)
    check("`iretq` present in disassembly", "iretq" in dis)
    check("yield `int $0x81` present in disassembly",
          "int    $0x81" in dis)

    # 7. F3: syscall stub, user GDT, syscall instruction, and the
    # user-program / syscall-wrapper symbols.
    for s in ("isr_128", "gdt", "user_prog_a", "user_prog_b",
              "user_prog_c", "user_prog_priv", "sys_call",
              "do_syscall", "tss_init", "sched_spawn_user"):
        check(f"symbol {s} present", s in syms,
              f"0x{syms[s]:x}" if s in syms else "missing")
    check("syscall `int $0x80` present in disassembly",
          "int    $0x80" in dis)
    check("`ltr` present in disassembly", "ltr" in dis)

    # 8. F4: driver IRQ stubs, driver symbols, and port I/O.
    for s in ("isr_33", "isr_36", "serial_init", "serial_interrupt",
              "kbd_init", "kbd_decode", "kbd_interrupt", "blk_init",
              "blk_rw", "kern_disk_read", "kern_disk_write",
              "timer_init", "timer_ticks", "user_prog_kbd",
              "user_prog_disk", "sys_disk_read", "sys_disk_write"):
        check(f"symbol {s} present", s in syms,
              f"0x{syms[s]:x}" if s in syms else "missing")
    check("stub stride isr_33 - isr_0 == 33*16",
          syms.get("isr_33", -1) - syms.get("isr_0", 0) == 528,
          f"isr_33=0x{syms.get('isr_33', 0):x}")
    check("stub stride isr_36 - isr_0 == 36*16",
          syms.get("isr_36", -1) - syms.get("isr_0", 0) == 576,
          f"isr_36=0x{syms.get('isr_36', 0):x}")
    # 16-bit and 32-bit port I/O (PCI config space, virtio
    # queue registers) must be present in the code. objdump
    # renders AT&T `in ax, dx` as `in (%dx),%ax`.
    check("16-bit port I/O (`in (%dx),%ax` / `out %ax,(%dx)`) present",
          re.search(r"\bin\s+\(%dx\),%ax\b", dis) is not None
          and re.search(r"\bout\s+%ax,\(%dx\)", dis) is not None)
    check("32-bit port I/O (`in (%dx),%eax` / `out %eax,(%dx)`) present",
          re.search(r"\bin\s+\(%dx\),%eax\b", dis) is not None
          and re.search(r"\bout\s+%eax,\(%dx\)", dis) is not None)

    # 9. F5: filesystem / VFS / ELF-loader symbols, the file
    # syscalls, and the new ring-3 file program.
    for s in ("fs_format", "fs_read", "fs_write", "fs_create",
              "fs_mount_disk", "fs_mount_ramdisk", "vfs_open",
              "vfs_read_fd", "vfs_write_fd", "vfs_close_fd",
              "vfs_mkdir", "vfs_list", "elf_load", "kern_open",
              "kern_close", "kern_mkdir", "kern_list", "sys_open",
              "sys_close", "sys_mkdir", "sys_list",
              "user_prog_file"):
        check(f"symbol {s} present", s in syms,
              f"0x{syms[s]:x}" if s in syms else "missing")
    # The hello program image: a single PT_LOAD at the user load
    # base (0x2000000), so the kernel's ELF loader accepts it.
    if not os.path.exists("build/hello.elf"):
        check("hello.elf exists (run ./scripts/build.sh first)", False, "missing")
    else:
        hello = run(["readelf", "-l", "build/hello.elf"])
        check("hello.elf has one PT_LOAD at 0x2000000",
              hello.count("LOAD") == 1 and "0x0000000002000000" in hello,
              f"LOAD count={hello.count('LOAD')}")
        hentry = [l for l in run(["readelf", "-h", "build/hello.elf"]).splitlines()
                  if "Entry point" in l][0].split()[-1]
        check("hello.elf entry == 0x2000000", hentry == "0x2000000",
              f"entry={hentry}")

    # 10. F6: the args program image: a single PT_LOAD at the user
    # load base (0x2000000), like hello.elf above.
    if not os.path.exists("build/args.elf"):
        check("args.elf exists (run ./scripts/build.sh first)", False, "missing")
    else:
        args = run(["readelf", "-l", "build/args.elf"])
        check("args.elf has one PT_LOAD at 0x2000000",
              args.count("LOAD") == 1 and "0x0000000002000000" in args,
              f"LOAD count={args.count('LOAD')}")
        aentry = [l for l in run(["readelf", "-h", "build/args.elf"]).splitlines()
                  if "Entry point" in l][0].split()[-1]
        check("args.elf entry == 0x2000000", aentry == "0x2000000",
              f"entry={aentry}")

    # 11. F6: shell / exec / wait / FS-lock symbols.
    for s in ("user_shell", "sys_exec", "sys_wait", "serve_exec",
              "serve_wait", "exec_setup_argv", "copy_user_cstr",
              "vfs_lock_try_syscall", "vfs_lock_acquire_main",
              "vfs_lock_release", "sched_free_slot", "task_nop",
              "shell_read_line", "shell_split", "shell_cat",
              "shell_ls", "shell_exec_cmd", "shell_strs_fill"):
        check(f"symbol {s} present", s in syms,
              f"0x{syms[s]:x}" if s in syms else "missing")

    # 12. F7: virtio-net driver + TCP/IP stack + socket syscalls.
    for s in ("net_init", "net_poll", "net_poll_collect",
              "net_rx_collect", "net_rx_process", "net_rx_frame",
              "net_rx_tcp", "net_rx_udp", "net_rx_icmp",
              "net_arp_resolve", "net_arp_lookup", "net_arp_store",
              "net_send_arp", "net_send_arp_locked",
              "net_checksum", "net_sum_raw", "net_fold",
              "net_tcp_send_locked", "net_tcp_ack_locked",
              "net_udp_send_locked", "net_tx_publish_locked",
              "net_retransmit", "net_ping", "net_sock_alloc",
              "net_sock_free", "kern_socket", "kern_connect",
              "kern_send", "kern_recv", "kern_listen", "kern_accept",
              "kern_sock_close"):
        check(f"symbol {s} present", s in syms,
              f"0x{syms[s]:x}" if s in syms else "missing")

    # 13. F7: the nettest / netlisten program images: a single
    # PT_LOAD at 0x2000000, entry 0x2000000 (like args.elf).
    for prog in ("nettest", "netlisten", "dnstest", "httpd"):
        if not os.path.exists(f"build/{prog}.elf"):
            check(f"{prog}.elf exists (run ./scripts/build.sh first)", False,
                  "missing")
            continue
        hdr = run(["readelf", "-l", f"build/{prog}.elf"])
        check(f"{prog}.elf has one PT_LOAD at 0x2000000",
              hdr.count("LOAD") == 1
              and "0x0000000002000000" in hdr,
              f"LOAD count={hdr.count('LOAD')}")
        pentry = [l for l in run(["readelf", "-h",
                  f"build/{prog}.elf"]).splitlines()
                  if "Entry point" in l][0].split()[-1]
        check(f"{prog}.elf entry == 0x2000000", pentry == "0x2000000",
              f"entry={pentry}")

    # 14. F8: httpd — kernel task auto-reap (handler threads must
    # not leak task slots) + the httpd image fits the FerFS max
    # file size (136192 bytes, direct + 2 indirect blocks).
    check("symbol reap_finished_tasks present",
          "reap_finished_tasks" in syms,
          f"0x{syms['reap_finished_tasks']:x}"
          if "reap_finished_tasks" in syms else "missing")
    if os.path.exists("build/httpd.elf"):
        hsize = os.path.getsize("build/httpd.elf")
        check("httpd.elf fits FerFS max file size (136192 bytes)",
              hsize <= 136192, f"{hsize} bytes")

    # 15. Phase E: modern virtio transport + virtio-gpu driver.
    for s in ("virtio_modern_find", "virtio_caps",
              "gpu_init", "gpu_cmd", "gpu_flush_rect", "kern_gpu",
              "input_init", "input_is_tablet", "kern_input",
              "kern_shm", "shm_create_main", "pe_cleanup_task",
              "kern_pipe", "pipe_init", "kern_kill"):
        check(f"symbol {s} present", s in syms,
              f"0x{syms[s]:x}" if s in syms else "missing")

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
