from plan import *
from run import launch,official,now
import fcntl,sys,concurrent.futures as cf,subprocess,time,shutil
ROOT.mkdir(exist_ok=True)
lock=open(ROOT/'batch.lock','a+')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
stage='holdout'
def event(label,**args):
    with open('order.jsonl','a+') as f:
        f.seek(0);seq=sum(1 for _ in f)+1
        print(json.dumps(dict(seq=seq,stage=stage,pid=os.getpid(),time=now(),mono_ns=time.monotonic_ns(),event=label,**args)),file=f,flush=True)
        os.fsync(f.fileno())
def check(f):
    subprocess.run(['sha256sum','-c',f],check=True)
    event('hashes_verified',name=f,digest=hashlib.sha256(Path(f).read_bytes()).hexdigest())
check('regression.sha256');check('firmware.sha256')
assert hashlib.sha256(BINARY.read_bytes()).hexdigest()=='fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc'
if stage=='holdout':
    check('validation.sha256')
    assert Path('regress.pass').exists() and all(official(c) for c in regressions())
check('external.sha256')
seal=json.load(open('sealed.json'))
assert json.loads(Path('order.jsonl').read_text().splitlines()[seal['seq']-1])==seal
assert seal['validation']==hashlib.sha256(Path('validation.sha256').read_bytes()).hexdigest()
workers=int(sys.argv[1]);assert 1<=workers<=12
pref=['I48-H0-XV2-75','R375-H0-90','I0-SP-75','V3-H1-90']
cs=sorted(mains(),key=lambda c:pref.index(c.input) if c.input in pref else len(pref))
planned={r['case']:r['argv'] for r in map(json.loads,open('planned.jsonl'))}
assert all(arguments(c,ROOT/'runs'/c.name/'attempt-01')==planned[c.name] for c in cs)
todo=[c for c in cs if not official(c)]
os.nice(10)
event('dispatch',n=len(todo),workers=workers,cases=[c.name for c in todo])
bad=[]; pending={}
with cf.ThreadPoolExecutor(max_workers=workers) as queue:
    while todo or pending:
        while todo and not bad and len(pending)<workers:
            c=todo.pop(0)
            pending[queue.submit(launch,c)]=c
        if not pending:break
        done,_=cf.wait(pending,return_when=cf.FIRST_COMPLETED)
        for p in done:
            c=pending.pop(p)
            try:ok=p.result()==0 and bool(official(c))
            except Exception as ex:print(repr(ex));ok=False
            if not ok:bad.append(c.name)
            event('done',case=c.name,ok=ok,free=shutil.disk_usage('.').free)
event('batch_complete',failed=bad,remaining=len(todo))
assert not bad and not todo
