    .section .text
    .globl _start
_start:
    li a0, 0
    li a1, 0
    .long 0x0000007b | (0x5a << 25)
idle:
    j idle
