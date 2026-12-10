# boot.s — FerOS F0 boot stub (GNU as syntax).
#
# Answers V3.0.md §10 Q1, option (b): a separate hand-written assembly
# file. The Ferra compiler emits no 32-bit entry stub and no long-mode
# switch, so this stub owns the whole 32-bit half of the boot:
#
#   QEMU -kernel (PVH note entry, 32-bit protected mode, paging off)
#     -> boot_entry (32-bit): build page tables, enable PAE + LME +
#        paging, load the 64-bit GDT, far-jump
#     -> long_mode (64-bit): set segments, save the boot-info
#        pointer, set the stack, call the Ferra kernel (main), halt.
#
# Two boot protocols are supported by this one stub, because the
# loader decides which one it uses and the stub cannot tell them
# apart in a useful way:
#   * Multiboot2 (GRUB / ISO boot, V3.0.md §1.6): the header below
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
#     way (stored to __ferra_boot_info; F0 never reads it).
#   Because PVH entry does not provide the Multiboot2 magic in eax,
#   the stub does NOT check eax: it proceeds unconditionally. A
#   wrong entry is a hang either way, and F0 has no diagnostic
#   channel before the serial port works.
#
# Register contract across the mode switch (V3.0.md §6.2): the
# boot-info pointer arrives in EBX (Multiboot2) or the start_info
# pointer arrives in EBX (PVH). The stub NEVER touches EBX, so it
# arrives in RBX in long mode, where the stub stores it to
# __ferra_boot_info (the Ferra runtime slot) before calling main.
# The generated Ferra _start is bypassed in F0: the stub performs
# _start's duties itself (stack setup, boot-info save, halt loop).
# _start stays in the image as dead code; wiring it in as the 64-bit
# half is F1 work, not F0.
#
# Page tables live at fixed physical addresses 0x1000 (PML4),
# 0x2000 (PDPT), 0x3000 (PD) — free low memory on QEMU (kernel loads
# at 0x100000). One PD maps the first 1 GiB identity-mapped with
# 2 MiB pages, which covers the kernel image, the VGA buffer
# (0xB8000) and the page tables themselves.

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
# Kept for the GRUB/ISO boot path (V3.0.md §10 Q2 fallback). QEMU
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
    # Zero the three page-table pages (0x1000..0x4000).
    mov $0x1000, %edi
    mov $0xC00, %ecx        # 3 pages * 4096 bytes / 4 = 3072 dwords
    xor %eax, %eax
    rep stosl

    # PML4[0] -> PDPT (0x2000), PDPT[0] -> PD (0x3000): present + writable.
    movl $0x2003, (0x1000)
    movl $0x3003, (0x2000)

    # PD[i] = (i * 2 MiB) | 0x83 (present + writable + page-size): identity-map 1 GiB.
    mov $0x3000, %edi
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
    mov $0x1000, %eax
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

# --- 64-bit GDT: null, code (L=1), data ---
    .balign 8
gdt:
    .quad 0x0000000000000000
    .quad 0x00209A0000000000   # code: present, exec/read, long mode
    .quad 0x0000920000000000   # data: present, writable
gdt_end:
gdt_ptr:
    .word gdt_end - gdt - 1
    .long gdt

# --- 64-bit half: segments, boot-info save, stack, call main, halt ---
    .code64
long_mode:
    mov $0x10, %ax
    mov %ax, %ds
    mov %ax, %es
    mov %ax, %fs
    mov %ax, %gs
    mov %ax, %ss
    # RBX still holds the Multiboot2 info pointer (EBX untouched since entry).
    mov %rbx, __ferra_boot_info(%rip)
    mov $__ferra_stack_top, %rsp
    call main
.Lhalt64:
    hlt
    jmp .Lhalt64
