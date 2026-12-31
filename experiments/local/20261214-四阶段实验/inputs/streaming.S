    .section .text
    .globl _start
    .equ ARRAY_BYTES, 2097152

    .macro visit offset
    ld t0, \offset(a2)
    ld t1, \offset(a3)
    add t0, t0, t1
    sd t0, \offset(a4)
    .endm

_start:
    la s0, array_a
    la s1, array_b
    la s2, array_c
    li s3, ARRAY_BYTES
    add s4, s0, s3
    mv a2, s0
    mv a3, s1
    li t0, 1
initialize:
    sd t0, 0(a2)
    sd a2, 0(a3)
    addi a2, a2, 8
    addi a3, a3, 8
    bltu a2, s4, initialize

    # Complete one sweep before starting the common timed warm-up.
    call sweep
    li a0, 0
    li a1, 0
    .long 0x0000007b | (0x5a << 25)
    li s5, 256
repeat:
    call sweep
    addi s5, s5, -1
    bnez s5, repeat
    li a0, 0
    li a7, 93
    ecall

sweep:
    mv a2, s0
    mv a3, s1
    mv a4, s2
stream:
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
    bltu a2, s4, stream
    ret

    .section .bss
    .balign 64
array_a:
    .skip ARRAY_BYTES
array_b:
    .skip ARRAY_BYTES
array_c:
    .skip ARRAY_BYTES
