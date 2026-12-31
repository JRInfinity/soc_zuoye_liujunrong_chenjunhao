#!/usr/bin/env python3
"""Build only SOC57C guest ELF files; never starts gem5 or writes prior batches."""
import csv,difflib,hashlib,json,os,re,shlex,subprocess,traceback
from datetime import datetime,timezone
from pathlib import Path
HERE=Path(__file__).resolve().parent
OLD=HERE.parent.parent/'5.7B'/'firmware'
WS=Path.home()/'5.7C'/'firmwareC'
TOOLS=(Path(__import__("os").environ.get("FINAL_GEM5_WORK", str(Path.home() / "soc-final-build"))) / "binutils/usr")
SEEDS={'e':0x69da093c113d3b59,'i':0x69da093c113d3b61,'j':0x69da093c113d3b97}
def sha(x):return hashlib.sha256(x).hexdigest()
def now():return datetime.now(timezone.utc).isoformat()
def write(p,x):
    if isinstance(x,str):x=x.encode('utf-8')
    if p.exists():assert p.read_bytes()==x,('refusing conflicting output',str(p))
    else:p.write_bytes(x)
def table(p,rows):
    import io
    s=io.StringIO(newline='');w=csv.DictWriter(s,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows);write(p,s.getvalue())
def chase(ops):
    if not ops:return '''    li t1, 2097152
chase:
    ld t0, 0(t0)
    addi t1, t1, -1
    bnez t1, chase
    xor a0, t0, s3
    snez a0, a0
    li a7, 93
    ecall

'''
    assert ops%4==0
    return f'''    li s9, 37
    li s10, 3
    li t1, 2097152
chase:
    ld t0, 0(t0)
    .rept {ops//4}
    xor s9, s9, t0
    mul s9, s9, s10
    addi s9, s9, 7
    xor s9, s9, s3
    .endr
    addi t1, t1, -1
    bnez t1, chase
    mv a2, s9
    xor a0, t0, s3
    snez a0, a0
    li a7, 93
    ecall

'''
STREAM_INIT='''    mv a2, s1
    li t2, 4194304
    add s4, s1, t2
'''
def line(stride):
    x='stream_line:\n'+''.join(f'    ld t0, {i}(a2)\n    addi t0, t0, 1\n    sd t0, {i}(a2)\n' for i in range(0,64,8))
    x+=f'    addi a2, a2, {64*stride}\n    bltu a2, s4, stream_continue\n'
    if stride==1:x+='    mv a2, s1\n'
    else:
        x+='    sub a2, a2, s4\n'
        if stride==2:x+='    xori a2, a2, 64\n'
        x+='    add a2, s1, a2\n'
    return x+'stream_continue:\n'
COMPUTE='''    .rept 16
    mul s9, s9, s10
    addi s9, s9, 7
    xor s9, s9, s5
    .endr
    .long RPNS
'''
def markers(name,period_us,first_us,read_first):
    targets=[0];t=first_us
    while t<40000:targets.append(t);t+=period_us
    return [dict(name=name,index=i,code=8000+i,target_ns=30000000+t*1000,roi_us=t,state=('stream' if (i+read_first)%2 else 'compute')) for i,t in enumerate(targets)]
def phase(name,period_us,first_us,read_first):
    count=len(markers(name,period_us,first_us,read_first))
    branch='    bnez t2, stream_line\n' if read_first else '    beqz t2, stream_line\n'
    return STREAM_INIT+f'''    .equ RPNS, 0x0000007b | (0x07 << 25)
    .equ WORK_BEGIN, 0x0000007b | (0x5a << 25)
    li s5, 30000000
    li s6, {period_us*1000}
    li s7, 0
    li s9, 37
    li s10, 3
    li s11, {count}
    li s8, 8000
before_epoch:
'''+COMPUTE+'''    bltu a0, s5, before_epoch
next_stage:
    beq s7, s11, after_roi
    call mark
    andi t2, s7, 1
'''+branch+'''compute:
'''+COMPUTE+'''    bltu a0, s5, compute
    j next_stage
'''+line(1)+'''    .long RPNS
    bltu a0, s5, stream_line
    j next_stage
mark:
    add a0, s7, s8
    li a1, 0
    .long WORK_BEGIN
    bnez s7, regular_duration
'''+f'    li t2, {first_us*1000}\n'+'''    add s5, s5, t2
    j mark_advance
regular_duration:
    add s5, s5, s6
mark_advance:
    addi s7, s7, 1
    ret
after_roi:
    j after_roi

'''
def main():
    original=(OLD/'CHASE.S').read_text(encoding='utf-8')
    prefix=original[:original.index('    li t1, 2097152')]
    suffix=original[original.index('    .section .bss'):]
    variants={}
    for name,seed,ops in [('I0','i',0),('J0','j',0),('I32','i',32),('I40','i',40),('I48','i',48)]:variants[name]=(seed,chase(ops),dict(kind='chase',extra_ops=ops,seed=seed,loop_instructions=ops+3))
    for stride in (2,3):variants['V'+str(stride)]=('e',STREAM_INIT+line(stride)+'    j stream_line\n\n',dict(kind='stream',stride_lines=stride,seed='e',full_sweep_lines=65536))
    dynamic=[('D200',200,200,0),('D800',800,800,0),('D375',375,175,0),('R375',375,175,1)]
    allmarks=[]
    for name,p,f,r in dynamic:
        rows=markers(name,p,f,r);allmarks+=rows
        variants[name]=('e',phase(name,p,f,r),dict(kind='dynamic',period_us=p,first_us=f,read_first=r,seed='e',markers=len(rows),epoch_ns=30000000))
    tag='attempt-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    logs=HERE/'builds'/tag;logs.mkdir(parents=True)
    local=WS/tag;local.mkdir(parents=True)
    receipt=dict(started=now(),attempt=tag,local=str(local),commands=[],tools={},exit=None)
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
            text=prefix.replace('0x69da093c113d3b59',hex(SEEDS[seed]))+body+suffix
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
            write(HERE/(name+'.diff'),''.join(difflib.unified_diff(original.splitlines(True),text.splitlines(True),fromfile='old/CHASE.S',tofile='firmwareC/'+name+'.S')))
            write(HERE/(name+'.objdump.txt'),dis.replace(str(elf),name));write(HERE/(name+'.readelf.txt'),info)
            manifest.append(dict(name=name,**meta,sha256=sha(data),bytes=len(data),source_sha256=sha(text.encode()),nodes_va='0x60000000',order_va='0x411200',bss_va='0x11200',node_count=65536,node_bytes=64,work_begin='0x101d8',common_init_sha256=sha(data[0xe8:0x1dc])))
            print(name,len(data),sha(data),flush=True)
        write(HERE/'manifest.json',json.dumps(manifest,indent=2)+'\n');table(HERE/'markers_expected.csv',allmarks)
        write(HERE/'seed_registry.json',json.dumps(dict(seeds={k:hex(v) for k,v in SEEDS.items()},prior_a_h=['0x69da093c113d3b39','0x69da093c113d3bd3','0x69da093c113d3b45','0x69da093c113d3bd9','0x69da093c113d3b59','0x69da093c113d3bed','0x69da093c113d3b73','0x69da093c113d3bc7'],note='a-f from prior delegated protocols; g/h confirmed from 5.6/PROTOCOL.md; i/j distinct'),indent=2)+'\n')
        receipt['exit']=0
    except BaseException:
        receipt.update(exit=1,error=traceback.format_exc());raise
    finally:
        receipt.update(ended=now(),build_py_sha256=sha(Path(__file__).read_bytes()))
        write(logs/'build.py',Path(__file__).read_bytes());write(logs/'receipt.json',json.dumps(receipt,indent=2)+'\n')
if __name__=='__main__':main()
