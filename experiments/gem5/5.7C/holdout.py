"""Validation design 5.7C. Only case generation and recorded command assembly."""
from plan import *
from functools import lru_cache
ROLES=('U','F40','P40','P12','Boost','Joint')
MAP={'H0':'B1024_000','H1':'B000_1024','SP':'B128_128'}
SEEDMAP={'i':'0x69da093c113d3b61','j':'0x69da093c113d3b97','e':'0x69da093c113d3b59'}
PHASES={'D200':(200,200,'compute'),'D800':(800,800,'compute'),'D375':(375,175,'compute'),'R375':(375,175,'stream')}
def cohort():
    # 12 single-chain: position, arithmetic ratio and a second permutation; 2 spread checks.
    for p in ('I0','J0','I32','I40','I48'):
        for h in ('H0','H1'):yield 'chain',p,h,75,'pointer-O'
    for p in ('I0','I40'):yield 'chain',p,'SP',75,'pointer-O'
    for p in PHASES:
        for hz in (75,90):yield 'phase',p,'H0',hz,'pointer-O'
    for p in ('V2','V3'):
        for hz in (75,90):yield 'stream',p,'H1',hz,'pointer-O'
    for p,other in [('I48','I48'),('I48','I32'),('I48','V2'),('V2','I48')]:
        for hz in (75,90):yield 'dual',p,'H0',hz,other
@dataclass(frozen=True)
class Test(Case):
    program:str=''
    bank:str=''
    cpu2_program:str='pointer-O'
    def detail(self):
        phase,first,state=PHASES.get(self.program,('','',''))
        return dict(**self.record(),program=self.program,bank=self.bank,cpu2_program=self.cpu2_program,
             cpu2_bank='H1' if self.group=='dual' else 'original',seed_hex=SEEDMAP[self.seed],cpu0_stage_us=phase,
             cpu0_first_us=first,cpu0_initial=state,cpu0_ops=self.program[1:] if self.group=='chain' else '',
             cpu0_line_stride=self.program[1:] if self.program.startswith('V') else '',
             phase='holdout')
@lru_cache(None)
def cases():
    out=[]
    for g,p,h,hz,other in cohort():
        cond=f'{p}-{h}'+(f'-X{other}' if g=='dual' else '')+f'-{hz}'
        for r in ROLES:
            out.append(Test(g,cond,r,MAP[h],2,p[0].lower() if p.startswith(('I','J')) else 'e',hz,50,'main',40000,p,h,other))
    assert len(out)==len(set(c.name for c in out))==192
    return out
@lru_cache(None)
def templates(role):
    return shlex.split((PRIOR/'runs'/('PHASE-H0-'+role)/'attempt-01/command.txt').read_text())
def argv(c,dest):
    args=templates(c.role).copy()
    assert args[0]==str(BINARY)
    args[1]='--outdir='+str(dest)
    args[2]=str(BATCH/('system_direction_c.py' if c.role in BASE else 'system_activity_c.py'))
    for opt,value in [('--cpu0-binary',BATCH/'firmwareC'/c.program),('--stream-fps',c.hz),('--layout',c.layout)]:
        assert args.count(opt)==1
        args[args.index(opt)+1]=str(value)
    if c.group=='dual':
        args[args.index('--binary')+1]=str(BATCH/'firmwareC'/c.cpu2_program)
        args+=['--map-core2']
    return args
if __name__=='__main__':
    data=[c.detail() for c in cases()]
    for fn,records in [('cases.csv',data),('inputs.csv',[r for r in data if r['role']=='U'])]:
        with open(fn,'x') as f:
            w=csv.DictWriter(f,fieldnames=records[0].keys(),lineterminator='\n')
            w.writeheader();w.writerows(records)
    with open('planned.jsonl','x') as f:
        for c in cases():
            line=argv(c,ROOT/'runs'/c.name/'attempt-01')
            print(json.dumps(dict(case=c.name,argv=line),ensure_ascii=False),file=f)
