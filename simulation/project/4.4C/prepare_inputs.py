"""Build four uninstrumented RV64 inputs and independent traversal probes."""
import difflib
from pathlib import Path
import shutil
import subprocess
import sys

from plan import BATCH,B44,BINARY,BINARY_SHA,BLIND,BLIND_ROOT,PROJECT,ROOT,SEEDS
from seed_reference import compile_elf,digest,env_and_tools,write_csv

sys.path.insert(0,str(PROJECT))
from phase_reversal_stage4a_seed import EXPORT,expected_chain,prove_binary


def main():
    assert digest(BINARY)==BINARY_SHA
    ROOT.mkdir(exist_ok=True)
    (BATCH/"build_root.txt").write_text(str(ROOT)+"\n")
    old_build=Path((B44/"build_root.txt").read_text().strip())
    ref={"O":(Path((PROJECT/"4.1/build_root.txt").read_text().strip())/
              "workload/pointer_chase").read_bytes(),"SH":(old_build/"workload/mapped").read_bytes()}
    frozen="0x69da093c113d3b7b"
    env,tool=env_and_tools()
    with (BATCH/"toolchain.txt").open("w") as f:
        for p in tool.values():
            subprocess.run([p,"--version"],env=env,stdout=f,check=True)
    for label,seed in SEEDS.items():
        out=BATCH/"seeds"/label
        out.mkdir(parents=True,exist_ok=True)
        local=ROOT/"inputs"/label
        osrc=(BATCH/"original_pointer_chase.S").read_text()
        shsrc=(BATCH/"mapped_pointer_chase.S").read_text()
        plain={"O":osrc,"SH":shsrc}
        probes={"O":osrc.replace("    # One warm-up traversal","    j export_chain\n    # One warm-up traversal").replace(
                     "    .section .bss",EXPORT+"\n    .section .bss"),
                "SH":(BATCH/"probe_pointer_chase.S").read_text()}
        for variant in ("O","SH"):
            for kind,original in (("pointer",plain[variant]),("probe",probes[variant])):
                name=f"{kind}-{variant}"
                assert original.count(frozen)==1
                edited=original.replace(frozen,f"0x{seed:016x}")
                code=out/(name+".S")
                code.write_text(edited)
                if kind=="pointer":
                    (out/(name+".diff")).write_text("".join(difflib.unified_diff(
                       original.splitlines(True),edited.splitlines(True),"a/original.S",f"b/{name}.S")))
                obj_name={"O":"pointer_chase.o","SH":"mapped.o"}[variant] if kind=="pointer" else None
                elf=compile_elf(code,local/name,tool,env,obj_name=obj_name)
                shutil.copyfile(elf,out/(name+".elf"))
                if kind!="pointer":
                    continue
                asm=subprocess.check_output([tool["objdump"],"-d","-M","no-aliases",elf],env=env,text=True)
                hdr=subprocess.check_output([tool["readelf"],"-W","-h","-l","-s",elf],env=env,text=True)
                prove_binary(ref[variant],elf.read_bytes(),seed,asm,hdr)
                (out/(name+".objdump.txt")).write_text(asm)
                (out/(name+".readelf.txt")).write_text(hdr)
        assert digest(local/"pointer-O")!=digest(local/"pointer-SH")
        (out/"expected-chain.u32le").write_bytes(expected_chain(seed))
    assert digest(BLIND_ROOT/"inputs/blind-A")==digest(BLIND/"blind-A")
    deps=[BINARY,BLIND_ROOT/"inputs/blind-A",BLIND/"blind-A",PROJECT/"phase_reversal_stage4a_seed.py"]
    deps.extend(p for p in (BATCH/"seeds").glob("*/*") if p.is_file())
    write_csv(BATCH/"input_fingerprints.csv",[dict(path=str(p),bytes=p.stat().st_size,sha256=digest(p)) for p in deps])

if __name__=="__main__":
    main()

