"""Only campaign entry for SOC54C. One owner via flock; never reuse failed attempt directories."""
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
    from pm_schedule import lock as lock_pm
    own=open(ROOT/'campaign.lock','a')
    fcntl.flock(own,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cmd=sys.argv[1];jobs=int(sys.argv[2]);assert cmd in ('smoke','base','joint','control','all') and 1<=jobs<=12
    worklist=all_cases()
    subprocess.run(['sha256sum','-c','frozen_inputs.sha256'],check=True)
    assert (BATCH/'unit.json').is_file()
    write_json(BATCH/'pid.json',dict(owner=os.getpid(),started=now(),argv=sys.argv,task='SOC54C'))
    def verified(c):
        return official(c) and (BATCH/'analysis'/c.name/official(c).name/'audit.json').exists()
    if cmd=='smoke':
        run_group('smoke',probes(),2)
        print(now(),'smoke done')
        sys.exit()
    assert (BATCH/'smoke.pass').is_file() and all(verified(c) for c in probes())
    def wave(seq):
        return [c for m in seq for c in mains() if c.mode==m]
    bases=wave(('cpu-only','fixed40','fixed42','p40'))
    joint=wave(('ps40','ps39','s40','s39','fixed39','p39'))
    pm=wave(('pm40','pm39'))
    for lab,cs in [('base',bases),('joint',joint),('control',pm)]:
        if cmd not in ('all',lab):continue
        if lab=='joint':assert all(verified(c) for c in bases)
        if lab=='control':
            assert all(verified(c) for c in joint)
            for c in pm:
                match=next(m for m in joint if m.name==c.name.replace('-pm','-ps'))
                value=int((BATCH/'analysis'/match.name/official(match).name/'pulse_count.txt').read_text())
                print('lock',lock_pm(c,value),flush=True)
        for i in range(0,len(cs),jobs):
            group=cs[i:i+jobs]
            run_group(lab+str(i//jobs),group,jobs)
            audit_group(group,3)
            print(now(),lab,i,'AUDITED',flush=True)
