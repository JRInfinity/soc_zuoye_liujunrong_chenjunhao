    .option norvc
    .option norelax
    .section .text
    .globl _start
    .equ NODE_COUNT, 65536
    .equ NODE_SHIFT, 6
    .equ CHAIN0, 0x60000000
    .equ CHAIN1, 0x60400000
    .equ RPNS, 0x0000007b | (0x07 << 25)
    .equ WORK_BEGIN, 0x0000007b | (0x5a << 25)
    .ifndef EXPORT_PROBE
    .equ EXPORT_PROBE, 0
    .endif

_start:
    # One ELF accepts exactly one selector character 0..3 in argv[1].
    ld t0, 0(sp)
    li t1, 2
    bltu t0, t1, bad_argument
    ld t0, 16(sp)
    lbu s10, 0(t0)
    addi s10, s10, -48
    li t1, 4
    bgeu s10, t1, bad_argument
    lbu t1, 1(t0)
    bnez t1, bad_argument
    la t0, deadline_pairs
    slli t1, s10, 4
    add t0, t0, t1
    ld s7, 0(t0)
    ld s8, 8(t0)

    la s0, order
    li s1, CHAIN0
    li s11, CHAIN1
    li s2, NODE_COUNT
    li t0, 0
init_order:
    slli t1, t0, 2
    add t1, s0, t1
    sw t0, 0(t1)
    addi t0, t0, 1
    bltu t0, s2, init_order

    # Original e seed and original RV64 xorshift/Fisher-Yates arithmetic.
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

    # Build both true pointer cycles from this one permutation concurrently.
    lwu t0, 0(s0)
    slli t0, t0, NODE_SHIFT
    add s3, s1, t0
    add s4, s11, t0
    mv t1, s3
    mv t6, s4
    li t2, 1
link_both:
    slli t3, t2, 2
    add t3, s0, t3
    lwu t3, 0(t3)
    slli t3, t3, NODE_SHIFT
    add t4, s1, t3
    add t5, s11, t3
    sd t4, 0(t1)
    sd t5, 0(t6)
    mv t1, t4
    mv t6, t5
    addi t2, t2, 1
    bltu t2, s2, link_both
    sd s3, 0(t1)
    sd s4, 0(t6)

    .if EXPORT_PROBE
    j export_both
    .endif

    # Only the initially active cycle receives one full dependent warm traversal.
    mv t0, s3
    mv t1, s2
warmup:
    ld t0, 0(t0)
    addi t1, t1, -1
    bnez t1, warmup
    bne t0, s3, bad_ring
    mv s6, s4                 # inactive cycle's saved cursor
    li s9, 0                  # 0 -> first change; 1 -> return; 2 -> never again
    li a0, 0
    li a1, 0
    .long WORK_BEGIN          # initialization complete, same marker ID as before

chase_batch:
    li t1, 8
chase:
    ld t0, 0(t0)              # genuine loop-carried address dependency
    addi t1, t1, -1
    bnez t1, chase             # unchanged three-instruction inner read loop
    .long RPNS                # absolute simulator nanoseconds, return in a0
    bltu a0, s7, chase_batch

    # The mark belongs to the old cursor; no guest memory instrumentation.
    mv a1, t0
    addi s9, s9, 1
    li a0, 7000
    add a0, a0, s9
    .long WORK_BEGIN          # 7001 / 7002; actual tick captured by the host
    mv t2, t0
    mv t0, s6
    mv s6, t2                 # preserve each cycle's cursor, never restart it
    li t2, 1
    bne s9, t2, after_return
    mv s7, s8
    j chase_batch
after_return:
    li s7, -1                 # continue same polling/read loop past 65 ms
    j chase_batch

bad_argument:
    li a0, 64
    li a7, 93
    ecall
bad_ring:
    li a0, 2
    li a7, 93
    ecall

    .if EXPORT_PROBE
    # Independent probe only: no RPNS/m5 instruction is executed on this path.
    # Binary stdout is <3Q selector, first_absolute_ns, second_absolute_ns>
    # followed by 2 * 65536 little-endian uint32 node indices.
export_both:
    la a1, probe_header
    sd s10, 0(a1)
    sd s7, 8(a1)
    sd s8, 16(a1)
    li a0, 1
    li a2, 24
    li a7, 64
    ecall
    li t0, 24
    bne a0, t0, bad_ring
    mv s5, s3
    mv s6, s1
    li s9, 0
dump_cycle:
    mv t0, s5
    mv t1, s2
    mv t2, s0
dump_node:
    sub t3, t0, s6
    srli t3, t3, NODE_SHIFT
    sw t3, 0(t2)
    addi t2, t2, 4
    ld t0, 0(t0)
    addi t1, t1, -1
    bnez t1, dump_node
    bne t0, s5, bad_ring       # actual RV64 full-cycle closure check
    li a0, 1
    mv a1, s0
    li a2, NODE_COUNT * 4
    li a7, 64
    ecall
    li t0, NODE_COUNT * 4
    bne a0, t0, bad_ring
    bnez s9, export_good
    li s9, 1
    mv s5, s4
    mv s6, s11
    j dump_cycle
export_good:
    li a0, 0
    li a7, 93
    ecall
    .endif

    .section .rodata
    .balign 8
    .globl deadline_pairs
deadline_pairs:
    .dword 35000000, 55000000  # selector0: ROI +10/+30 ms
    .dword 30000000, 60000000  # selector1: ROI +5/+35 ms
    .dword 40000000, 50000000  # selector2: ROI +15/+25 ms
    .dword 35370000, 55370000  # selector3: ROI +10.37/+30.37 ms

    .section .bss
    .balign 64
unused_original_nodes:
    .skip NODE_COUNT * (1 << NODE_SHIFT)
order:
    .skip NODE_COUNT * 4
    .if EXPORT_PROBE
probe_header:
    .skip 24

    # Probe ELF only. Main ELF MUST NOT pre-map the two high virtual ranges;
    # the main system configuration provides its two cached Process.map tables.
    .section .chain_memory,"aw",@nobits
    .balign 4096
    .skip 2 * NODE_COUNT * (1 << NODE_SHIFT)
    .endif
