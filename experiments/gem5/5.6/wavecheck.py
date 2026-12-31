from audit import *
import time,fcntl
wave=sys.argv[1]
jobs=int(sys.argv[2])
def done(c):
    return official(c) and (output(c)/'audit.json').exists()
def main():
    lock=open(ROOT/('analysis-'+wave+'.lock'),'a+')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    cc=[c for c in all_cases() if c.group in wave]
    if wave=='ends':cc=mains()[:12]
    elif wave=='interior':cc=mains()[12:24]
    assert cc
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        queue=list(cc)
        pending={}
        last=time.monotonic()
        while queue or pending:
            for c in queue[:]:
                if done(c):queue.remove(c);continue
                if len(pending)>=jobs:break
                if official(c):
                    pending[pool.submit(task,c.name)]=c
                    queue.remove(c)
            for f in list(pending):
                if f.done():
                    c=pending.pop(f);last=time.monotonic()
                    if not f.result():raise RuntimeError(c.name)
            if queue or pending:time.sleep(3)
            assert time.monotonic()-last<2200,'No audit progress'
    print('passed',len(cc),wave,now())
if __name__=='__main__':main()
