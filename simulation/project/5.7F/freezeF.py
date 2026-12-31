from analysis_plan import *
import dispatchF as dd, difflib, subprocess, sys
from holdout import MAP
from pathlib import Path
def cases_f():
    configs=[
     ('dynamic','K44','H0','T275','H1','dyn275-diff'),('dynamic','K44','H0','T275','H0','dyn275-same'),
     ('dual','K44','H0','L36','H1','two-diff'),('dual','K44','H0','L36','H0','two-same'),
     ('dense','K44','H0','V5','H1','one-dense'),('dense','V5','H0','V5','H1','two-dense'),
     ('dynamic','K44','H0','T725','H1','dyn725-diff'),
     ('chain','K44','H0','pointer-O','original','mid'),
     ('spread','K44','SP','pointer-O','original','spread'),('chain','K20','H0','pointer-O','original','short'),
     ('chain','K56','H0','pointer-O','original','long'),('stream','V5','H1','pointer-O','original','stride5')]
    for strata,p,h,x,b,pair in configs:
        for hz in (75,90):
            dual=x!='pointer-O'
            ident=p+'-'+h+('-X'+x+'-'+b if dual else '')+'-'+str(hz)
            for role in ('U','F40','P40','P12','Zero20','Multi12'):
                c=FTest('dual' if dual else 'stream' if p=='V5' else 'chain',ident,role,MAP[h],2,'k',hz,50,'main',40000,p,h,x,b)
                d=dict(**c.record(),program=p,bank=h,cpu2_program=x,cpu2_bank=b,seed_hex='0x69da093c113d3b27',cpu2_seed='l' if x[0] in 'LT' else 'k' if x=='V5' else 'e',cpu2_seed_hex='0x69da093c113d3bc9' if x[0] in 'LT' else '0x69da093c113d3b27' if x=='V5' else '0x69da093c113d3b59',
                  cpu0_stage_us='',cpu0_first_us='',cpu0_initial='',cpu0_ops=p[1:] if p.startswith('K') else '',cpu0_line_stride=5 if p=='V5' else '',
                  cpu2_stage_us=x[1:] if x.startswith('T') else '',cpu2_first_us={'T275':135,'T725':315}.get(x,''),phase='validation',stratum=strata,pair=pair)
                yield c,d
def argv_f(c):
    o={'Zero20':DROOT,'Multi12':EROOT}.get(c.role,CROOT)
    t=o/'runs'/('I40-H0-75-'+c.role)/'attempt-01'
    raw=json.load(open(t/'receipt.json'))
    assert raw['exit']==0 and raw['archive']=='verified'
    a=raw['argv'].copy()
    assert a[0]==str(BINARY) and a[2].endswith('_'+{'Zero20':'d','Multi12':'e'}.get(c.role,'c')+'.py')
    a[1]='--outdir='+str(ROOT/'runs'/c.name/'attempt-01')
    a[2]=str(BATCH/(Path(a[2]).stem+'_f.py'))
    def put(k,v):
        assert a.count(k)==1
        a[a.index(k)+1]=str(v)
    put('--cpu0-binary',BATCH/'firmwareF'/c.program)
    put('--layout',c.layout);put('--stream-fps',c.hz)
    if c.group=='dual':
        put('--binary',BATCH/'firmwareF'/c.cpu2_program)
        a.extend(['--map-core2','--second-bank',str(c.cpu2_bank[-1])])
    assert all(Path(v).exists() for v in a if v.startswith('/'))
    return a
def prepare():
    rows=list(cases_f())
    assert len(set(c.name for c,d in rows))==len(rows)==144
    assert all(r['phase']=='validation' for c,r in rows)
    dd.writer('cases.csv',[r for c,r in rows])
    dd.writer('inputs.csv',[r for c,r in rows if c.role=='U'])
    with open('planned.jsonl','x') as f:
        for c,d in rows:print(json.dumps({'case':c.name,'argv':argv_f(c)},ensure_ascii=False),file=f)
    with open('evidence/adapter.diff','x') as f:
        for a,b in [('single_address_layout','addrF'),('extra_map','mapF'),('activity_driver_e','activity_driver_f')]+[(p,p+'_f') for p in ['system_activity_c','system_activity_d','system_direction_c','system_activity_e']]:
            f.writelines(difflib.unified_diff(Path(a+'.py').read_text().splitlines(True),Path(b+'.py').read_text().splitlines(True),a+'.py',b+'.py'))
    dd.event('plan',conditions=24,roles=144,plan=dd.sha('planned.jsonl'),inputs=dd.sha('inputs.csv'))
def freeze():
    assert not Path('frozen.sha256').exists() and Path('regress.pass').exists()
    cs=list(cases_f());assert list(csv.DictReader(open('cases.csv')))==[{k:str(x) for k,x in d.items()} for c,d in cs]
    assert list(map(json.loads,open('planned.jsonl')))==[dict(case=c.name,argv=argv_f(c)) for c,d in cs]
    subprocess.run(['sha256sum','--quiet','-c','regress.sha256'],check=True)
    proofs=list(csv.DictReader(open('tables/regression.csv')))
    assert len(proofs)==8 and all(p['diff']=='0' for p in proofs)
    files=['shadow.json','shadowF.py','system_activity_shadow.py','cases.csv','inputs.csv','planned.jsonl','PROTOCOL.md','freezeF.py','dispatchF.py','evidence/adapter.diff','analysis_plan.py','regress.pass','regress.sha256','tables/regression.csv','addrF.py','mapF.py','activity_driver_f.py','activity_control_e.py']
    files+=[p.as_posix() for p in Path('.').glob('system_*_f.py')]
    files+=[p.as_posix() for p in Path('firmwareF').rglob('*') if p.is_file()]
    files+=[s.strip().split(None,1)[1] for s in open('regress.sha256')]
    with open('frozen.sha256','x') as f:
        for p in sorted(set(files)):print(dd.sha(p),p,sep='  ',file=f)
    dd.event('seal',sha=dd.sha('frozen.sha256'),count=len(cs))
if __name__=='__main__':
    dd.stage='validation'
    lock=dd.lock()
    if sys.argv[1]=='prepare': prepare()
    else:freeze()
