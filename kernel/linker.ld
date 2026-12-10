/* feros.ld — GNU ld script for the FerOS F0 kernel image.
 *
 * Layout: .text at 0x100000, the stub's .text.boot first (so the
 * Multiboot2 header is the first bytes of the image), then the
 * Ferra code (.text), then .rodata, .data, .bss. The entry point
 * is boot_entry (the 32-bit stub), not _start — the stub switches
 * to long mode and calls the Ferra main itself (see kernel/boot.s).
 *
 * Program headers: one RWE PT_LOAD for everything loadable, plus
 * a PT_NOTE for the .note.Xen section. The PT_NOTE is required:
 * QEMU 8.2's -kernel on an x86 ELF takes the PVH path and scans
 * PT_NOTE program headers for the Xen note type 18
 * (XEN_ELFNOTE_PHYS32_ENTRY); without it the load fails with
 * "Error loading uncompressed kernel without PVH ELF Note".
 * QEMU -kernel loads the ELF program headers; with no Multiboot2
 * address/entry tags, the entry comes from the ELF header.
 */
ENTRY(boot_entry)

PHDRS {
  text PT_LOAD FLAGS(7);
  note PT_NOTE;
}

SECTIONS {
  . = 0x100000;

  .text : {
    *(.text.boot)
    *(.text)
    *(.text.*)
  } :text

  .note.Xen : {
    *(.note.Xen)
  } :note

  .rodata : {
    *(.rodata)
    *(.rodata.*)
  } :text

  .data : {
    *(.data)
    *(.data.*)
  } :text

  .bss : {
    *(.bss)
    *(.bss.*)
    *(COMMON)
  } :text

  /DISCARD/ : {
    *(.eh_frame*)
    *(.comment)
  }
}
