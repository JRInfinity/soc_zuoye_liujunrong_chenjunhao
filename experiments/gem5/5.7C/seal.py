"""One time, before the validation cohort. No raw performance input."""
from holdout import *
from archive_io import digest,now
import fcntl,time,platform
lock=open(ROOT/'batch.lock','a+')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
assert not (BATCH/'validation.sha256').exists()
with open('order.jsonl') as f:ev=[json.loads(q) for q in f]
assert all(e['stage']=='regress' for e in ev)
assert ev[-1]['event']=='batch_complete' and not ev[-1]['failed']
assert (BATCH/'regress.pass').exists()
assert not any((BATCH/'runs'/c.name).exists() for c in cases())
meta=json.load(open('firmwareC/manifest.json'))
for z in meta:
    assert digest(BATCH/'firmwareC'/z['name'])[1]==z['sha256']
assert len(meta)==11 and json.load(open('firmwareC/check_elf.json'))['status']=='PASS'
orders=list(csv.DictReader(open('firmwareC/order_checks.csv')))
assert len({r['order_sha256'] for r in orders})==3 and all(int(x['match'])==int(x['ring_closure'])==1 for x in orders)
assert all(int(x['unique_nodes'])==65536 for x in orders)
oldfiles=[]
for fn in ['bank_control.py','activity_control.py','direction_driver.py','activity_driver.py','probe_reference.py','single_address_layout.py','single_schedule.py','upstream/calibration.csv','system_activity.py','system_direction.py']:
    prev=digest(PRIOR/fn)[1]
    assert digest(BATCH/fn)[1]==prev
    oldfiles.append((fn,prev,digest(BATCH/fn)[1]))
with open('tables/frozen_code.csv','x') as f:
    w=csv.writer(f,lineterminator='\n');w.writerow(['file','original','current']);w.writerows(oldfiles)
assert list(csv.DictReader(open('cases.csv')))==[{k:str(v) for k,v in c.detail().items()} for c in cases()]
external=set([BINARY,PROJECT/'check_run.py',BINARY.parents[2]/'configs/learning_gem5/part1/caches.py'])
for c,x in zip(cases(),map(json.loads,open('planned.jsonl')),strict=True):
    a=argv(c,ROOT/'runs'/c.name/'attempt-01')
    assert x['case']==c.name and x['argv']==a
    for k in ['--binary','--binary-second','--input','--input-second','--cpu0-binary']:
        src=Path(a[a.index(k)+1])
        assert src.is_file()
        if not src.is_relative_to(BATCH):external.add(src)
assert digest(BINARY)[1]=='fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc'
with open('external.sha256','x') as f:
    for p in sorted(external):
        print(digest(p)[1],p,sep='  ',file=f)
with open('validation.sha256','x') as f:
    names='PROTOCOL.md inputs.csv cases.csv planned.jsonl holdout.py launchC.py seal.py external.sha256 regression.sha256 regress.csv regress.pass tables/frozen_code.csv system_activity_c.py system_direction_c.py engineering/systems.diff extra_map.py make_systems.py'.split()
    paths={Path(s) for s in names}
    paths.update(p for p in Path('firmwareC').rglob('*') if p.is_file())
    for p in sorted(paths):print(digest(p)[1],p.as_posix(),sep='  ',file=f)
info=dict(seq=len(ev)+1,stage='holdout',event='seal',time=now(),mono_ns=time.monotonic_ns(),pid=os.getpid(),
    matrix=192,inputs=32,python=platform.python_version(),validation=digest('validation.sha256')[1],plan=digest('planned.jsonl')[1],cases=digest('cases.csv')[1])
with open('order.jsonl','a') as f:
    print(json.dumps(info),file=f);f.flush();os.fsync(f.fileno())
Path('sealed.json').write_text(json.dumps(info,indent=2)+'\n')
print(info)
