"""Only campaign entry for SOC55. One owner via flock; never reuse failed attempt directories."""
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
if __name__=='__main__':
    import subprocess

    own=open(ROOT/'campaign.lock','a')
    fcntl.flock(own,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cmd=sys.argv[1];jobs=int(sys.argv[2]);assert cmd in ('smoke','A','B','C','all') and 1<=jobs<=12
    worklist=all_cases()
    subprocess.run(['sha256sum','-c','frozen_inputs.sha256'],check=True)
    assert (BATCH/'unit.json').is_file()
    write_json(BATCH/'pid.json',dict(owner=os.getpid(),started=now(),argv=sys.argv,task='SOC55'))
    def verified(c):
        return official(c) and (BATCH/'analysis'/c.name/official(c).name/'audit.json').exists()
    if cmd=='smoke':
        run_group('smoke',probes(),jobs)
        print(now(),'smoke done')
        sys.exit()
    assert (BATCH/'smoke.pass').is_file() and all(verified(c) for c in probes())
    assert (BATCH/'ring.pass').exists()
    def stages(k):
        return [c for c in mains() if c.addr[0] in dict(A='C',B='M',C='HT')[k]]
    for label in 'ABC':
        if cmd not in ('all',label):continue
        if label!='A': assert (BATCH/('phase'+('A' if label=='B' else 'B')+'.pass')).is_file()
        group=stages(label)
        # pair normal and continuous control per scene early
        for i in range(0,len(group),jobs):
            cs=group[i:i+jobs]
            run_group(label+str(i//jobs),cs,jobs)
            audit_group(cs,4)
            print(now(),label,i,'AUDITED',flush=True)
        subprocess.run([sys.executable,'-B','phase_check.py',label],check=True)
        print(now(),label,'PHASE CHECKED',flush=True)
