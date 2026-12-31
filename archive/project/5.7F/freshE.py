"""For deliberate reproduction on Ubuntu with the matching gem5 installation. Never writes original runs."""
import sys,shlex,os,json,argparse,subprocess,fcntl,csv,datetime
from pathlib import Path
from hashlib import sha256
from concurrent.futures import ThreadPoolExecutor
R=Path(__file__).resolve().parent
def sha(f):
    h=sha256()
    with open(f,'rb') as src:
        while x:=src.read(1<<20):h.update(x)
    return h.hexdigest()
P=argparse.ArgumentParser()
P.add_argument('--case',default='all',help='Case ID or all 40 new processes including the eight regressions. Requires --run-in to execute.')
P.add_argument('--gem5',type=Path,default=Path('build-work').resolve()/'5.5/gem5')
P.add_argument('--run-in',type=Path,help='Run in a new, nonexistent directory. Default is dry-run only.')
P.add_argument('--jobs',type=int,choices=range(1,13),default=4)
a=P.parse_args()
binary=a.gem5.resolve()/'build/RISCV/gem5.opt'
assert sha(binary)=='fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc'
assert sha(binary.parents[2]/'configs/learning_gem5/part1/caches.py')==sha(R/'evidence/inputs/caches.py')
assert not sys.flags.optimize
for src in csv.DictReader((R/'evidence/inputs.csv').open()):
    assert sha(R/'evidence/inputs'/src['file'])==src['sha256']
for file in ('frozen.sha256','regress.sha256','firmware.sha256'):
    for line in (R/file).read_text().splitlines():
        h,rel=line.split('  ',1)
        assert sha(R/rel)==h,rel
cases=list(csv.DictReader((R/'cases.csv').open()))+list(csv.DictReader((R/'regress.csv').open()))
plans={x['case']:x['argv'] for k in ('regress.jsonl','planned.jsonl') for x in map(json.loads,(R/k).read_text(encoding='utf-8').splitlines())}
assert len(plans)==len(cases)==40
queue=[c for c in cases if a.case in (c['case'],'all')]
assert queue
out=a.run_in.resolve() if a.run_in else Path('/DRY_ONLY')
if a.run_in:
    assert not out.is_relative_to(R)
    out.mkdir(parents=True,exist_ok=False)
if a.run_in:os.nice(10)
def launch(row):
    where=out/row['case']
    cmd=plans[row['case']].copy()
    cmd[0]=str(binary);cmd[1]='--outdir='+str(where);cmd[2]=str(R/Path(cmd[2]).name)
    change={'--gem5-source':binary.parents[2],'--cpu0-binary':R/('firmware' if row['program']=='HEAVY' else 'firmwareC')/row['program']}
    for arg in ['--binary','--binary-second','--input','--input-second']:
        change[arg]=R/'evidence/inputs'/Path(cmd[cmd.index(arg)+1]).name
    if row['group']=='dual':change['--binary']=R/'firmwareC'/row['cpu2_program']
    for key,val in change.items():
        if key!='--gem5-source':assert val.name==Path(cmd[cmd.index(key)+1]).name
        assert val.exists()
        cmd[cmd.index(key)+1]=str(val)
    if not a.run_in:return 0
    where.mkdir()
    def now():return datetime.datetime.now().astimezone().isoformat()
    stamp=dict(start=now(),command=cmd)
    (where/'command.txt').write_text(shlex.join(cmd)+'\n')
    with (where/'simulation.log').open('wb') as f:
        env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',LC_ALL='C',TZ='Asia/Shanghai',PYTHONPATH=os.pathsep.join([str(R),str(R/'upstream')]))
        p0=subprocess.Popen(cmd,cwd=where,env=env,stdout=f,stderr=subprocess.STDOUT)
        stamp.update(pid=p0.pid)
        (where/'launch.json').write_text(json.dumps(stamp))
        stamp.update(exit=p0.wait(),end=now())
    (where/'status.json').write_text(json.dumps(stamp,indent=2)+'\n')
    return stamp['exit']
with ThreadPoolExecutor(max_workers=a.jobs) as pool:
    results=list(pool.map(launch,queue))
assert not any(results)
print('DRY CHECK only' if not a.run_in else 'new simulation exits',len(results))
