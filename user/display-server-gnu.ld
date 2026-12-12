/* display-server-gnu.ld — GNU ld script for the FerOS user program display-server.elf.
 *
 * The Ferra --emit-asm output already defines __ferra_stack (the
 * 64 KiB stack reservation at the end of .bss), __ferra_bss_end,
 * __ferra_stack_top (= __ferra_bss_end), __ferra_heap_start (=
 * __ferra_bss_end) and __ferra_heap_end (= heap_start + heap_size,
 * 1 MiB — from user/display-server.ld, the Ferra-subset script passed to
 * `ferra build`). This script only places the sections: .text at
 * 0x2000000 (the F5 ELF loader convention — above the kernel image
 * and its 16 MiB bump heap, inside the 1 GiB identity map), then
 * .rodata/.data/.bss. Do NOT redefine the __ferra_* symbols here.
 */
ENTRY(_start)

SECTIONS {
  . = 0x2000000;

  .text : {
    *(.text)
    *(.text.*)
  }

  .rodata : {
    *(.rodata)
    *(.rodata.*)
  }

  .data : {
    *(.data)
    *(.data.*)
  }

  .bss : {
    *(.bss)
    *(.bss.*)
    *(COMMON)
  }

  /DISCARD/ : {
    *(.eh_frame*)
    *(.comment)
  }
}
