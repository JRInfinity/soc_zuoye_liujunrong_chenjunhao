#!/usr/bin/env python3
"""SOC57A, build only the four new RV64 CPU0s. Run with python3 -B under WSL."""
import csv, difflib, hashlib, json, os, pathlib, re, shlex, subprocess, traceback
from datetime import datetime, timezone
from pathlib import Path
here=Path(__file__).resolve().parent
ws=Path.home()/'5.7A'/'firmware-build'
binutils=(Path(__import__("os").environ.get("FINAL_GEM5_WORK", str(Path.home() / "soc-final-build"))) / "binutils/usr")
env={**os.environ,'LD_LIBRARY_PATH':str(binutils/'lib/x86_64-linux-gnu')}
def sha(data):
    return hashlib.sha256(data).hexdigest()
def write(path,data):
    if isinstance(data,str):data=data.encode()
    if path.exists():assert path.read_bytes()==data,('refusing to overwrite',path)
    else:path.write_bytes(data)
def now():return datetime.now(timezone.utc).isoformat()

def chase(n):
    return f'''    li s9, 37
    li s10, 3
    li t1, 2097152
chase:
    ld t0, 0(t0)
    # Loop-carried checksum, independent of the next pointer address.
    .rept {n}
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
stream_init='''    # In-place 8-byte update. Cursor stays live across compute intervals.
    mv a2, s1
    li t2, 4194304
    add s4, s1, t2
'''
line='''stream_line:
''' + ''.join(f'''    ld t0, {i}(a2)
    addi t0, t0, 1
    sd t0, {i}(a2)
''' for i in range(0,64,8))+'''    addi a2, a2, 64
    bltu a2, s4, stream_continue
    mv a2, s1
stream_continue:
'''
compute='''    .rept 16
    mul s9, s9, s10
    addi s9, s9, 7
    xor s9, s9, s5
    .endr
    .long RPNS
'''
phase=stream_init+'''    .equ RPNS, 0x0000007b | (0x07 << 25)
    .equ WORK_BEGIN, 0x0000007b | (0x5a << 25)
    li s5, 30000000
    li s6, 500000
    li s7, 0
    li s9, 37
    li s10, 3
    li s11, 80
    li s8, 8000
    # Already initialized and chased; do only register work until epoch.
before_epoch:
'''+compute+'''    bltu a0, s5, before_epoch
compute_begin:
    beq s7, s11, after_roi
    call mark
compute:
'''+compute+'''    bltu a0, s5, compute
    call mark
'''+line+'''    .long RPNS
    bltu a0, s5, stream_line
    j compute_begin
mark:
    add a0, s7, s8
    li a1, 0
    .long WORK_BEGIN
    add s5, s5, s6
    addi s7, s7, 1
    ret
after_roi:
    j after_roi

'''
def main():
    old=(here/'CHASE.S').read_text()
    prefix=old[:old.index('    li t1, 2097152')]
    suffix=old[old.index('    .section .bss'):]
    variants={'LIGHT':chase(1),'HEAVY':chase(16),'STREAM':stream_init+line+'    j stream_line\n\n','PHASE':phase}
    tag='attempt-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    logs=here/'builds'/tag; logs.mkdir(parents=True)
    local=ws/tag; local.mkdir(parents=True)
    receipt=dict(started=now(),local=str(local),attempt=tag,commands=[],exit=None,tools={},files=[])
    def cmd(tool,*args):
        prog=binutils/'bin'/('riscv64-linux-gnu-'+tool)
        line=[str(prog),*args]
        receipt['commands'].append(shlex.join(line))
        p=subprocess.run(line,env=env,cwd=local,capture_output=True)
        with (logs/'build.log').open('ab') as f:
            f.write(('$ '+shlex.join(line)+'\n').encode()+p.stdout+p.stderr)
        p.check_returncode();return p.stdout.decode()
    try:
        for tool in ('as','ld','objdump','readelf'):
            prog=binutils/'bin'/('riscv64-linux-gnu-'+tool)
            receipt['tools'][tool]=dict(path=str(prog),sha256=sha(prog.read_bytes()),version=cmd(tool,'--version').splitlines()[0])
        ref=(here/'CHASE').read_bytes()
        files={}
        for name in ('CHASE',*variants):
            unit=local/name;unit.mkdir()
            src=unit/(name+'.S');elf=unit/name;obj=unit/'mapped.o'
            text=old if name=='CHASE' else prefix+variants[name]+suffix
            write(src,text)
            write(logs/(name+'.S'),text)
            if name=='CHASE':write(elf,ref)
            else:
                cmd('as','-march=rv64im','-mabi=lp64','-o',str(obj),str(src))
                cmd('ld','-m','elf64lriscv','-static','-Tbss=0x11200','-o',str(elf),str(obj))
                files[name+'.diff']=''.join(difflib.unified_diff(old.splitlines(True),text.splitlines(True),fromfile='CHASE.S',tofile=name+'.S'))
                files[name+'.S']=text;files[name]=elf.read_bytes()
            dis=cmd('objdump','-d','-M','no-aliases',str(elf))
            info=cmd('readelf','-W','-h','-S','-l','-s',str(elf))
            files[name+'.objdump.txt']=dis.replace(str(elf),name)
            files[name+'.readelf.txt']=info
            data=elf.read_bytes()
            assert data[0xe8:0x1dc]==ref[0xe8:0x1dc],('different shared initialization',name)
            assert 'Entry point address:               0x100e8' in info
            assert re.search(r'0000000000011200\s+0 NOTYPE.* nodes$',info,re.M)
            assert re.search(r'0000000000411200\s+0 NOTYPE.* order$',info,re.M)
            assert '0000000000011200' in info and '0x440000 RW' in info
            assert 'b400007b' in dis
            ops=re.findall(r'^\s*([0-9a-f]+):\s+[0-9a-f]{8}\s+(\S+)',dis,re.M)
            op=[v for pc,v in ops if int(pc,16)>=0x101dc]
            if name in ('CHASE','LIGHT','HEAVY'):
                count={'CHASE':0,'LIGHT':1,'HEAVY':16}[name]
                start=op.index('ld')
                assert op[start:start+3+count*4]==['ld']+['xor','mul','addi','xor']*count+['addi','bne'],(name,op)
            else:
                start=op.index('ld')
                assert op[start:start+24]==['ld','addi','sd']*8 and op.count('ld')==op.count('sd')==8
                if name=='PHASE':assert op.count('mul')==32 and len(re.findall(r'^\s*[0-9a-f]+:\s+0e00007b\s',dis,re.M))==3
            receipt['files'].append(dict(name=name,sha256=sha(data),bytes=len(data),source_sha256=sha(src.read_bytes()),common_code_sha256=sha(data[0xe8:0x1dc]),nodes_va='0x60000000',unused_bss_nodes='0x11200',order_va='0x411200',work_begin='0x101d8'))
            print(name,sha(data),flush=True)
        for file,data in files.items():write(here/file,data)
        write(here/'manifest.json',json.dumps(receipt['files'],indent=2)+'\n')
        receipt['exit']=0
    except BaseException:
        receipt.update(exit=1,error=traceback.format_exc());raise
    finally:
        receipt.update(ended=now(),build_py_sha256=sha(Path(__file__).read_bytes()))
        write(logs/'build.py',Path(__file__).read_bytes())
        write(logs/'receipt.json',json.dumps(receipt,indent=2)+'\n')
if __name__=='__main__':main()
