"""Run independent trace and raw-file integrity checks on all complete conditions; no gem5 here."""
from plan import *
from run import official,now
from ledger57c import check
from native_support import table
import fcntl,subprocess as sp,time,sys,uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
os.nice(14)
lock=open(ROOT/'trace-reader.lock','a+');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
start=time.monotonic()
groups=defaultdict(list)
for c in regressions()+mains():groups['reg' if c.kind=='regression' else c.input].append(c)
dest=BATCH/'traceC';dest.mkdir(exist_ok=True)
index={}
for g in groups:
    for p in dest.glob(g+'.*/accepted.json'):
        assert g not in index
        index[g]=p
print(now(),'verified groups',len(index),flush=True)
while len(index)<len(groups):
    assert time.monotonic()-start<18000
    for name,items in groups.items():
        if name in index or not all(official(c) for c in items):continue
        tag=name+'.'+uuid.uuid4().hex[:6];d=dest/tag;d.mkdir()
        print(now(),'verify',tag,flush=True)
        cmd=[sys.executable,'-Bu','chainC/check.py','--label',tag,'--case',*[c.name for c in items]]
        if name=='reg':cmd.append('--include-regressions')
        with (d/'chain.log').open('x') as f:
            print(shlex.join(cmd),file=f,flush=True)
            trace=sp.Popen(cmd,stdout=f,stderr=sp.STDOUT)
            with ThreadPoolExecutor(max_workers=2) as pool:
                receipt=list(pool.map(check,[(c,p) for c in items for p in sorted((BATCH/'runs'/c.name).glob('attempt-*')) if (p/'receipt.json').exists()]))
            rc=trace.wait()
        assert rc==0,(tag,rc)
        report=json.loads((d/'chain.log').read_text().splitlines()[-1])
        assert report['checked']==len(items) and report['errors']==report['pending']==0
        assert sum(q['selected'] for q,_ in receipt)==len(items)
        table(d/'attempts.csv',[q for q,_ in receipt])
        table(d/'raw_files.csv',[q for _,x in receipt for q in x])
        marker=d/'accepted.json'
        marker.write_text(json.dumps(dict(name=name,time=now(),trace=report,full=len(receipt)),indent=2)+'\n')
        index[name]=marker
        print(now(),name,'PASS',len(receipt),flush=True)
    if len(index)<len(groups):time.sleep(45)
def readtable(p):
    with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
for name in ('attempts.csv','raw_files.csv'):
    table(BATCH/'tables'/name,[q for g in groups for q in readtable(index[g].parent/name)])
out=[]
for g in groups:
    p=index[g];directory=Path(json.loads(p.read_text())['trace']['directory'])
    for item in readtable(directory/'summary.csv'):
        out.append(dict(condition=g,trace=directory.relative_to(BATCH).as_posix(),receipt=p.relative_to(BATCH).as_posix())|item)
assert len(out)==len(set(z['case'] for z in out))==199
table(BATCH/'tables/trace_checks.csv',out)
print(now(),'trace verification complete',len(out))
