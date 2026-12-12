/* display-server.ld — FerOS user-program linker script (Ferra subset, V3.1.md §1.6).
 *
 * Layout (the F5 ELF loader convention, see F5.md):
 *   .text at 0x2000000 (32 MiB) — above the kernel image (0x100000)
 *   and the kernel's 16 MiB bump heap (ends ~0x1137088), inside the
 *   1 GiB identity map. .rodata/.data/.bss follow .text.
 *   Stack: 64 KiB above the end of .bss (__ferra_stack_top =
 *   bss end + 64K); heap: 1 MiB above the stack top.
 * The loader maps [0x2000000, heap_end) as user pages, where
 * heap_end = (top of the last PT_LOAD segment) + 64K + 1M, so it
 * needs no symbol-table parsing: the image top comes from the
 * program headers and the stack/heap sizes are this convention.
 */
ENTRY(_start)
SECTIONS {
  .text 0x2000000 : { *(.text) }
  .rodata : { *(.rodata) }
  .data : { *(.data) }
  .bss : { *(.bss) }
}
__ferra_heap_start = .;
__ferra_heap_end = . + 1M;
__ferra_stack_top = . + 64K;
