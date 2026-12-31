#!/usr/bin/env python3
"""SOC56 isolated guest build. Never invokes gem5 or writes upstream files."""
from pathlib import Path
import csv,difflib,hashlib,json,os,shlex,shutil,struct,subprocess
from datetime import datetime,timezone

HERE=Path(__file__).resolve().parent
PROJECT=HERE.parent.parent
OLD55=PROJECT/'5.5'
OLD52=PROJECT/'5.1-5.2'
TOOLS=((Path("build-work").resolve() / "soc-final-build") / "binutils/usr")
SEEDS={'e':0x69da093c113d3b59,'g':0x69da093c113d3b73,'h':0x69da093c113d3bc7}
EARLIER={0x69da093c113d3b39,0x69da093c113d3bd3,0x69da093c113d3b45,0x69da093c113d3bd9,0x69da093c113d3b59,0x69da093c113d3bed}
assert SEEDS['g'] not in EARLIER and SEEDS['h'] not in EARLIER and SEEDS['g']!=SEEDS['h']
def sha(x):return hashlib.sha256(x if isinstance(x,bytes) else x.read_bytes()).hexdigest()
def put(p,text):
    text=text.replace('\r\n','\n')
    if p.exists():assert p.read_text()==text,('refuse overwrite',p)
    else:p.write_text(text,encoding='utf-8',newline='\n')
def csvout(p,rows):
    with p.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,rows[0],lineterminator='\n');w.writeheader();w.writerows(rows)
def expected(seed):
    a=list(range(65536));state=seed;mask=(1<<64)-1
    for j in range(65535,0,-1):
        state^=(state<<13)&mask;state^=state>>7;state^=(state<<17)&mask
        k=state%(j+1);a[j],a[k]=a[k],a[j]
    return struct.pack('<65536I',*a)
def static_probe(src):
    start=src.index('    # One warm-up traversal')
    end=src.index('    .section .bss',start)
    return src[:start]+'''    # Probe-only actual linked-pointer traversal; no m5/RPNS instruction.
    mv t0, s3
    mv t1, s2
    mv t2, s0
probe_loop:
    sub t3, t0, s1
    srli t3, t3, NODE_SHIFT
    sw t3, 0(t2)
    addi t2, t2, 4
    ld t0, 0(t0)
    addi t1, t1, -1
    bnez t1, probe_loop
    bne t0, s3, probe_bad
    li a0, 1
    mv a1, s0
    li a2, 262144
    li a7, 64
    ecall
    li t0, 262144
    bne a0, t0, probe_bad
    li a0, 0
    li a7, 93
    ecall
probe_bad:
    li a0, 2
    li a7, 93
    ecall
'''+src[end:]
def main():
    for d in ('sources','bin','expected','builds','diffs'): (HERE/d).mkdir(exist_ok=True)
    out=HERE/'builds'/('attempt-'+format(1+len(list((HERE/'builds').glob('attempt-*'))),'02d'));out.mkdir()
    env=dict(os.environ,LD_LIBRARY_PATH=str(TOOLS/'lib/x86_64-linux-gnu'))
    cmds=[];rows=[];deps=[]
    def read(p):
        deps.append(dict(path=str(p.relative_to(PROJECT)),bytes=p.stat().st_size,sha256=sha(p)))
        return p.read_text()
    static={k:read(OLD52/'inputs'/('pointer-'+k+'.S')) for k in ('O','SH')}
    dual=read(OLD55/'firmware/pointer_dual.S')
    phase=read(OLD55/'inputs/blind_dynamic.S')
    put(HERE/'sources/blind_dynamic.S',phase)
    specs=[]
    def spec(name,text,defines=(),probe=False,high=False):
        src=HERE/'sources'/(name+'.S');put(src,text)
        specs.append((name,src,defines,probe,high))
    # Preserve instruction count and deadlines: only current-cursor operand changes.
    assert dual.count('    mv t0, s6\n')==1
    a3=dual.replace('    mv t0, s6\n','    mv t0, t2\n')
    spec('e-A3',a3,('EXPORT_PROBE=0',))
    for seed in ('e','g','h'):
        literal=f'0x{SEEDS[seed]:016x}'
        for kind,original in static.items():
            assert original.count('0x69da093c113d3b59')==1
            text=original.replace('0x69da093c113d3b59',literal)
            spec(seed+'-'+kind,text)
            probe=static_probe(text)
            if kind=='SH':probe+='\n    .section .chain_memory,"aw",@nobits\n    .balign 4096\n    .skip 4194304\n'
            spec(seed+'-'+kind+'-probe',probe,probe=True,high=kind=='SH')
        text=dual.replace('0x69da093c113d3b59',literal)
        spec(seed+'-dual',text,('EXPORT_PROBE=0',))
        spec(seed+'-dual-probe',text,('EXPORT_PROBE=1',),probe=True,high=True)
        data=expected(SEEDS[seed]);p=HERE/'expected'/(seed+'-chain.u32le')
        if p.exists():assert p.read_bytes()==data
        else:p.write_bytes(data)
    for epoch in (25,30):
        for tag,a,b in (('original',50000,300000),('offset',180000,430000)):
            name=f'phase-{tag}-{epoch}'
            spec(name,phase,(f'EPOCH_NS={epoch*1000000}','PHASE_NS=500000',f'FIRST_CPU1_NS={a}',f'FIRST_CPU3_NS={b}'))
    status={'started':datetime.now(timezone.utc).isoformat(),'attempt':out.name,'exit':None}
    try:
        with (out/'build.log').open('wb') as log:
            for name,src,defines,probe,high in specs:
                unit=out/name;unit.mkdir()
                canonical=('pointer-dual'+('-probe' if probe else '')+'.o' if 'dual' in name or name=='e-A3' else
                           'pointer_chase.o' if '-O' in name else 'mapped.o' if '-SH' in name else 'blind-A.o')
                obj=unit/canonical;elf=unit/name
                commands=[[str(TOOLS/'bin/riscv64-linux-gnu-as'),'-march=rv64im','-mabi=lp64',*[arg for d in defines for arg in ('--defsym',d)],'-o',str(obj),str(src)],
                          [str(TOOLS/'bin/riscv64-linux-gnu-ld'),'-m','elf64lriscv','-static',*(['--section-start','.chain_memory=0x60000000'] if high else []),'-o',str(elf),str(obj)]]
                for c in commands:
                    cmds.append(shlex.join(c));subprocess.run(c,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
                for tool,args in (('objdump',['-d','-M','no-aliases']),('readelf',['-W','-h','-l','-s'])):
                    cmd=[str(TOOLS/'bin'/('riscv64-linux-gnu-'+tool)),*args,str(elf)];cmds.append(shlex.join(cmd))
                    with (out/(name+'.'+tool+'.txt')).open('wb') as f:subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT,check=True)
                dst=HERE/'bin'/name
                if dst.exists() and dst.read_bytes()!=elf.read_bytes():
                    shutil.copyfile(dst,out/(name+'.previous-unaccepted'))
                shutil.copyfile(elf,dst)
                rows.append(dict(name=name,path=str(dst.relative_to(HERE)),source=str(src.relative_to(HERE)),source_sha256=sha(src),bytes=elf.stat().st_size,sha256=sha(elf),defines='|'.join(defines),probe=int(probe)))
                print(name,sha(elf),flush=True)
            for tool in ('as','ld'):
                cmd=[str(TOOLS/'bin'/('riscv64-linux-gnu-'+tool)),'--version'];cmds.append(shlex.join(cmd))
                subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
        for name,old in [('e-O',OLD52/'inputs/pointer-O'),('e-SH',OLD52/'inputs/pointer-SH'),('e-dual',OLD55/'firmware/pointer-dual'),('phase-original-30',OLD55/'firmware/epoch30/blind-A'),('phase-original-25',OLD55/'inputs/blind-A')]:
            assert (HERE/'bin'/name).read_bytes()==old.read_bytes(),('reference ELF differs',name)
        # Only one four-byte instruction is changed in A3; all ELF metadata identical.
        old=(HERE/'bin/e-dual').read_bytes();new=(HERE/'bin/e-A3').read_bytes()
        changes=[i for i,(a,b) in enumerate(zip(old,new)) if a!=b]
        assert len(old)==len(new) and changes and len({i//4 for i in changes})==1,(len(changes),changes)
        pos=(changes[0]//4)*4
        assert struct.unpack_from('<I',old,pos)[0]==0x000b0293
        assert struct.unpack_from('<I',new,pos)[0]==0x00038293
        status.update(exit=0,e_A3_changed_bytes=changes,reference_elf_matches=5)
    except Exception as e:status.update(exit=1,error=repr(e));raise
    finally:
        status['ended']=datetime.now(timezone.utc).isoformat()
        (out/'commands.txt').write_text('\n'.join(cmds)+'\n')
        (out/'receipt.json').write_text(json.dumps(status,indent=2)+'\n')
        if rows:csvout(HERE/'firmware_manifest.csv',rows)
        csvout(HERE/'dependencies.csv',deps)
    # Stable interface aliases, byte-for-byte copies within this isolated directory.
    for alias,target in [('phase-main','phase-original-30'),('phase-offset','phase-offset-30')]:
        p=HERE/'bin'/alias;data=(HERE/'bin'/target).read_bytes()
        if p.exists():assert p.read_bytes()==data
        else:p.write_bytes(data)
    diff=''.join(difflib.unified_diff(dual.splitlines(True),a3.splitlines(True),fromfile='reference55/firmware/pointer_dual.S',tofile='engineering/sources/e-A3.S'))
    put(HERE/'diffs/e-A3.diff',diff)
    print(json.dumps(status,indent=2))
if __name__=='__main__':main()
