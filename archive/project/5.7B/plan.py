from pathlib import Path
from dataclasses import dataclass,asdict
import json,os,hashlib,csv,shlex
BATCH=Path(__file__).resolve().parent
ROOT=Path('build-work').resolve()/BATCH.name
PROJECT=BATCH.parent
OLD=PROJECT/'5.4C'
PREV=PROJECT/'5.5'
V41=PROJECT/'4.1'
BINARY=Path('build-work').resolve()/PREV.name/'gem5/build/RISCV/gem5.opt'
from bank_control import ACTIVE
from single_schedule import B2,key
US=1000000
ALIASES={'U':'cpu-only','F40':'fixed40','F42':'fixed42','RR40':'rr40','Once40':'once40','P40':'p40','PS40':'ps40','shift100':'replay40','shift198':'replay40'}
SEEDS={'e':0x69da093c113d3b59,'g':0x69da093c113d3b73,'h':0x69da093c113d3bc7}
@dataclass(frozen=True)
class Case:
    group:str
    input:str
    role:str
    layout:str
    version:int
    seed:str='e'
    hz:int=75
    first1_us:int=50
    kind:str='main'
    window_us:int=40000
    @property
    def name(self):return self.input+'-'+self.role
    @property
    def mode(self):return ALIASES[self.role]
    @property
    def first3_us(self):return self.first1_us+250
    @property
    def epoch_ms(self):return 25 if self.version==1 else 30
    @property
    def period(self):return 24 if self.role=='U' else 42 if self.role=='F42' else 40
    @property
    def base_case(self):return (self.layout if self.group=='B' else self.input)+'-U'
    @property
    def reference(self):
        if self.group=='A' and self.version==1:return OLD/'runs'/('e75'+self.layout+'-'+self.mode)/'attempt-01'
        if self.group=='A' and self.version==4:return PREV/'runs'/(self.layout+'-'+self.role)/'attempt-01'
        if self.group=='B':return PREV/'runs'/(self.layout+'-P40')/'attempt-01'
    def record(self):return dict(case=self.name,input=self.input,group=self.group,role=self.role,mode=self.mode,layout=self.layout,version=self.version,seed=self.seed,hz=self.hz,epoch_ms=self.epoch_ms,first1_us=self.first1_us,first3_us=self.first3_us,base_case=self.base_case,reference=os.path.relpath(self.reference,BATCH) if self.reference else '',kind=self.kind,window_us=self.window_us)
PRIOR=PROJECT/'5.7A'
BASE=('U','F40','P40')
MORE=('P8','P12','Relax','Boost','Joint')
ALIASES.update(dict(zip(MORE,['p840','p1240','relax40','boost40','joint40'])))
ACTIVE=(*ACTIVE,*(ALIASES[m] for m in MORE))
def mains():
    return [Case('W',f'{p}-H{i}',r,('B1024_000','B000_1024')[i],2) for phase in (BASE,MORE) for p in ('CHASE','LIGHT','HEAVY','STREAM','PHASE') for i in range(2) for r in phase]
def probes():return []
def preflights():return []
def historical(c):return PRIOR/'runs'/(c.input+'-'+(c.role if c.role in BASE else 'P40'))/'attempt-01'
def arguments(c,dest):
    raw=shlex.split((historical(c)/'command.txt').read_text())
    assert raw[0]==str(BINARY)
    raw[1]='--outdir='+str(dest)
    raw[2]=str(BATCH/('system_direction.py' if c.role in BASE else 'system_activity.py'))
    if c.role in MORE:raw[raw.index('--direction-mode')+1]=c.mode
    if not c.input.startswith('CHASE'):
        raw[raw.index('--cpu0-binary')+1]=str(BATCH/'firmware'/c.input.split('-')[0])
    return raw
if __name__=='__main__':
    rows=[dict(c.record(),phase='regress' if c.role in BASE else 'mechanism',program=c.input.split('-')[0],bank=c.input.split('-')[1]) for c in mains()]
    with open('cases.csv','x') as fp:
        w=csv.DictWriter(fp,fieldnames=rows[0],lineterminator='\n');w.writeheader();w.writerows(rows)
