"""Isolated, build only after observing the 25 ms readiness probes."""
from pathlib import Path
from datetime import datetime
import sys,subprocess,hashlib,os,shlex,shutil
epoch=int(sys.argv[1])
assert epoch in (25,30)
out=Path('firmware').resolve();new=not out.exists();out.mkdir(exist_ok=True)
d=epoch-25
for name in ['pointer_dual.S','verify_chain.py','build_pointer.py']:
    t=(Path('engineering')/name).read_text()
    if name!='build_pointer.py':
        for i in (35_370_000,55_370_000,35_000_000,55_000_000,30_000_000,60_000_000,40_000_000,50_000_000):
            fmt=lambda k:format(k,'_') if name.endswith('.py') else str(k)
            import re
            t=re.sub(r'(?<![a-zA-Z0-9_])'+fmt(i)+r'(?![a-zA-Z0-9_])',f'SOC55_TMP{i}x',t)
        for i in (35_370_000,55_370_000,35_000_000,55_000_000,30_000_000,60_000_000,40_000_000,50_000_000):
            t=t.replace(f'SOC55_TMP{i}x',fmt(i+d*1000000))
    if new:(out/name).write_text(t)
    else:assert (out/name).read_text()==t
if new:subprocess.run([sys.executable,'-B',out/'build_pointer.py'],check=True)
import struct
for binary in ['pointer-dual','pointer-dual-probe']:
    old=Path('engineering',binary).read_bytes();newelf=(out/binary).read_bytes()
    deadlines=[35000000,55000000,30000000,60000000,40000000,50000000,35370000,55370000]
    blob=struct.pack('<8Q',*deadlines)
    assert old.count(blob)==1 and old.replace(blob,struct.pack('<8Q',*(i+5000000 for i in deadlines)))==newelf
    print('Full ELF equal apart from deadlines',binary)
tool=(Path(__import__("os").environ.get("FINAL_GEM5_WORK", str(Path.home() / "soc-final-build"))) / "binutils/usr")
env=dict(os.environ,LD_LIBRARY_PATH=str(tool/'lib/x86_64-linux-gnu'))
a=tool/'bin/riscv64-linux-gnu-as';l=tool/'bin/riscv64-linux-gnu-ld'
assembly=Path('inputs/blind_dynamic.S').resolve()
for t in sorted({25,epoch}):
    work=out/f'epoch{t}';work.mkdir()
    obj=work/'blind-A.o';elf=work/'blind-A'
    for arg in [[a,'-march=rv64im','-mabi=lp64','--defsym',f'EPOCH_NS={t*1000000}','--defsym','PHASE_NS=500000','--defsym','FIRST_CPU1_NS=50000','--defsym','FIRST_CPU3_NS=300000','-o',obj,assembly],[l,'-m','elf64lriscv','-static','-o',elf,obj]]:
        print(shlex.join(map(str,arg)),flush=True)
        subprocess.run(arg,env=env,check=True)
assert (out/'epoch25/blind-A').read_bytes()==Path('inputs/blind-A').read_bytes()
print('Original dynamic ELF bit-exact. Epoch ms',epoch)
root=Path.home()/Path.cwd().name
for src,dst in [('pointer-dual','dual-main'),(f'epoch{epoch}/blind-A','phase-main')]:
    target=root/dst
    if target.exists():assert target.read_bytes()==(out/src).read_bytes()
    else:shutil.copyfile(out/src,target)
    print(hashlib.sha256(target.read_bytes()).hexdigest(),target)
