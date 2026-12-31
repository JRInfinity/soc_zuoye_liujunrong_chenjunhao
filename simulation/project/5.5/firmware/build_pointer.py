#!/usr/bin/env python3
"""Assemble/link only. No gem5 invocation. Outputs remain in engineering."""
from pathlib import Path
from datetime import datetime,timezone
import hashlib
import json
import os
import shlex
import shutil
import subprocess

HERE=Path(__file__).resolve().parent
TOOLS=(Path(__import__("os").environ.get("FINAL_GEM5_WORK", str(Path.home() / "soc-final-build"))) / "binutils/usr")
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    number=max((int(p.name.split("-")[-1]) for p in (HERE/"builds").glob("attempt-*")),default=0)+1
    out=HERE/"builds"/f"attempt-{number:02d}";out.mkdir(parents=True)
    env=os.environ.copy();env["LD_LIBRARY_PATH"]=str(TOOLS/"lib/x86_64-linux-gnu")
    tools={x:TOOLS/"bin"/f"riscv64-linux-gnu-{x}" for x in ("as","ld","objdump","readelf")}
    source=HERE/"pointer_dual.S";commands=[];meta=dict(started=datetime.now(timezone.utc).isoformat(),source_sha256=sha(source),attempt=out.name)
    try:
        with (out/"build.log").open("wb") as log:
            for variant,probe in (("pointer-dual",0),("pointer-dual-probe",1)):
                obj=out/(variant+".o");elf=out/variant
                work=[[str(tools["as"]),"-march=rv64im","-mabi=lp64","--defsym",f"EXPORT_PROBE={probe}","-o",str(obj),str(source)],
                      [str(tools["ld"]),"-m","elf64lriscv","-static",*( ["--section-start", ".chain_memory=0x60000000"] if probe else []),"-o",str(elf),str(obj)]]
                for command in work:
                    commands.append(shlex.join(command));subprocess.run(command,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
                for tool,args in (("objdump",["-d","-M","no-aliases"]),("readelf",["-W","-h","-l","-s"])):
                    with (out/(variant+"."+tool+".txt")).open("wb") as output:
                        subprocess.run([str(tools[tool]),*args,str(elf)],env=env,stdout=output,stderr=subprocess.STDOUT,check=True)
                target=HERE/variant
                if target.exists() and target.read_bytes()!=elf.read_bytes():raise RuntimeError("preserve previous stable ELF instead of overwriting")
                if not target.exists():shutil.copyfile(elf,target)
                meta[variant]=dict(path=str(target),bytes=target.stat().st_size,sha256=sha(target))
            with (out/"tool-version.txt").open("wb") as v:
                for name in ("as","ld"):subprocess.run([str(tools[name]),"--version"],env=env,stdout=v,check=True)
        meta["exit"]=0
    except Exception as exc:
        meta.update(exit=1,error=repr(exc));raise
    finally:
        meta["ended"]=datetime.now(timezone.utc).isoformat()
        (out/"commands.txt").write_text("\n".join(commands)+"\n")
        (out/"receipt.json").write_text(json.dumps(meta,indent=2)+"\n")
        (HERE/"build_receipt.json").write_text(json.dumps(meta,indent=2)+"\n")
    print(json.dumps(meta,indent=2))
if __name__=="__main__":main()
