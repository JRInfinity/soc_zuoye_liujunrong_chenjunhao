"""One-shot regression gate, read-only with respect to all gem5 attempts. No simulation calls."""
from plan import *
from archive_io import now
import time,subprocess,sys
from run import official
from concurrent.futures import ThreadPoolExecutor
def submit(*args):
    print(now(),'RUN',shlex.join(args),flush=True)
    subprocess.run(args,check=True)
def ready(group):
    for c in group:
        while not official(c):
            if any((BATCH/'runs'/c.name).glob('attempt-*/receipt.json')) or time.monotonic()>deadline: raise RuntimeError(c.name)
            time.sleep(7)
def primary():
    for start in range(0,30,4):
        part=cs[start:start+4]
        ready(part)
        submit('python3','-Bu','audit.py','--jobs','2',*[c.name for c in part])
def secondary():
    outputs=[]
    for i in range(0,30,6):
        part=cs[i:i+6]
        ready(part)
        name='qualify-'+tag+'-'+str(i)
        submit('python3','-Bu','review/audit57b.py','--only','baseline','--input',part[0].input,'--input',part[3].input,'--output',name,'--jobs','2')
        outputs.append(name)
    return outputs
def read(f):return list(csv.DictReader(Path(f).open()))
def agree():
    a=read('prelim/summary.csv');b=read(PRIOR/'tables/summary.csv')
    assert len(a)==len(b)==30
    b={r['case']:r for r in b}
    for x in a:
        y=b[x['case']]
        wrong=[k for k in y if k not in ('started','ended','run','base_run') and x[k]!=y[k]]
        assert not wrong,(x['case'],wrong)
    assert all(x['differences']=='0' for x in read('prelim/regression.csv')) and len(read('prelim/regression.csv'))==30
    order=[json.loads(q) for q in Path('order.jsonl').read_text().splitlines()]
    assert order[-1]['event']=='batch_complete' and not order[-1]['failed']
    assert len({x['case'] for x in order if x['event']=='done' and x['ok']})==30
    assert all(x['seq']==i for i,x in enumerate(order,1))
    return len(order)
if __name__=='__main__':
    tag=str(os.getpid())
    cs=mains()[:30];deadline=time.monotonic()+3600
    assert not Path('regress.pass').exists()
    os.nice(9)
    with ThreadPoolExecutor(max_workers=2) as ex:
        a=ex.submit(primary);b=ex.submit(secondary)
        a.result(); audited=b.result()
    submit('python3','-Bu','assemble57.py','--partial')
    seq=agree()
    for name in audited:
        assert read(BATCH/'review'/name/'status.csv')==[dict(roles='6',windows='2400',historical_references='6',mismatches='0',errors='0')]
    with open('regress.pass','x') as f:
        print(json.dumps(dict(seq_before=seq,mono_ns=time.monotonic_ns(),time=now(),audits=audited,roles=30,windows=12000,reference=PRIOR.name)),file=f)
    print('PASS 30 baselines, 2 independent raw paths and historical summary',flush=True)
