"""Only campaign entry for SOC51-52. One owner via flock; never reuse failed attempt directories."""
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

if __name__=='__main__':
    own=open(ROOT/'campaign.lock','a')
    fcntl.flock(own,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cmd=sys.argv[1]
    jobs=int(sys.argv[2])
    assert 1<=jobs<=12 and (BATCH/'new_binary.txt').read_text().strip()==str(BINARY)
    expected=[p.read_text().split()[0] for p in BATCH.glob('build.*/gem5.sha256')]
    assert digest(BINARY)[1] in expected
    worklist=all_cases()
    table(BATCH/f'manifest-{cmd}.csv',[dict(case=c.name,**asdict(c),base_case=c.base_case,period=c.period,group=c.input) for c in worklist])
    write_json(BATCH/'pid.json',dict(owner=os.getpid(),started=now(),argv=sys.argv,task='SOC51-52'))
    pilotkeys=['e75HDn-cpu-only','e75HDn-fixed40','e75O-cpu-only','e75O-fixed28','e75O-force',
               'e75HDn-one0','e75HDn-one1','e75HDn-alt','e75HDs-cpu-only','e75HDs-fixed40','e75OS100-cpu-only','e75OS100-fixed28']
    index={c.name:c for c in worklist}
    if cmd in ('pilot','main'):
        run_group('ring',probes(),2)
        for c in probes():check_ring(c)
        run_group('pilot',[index[n] for n in pilotkeys],jobs)
        if cmd=='main':
            assert (BATCH/'regression.ok').is_file()
            run_group('primary',mains(),jobs)
    elif cmd=='extra':
        assert (BATCH/'regression.ok').is_file()
        run_group('extra',supplements(),jobs)
    elif cmd=='check':
        for c in probes():check_ring(c)
    else:raise ValueError(cmd)
    print(now(),cmd,'FINISHED',flush=True)
