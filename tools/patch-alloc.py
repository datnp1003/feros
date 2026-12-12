#!/usr/bin/env python3
"""patch-alloc.py — replace the Ferra bump allocator in a
generated user-program .s with a free-list allocator.

Why (Phase D): Ferra's freestanding runtime allocator is a
bump pointer and ferra_free is a no-op. The extracted
packages/crypto field arithmetic allocates tens of MiB of
short-lived limb Vecs inside one P-256 scalar multiplication
(measured: 48 MiB heap still panics OOM), even though the
live set is tiny and drop_vec does call ferra_free. This
patch keeps the ABI (size header at ptr-8, free takes the
payload pointer like drop_vec does) and adds size-class free lists (32 log2 classes, first-fit
with splitting, next pointer in the payload) behind a
262144-entry quarantine ring (see ferra_free). Realloc
frees the old block after copying (the stock one leaks it).

Usage: patch-alloc.py <file.s>   (in place)
"""
import re, sys

ALLOC = '''ferra_alloc:
    mov %rdi, %rax
    add $8, %rax
    add $7, %rax
    and $-8, %rax                  # block total, 8-aligned
    cmp $16, %rax
    jae .Lfa_size_ok
    mov $16, %rax
.Lfa_size_ok:
    push %rbx
    push %r12
    push %r13
    mov %rax, %rbx                 # rbx = total needed
    bsr %rax, %rcx                 # class = floor(log2(total))
    mov %rcx, %r12                 # r12 = class
.Lfa_class:
    cmp $32, %r12
    jae .Lfa_bump
    lea ferra_freelist(%rip), %rdx
    lea (%rdx,%r12,8), %rdx        # &bucket head
    mov (%rdx), %rsi               # node
    mov $64, %r9                   # scan cap per class
.Lfa_scan:
    test %rsi, %rsi
    jz .Lfa_next_class
    mov (%rsi), %rax
    btr $63, %rax                 # clear free-mark
    cmp %rbx, %rax
    jae .Lfa_found                 # block size >= needed
    dec %r9
    jz .Lfa_next_class
    lea 8(%rsi), %rdx
    mov (%rdx), %rsi
    jmp .Lfa_scan
.Lfa_next_class:
    inc %r12
    jmp .Lfa_class
.Lfa_found:
    mov 8(%rsi), %rcx
    mov %rcx, (%rdx)               # unlink
    mov (%rsi), %rax               # block size (marked)
    btr $63, %rax
    mov %rax, %r13
    sub %rbx, %r13                 # remainder
    cmp $32, %r13
    jb .Lfa_whole
    # split: header = needed, remainder block freed
    mov %rbx, (%rsi)
    lea (%rsi,%rbx), %rdi          # remainder base
    mov %r13, (%rdi)
    add $8, %rdi                   # ferra_free takes payload ptr
    push %rsi
    call ferra_free
    pop %rsi
    lea 8(%rsi), %rax
    jmp .Lfa_ret
.Lfa_whole:
    mov %r13, %rax
    add %rbx, %rax                 # original block size
    mov %rax, (%rsi)               # clear free-mark
    lea 8(%rsi), %rax
    jmp .Lfa_ret
.Lfa_bump:
    mov ferra_heap_cur(%rip), %rcx
    mov %rcx, %rsi
    add %rbx, %rcx
    mov $__ferra_heap_end, %r8
    cmp %r8, %rcx
    ja .Lfa_oom
    mov %rbx, (%rsi)
    mov %rcx, ferra_heap_cur(%rip)
    lea 8(%rsi), %rax
.Lfa_ret:
    pop %r13
    pop %r12
    pop %rbx
    ret
.Lfa_oom:
    pop %r13
    pop %r12
    pop %rbx
    jmp ferra_panic_oom
ferra_free:
    # Argument is the payload pointer (drop_vec/drop_box/
    # drop_slice convention; drop_string is patched below to
    # match). Block base = payload - 8, size header there.
    # Freed blocks go through a 262144-entry quarantine ring
    # before reaching the free lists: Ferra codegen drops
    # some moved Vecs at scope exit (the returned Vec is
    # freed by its producer), which the bump allocator hid
    # by never reusing memory. Immediate reuse corrupts
    # live results (measured: SHA-256 vector fails); the
    # quarantine delays reuse past the use-after-drop window
    # while still recycling in long crypto loops.
    test %rdi, %rdi
    jz .Lff_done
    sub $8, %rdi
    mov $__ferra_heap_start, %rax
    cmp %rax, %rdi
    jb .Lff_done
    mov $__ferra_heap_end, %rax
    cmp %rax, %rdi
    jae .Lff_done
    mov (%rdi), %rax
    bt $63, %rax
    jc .Lff_done                   # double free: ignore
    cmp $16, %rax
    jb .Lff_done
    cmp $67108864, %rax
    ja .Lff_done
    mov %rax, %rcx
    bts $63, %rcx
    mov %rcx, (%rdi)               # mark free
    push %rbx
    mov ferra_qidx(%rip), %rbx
    lea ferra_quarantine(%rip), %rdx
    mov (%rdx,%rbx,8), %rax       # evicted block (or 0)
    mov %rdi, (%rdx,%rbx,8)
    inc %rbx
    and $262143, %rbx
    mov %rbx, ferra_qidx(%rip)
    pop %rbx
    test %rax, %rax
    jz .Lff_done
    mov %rax, %rdi                 # evicted: to free list
    mov (%rdi), %rax
    btr $63, %rax
    bsr %rax, %rcx
    lea ferra_freelist(%rip), %rdx
    lea (%rdx,%rcx,8), %rdx
    mov (%rdx), %rax
    mov %rax, 8(%rdi)
    mov %rdi, (%rdx)
.Lff_done:
    ret
ferra_realloc:
    test %rdi, %rdi
    jne .Lre_grow
    mov %rsi, %rdi
    jmp ferra_alloc
.Lre_grow:
    push %rdi
    push %rsi
    mov %rsi, %rdi
    call ferra_alloc
    mov %rax, %r8
    pop %rsi
    pop %r9
    mov -8(%r9), %rcx
    sub $8, %rcx
    cmp %rsi, %rcx
    jbe .Lre_copy
    mov %rsi, %rcx
.Lre_copy:
    mov %r9, %rsi
    mov %r8, %rdi
    rep movsb
    mov %r9, %rdi                  # ferra_free takes payload ptr
    push %r8
    call ferra_free
    pop %rax
    ret
'''


def main():
    path = sys.argv[1]
    s = open(path).read()
    if "ferra_freelist" in s:
        return 0
    # Replace from ferra_alloc: through the end of ferra_realloc
    # (the next top-level label after it).
    start = s.index("ferra_alloc:")
    m = re.search(r"\nferra_str_eq:", s[start:])
    if not m:
        print(f"patch-alloc: {path}: ferra_str_eq not found")
        return 1
    end = start + m.start() + 1
    s = s[:start] + ALLOC + s[end:]
    # drop_string passes base (ptr-8); make it pass payload
    # like every other drop helper.
    s = s.replace("    sub $8, %rdi                   # base = ptr - 8\n", "")
    s += """
    .section .data
    .balign 8
ferra_freelist:
    .zero 256
ferra_qidx:
    .quad 0
"""
    # Quarantine ring in .bss (512 KiB in .data would push
    # the ELF over the FerFS file cap), inserted before
    # __ferra_bss_end so the heap starts after it.
    q = """
    .section .bss
    .balign 8
ferra_quarantine:
    .zero 2097152
"""
    # Stack sits above the quarantine: stack_top/heap_start
    # move up 64 KiB past bss end.
    s = s.replace("__ferra_stack_top = __ferra_bss_end",
                  "__ferra_stack_top = __ferra_bss_end + 65536")
    s = s.replace("__ferra_heap_end = __ferra_heap_start + 16777216",
                  "__ferra_heap_end = __ferra_heap_start + 58720256")
    s = s.replace("__ferra_heap_start = __ferra_bss_end",
                  "__ferra_heap_start = __ferra_bss_end + 65536")
    marker = "__ferra_bss_end:"
    if marker in s:
        s = s.replace(marker, q + marker, 1)
    else:
        s += q
    open(path, "w").write(s)
    return 0

if __name__ == "__main__":
    sys.exit(main())
