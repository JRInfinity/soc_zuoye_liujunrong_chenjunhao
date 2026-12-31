from plan import *
from schedule import target_times,SCENES
from holdout import Test
import run
CROOT=PROJECT/'5.7C'
DROOT=PROJECT/'5.7D'
DROLES={'Multi12':'multi12','Zero12':'zero12','Zero20':'zero20','P16':'p1640','P20':'p2040'}
EROOT=PROJECT/'5.7E'
EPOCH=0
ALIASES.update(DROLES);ONLINE=ACTIVE=(*ACTIVE,*DROLES.values())
MORE=(*MORE,*DROLES)
Case.block=4
@dataclass(frozen=True)
class FTest(Test):
    cpu2_bank:str='original'
def make(r):
    return FTest(r['group'],r['input'],r['role'],r['layout'],2,r['seed'],int(r['hz']),50,r['kind'],40000,r['program'],r['bank'],r['cpu2_program'],r['cpu2_bank'])
def loadp(f):return [make(r) for r in csv.DictReader(open(BATCH/f))]
def regressions():return loadp('regress.csv')
def mains():return loadp('cases.csv') if (BATCH/'cases.csv').exists() else []
def all_cases():return regressions()+mains()
def historical(c):return reference(c)/'runs'/c.name/'attempt-01' if c.kind=='regression' else None
def reference(c):return EROOT if c.kind=='regression' else CROOT
def official(c):
    if c.kind=='reuse':return reference(c)/'runs'/c.name/'attempt-01'
    return run.official(c)
def arguments(c,dest):
    s='regress.jsonl' if c.kind=='regression' else 'planned.jsonl'
    a=next(r['argv'] for r in map(json.loads,open(BATCH/s)) if r['case']==c.name)
    a[1]='--outdir='+str(dest)
    return a
def base(c):
    from dataclasses import replace
    return replace(c,role='U',kind='reuse' if c.kind=='regression' else 'main')
