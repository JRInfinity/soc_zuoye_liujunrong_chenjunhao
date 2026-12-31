"""Build and prove the frozen RISC-V seed variants without touching the original ELF."""

import hashlib
import os
import re
import shlex
import shutil
import struct
import subprocess
from pathlib import Path

from media_boundary import PROJECT, atomic_csv
from scale_metrics import check


SEEDS = (0x69DA093C113D3B7B, 0x69DA093C113D3B21, 0x69DA093C113D3BA5, 0x69DA093C113D3BEF)
NODE_COUNT = 65536
NODE_BYTES = 64
SEED_PC = 0x10130
XOR_MASK = (1 << 64) - 1

EXPORT = """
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
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def persist(path, payload):
    if path.exists():
        check(path.read_bytes() == payload, f"Locked seed artifact changed: {path}")
    else:
        path.write_bytes(payload)


def toolchain(original_elf):
    bundled = original_elf.parent.parent/"binutils"/"usr"
    env = dict(os.environ)
    if not shutil.which("riscv64-linux-gnu-as"):
        env["PATH"] = str(bundled/"bin")+os.pathsep+env["PATH"]
        library = str(bundled/"lib/x86_64-linux-gnu")
        env["LD_LIBRARY_PATH"] = library+(os.pathsep+env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    tool = {k: shutil.which(f"riscv64-linux-gnu-{k}", path=env["PATH"]) for k in ("as", "ld", "objdump", "readelf")}
    check(all(tool.values()), "Missing original RISC-V assembly tools")
    return tool, env


def expected_chain(seed):
    order = list(range(NODE_COUNT))
    state = seed
    for i in range(NODE_COUNT-1, 0, -1):
        state ^= (state << 13) & XOR_MASK
        state ^= state >> 7
        state ^= (state << 17) & XOR_MASK
        j = state % (i+1)
        order[i], order[j] = order[j], order[i]
    return struct.pack(f"<{NODE_COUNT}I", *order)


def build_elf(source, output, tool, env):
    obj = output.with_suffix(".o")
    commands = ([tool["as"], "-march=rv64im", "-mabi=lp64", "-o", str(obj), str(source)],
                [tool["ld"], "-m", "elf64lriscv", "-static", "-o", str(output), str(obj)])
    (output.with_suffix(".commands.txt")).write_text("\n".join(map(shlex.join, commands))+"\n", encoding="utf-8")
    if not output.exists():
        build_log = output.with_suffix(".build.log")
        with build_log.open("ab") as log:
            for cmd in commands:
                subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)


def prove_binary(original, current, seed, disassembly, elf_layout):
    start_file = SEED_PC - 0x10000
    a, b = (struct.unpack_from("<I", data, start_file)[0] for data in (original, current))
    check(len(original) == len(current) and original[:start_file] == current[:start_file] and
          original[start_file+4:] == current[start_file+4:] and a & 0xfffff == b & 0xfffff == 0x28293 and
          b >> 20 == seed & 0xfff and a >> 20 == SEEDS[0] & 0xfff and
          re.search(r"^\s*10130:\s+%08x\s+addi\s+t0,t0," % b, disassembly, re.MULTILINE),
          "Main ELF change is outside the last seed ADDI immediate")
    check(all(fragment in elf_layout for fragment in ("RISC-V", "little endian", "0x100e8", "0x440000 RW")) and
          all(re.search(rf"\b{addr}\b.*\b{symbol}$", elf_layout, re.MULTILINE)
              for addr, symbol in (("0000000000011200", "nodes"), ("0000000000411200", "order"))),
          "Main ELF layout or 4 MiB + 256 KiB working storage changed")
    return a, b


def build_seeds(batch, original_elf):
    seed_root = batch/"seeds"
    seed_root.mkdir(exist_ok=True)
    tool, env = toolchain(original_elf)
    source = (PROJECT/"pointer_chase.S").read_text(encoding="utf-8")
    original_bytes = original_elf.read_bytes()
    original_hex = f"0x{SEEDS[0]:016x}"
    check(source.count(original_hex) == 1 and source.count("    # One warm-up traversal") == 1 and
          source.count("    .section .bss") == 1, "Cannot isolate the original seed and probe hook")
    paths, rows = {0: original_elf}, []
    for index, seed in enumerate(SEEDS):
        folder = seed_root/str(index)
        folder.mkdir(exist_ok=True)
        tagged = source.replace(original_hex, f"0x{seed:016x}")
        main = folder/"pointer_chase.S"
        persist(main, tagged.encode("utf-8"))
        if index:
            paths[index] = folder/"pointer_chase"
            build_elf(main, paths[index], tool, env)
        elf = paths[index]
        disasm = subprocess.check_output([tool["objdump"], "-d", "-M", "no-aliases", str(elf)], text=True, env=env)
        layout = subprocess.check_output([tool["readelf"], "-W", "-h", "-l", "-s", str(elf)], text=True, env=env)
        before, after = prove_binary(original_bytes, elf.read_bytes(), seed, disasm, layout)
        persist(folder/"main.objdump.txt", disasm.encode())
        persist(folder/"main.readelf.txt", layout.encode())
        probe_source = folder/"probe.S"
        probe = tagged.replace("    # One warm-up traversal", "    j export_chain\n    # One warm-up traversal").replace(
            "    .section .bss", EXPORT+"\n    .section .bss")
        persist(probe_source, probe.encode("utf-8"))
        probe_elf = folder/"probe"
        build_elf(probe_source, probe_elf, tool, env)
        expected = expected_chain(seed)
        persist(folder/"expected-chain.u32le", expected)
        rows.append(dict(seed_index=index, seed_hex=f"0x{seed:016x}", source_sha256=sha(main.read_bytes()), elf_sha256=sha(elf.read_bytes()),
                         probe_elf_sha256=sha(probe_elf.read_bytes()), seed_instruction_pc=hex(SEED_PC), original_instruction=f"{before:08x}",
                         actual_instruction=f"{after:08x}", node_count=NODE_COUNT, node_bytes=NODE_BYTES, nodes_va="0x11200", order_va="0x411200",
                         expected_first256_sha256=sha(expected[:1024]), expected_full_sha256=sha(expected), main_elf=str(elf), probe_elf=str(probe_elf)))
    check(len({row["expected_first256_sha256"] for row in rows}) == len(rows), "Duplicate seed prefixes")
    atomic_csv(batch/"seed_build.csv", rows)
    (seed_root/"toolchain.txt").write_text("".join(subprocess.check_output([tool[k], "--version"], text=True, env=env) for k in ("as", "ld")), encoding="utf-8")
    return paths
