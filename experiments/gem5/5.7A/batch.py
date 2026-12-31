from plan import *
from run import official,launch,now
import sys,fcntl,subprocess,concurrent.futures as cf
ROOT.mkdir(exist_ok=True)
lock=open(ROOT/'batch.lock','a+')
fcntl.flock(lock,fcntl.LOCK_NB|fcntl.LOCK_EX)
subprocess.run(['sha256sum','-c','protocol.sha256'],check=True)
assert hashlib.sha256(BINARY.read_bytes()).hexdigest()=='fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc'
part=sys.argv[1]
assert part in ('anchor','rest')
cs=mains()[:6] if part=='anchor' else mains()[6:]
if part=='rest':
    assert Path('anchor.pass').exists()
    subprocess.run(['sha256sum','-c','firmware.sha256'],check=True)
with open('progress.jsonl','a') as f, cf.ThreadPoolExecutor(max_workers=12) as pool:
    future={pool.submit(launch,c):c for c in cs if not official(c)}
    bad=[]
    for fut in cf.as_completed(future):
        c=future[fut]
        try:ok=fut.result()==0 and bool(official(c))
        except Exception as ex:print(repr(ex));ok=False
        if not ok:bad.append(c.name)
        print(json.dumps(dict(time=now(),case=c.name,pid=os.getpid(),ok=ok)),file=f,flush=True)
    print(now(),part,'done',len(cs),'new',len(future),'failed',bad)
    assert not bad
