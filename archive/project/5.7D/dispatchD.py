import fcntl,os,time,shlex,hashlib,sys,csv,json,subprocess,shutil,concurrent.futures as cf
from pathlib import Path
from types import SimpleNamespace as NS
import run
from plan import ROOT,BATCH,BINARY
from archive_io import now
assert Path.cwd()==BATCH and ROOT.exists()
OLD=BATCH.parent/'5.7C'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def event(label,**kw):
    with open('order.jsonl','a+') as f:
        f.seek(0);prev=f.readlines()
        row=dict(seq=len(prev)+1,stage=stage,event=label,time=now(),pid=os.getpid(),mono=time.monotonic_ns(),prev=hashlib.sha256((prev[-1] if prev else '').encode()).hexdigest(),**kw)
        print(json.dumps(row,separators=(',',':')),file=f,flush=True);os.fsync(f.fileno())
def lock():
    f=open(ROOT/'batch.lock','a+');fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);return f
def writer(fn,rows):
    with open(fn,'x',newline='') as f:
        w=csv.DictWriter(f,rows[0],lineterminator='\n');w.writeheader();w.writerows(rows)
def regression():
    cases=['I40-H0-75-'+s for s in ['U','F40','P40','Joint']]+['D375-H0-90-Boost','D375-H0-90-Joint','V2-H1-75-P12','I48-H0-XV2-75-Joint']
    rows=[dict(x,kind='regression',phase='regression') for x in csv.DictReader(open('baseline/cases.csv')) if x['case'] in cases]
    assert len(rows)==8
    writer('regress.csv',rows)
    with open('regress.jsonl','x') as f:
        for c in cases:
            argv=json.load(open(OLD/'runs'/c/'attempt-01/receipt.json'))['argv']
            args=[s.replace(OLD.name,BATCH.name) for s in argv]
            assert args[0]==str(BINARY) and args[1]=='--outdir='+str(ROOT/'runs'/c/'attempt-01')
            for a,b in zip(argv[2:],args[2:]):
                if a!=b:assert sha(a)==sha(b)
            print(json.dumps(dict(case=c,argv=args)),file=f)
    fs=['regress.csv','regress.jsonl','REGRESSION.md','worker.sh','dispatchD.py','run.py','plan.py','archive_io.py','external.sha256','firmware.sha256','upstream/calibration.csv']
    for orig in ('baseline/validation.sha256','baseline/regression.sha256'):
        for s in open(orig):
            h,p=s.strip().split(None,1)
            if (p.endswith('.py') or p.startswith('firmwareC/')) and Path(p).exists():
                assert sha(p)==h,p
                fs.append(p)
    with open('regress.sha256','x') as f:
        for p in sorted(set(fs)):print(sha(p),p,sep='  ',file=f)
    event('seal',sha=sha('regress.sha256'))
def launch(stage,n):
    a,b,m=('regress.csv','regress.jsonl','regress.sha256') if stage=='regression' else ('cases.csv','planned.jsonl','frozen.sha256')
    for h in (m,'external.sha256','firmware.sha256'):
        subprocess.run(['sha256sum','--quiet','-c',h],check=True)
        event('checked',file=h,sha=sha(h))
    assert any(v['event']=='seal' and v['stage']==stage and v['sha']==sha(m) for v in map(json.loads,open('order.jsonl')))
    if stage!='regression':assert Path('regress.pass').exists()
    assert 1<=n<=12
    jobs={x['case']:x['argv'] for x in map(json.loads,open(b))}
    cs=[NS(**r,name=r['case']) for r in csv.DictReader(open(a))]
    assert set(jobs)=={c.name for c in cs}
    def argv(c,d):
        a=jobs[c.name][:]
        assert a[0]==str(BINARY) and a[1]=='--outdir='+str(ROOT/'runs'/c.name/'attempt-01')
        a[1]='--outdir='+str(d)
        return a
    run.arguments=argv
    todo=[c for c in cs if not run.official(c)]
    os.nice(10)
    event('dispatch',workers=n,n=len(todo),cases=[c.name for c in todo])
    bad=[];pending={}
    with cf.ThreadPoolExecutor(n) as pool:
        while pending or todo:
            while todo and not bad and len(pending)<n:
                c=todo.pop(0);pending[pool.submit(run.launch,c)]=c
            if not pending:break
            for p in cf.wait(pending,return_when=cf.FIRST_COMPLETED).done:
                c=pending.pop(p)
                try:ok=(p.result()==0 and bool(run.official(c)))
                except Exception as e:print(c.name,repr(e));ok=False
                if not ok:bad.append(c.name)
                event('done',case=c.name,ok=ok,free=shutil.disk_usage('.').free)
    event('complete',failed=bad,remaining=len(todo));assert not bad and not todo
if __name__=='__main__':
    stage=sys.argv[1];assert stage in ('regression','development')
    guard=lock()
    if stage=='regression' and not Path('regress.sha256').exists():regression()
    launch(stage,int(sys.argv[2]))
