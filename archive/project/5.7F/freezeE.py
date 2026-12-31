from analysis_plan import *
import dispatchE as dd
from dataclasses import replace
from pathlib import Path
from subprocess import run as execute
from itertools import product
dd.stage='development'
def freeze():
    guard=dd.lock()
    assert len(regressions())==8 and Path('regress.pass').is_file()
    checks=next(csv.DictReader(open('reviewE/regression-review-01/status.csv')))
    assert int(checks['audited'])==8 and int(checks['errors'])==0,checks
    for file in ['regress.sha256','regress.pass','external.sha256','firmware.sha256']:
        execute(['sha256sum','--quiet','-c',file],check=True)
    execute(['python3','-B','unitE.py'],check=True)
    plan=loadp('baseline/inputs.csv')
    assert len(plan)==32
    out=[replace(c,role='Multi12',kind='main') for c in plan]
    first=['I48-H0-XI48-75','I48-H0-XI32-75','I48-H0-XI48-90','I48-H0-XI32-90']
    assert len(out)==len(set(c.name for c in out))==32
    out.sort(key=lambda c:first.index(c.input) if c.input in first else len(first))
    assert set(first)<={c.input for c in out}
    dd.writer('cases.csv',[dict(c.detail(),phase='development') for c in out])
    def args(c):
        orig=reference(c)
        p=orig/'runs'/(c.input+'-Zero20')/'attempt-01'
        argv=json.loads((p/'receipt.json').read_text())['argv']
        assert argv[0]==str(BINARY) and argv[argv.index('--direction-mode')+1]=='zero20'
        a=[s.replace(orig.name,BATCH.name) for s in argv]
        a[1]='--outdir='+str(ROOT/'runs'/c.name/'attempt-01')
        a[2]=str(BATCH/'system_activity_e.py')
        a[a.index('--direction-mode')+1]=c.mode
        for opt in ('--cpu0-binary','--binary','--binary-second','--input','--input-second'):
            i=a.index(opt)+1
            assert dd.sha(a[i])==dd.sha(argv[i])
        return a
    with open('planned.jsonl','x') as f:
        for c in out:print(json.dumps({'case':c.name,'argv':args(c)},ensure_ascii=False),file=f)
    cc=[]
    for x in plan:
        for role in ('U','F40','P40','P12','Boost','Joint','Zero12','Zero20'):
            c=replace(x,role=role,kind='reuse')
            src=reference(c)/'runs'/c.name/'attempt-01'
            r=json.loads((src/'receipt.json').read_text())
            assert r['archive']=='verified' and r['exit']==0
            cc.append(dict(case=c.name,input=c.input,role=c.role,study='history' if c.group=='heavy' else 'primary',origin=reference(c).name,path=os.path.relpath(src,BATCH),receipt=dd.sha(src/'receipt.json'),stats=next(z['raw_sha256'] for z in r['raw'] if z['raw_file']=='stats.txt'),command=dd.sha(src/'command.txt')))
    dd.writer('references.csv',cc)
    assert len(cc)==256
    srcs='PROTOCOL.md cases.csv references.csv planned.jsonl implement.py evidence/controller.diff evidence/unitE.txt unitE.py activity_control_e.py activity_driver_e.py system_activity_e.py analysis_plan.py freezeE.py regress.pass regress.sha256 baseline/cases.csv baseline/inputs.csv baseline/validation.sha256 reviewE/regression-review-01/status.csv reviewE/audit57e.py reviewE/width_audit.py reviewE/compare_formal.py reviewE/test_width_audit.py'.split()
    with open('frozen.sha256','x') as f:
        for p in sorted(srcs):print(dd.sha(p),p,sep='  ',file=f)
    dd.event('seal',sha=dd.sha('frozen.sha256'),count=len(out),refs=len(cc))
if __name__=='__main__':freeze()
