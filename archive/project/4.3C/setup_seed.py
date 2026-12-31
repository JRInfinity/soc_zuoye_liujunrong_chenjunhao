from hashlib import sha256
import difflib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from plan import BATCH, BINARY, BINARY_SHA, PARENT, PROJECT, ROOT, BLIND
from seed_reference import compile_elf, env_and_tools, write_csv, digest

FROZEN={"c":0x69da093c113d3b45,"d":0x69da093c113d3bd9}


def main():
    assert digest(BINARY)==BINARY_SHA
    ROOT.mkdir(exist_ok=True)
    (BATCH/"build_root.txt").write_text(str(ROOT)+"\n")
    sys.path.insert(0,str(PROJECT))
    from phase_reversal_stage4a_seed import EXPORT, expected_chain, prove_binary, sha
    env,tool=env_and_tools()
    with (BATCH/"toolchain.txt").open("w") as f:
        for p in tool.values():
            subprocess.run([p,"--version"],env=env,stdout=f,check=True)
    source=(PROJECT/"pointer_chase.S").read_text()
    original=(PARENT/"workload/pointer_chase").read_bytes()
    rows=[]
    for label,seed in FROZEN.items():
        target=BATCH/"seeds"/label
        target.mkdir(parents=True,exist_ok=True)
        old="0x69da093c113d3b7b"
        assert source.count(old)==1
        modified=source.replace(old,f"0x{seed:016x}")
        main=target/"pointer_chase.S"
        main.write_text(modified)
        (target/"seed.diff").write_text("".join(difflib.unified_diff(source.splitlines(True),modified.splitlines(True),
               "a/pointer_chase.S",f"b/seeds/{label}/pointer_chase.S")))
        probe=target/"probe.S"
        probe.write_text(modified.replace("    # One warm-up traversal","    j export_chain\n    # One warm-up traversal").replace(
            "    .section .bss",EXPORT+"\n    .section .bss"))
        folder=ROOT/"inputs"/label
        main_elf=compile_elf(main,folder/"pointer_chase",tool,env)
        probe_elf=compile_elf(probe,folder/"probe",tool,env)
        asm=subprocess.check_output([tool["objdump"],"-d","-M","no-aliases",main_elf],env=env,text=True)
        elf=subprocess.check_output([tool["readelf"],"-W","-h","-l","-s",main_elf],env=env,text=True)
        before,after=prove_binary(original,main_elf.read_bytes(),seed,asm,elf)
        (target/"main.objdump.txt").write_text(asm)
        (target/"main.readelf.txt").write_text(elf)
        for p in (main_elf,probe_elf):
            shutil.copyfile(p,target/p.name)
        expected=expected_chain(seed)
        (target/"expected-chain.u32le").write_bytes(expected)
        rows.append(dict(seed=label,seed_hex=f"0x{seed:016x}",main_sha256=digest(main_elf),
             probe_sha256=digest(probe_elf),source_sha256=digest(main),original_instruction=f"{before:08x}",
             new_instruction=f"{after:08x}",seed_pc="0x10130",nodes_va="0x11200",order_va="0x411200",
             node_count=65536,node_bytes=64,expected_first256_sha256=sha(expected[:1024]),expected_chain_sha256=sha(expected)))
    assert rows[0]["expected_chain_sha256"]!=rows[1]["expected_chain_sha256"]
    write_csv(BATCH/"seeds_built.csv",rows)
    deps=[PROJECT/"pointer_chase.S",PROJECT/"phase_reversal_stage4a_seed.py",BINARY,
          PARENT/"workload/phase5000"]
    for label in "SA":
        original_path=Path((BLIND/"build_root.txt").read_text().strip())/"inputs"/f"blind-{label}"
        assert digest(original_path)==digest(BLIND/f"blind-{label}")
        deps.extend((original_path,BLIND/f"blind-{label}"))
    write_csv(BATCH/"input_fingerprints.csv",[dict(path=str(p),bytes=p.stat().st_size,sha256=digest(p)) for p in deps])

if __name__=="__main__":
    main()
