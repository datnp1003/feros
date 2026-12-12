/* cryptotest-gnu.ld — GNU ld script for the FerOS user program cryptotest.elf.
 * Like the other user programs, plus a PT_NOTE "FerOS" type 1
 * requesting a 56 MiB heap from the ELF loader (Phase D: the
 * Ferra bump allocator never reuses Vec allocations, and the
 * extracted crypto field arithmetic exhausts the default
 * 1 MiB heap inside one P-256 scalar multiplication).
 */
ENTRY(_start)
PHDRS { text PT_LOAD; note PT_NOTE; }
SECTIONS {
  . = 0x2000000;
  .text : { *(.text) *(.text.*) } :text
  .rodata : { *(.rodata) *(.rodata.*) } :text
  .data : { *(.data) *(.data.*) } :text
  .bss : { *(.bss) *(.bss.*) *(COMMON) } :text
  .note.feros : {
    LONG(6); LONG(8); LONG(1);
    BYTE(70); BYTE(101); BYTE(114); BYTE(79); BYTE(83); BYTE(0); BYTE(0); BYTE(0);
    QUAD(58720256);
  } :note
  /DISCARD/ : { *(.eh_frame*) *(.comment) }
}
