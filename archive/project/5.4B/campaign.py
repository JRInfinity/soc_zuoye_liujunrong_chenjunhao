"""Only campaign entry for SOC54B. One owner via flock; never reuse failed attempt directories."""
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
    ROOT.mkdir(exist_ok=True)
    own=open(ROOT/'campaign.lock','a')
    fcntl.flock(own,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cmd=sys.argv[1];jobs=int(sys.argv[2]);assert cmd in ('smoke','bases','pulse') and 1<=jobs<=12
    worklist=all_cases()
    subprocess.run(['sha256sum','-c','frozen_inputs.sha256'],check=True)
    write_json(BATCH/'pid.json',dict(owner=os.getpid(),started=now(),argv=sys.argv,task='SOC54B'))
    if cmd in ('smoke','bases'):
        run_group('smoke',probes(),2)
        audit_group(probes(),2)
        subprocess.run([sys.executable,'-B','smoke_check.py'],check=True)
    if cmd=='bases':
        run_group('bases',bases(),min(8,jobs))
        audit_group(bases())
    if cmd=='pulse':
        assert len(pulses())==48 and (BATCH/'approved.sha256').exists()
        subprocess.run(['sha256sum','-c','approved.sha256'],check=True)
        for idx in range(0,48,jobs):
            group=pulses()[idx:idx+jobs]
            run_group('pulse'+str(idx),group,jobs)
            audit_group(group)
            print(now(),'passed',idx+len(group),flush=True)
    print(now(),cmd,'PASS',flush=True)
