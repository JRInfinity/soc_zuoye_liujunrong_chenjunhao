    .section .text
    .globl _start
_start:
    li s0, 0x50000000
    # TileNpu physical page layout: W at 0, X0 and X1 at 256 and 512.
    addi s1, s0, 256
    addi s2, s0, 512
    addi s3, s0, 1024
    li t0, 0
    li t4, 256
produce:
    slli t1, t0, 4
    add t1, t1, t0
    andi t1, t1, 255
    addi t2, t0, 1
    andi t2, t2, 255
    add t3, s1, t0
    sb t1, 0(t3)
    add t3, s2, t0
    sb t2, 0(t3)
    srli t1, t0, 4
    andi t2, t0, 15
    xor t1, t1, t2
    seqz t1, t1
    add t3, s0, t0
    sb t1, 0(t3)
    addi t0, t0, 1
    bltu t0, t4, produce

    mv t0, s3
    li t1, 2048
    add t1, s3, t1
    li t2, 0x7fff0123
clear_outputs:
    sw t2, 0(t0)
    addi t0, t0, 4
    bltu t0, t1, clear_outputs
    fence rw, rw
    li a0, 0
    li a1, 0
    .long 0x0000007b | (0x5a << 25)

    # Identity W: every NPU result must equal the signed guest-produced input.
    mv t0, s1
    mv t1, s3
    addi t4, s2, 256
verify:
    lb t2, 0(t0)
await_result:
    lw t3, 0(t1)
    bne t2, t3, await_result
    addi t0, t0, 1
    addi t1, t1, 4
    bltu t0, t4, verify
    fence rw, rw
    li a0, 0
    li a1, 0
    .long 0x0000007b | (0x5b << 25)
    li a7, 93
    ecall
