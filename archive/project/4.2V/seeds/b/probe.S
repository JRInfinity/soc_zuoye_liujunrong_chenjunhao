    .section .text
    .globl _start
    .equ NODE_COUNT, 65536
    .equ NODE_SHIFT, 6

_start:
    la s0, order
    la s1, nodes
    li s2, NODE_COUNT
    li t0, 0
init_order:
    slli t1, t0, 2
    add t1, s0, t1
    sw t0, 0(t1)
    addi t0, t0, 1
    bltu t0, s2, init_order

    # Fisher-Yates shuffle, using a fixed nonzero xorshift64 seed.
    li t0, 0x69da093c113d3bd3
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

    j export_chain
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
    li t1, 2097152
chase:
    ld t0, 0(t0)
    addi t1, t1, -1
    bnez t1, chase
    xor a0, t0, s3
    snez a0, a0
    li a7, 93
    ecall


    # Probe only. Export actual dependent chain traversal before warmup.
export_chain:
    mv t0, s3
    mv a1, s0
    li t1, NODE_COUNT
probe_walk:
    sub t2, t0, s1
    srli t2, t2, NODE_SHIFT
    sw t2, 0(a1)
    ld t0, 0(t0)
    addi a1, a1, 4
    addi t1, t1, -1
    bnez t1, probe_walk
    bne t0, s3, probe_error
    li a0, 1
    mv a1, s0
    li a2, NODE_COUNT * 4
    li a7, 64
    ecall
    li t0, NODE_COUNT * 4
    bne a0, t0, probe_error
    li a0, 0
    j probe_exit
probe_error:
    li a0, 1
probe_exit:
    li a7, 93
    ecall

    .section .bss
    .balign 64
nodes:
    .skip NODE_COUNT * (1 << NODE_SHIFT)
order:
    .skip NODE_COUNT * 4
