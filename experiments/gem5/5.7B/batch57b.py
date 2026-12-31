from plan import *
from run import launch,official,now
import fcntl,sys,concurrent.futures as cf,subprocess,time,shutil
ROOT.mkdir(exist_ok=True)
lock=open(ROOT/'batch.lock','a+')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
stage=sys.argv[1];assert stage in ('regress','mechanism')
def event(label,**args):
    with open('order.jsonl','a+') as f:
        f.seek(0);seq=sum(1 for _ in f)+1
        print(json.dumps(dict(seq=seq,stage=stage,pid=os.getpid(),time=now(),mono_ns=time.monotonic_ns(),event=label,**args)),file=f,flush=True)
        os.fsync(f.fileno())
def check(f):
    subprocess.run(['sha256sum','-c',f],check=True)
    event('hashes_verified',name=f,digest=hashlib.sha256(Path(f).read_bytes()).hexdigest())
check('protocol.sha256');check('firmware.sha256')
assert hashlib.sha256(BINARY.read_bytes()).hexdigest()=='fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc'
if stage=='mechanism':
    check('mechanism.sha256')
    assert Path('regress.pass').exists() and all(official(c) for c in mains()[:30])
jobs=int(sys.argv[2]); assert 1<=jobs<=12
cs=[c for c in mains() if (c.role in BASE)==(stage=='regress') and not official(c)]
event('dispatch',n=len(cs),workers=jobs,cases=[c.name for c in cs])
os.nice(8)
with cf.ThreadPoolExecutor(max_workers=jobs) as pool:
    future={pool.submit(launch,c):c for c in cs}
    bad=[]
    for fut in cf.as_completed(future):
        c=future[fut]
        try:ok=fut.result()==0 and bool(official(c))
        except Exception as ex:print(repr(ex));ok=False
        if not ok:bad.append(c.name)
        event('done',case=c.name,ok=ok,free=shutil.disk_usage('.').free)
event('batch_complete',failed=bad)
assert not bad,bad
