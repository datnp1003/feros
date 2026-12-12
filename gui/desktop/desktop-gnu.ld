/* desktop-gnu.ld — GNU ld script for the FerOS user program desktop.elf.
 * Like the other user programs, plus a PT_NOTE "FerOS" type 1
 * requesting a 32 MiB heap from the ELF loader (Phase E: the
 * vendored ui toolkit renders into a Vec<u32> framebuffer —
 * 1024x768 for the desktop shell — and the Ferra bump allocator
 * never reuses Vec growth copies; scripts/build.sh also applies the
 * free-list allocator patch to this program). Wallpaper pixels
 * live in the arena (raw chunks, no PNG decode), so 32 MiB
 * still suffices; 56 MiB exhausted kernel frames beside the
 * crypto services.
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
    QUAD(33554432);
  } :note
  /DISCARD/ : { *(.eh_frame*) *(.comment) }
}
