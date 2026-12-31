"""Only campaign entry for SOC53B. One owner via flock; never reuse failed attempt directories."""
import csv,fcntl,sys,traceback,os,time,json,hashlib,shutil,threading
from concurrent.futures import ThreadPoolExecutor
from plan import *
from run import launch,official
from archive_io import write_json,digest,now,reserve
from native_support import table

def check_firmware(c):
    args=arguments(c,ROOT)
    for flag in ['--binary','--binary-second','--cpu0-binary','--input','--input-second']:
        if flag not in args:continue
        p=Path(args[args.index(flag)+1])
        expected=BATCH/'inputs'/p.name
        if not expected.exists():
            assert flag.startswith('--input')
            shutil.copyfile(p,expected)
        assert p.read_bytes()==expected.read_bytes(),p

def run_group(label,cases,jobs):
    reserve()
    for c in cases:check_firmware(c)
    print(now(),label,'jobs',jobs,'pending',[c.name for c in cases if not official(c)],flush=True)
    def work(c):
        try:
            if official(c): return True
            ok=launch(c)==0
            with lock:
                record(c,'archived' if ok else 'simulator_error')
            return ok
        except Exception:
            traceback.print_exc()
            with lock:record(c,'exception')
            return False
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        ok=list(pool.map(work,cases))
    if not all(ok): raise RuntimeError([c.name for c,v in zip(cases,ok) if not v])
    print(now(),label,'ALL ARCHIVED',flush=True)

lock=threading.Lock()
def record(c,label):
    with open('progress.jsonl','a') as f:
        f.write(json.dumps(dict(at=now(),case=c.name,stage=label,progress=sum(bool(official(x)) for x in worklist),
                        total=len(worklist),host_free=shutil.disk_usage('.').free,wsl_free=shutil.disk_usage(ROOT).free))+'\n')

def check_ring(c):
    import struct
    run=official(c)
    receipt=json.loads((run/'receipt.json').read_text())
    rows=[]
    for j,opt in enumerate(('--input','--input-second')):
        src=Path(receipt['argv'][receipt['argv'].index(opt)+1])
        x=struct.unpack('<768b',src.read_bytes())
        expected=[struct.pack('<256i',*(sum(x[(tile+1)*256+r*16+k]*x[16*k+col] for k in range(16))
                  for r in range(16) for col in range(16))) for tile in (0,1)]
        data=(run/f'ring{j}.bin').read_bytes()
        assert len(data)==64*1026
        seen=set()
        for start in range(0,len(data),1026):
            slot,tile=data[start:start+2]
            assert slot not in seen and tile==slot%2 and data[start+2:start+1026]==expected[tile]
            seen.add(slot)
        assert seen==set(range(64))
        rows.append(dict(case=c.name,device=j,slots=64,elements=16384,errors=0,ring_sha256=digest(run/f'ring{j}.bin')[1],
                y0=hashlib.sha256(expected[0]).hexdigest(),y1=hashlib.sha256(expected[1]).hexdigest()))
    table(run/'functional.csv',rows)
    print(c.name,'reference OK',flush=True)

from schedule import counts
def verify_immutable():
    assert digest(BINARY)[1]=='b86ea0f22313dd296135a7c794b90eb2369fb31c45849d2955b812a431941a9e'
    assert digest(BATCH/'PROTOCOL.md')[1]=='bd0a2632748b693e34c8363c77bcf6d815d66cff12ca0b9896a3a61cd58d514f'
    print('verified old gem5 and protocol',flush=True)
    from address_layout import addresses
    m=json.loads((OLD/'runs/e75HDn-fixed40/attempt-01/mapping.json').read_text())
    for addr in LAYOUTS:
        a,b,c=addresses(addr,m['pool_base'])
        assert [a,b]==m['npu_pages'] and len(set(c+a+b))==1058
        if addr in ['B128_128','B1024_000']:
            name='SDn' if addr=='B128_128' else 'HDn'
            assert c==json.loads((OLD/'runs'/f'e75{name}-fixed40/attempt-01/mapping.json').read_text())['cpu_pages']
    for case in all_cases():check_firmware(case)
    names=['system_direction.py','direction_driver.py','probe_reference.py','schedule.py','address_layout.py','plan.py','plan_tail.txt','run.py','archive_io.py','campaign.py','PROTOCOL.md','BOUNDARY_ADDENDUM.md']
    files=[BATCH/n for n in names]+[BINARY]
    args=arguments(mains()[0],ROOT)
    files+=[Path(args[args.index(f)+1]) for f in ['--binary','--cpu0-binary','--binary-second','--input','--input-second']]
    text=''.join(f'{digest(f)[1]}  {f}\n' for f in files)
    out=BATCH/'frozen_inputs.sha256'
    if out.exists():assert out.read_text()==text
    else:out.write_text(text)
def audit_group(cases):
    names=[c.name for c in cases]
    subprocess.run([sys.executable,'-B','audit.py','--jobs','4',*names],check=True)
    for c in cases:assert (BATCH/'analysis'/c.name/official(c).name/'audit.json').is_file()
if __name__=='__main__':
    import subprocess
    own=open(ROOT/'campaign.lock','a')
    fcntl.flock(own,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cmd=sys.argv[1];jobs=int(sys.argv[2])
    assert 1<=jobs<=12
    worklist=all_cases()
    verify_immutable()
    table(BATCH/'manifest.csv',[dict(case=c.name,**asdict(c),base_case=c.base_case,period=c.period,group=c.input) for c in mains()])
    used=set();remap=[]
    for part,c in roles():
        remap.append(dict(group=part,case=c.name,layout=c.addr,mode=c.mode,shared_from_B1=int(c.name in used),page_counts='|'.join(map(str,counts(c.addr)))))
        used.add(c.name)
    assert (len(remap),len(used))==(50,48)
    table(BATCH/'roles.csv',remap)
    write_json(BATCH/'pid.json',dict(owner=os.getpid(),started=now(),argv=sys.argv,task='SOC53B'))
    assert cmd in ('all','smoke','pilot')
    run_group('ring',probes(),3)
    for c in probes():check_ring(c)
    audit_group(probes())
    print('smoke OK',now(),flush=True)
    pilot=[c for c in mains() if c.addr in ('B128_128','B1024_000')]+[Case('B000_1024','cpu-only'),Case('B000_1024','fixed40')]
    assert len(pilot)==12
    if cmd in ('pilot','all'):
        run_group('pilot',pilot,jobs)
        audit_group(pilot)
        print('pilot OK',now(),flush=True)
    if cmd=='all':
        others=[c for c in mains() if c not in pilot]
        for ix in range(0,len(others),jobs):
            cases=others[ix:ix+jobs]
            run_group('wave'+str(ix//jobs+1),cases,jobs)
            audit_group(cases)
        print('48 main and 3 smoke archived and checked',now(),flush=True)
