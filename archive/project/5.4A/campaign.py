"""Only campaign entry for SOC54A. One owner via flock; never reuse failed attempt directories."""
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

def audit_group(cases,workers=4):
    import subprocess
    subprocess.run([sys.executable,'-B','audit.py','--jobs',str(workers),*[c.name for c in cases]],check=True)
    for c in cases:assert (BATCH/'analysis'/c.name/official(c).name/'audit.json').is_file()
def check_smoke():
    for c in probes():
        r=json.loads((BATCH/'analysis'/c.name/official(c).name/'audit.json').read_text())
        assert r['intervals_checked']==10
        expected={'pd':5,'alt':10,'arr':5,'prr':0}[c.mode]
        assert r['gate_windows']==expected and (r['gate_idle']>0)==bool(expected)
        if c.mode=='pd':
            assert r['mask0_us']==(100 if c.addr==LAYOUTS[0] else 0)
    print('Smoke validation OK',now(),flush=True)
if __name__=='__main__':
    import subprocess
    own=open(ROOT/'campaign.lock','a')
    fcntl.flock(own,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cmd=sys.argv[1];jobs=int(sys.argv[2]);assert cmd in ('smoke','all') and 1<=jobs<=12
    worklist=all_cases()
    subprocess.run(['sha256sum','-c','frozen_inputs.sha256'],check=True)
    assert (BATCH/'diagnostic.csv').is_file() and (BATCH/'unit.json').is_file()
    write_json(BATCH/'pid.json',dict(owner=os.getpid(),started=now(),argv=sys.argv,task='SOC54A'))
    run_group('smoke',probes(),5)
    audit_group(probes())
    check_smoke()
    if cmd=='all':
        first=[c for c in mains() if c.mode in ('cpu-only','fixed40') or c.mode=='alt' and c.addr in (LAYOUTS[0],LAYOUTS[-1])]
        assert len(first)==12 and all(historical(c) for c in first)
        other=[c for c in mains() if c not in first]
        groups=[first]+[other[i:i+jobs] for i in range(0,len(other),jobs)]
        for ix,group in enumerate(groups):
            run_group('main'+str(ix+1),group,jobs)
            audit_group(group)
            print('wave',ix+1,'passed',now(),flush=True)
        print('45 long, 5 smoke OK',now())
