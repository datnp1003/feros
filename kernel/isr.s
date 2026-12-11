# isr.s — FerOS F2 interrupt stubs (GNU as, AT&T syntax).
#
# The Ferra compiler has no interrupt-handler calling convention
# (V3.1.md §0.2), so the interrupt entry points are hand-written
# assembly. The stubs are thin: each one pushes the vector number
# (and a dummy error code 0 when the CPU did not push one), then
# jumps to isr_common, which saves all general-purpose registers,
# calls the Ferra handler `irq_handler(vec, err, saved_sp, sched)`,
# and restores the (possibly different) task's context before iretq.
#
# Stub layout (the contract the Ferra side relies on, see
# kernel/main.fer isr_stub_addr):
#   * One stub per vector, in vector order: 0..47, then 128, then 129.
#   * Each stub is exactly 16 bytes apart from the next (`.align 16`
#     before each stub; every stub body is <= 12 bytes), so
#     stub_addr(v) = isr_0 + v*16 for v <= 47, isr_128 is the
#     49th stub at isr_0 + 48*16, and isr_129 is the 50th stub
#     at isr_0 + 49*16. scripts/check.sh asserts the stride.
#   * A stub pushes, from low to high address: [err][vec] — i.e. the
#     error code is BELOW the vector number on the stack, so that
#     isr_common sees [vec][err][RIP][CS][RFLAGS][RSP][SS], the same
#     layout the CPU produces for an exception WITH an error code.
#     For exceptions WITHOUT an error code the stub pushes a dummy
#     $0 first; for exceptions WITH one the CPU already pushed it
#     and the stub pushes only the vector number.
#   * isr_common pushes the 15 GPRs in the order
#     rax, rcx, rdx, rbx, rbp, rsi, rdi, r8..r15, so the saved
#     context on the stack is, from the saved stack pointer upward:
#     r15, r14, r13, r12, r11, r10, r9, r8, rdi, rsi, rbp, rbx,
#     rdx, rcx, rax, vec, err, RIP, CS, RFLAGS, RSP, SS (22 words,
#     176 bytes). That is the order the CPU itself pushes the
#     interrupt frame (SS first, RIP last, so RIP is lowest), and
#     iretq pops it back in reverse. A fresh task's stack is
#     fabricated in exactly this layout (kernel/main.fer
#     sched_spawn), so the restore path (pop 15 GPRs, skip
#     vec+err, iretq) starts a new task the same way it resumes a
#     preempted one.
#
# Error-code vectors (the CPU pushes an error code; the stub must
# NOT push a dummy): 8, 10, 11, 12, 13, 14, 17, 21, 29, 30.
# All other CPU exceptions (0-7, 9, 15, 16, 18-20, 22-28, 31),
# the PIC IRQs (32-47), and the yield vector (129) push no error
# code, so their stubs push a dummy $0. Getting this wrong
# misaligns the stack and the iretq lands nowhere — the list above
# is the x86-64 architectural list, double-checked when writing it.
#
# sched_state_ptr (in .data) holds the address of the scheduler
# state page. The Ferra kernel writes it once at boot (it is the
# only writer); isr_common loads it into %rcx (the handler's 4th
# argument) on every interrupt. There is no Ferra mutable global
# (V3.1.md §2.4), so the word lives here, in assembly-owned data.

    .section .text.isr, "ax"

# --- One stub per vector. ---
# ISR_NOERR vec: the CPU pushed no error code; push a dummy $0, then
# the vector number. ISR_ERR vec: the CPU pushed an error code;
# push only the vector number.
    .macro ISR_NOERR vec
    .align 16
    .globl isr_\vec
isr_\vec:
    pushq $0
    pushq $\vec
    jmp isr_common
    .endm

    .macro ISR_ERR vec
    .align 16
    .globl isr_\vec
isr_\vec:
    pushq $\vec
    jmp isr_common
    .endm

# CPU exceptions 0-31 (error-code list above).
    ISR_NOERR 0
    ISR_NOERR 1
    ISR_NOERR 2
    ISR_NOERR 3
    ISR_NOERR 4
    ISR_NOERR 5
    ISR_NOERR 6
    ISR_NOERR 7
    ISR_ERR 8
    ISR_NOERR 9
    ISR_ERR 10
    ISR_ERR 11
    ISR_ERR 12
    ISR_ERR 13
    ISR_ERR 14
    ISR_NOERR 15
    ISR_NOERR 16
    ISR_ERR 17
    ISR_NOERR 18
    ISR_NOERR 19
    ISR_NOERR 20
    ISR_ERR 21
    ISR_NOERR 22
    ISR_NOERR 23
    ISR_NOERR 24
    ISR_NOERR 25
    ISR_NOERR 26
    ISR_NOERR 27
    ISR_NOERR 28
    ISR_ERR 29
    ISR_ERR 30
    ISR_NOERR 31

# PIC IRQs, remapped to vectors 32-47 (kernel/main.fer pic_remap).
# No error code is ever pushed for a hardware interrupt.
    ISR_NOERR 32
    ISR_NOERR 33
    ISR_NOERR 34
    ISR_NOERR 35
    ISR_NOERR 36
    ISR_NOERR 37
    ISR_NOERR 38
    ISR_NOERR 39
    ISR_NOERR 40
    ISR_NOERR 41
    ISR_NOERR 42
    ISR_NOERR 43
    ISR_NOERR 44
    ISR_NOERR 45
    ISR_NOERR 46
    ISR_NOERR 47

# Syscall vector (kernel/main.fer sys_call: `int 128`, 0x80).
# DPL 3 gate (set by idt_init in main.fer), so ring-3 code can
# invoke it; the CPU switches to the TSS rsp0 kernel stack on
# entry. No error code.
    ISR_NOERR 128

# Yield vector (kernel/main.fer task_yield: `int 129`). No error code.
    ISR_NOERR 129

# --- Common entry: save all GPRs, call the Ferra handler, restore. ---
# On entry the stack is [vec][err][RIP][CS][RFLAGS][RSP][SS]
# (vec on top; the CPU pushed the frame as SS, RSP, RFLAGS, CS,
# RIP, so RIP is lowest). After the 15 pushes it is
# [r15]...[rax][vec][err][RIP][CS][RFLAGS][RSP][SS], so the vector
# is at 120(%rsp) and the error code at 128(%rsp), and %rsp itself
# is the saved stack pointer handed to the handler (and stored as
# the outgoing task's SP by the scheduler).
#
# The handler (kernel/main.fer irq_handler) follows the System V
# ABI: args in %rdi (vec), %rsi (err), %rdx (saved_sp), %rcx
# (sched state address); return value in %rax (the stack pointer
# of the task to resume — the same value when no switch happens).
# The handler runs with interrupts disabled (all IDT entries are
# interrupt gates, which clear IF on entry), on the interrupted
# task's stack, below the saved context — so the handler's own
# pushes/calls never touch the saved registers. All GPRs were
# already saved before the call, so the handler may clobber any
# of them; the stub restores from the stack, not from the
# registers. The Ferra compiler uses frame-based locals (push
# %rbp / sub %rsp, no red zone), so the CPU's interrupt-frame push
# below %rsp cannot clobber a live local.
    .section .text, "ax"
    .globl isr_common
isr_common:
    push %rax
    push %rcx
    push %rdx
    push %rbx
    push %rbp
    push %rsi
    push %rdi
    push %r8
    push %r9
    push %r10
    push %r11
    push %r12
    push %r13
    push %r14
    push %r15
    mov 120(%rsp), %rdi     # vec
    mov 128(%rsp), %rsi     # error code
    mov %rsp, %rdx          # saved_sp: top of the saved context
    mov sched_state_ptr(%rip), %rcx  # scheduler state page address
    call irq_handler
    mov %rax, %rsp          # switch to the resumed task's stack
    pop %r15
    pop %r14
    pop %r13
    pop %r12
    pop %r11
    pop %r10
    pop %r9
    pop %r8
    pop %rdi
    pop %rsi
    pop %rbp
    pop %rbx
    pop %rdx
    pop %rcx
    pop %rax
    add $16, %rsp           # skip vec + err
    iretq

# --- Scheduler state pointer (assembly-owned mutable word). ---
    .section .data, "aw"
    .globl sched_state_ptr
sched_state_ptr:
    .quad 0
