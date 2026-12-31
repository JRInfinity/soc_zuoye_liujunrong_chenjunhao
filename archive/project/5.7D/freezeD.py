from analysis_plan import *
import dispatchD as dd
from dataclasses import replace
from pathlib import Path
from subprocess import run as execute
from itertools import product
dd.stage='development'
def freeze():
    guard=dd.lock()
    assert len(regressions())==8 and Path('regress.pass').is_file()
    checks=next(csv.DictReader(open('reviewD/regression-review-01/status.csv')))
    assert int(checks['audited'])==8 and int(checks['errors'])==0,checks
    for file in ['regress.sha256','regress.pass','external.sha256','firmware.sha256']:
        execute(['sha256sum','--quiet','-c',file],check=True)
    execute(['python3','-B','unitD.py'],check=True)
    plan=loadp('baseline/inputs.csv')
    assert len(plan)==32
    hard=['V2-H1-75','V2-H1-90','I48-H0-XV2-75','V2-H0-XI48-75','V2-H0-XI48-90']
    all_in=plan+[Test('heavy','HEAVY-'+h,'U',loc,2,'e',75,50,'diagnostic',40000,'HEAVY',h,'pointer-O') for h,loc in [('H0','B1024_000'),('H1','B000_1024')]]
    out=[]
    for c in all_in:
        roles=['Zero12'] if c.group=='heavy' else (['P16','P20'] if c.input in hard else [])+['Zero12','Zero20']
        for r in roles:
            out.append(replace(c,role=r,kind='diagnostic' if c.group=='heavy' else 'dose' if r in ['P16','P20'] else 'main'))
    assert len(out)==len(set(c.name for c in out))==76
    first=['V2-H1-75-P20','V2-H1-75-P16','I40-H0-75-Zero12','D375-H0-90-Zero20','I48-H0-XV2-75-Zero20','HEAVY-H0-Zero12','D200-H0-75-Zero12','I0-SP-75-Zero12']
    out.sort(key=lambda c:first.index(c.name) if c.name in first else len(first))
    dd.writer('cases.csv',[dict(c.detail(),phase='development') for c in out])
    def args(c):
        orig=reference(c)
        p=orig/'runs'/(c.input+'-Joint')/'attempt-01'
        argv=json.loads((p/'receipt.json').read_text())['argv']
        assert argv[0]==str(BINARY) and argv[argv.index('--direction-mode')+1]=='joint40'
        a=[s.replace(orig.name,BATCH.name) for s in argv]
        a[1]='--outdir='+str(ROOT/'runs'/c.name/'attempt-01')
        a[2]=str(BATCH/('system_activity_heavy.py' if c.group=='heavy' else 'system_activity_d.py'))
        a[a.index('--direction-mode')+1]=c.mode
        for opt in ('--cpu0-binary','--binary','--binary-second','--input','--input-second'):
            i=a.index(opt)+1
            assert dd.sha(a[i])==dd.sha(argv[i])
        return a
    with open('planned.jsonl','x') as f:
        for c in out:print(json.dumps({'case':c.name,'argv':args(c)},ensure_ascii=False),file=f)
    cc=[]
    for x in all_in:
        for role in ('U','F40','P40','P12','Boost','Joint'):
            c=replace(x,role=role,kind='reuse')
            src=reference(c)/'runs'/c.name/'attempt-01'
            r=json.loads((src/'receipt.json').read_text())
            assert r['archive']=='verified' and r['exit']==0
            cc.append(dict(case=c.name,input=c.input,role=c.role,study='history' if c.group=='heavy' else 'primary',origin=reference(c).name,path=os.path.relpath(src,BATCH),receipt=dd.sha(src/'receipt.json'),stats=next(z['raw_sha256'] for z in r['raw'] if z['raw_file']=='stats.txt'),command=dd.sha(src/'command.txt')))
    dd.writer('references.csv',cc)
    assert len(cc)==204
    srcs='PROTOCOL.md cases.csv references.csv planned.jsonl makeD.py control.diff unitD.py activity_control_d.py activity_driver_d.py system_activity_d.py system_activity_heavy.py analysis_plan.py freezeD.py regress.pass regress.sha256 baseline/cases.csv baseline/inputs.csv baseline/validation.sha256 reviewD/regression-review-01/status.csv'.split()
    with open('frozen.sha256','x') as f:
        for p in sorted(srcs):print(dd.sha(p),p,sep='  ',file=f)
    dd.event('seal',sha=dd.sha('frozen.sha256'),count=len(out),refs=len(cc))
if __name__=='__main__':freeze()
