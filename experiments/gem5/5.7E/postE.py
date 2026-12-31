"""One-shot verification only. Never starts a simulation or changes any old input."""
from pathlib import Path
import subprocess as sp,sys,csv,os,time,datetime,json,shlex,uuid
import fcntl
R=Path(__file__).resolve().parent
os.chdir(R)
f=open(Path.home()/R.name/'post.lock','a+');fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
os.nice(12)
def status(*a): print(datetime.datetime.now().astimezone().isoformat(timespec='seconds'),*a,flush=True)
start=time.monotonic()
def wait(job):
    where=list(Path('jobs').glob(job+'-*.start'));assert len(where)==1,where
    p=where[0].with_suffix('.exit')
    while not p.exists() and time.monotonic()-start<5500:time.sleep(10)
    assert int(p.read_text())==0,p
    status('prerequisite',p,'ok')
def launch(tag,*args):
    command=[sys.executable,'-Bu',*args]
    log=Path('jobs')/('post_'+tag+'-'+uuid.uuid4().hex[:6]+'.log')
    with log.open('x') as out:
        print(shlex.join(command),file=out,flush=True)
        status('run',log,shlex.join(command)[:100])
        return sp.Popen(command,stdout=out,stderr=sp.STDOUT)
def need(p):assert p.wait()==0,p.args
if __name__=='__main__':
    wait('mainE')
    assert not (Path('auditE')/'new-final-01').exists()
    assert not Path('tables/windows.csv.gz').exists()
    evidence=launch('evidence','auditE/evidence_check.py','--new','--out','new-final-01')
    pressure=launch('pressure','pressureD.py','new')
    wait('watcher')
    waves=[p.parent.name for p in sorted(Path('reviewE').glob('wave-*/status.csv')) if next(csv.DictReader(p.open()))['errors']=='0']
    assert len(waves)==32
    need(launch('assemble','assembleE.py'))
    compare=launch('compare','reviewE/compare_formal.py',*waves,'--output','formal-crosscheck-01')
    graph=launch('graph','statsE/plot_results.py','tables/summary.csv','--out','statsE/plots')
    need(pressure)
    paired=launch('paired','contrastE.py')
    branch=launch('branch','branchE.py')
    need(branch)
    need(launch('edges','edgesE.py'))
    for p in (paired,compare,graph,evidence):need(p)
    wait('inventory')
    need(launch('receipts','receiptsE.py'))
    need(launch('transfer','transferE.py'))
    status('all analysis checks passed')
