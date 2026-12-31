"""Generate the main mapped guest and separate self-verifying chain guest."""
from pathlib import Path
import difflib

here=Path(__file__).resolve().parent
raw=(here/"original_pointer_chase.S").read_text()
assert raw.count("    la s1, nodes\n")==1
mapped=raw.replace("    la s1, nodes\n","    li s1, 0x60000000\n    nop\n")
(here/"mapped_pointer_chase.S").write_text(mapped)
source='''    mv t0, s3
    mv t1, s2
warmup:
    ld t0, 0(t0)
    addi t1, t1, -1
    bnez t1, warmup
'''
probe='''    mv t0, s3
    mv t1, s2
    mv t2, s0
warmup:
    sub t3, t0, s1
    srli t3, t3, NODE_SHIFT
    sw t3, 0(t2)
    addi t2, t2, 4
    ld t0, 0(t0)
    addi t1, t1, -1
    bnez t1, warmup
    bne t0, s3, bad_ring

    li a0, -100
    la a1, audit_path
    li a2, 577
    li a3, 420
    li a7, 56
    ecall
    bltz a0, bad_ring
    mv s4, a0
    mv a1, s0
    li a2, 262144
    li a7, 64
    ecall
    li t0, 262144
    bne a0, t0, bad_ring
    mv a0, s4
    li a7, 57
    ecall
    mv t0, s3
'''
assert mapped.count(source)==1
audit=mapped.replace(source,probe)
audit=audit.replace("    .section .bss",'''bad_ring:
    li a0, 2
    li a7, 93
    ecall

    .section .rodata
audit_path:
    .asciz "cpu0-ring.bin"

    .section .bss''')
(here/"probe_pointer_chase.S").write_text(audit)
patches=[]
for relative,actual,head in (("pointer_chase.S",mapped,raw),("probe_pointer_chase.S",audit,mapped)):
    patches.extend(difflib.unified_diff(head.splitlines(True),actual.splitlines(True),
                  fromfile="a/"+relative,tofile="b/"+relative))
(here/"pointer.patch").write_text("".join(patches))
