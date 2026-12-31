    .section .text
    .globl _start
    .equ NODE_COUNT, 65536
    .equ NODE_SHIFT, 6

_start:
    la s0, order
    li s1, 0x60000000
    nop
    li s2, NODE_COUNT
    li t0, 0
init_order:
    slli t1, t0, 2
    add t1, s0, t1
    sw t0, 0(t1)
    addi t0, t0, 1
    bltu t0, s2, init_order

    # Fisher-Yates shuffle, using a fixed nonzero xorshift64 seed.
    li t0, 0x69da093c113d3b59
    addi t1, s2, -1
shuffle:
    slli t2, t0, 13
    xor t0, t0, t2
    srli t2, t0, 7
    xor t0, t0, t2
    slli t2, t0, 17
    xor t0, t0, t2
    addi t2, t1, 1
    remu t2, t0, t2
    slli t3, t1, 2
    add t3, s0, t3
    slli t4, t2, 2
    add t4, s0, t4
    lwu t5, 0(t3)
    lwu t6, 0(t4)
    sw t6, 0(t3)
    sw t5, 0(t4)
    addi t1, t1, -1
    bnez t1, shuffle

    # Link all shuffled nodes into one cycle. Each node occupies a cache line.
    lwu t0, 0(s0)
    slli t0, t0, NODE_SHIFT
    add s3, s1, t0
    mv t1, s3
    li t2, 1
link_nodes:
    slli t3, t2, 2
    add t3, s0, t3
    lwu t3, 0(t3)
    slli t3, t3, NODE_SHIFT
    add t3, s1, t3
    sd t3, 0(t1)
    mv t1, t3
    addi t2, t2, 1
    bltu t2, s2, link_nodes
    sd s3, 0(t1)

    # One warm-up traversal brings the workload to steady-state before ROI.
    mv t0, s3
    mv t1, s2
warmup:
    ld t0, 0(t0)
    addi t1, t1, -1
    bnez t1, warmup

    li a0, 0
    li a1, 0
    # gem5 RISC-V m5_work_begin from util/m5/src/abi/riscv/m5op.S.
    .long 0x0000007b | (0x5a << 25)
    mv a2, s1
    li t2, 4194304
    add s4, s1, t2
    .equ RPNS, 0x0000007b | (0x07 << 25)
    .equ WORK_BEGIN, 0x0000007b | (0x5a << 25)
    li s5, 30000000
    li s6, 375000
    li s7, 0
    li s9, 37
    li s10, 3
    li s11, 108
    li s8, 8000
before_epoch:
    .rept 16
    mul s9, s9, s10
    addi s9, s9, 7
    xor s9, s9, s5
    .endr
    .long RPNS
    bltu a0, s5, before_epoch
next_stage:
    beq s7, s11, after_roi
    call mark
    andi t2, s7, 1
    bnez t2, stream_line
compute:
    .rept 16
    mul s9, s9, s10
    addi s9, s9, 7
    xor s9, s9, s5
    .endr
    .long RPNS
    bltu a0, s5, compute
    j next_stage
stream_line:
    ld t0, 0(a2)
    addi t0, t0, 1
    sd t0, 0(a2)
    ld t0, 8(a2)
    addi t0, t0, 1
    sd t0, 8(a2)
    ld t0, 16(a2)
    addi t0, t0, 1
    sd t0, 16(a2)
    ld t0, 24(a2)
    addi t0, t0, 1
    sd t0, 24(a2)
    ld t0, 32(a2)
    addi t0, t0, 1
    sd t0, 32(a2)
    ld t0, 40(a2)
    addi t0, t0, 1
    sd t0, 40(a2)
    ld t0, 48(a2)
    addi t0, t0, 1
    sd t0, 48(a2)
    ld t0, 56(a2)
    addi t0, t0, 1
    sd t0, 56(a2)
    addi a2, a2, 64
    bltu a2, s4, stream_continue
    mv a2, s1
stream_continue:
    .long RPNS
    bltu a0, s5, stream_line
    j next_stage
mark:
    add a0, s7, s8
    li a1, 0
    .long WORK_BEGIN
    bnez s7, regular_duration
    li t2, 175000
    add s5, s5, t2
    j mark_advance
regular_duration:
    add s5, s5, s6
mark_advance:
    addi s7, s7, 1
    ret
after_roi:
    j after_roi

    .section .bss
    .balign 64
nodes:
    .skip NODE_COUNT * (1 << NODE_SHIFT)
order:
    .skip NODE_COUNT * 4
