# boot.s — FerOS F1 boot stub (GNU as syntax).
#
# The 32-bit half of the boot only. The Ferra compiler emits no
# 32-bit entry stub and no long-mode switch, so this stub owns the
# 32-bit half:
#
#   QEMU -kernel (PVH note entry, 32-bit protected mode, paging off)
#     -> boot_entry (32-bit): build page tables, enable PAE + LME +
#        paging, load the 64-bit GDT, far-jump
#     -> long_mode (64-bit): set segments, jump to the generated
#        Ferra _start (the 64-bit half: stack, boot-info save,
#        call main, halt — V3.1.md §6.2).
#
# F1 change (F0 open item, closed here): the generated Ferra _start
# is WIRED IN as the 64-bit half. The stub no longer sets the stack,
# no longer saves the boot-info pointer, and no longer calls main
# itself — _start does all three (built with --boot multiboot2, so
# _start saves %rbx to __ferra_boot_info; the stub must not touch
# %rbx/EBX across the switch). Rationale: one owner for the 64-bit
# setup (the compiler-generated runtime, covered by the compiler's
# own tests) instead of hand-written asm duplicating it. Cost: the
# Ferra --boot header is a second Multiboot2 header in the image
# (after the stub's); it is inert — QEMU -kernel uses the PVH note,
# GRUB takes the first header it finds (the stub's, which has no
# entry tag, so the ELF entry boot_entry is used). See F1.md.
#
# Two boot protocols are supported by this one stub, because the
# loader decides which one it uses and the stub cannot tell them
# apart in a useful way:
#   * Multiboot2 (GRUB / ISO boot, V3.1.md §1.6): the header below
#     is the Multiboot2 header; eax holds 0x36d76289 and ebx the
#     info pointer. This is the GRUB path; QEMU -kernel does NOT
#     take it for ELF files (see the PVH note below).
#   * PVH (QEMU -kernel, x86): QEMU 8.2's -kernel on an ELF file
#     takes the PVH path only — it scans PT_NOTE program headers
#     for the Xen note type 18 (XEN_ELFNOTE_PHYS32_ENTRY) and
#     errors with "Error loading uncompressed kernel without PVH
#     ELF Note" when there is none. It does NOT scan for the
#     Multiboot2 header. So this file also emits a .note.Xen
#     section (type 18, value = boot_entry), and kernel/linker.ld
#     puts it in a PT_NOTE segment. PVH enters in 32-bit protected
#     mode with paging off and ebx = start_info pointer, the same
#     environment as Multiboot2 entry; the stub treats ebx the same
#     way (it arrives in %rbx in long mode, untouched, and _start
#     stores it to __ferra_boot_info; F1 reads the memory map from
#     it via ferra_boot_info()).
#   Because PVH entry does not provide the Multiboot2 magic in eax,
#   the stub does NOT check eax: it proceeds unconditionally. A
#   wrong entry is a hang either way, and F1 has no diagnostic
#   channel before the serial port works.
#
# Register contract across the mode switch (V3.1.md §6.2): the
# boot-info pointer arrives in EBX (Multiboot2) or the start_info
# pointer arrives in EBX (PVH). The stub NEVER touches EBX, so it
# arrives in RBX in long mode, where the generated _start stores it
# to __ferra_boot_info before calling main.
#
# Page tables live at fixed physical addresses 0x10000 (PML4),
# 0x11000 (PDPT), 0x12000 (PD) — free low memory on QEMU (kernel loads
# at 0x100000). F1 moved them here from 0x1000/0x2000/0x3000: QEMU
# 8.2's -kernel (PVH) places its hvm_start_info struct at 0x21e0,
# inside the old table range, and the F0 stub zeroed it before the
# kernel could read the memory map. One PD maps the first 1 GiB
# identity-mapped with 2 MiB pages, which covers the kernel image,
# the VGA buffer (0xB8000) and the page tables themselves. The
# kernel replaces these tables with its own (kernel/main.fer,
# pt_init: 4 KiB pages below 1 GiB, 2 MiB large pages above it up
# to the 16 GiB MAX_MAP cap since Phase A) once the page
# allocator runs; the stub tables only have to survive until
# then, so they still map only the first 1 GiB.

    .section .text.boot, "ax"
    .code32
    .balign 8

# --- PVH ELF note: Xen note type 18 names the 32-bit entry point.
# QEMU -kernel (x86) requires this; without it the load fails.
# (The section type must be SHT_NOTE; the linker script puts it
# in a PT_NOTE program header. See kernel/linker.ld.) ---
    .section .note.Xen, "a", @note
    .balign 4
    .long 4                 # namesz: "Xen" + NUL
    .long 4                 # descsz: one 32-bit entry address
    .long 18                # type: XEN_ELFNOTE_PHYS32_ENTRY
    .asciz "Xen"
    .long boot_entry        # desc: 32-bit entry point

    .section .text.boot, "ax"

# --- Multiboot2 header (must be 8-byte aligned, in the first 8 KiB) ---
# Kept for the GRUB/ISO boot path (V3.1.md §10 Q2 fallback). QEMU
# -kernel ignores it for ELF files; GRUB uses it.
    .globl __ferra_mb_header
__ferra_mb_header:
    .long 0xE85250D6        # magic
    .long 0                 # architecture: i386 (protected mode)
    .long 24                # header length (magic+arch+length+checksum+end tag)
    .long -(0xE85250D6 + 24) # checksum: magic+arch+length+checksum == 0 (mod 2^32)
    .word 0                 # end tag: type 0
    .word 0                 # end tag: flags 0
    .long 8                 # end tag: size 8

# --- 32-bit entry: bootloader jumps here with ebx=info/start_info pointer ---
    .globl boot_entry
boot_entry:
    cli
    # No eax magic check: PVH entry does not provide the Multiboot2
    # magic, and the stub proceeds identically for both protocols.
    # Zero the three page-table pages (0x10000..0x13000).
    mov $0x10000, %edi
    mov $0xC00, %ecx        # 3 pages * 4096 bytes / 4 = 3072 dwords
    xor %eax, %eax
    rep stosl

    # PML4[0] -> PDPT (0x11000), PDPT[0] -> PD (0x12000): present + writable.
    movl $0x11003, (0x10000)
    movl $0x12003, (0x11000)

    # PD[i] = (i * 2 MiB) | 0x83 (present + writable + page-size): identity-map 1 GiB.
    mov $0x12000, %edi
    mov $0x0, %eax
    mov $512, %ecx
.Lpd_loop:
    mov %eax, %edx
    or $0x83, %edx
    mov %edx, (%edi)
    add $0x8, %edi
    add $0x200000, %eax
    loop .Lpd_loop

    # CR3 = PML4; enable PAE (CR4 bit 5); enable LME (EFER bit 8); enable paging (CR0 bit 31).
    mov $0x10000, %eax
    mov %eax, %cr3
    mov %cr4, %eax
    or $0x20, %eax
    mov %eax, %cr4
    mov $0xC0000080, %ecx   # EFER MSR
    rdmsr
    or $0x100, %eax         # LME
    wrmsr
    mov %cr0, %eax
    or $0x80000000, %eax
    mov %eax, %cr0

    # Load the 64-bit GDT and far-jump into long mode. EBX is untouched.
    lgdt (gdt_ptr)
    ljmp $0x08, $long_mode

.Lhang32:
    hlt
    jmp .Lhang32

# --- 64-bit GDT: null, code (L=1), data, user data, user code, TSS ---
# F3: user segments (DPL 3) for ring-3 programs, and a 16-byte
# TSS descriptor slot (selector 0x28) filled in by the Ferra
# kernel at boot (tss_init): the TSS holds rsp0, the kernel
# stack the CPU switches to on a ring-3 -> ring-0 transition
# (int 0x80 / fault). The descriptor is zero here (not present)
# until the kernel writes it and executes ltr.
    .balign 8
    .globl gdt
gdt:
    .quad 0x0000000000000000
    .quad 0x00209A0000000000   # code: present, exec/read, long mode
    .quad 0x0000920000000000   # data: present, writable
    .quad 0x0000F20000000000   # user data (0x18): present, DPL 3, writable
    .quad 0x0020FA0000000000   # user code (0x20): present, DPL 3, exec/read, long mode
    .quad 0x0000000000000000   # TSS descriptor low (0x28), filled in by tss_init
    .quad 0x0000000000000000   # TSS descriptor high, filled in by tss_init
gdt_end:
gdt_ptr:
    .word gdt_end - gdt - 1
    .long gdt

# --- 64-bit half: segments, then hand over to the generated _start ---
# _start (Ferra runtime, built with --boot multiboot2) sets the stack
# (__ferra_stack_top), stores %rbx to __ferra_boot_info, calls main,
# and halts if main ever returns. The stub does none of that any more.
    .code64
long_mode:
    mov $0x10, %ax
    mov %ax, %ds
    mov %ax, %es
    mov %ax, %fs
    mov %ax, %gs
    mov %ax, %ss
    # RBX still holds the Multiboot2 info / PVH start_info pointer
    # (EBX untouched since entry); _start saves it.
    jmp _start
.Lhang64:
    hlt
    jmp .Lhang64
