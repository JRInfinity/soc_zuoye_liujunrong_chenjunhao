#!/usr/bin/env python3
"""SOC57F guest-only build. Never invokes gem5 or writes any old batch."""
import csv,difflib,hashlib,io,json,os,re,shlex,subprocess,traceback
from datetime import datetime,timezone
from pathlib import Path
HERE=Path(__file__).resolve().parent
SOURCE=HERE.parent/'firmwareC'/'I48.S'
WS=Path.home()/'5.7F'/'firmwareF'
TOOLS=(Path(__import__("os").environ.get("FINAL_GEM5_WORK", str(Path.home() / "soc-final-build"))) / "binutils/usr")
SEEDS={'k':0x69da093c113d3b27,'l':0x69da093c113d3bc9}
def sha(x):return hashlib.sha256(x).hexdigest()
def now():return datetime.now(timezone.utc).isoformat()
def write(p,x):
    if isinstance(x,str):x=x.encode('utf-8')
    if p.exists():assert p.read_bytes()==x,('refusing conflicting output',str(p))
    else:p.write_bytes(x)
def table(p,rows):
    s=io.StringIO(newline='');w=csv.DictWriter(s,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows);write(p,s.getvalue())
def ops(n):
    assert n%4==0
    return f'''    .rept {n//4}
    xor s9, s9, t0
    mul s9, s9, s10
    addi s9, s9, 7
    xor s9, s9, s3
    .endr
'''
def chase(n):
    return '''    li s9, 37
    li s10, 3
    li t1, 2097152
chase:
    ld t0, 0(t0)
'''+ops(n)+'''    addi t1, t1, -1
    bnez t1, chase
    mv a2, s9
    xor a0, t0, s3
    snez a0, a0
    li a7, 93
    ecall

'''
def stream():
    text='''    mv a2, s1
    li t2, 4194304
    add s4, s1, t2
stream_line:
'''
    for i in range(0,64,8):text+=f'    ld t0, {i}(a2)\n    addi t0, t0, 1\n    sd t0, {i}(a2)\n'
    return text+'''    addi a2, a2, 320
    bltu a2, s4, stream_continue
    sub a2, a2, s4
    add a2, s1, a2
stream_continue:
    j stream_line

'''
COMPUTE='''    .rept 16
    mul s9, s9, s10
    addi s9, s9, 7
    xor s9, s9, s5
    .endr
    .long RPNS
'''
def markers(name,period,first):
    targets=[0];t=first
    while t<40000:targets.append(t);t+=period
    return [dict(name=name,index=i,code=9000+i,target_ns=30000000+t*1000,roi_us=t,state=('compute' if i%2==0 else 'chase')) for i,t in enumerate(targets)]
def dynamic(period,first):
    # t0 is the current dependent pointer across all compute phases and marks.
    # No ROI-end stop: the same absolute target series continues after 70ms.
    return f'''    .equ RPNS, 0x0000007b | (0x07 << 25)
    .equ WORK_BEGIN, 0x0000007b | (0x5a << 25)
    li s5, 30000000
    li s6, {period*1000}
    li s7, 0
    li s8, 9000
    li s9, 37
    li s10, 3
before_epoch:
'''+COMPUTE+'''    bltu a0, s5, before_epoch
next_stage:
    call mark
    andi t2, s7, 1
    beqz t2, chase
compute:
'''+COMPUTE+'''    bltu a0, s5, compute
    j next_stage
chase:
    ld t0, 0(t0)
'''+ops(36)+'''    .long RPNS
    bltu a0, s5, chase
    j next_stage
mark:
    add a0, s7, s8
    li a1, 0
    .long WORK_BEGIN
    bnez s7, regular_duration
'''+f'    li t2, {first*1000}\n'+'''    add s5, s5, t2
    j mark_advance
regular_duration:
    add s5, s5, s6
mark_advance:
    addi s7, s7, 1
    ret

'''
def main():
    original=SOURCE.read_text(encoding='utf-8')
    prefix=original[:original.index('    li s9, 37')]
    suffix=original[original.index('    .section .bss'):]
    variants={}
    for n in (20,44,56):variants['K'+str(n)]=('k',chase(n),dict(kind='chase',extra_ops=n,loop_instructions=n+3))
    variants['L36']=('l',chase(36),dict(kind='chase',extra_ops=36,loop_instructions=39))
    variants['V5']=('k',stream(),dict(kind='stream',stride_lines=5,full_sweep_lines=65536))
    allmarks=[]
    for name,p,f in [('T275',275,135),('T725',725,315)]:
        allmarks+=markers(name,p,f)
        variants[name]=('l',dynamic(p,f),dict(kind='dynamic_chase',period_us=p,first_us=f,read_first=0,extra_ops=36,epoch_ns=30000000,marker_base=9000,post_roi='continues compute/chase forever',markers=len(markers(name,p,f))))
    tag='attempt-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    logs=HERE/'builds'/tag;logs.mkdir(parents=True)
    local=WS/tag;local.mkdir(parents=True)
    receipt=dict(started=now(),attempt=tag,local=str(local),commands=[],tools={},exit=None,source=str(SOURCE),source_sha256=sha(SOURCE.read_bytes()))
    env={**os.environ,'LD_LIBRARY_PATH':str(TOOLS/'lib/x86_64-linux-gnu')}
    def cmd(tool,*args):
        prog=TOOLS/'bin'/('riscv64-linux-gnu-'+tool);argv=[str(prog),*map(str,args)];receipt['commands'].append(shlex.join(argv))
        p=subprocess.run(argv,env=env,cwd=local,capture_output=True)
        with (logs/'build.log').open('ab') as f:f.write(('$ '+shlex.join(argv)+'\n').encode()+p.stdout+p.stderr)
        p.check_returncode();return p.stdout.decode()
    manifest=[]
    try:
        for tool in ('as','ld','objdump','readelf'):
            prog=TOOLS/'bin'/('riscv64-linux-gnu-'+tool)
            receipt['tools'][tool]=dict(path=str(prog),sha256=sha(prog.read_bytes()),version=cmd(tool,'--version').splitlines()[0])
        for name,(seed,body,meta) in variants.items():
            text=prefix.replace('0x69da093c113d3b61',hex(SEEDS[seed]))+body+suffix
            unit=local/name;unit.mkdir();src=unit/(name+'.S');obj=unit/'mapped.o';elf=unit/name
            write(src,text);write(logs/(name+'.S'),text)
            cmd('as','-march=rv64im','-mabi=lp64','-o',obj,src)
            cmd('ld','-m','elf64lriscv','-static','-Tbss=0x11200','-o',elf,obj)
            dis=cmd('objdump','-d','-M','no-aliases',elf);info=cmd('readelf','-W','-h','-S','-l','-s',elf)
            assert 'Entry point address:               0x100e8' in info
            assert re.search(r'0000000000011200\s+0 NOTYPE.* nodes$',info,re.M)
            assert re.search(r'0000000000411200\s+0 NOTYPE.* order$',info,re.M)
            assert 'b400007b' in dis and '0x440000 RW' in info
            data=elf.read_bytes();write(HERE/(name+'.S'),text);write(HERE/name,data)
            write(HERE/(name+'.diff'),''.join(difflib.unified_diff(original.splitlines(True),text.splitlines(True),fromfile='firmwareC/I48.S',tofile='firmwareF/'+name+'.S')))
            write(HERE/(name+'.objdump.txt'),dis.replace(str(elf),name));write(HERE/(name+'.readelf.txt'),info)
            manifest.append(dict(name=name,seed=seed,seed_hex=hex(SEEDS[seed]),**meta,sha256=sha(data),bytes=len(data),source_sha256=sha(text.encode()),nodes_va='0x60000000',order_va='0x411200',bss_va='0x11200',node_count=65536,node_bytes=64,work_begin='0x101d8',common_init_sha256=sha(data[0xe8:0x1dc])))
            print(name,len(data),sha(data),flush=True)
        write(HERE/'manifest.json',json.dumps(manifest,indent=2)+'\n');table(HERE/'markers_expected.csv',allmarks)
        write(HERE/'seed_registry.json',json.dumps(dict(seeds={k:hex(v) for k,v in SEEDS.items()},prior=['0x69da093c113d3b39','0x69da093c113d3bd3','0x69da093c113d3b45','0x69da093c113d3bd9','0x69da093c113d3b59','0x69da093c113d3bed','0x69da093c113d3b73','0x69da093c113d3bc7','0x69da093c113d3b61','0x69da093c113d3b97'],note='k/l are new seed identifiers in this firmware only; no prior registry or source occurrence found'),indent=2)+'\n')
        receipt['exit']=0
    except BaseException:
        receipt.update(exit=1,error=traceback.format_exc());raise
    finally:
        receipt.update(ended=now(),build_py_sha256=sha(Path(__file__).read_bytes()))
        write(logs/'build.py',Path(__file__).read_bytes());write(logs/'receipt.json',json.dumps(receipt,indent=2)+'\n')
if __name__=='__main__':main()
