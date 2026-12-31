    .section .text
    .globl _start
    .equ ARRAY_BYTES, 2097152
    .equ RPNS, 0x0000007b | (0x07 << 25)
    .equ WORK_BEGIN, 0x0000007b | (0x5a << 25)

    .macro visit offset
    ld t0, \offset(a2)
    ld t1, \offset(a3)
    add t0, t0, t1
    sd t0, \offset(a4)
    .endm

_start:
    # argc, argv[0], argv[1]; CPU ID is a one-digit per-process argument.
    ld t0, 16(sp)
    lbu s8, 0(t0)
    addi s8, s8, -48
    la s0, array_a
    la s1, array_b
    la s2, array_c
    li t0, ARRAY_BYTES
    add s4, s0, t0
    mv a2, s0
    mv a3, s1
    li t0, 1
initialize:
    sd t0, 0(a2)
    sd a2, 0(a3)
    addi a2, a2, 8
    addi a3, a3, 8
    bltu a2, s4, initialize
    call sweep
    li a0, 0
    li a1, 0
    .long WORK_BEGIN

    li s5, EPOCH_NS            # absolute nanoseconds in the simulator
    li s6, PHASE_NS
    li s11, FIRST_CPU1_NS
    li t0, 3
    bne s8, t0, initial_ready
    li s11, FIRST_CPU3_NS
initial_ready:
    li s7, 0                   # phase index (even compute, odd streaming)
    li s9, 37
    li s10, 3
await_epoch:
    .long RPNS
    bltu a0, s5, await_epoch
compute_begin:
    call mark
compute:
    .rept 16
    mul s9, s9, s10
    addi s9, s9, 7
    xor s9, s9, s5
    .endr
    .long RPNS
    bltu a0, s5, compute
    call mark
    mv a2, s0
    mv a3, s1
    mv a4, s2
memory:
    call line
    bltu a2, s4, memory_poll
    mv a2, s0
    mv a3, s1
    mv a4, s2
memory_poll:
    .long RPNS
    bltu a0, s5, memory
    j compute_begin

mark:
    # 1000+10*phase_index+physical CPU ID; a0 previously held the sampled time.
    li t0, 10
    mul a0, s7, t0
    add a0, a0, s8
    addi a0, a0, 1000
    li a1, 0
    .long WORK_BEGIN
    bnez s7, advance_regular
    add s5, s5, s11            # initial compute fragment
    j advance_done
advance_regular:
    add s5, s5, s6             # steady 500-us spacing without drift
advance_done:
    addi s7, s7, 1
    ret

sweep:
    mv t2, ra
    mv a2, s0
    mv a3, s1
    mv a4, s2
sweep_line:
    call line
    bltu a2, s4, sweep_line
    jr t2

line:
    visit 0
    visit 8
    visit 16
    visit 24
    visit 32
    visit 40
    visit 48
    visit 56
    addi a2, a2, 64
    addi a3, a3, 64
    addi a4, a4, 64
    ret

    .section .bss
    .balign 64
array_a:
    .skip ARRAY_BYTES
array_b:
    .skip ARRAY_BYTES
array_c:
    .skip ARRAY_BYTES
