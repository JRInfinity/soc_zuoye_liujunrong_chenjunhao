"""SOC54B fixed input manifest. No online reads of validation runs."""
from pathlib import Path
import shlex, json
from dataclasses import dataclass,asdict
BATCH=Path(__file__).resolve().parent
ROOT=Path('build-work').resolve()/BATCH.name
PROJECT=BATCH.parent
C44=PROJECT/'4.4C'
B44=PROJECT/'4.4B'
C43=PROJECT/'4.3C'
V41=PROJECT/'4.1'
BLIND=PROJECT/'4.2V'
import csv
OLD=PROJECT/'5.1-5.2'
SA=PROJECT/'5.3A'
CAL=PROJECT/'4.2M'
BINARY=Path('build-work').resolve()/OLD.name/'gem5/build/RISCV/gem5.opt'
CAL_OLD=T=None
US=1000000
EPOCH=25_000*US
ONLINE=REGULAR=()
PERIOD={'e75O':25,'e75OS500':25,'e75SDn':33,'e75HDn':40}
@dataclass(frozen=True)
class Case:
    input:str
    mode:str
    k:int=0
    delta:int=0
    kind:str='main'
    window_us:int=40000
    phase:int=500
    hz:int=75
    seed:str='e'
    block:int=4
    @property
    def addr(self):return self.input[3:].split('S500')[0]
    @property
    def layout(self):return 'S' if self.input.endswith('S500') else 'A'
    @property
    def name(self):return self.input+'-'+self.mode+('-smoke' if self.kind=='smoke' else '')
    @property
    def period(self):return 24 if self.mode=='cpu-only' else PERIOD[self.input]
    @property
    def base_case(self):return self.input+'-cpu-only'
    @property
    def ref(self):return self.base_case if self.mode=='cpu-only' else self.input+'-fixed'+str(self.period)
def bases():return [Case(i,m) for i in PERIOD for m in ('cpu-only','hold')]
def pulses():
    if not (BATCH/'selection.csv').exists():return []
    rows=[]
    for r in csv.DictReader((BATCH/'selection.csv').open()):
        for tag,v in [('signal','k'),('control','m')]:
            c=Case(r['input'],r[tag][len(r['input'])+1:],int(r[v]),-1 if r['action']=='fast' else 1)
            assert c.name==r[tag] and 5<=c.k<=395
            rows.append(c)
    assert len(rows)==len(set(c.name for c in rows))==48
    return rows
def mains():return bases()+pulses()
def preflights():return []
def probes():return [Case('e75O',name,5,step,'smoke',1000) for name,step in [('minus',-1),('plus',1)]]
def all_cases():return probes()+mains()
def historical(c):return OLD/'runs'/c.ref/'attempt-01'
def arguments(c,dest):
    args=shlex.split((historical(c)/'command.txt').read_text())
    assert args[0]==str(BINARY) and args[args.index('--budget-period')+1]==str(c.period)
    args[1:3]=['--outdir='+str(dest),str(BATCH/'system_direction.py')]
    args[args.index('--roi-slices')+1]=str(c.window_us//100)
    args[args.index('--roi-ticks')+1]=str(c.window_us*US)
    if c.k:args.extend(['--pulse-k',str(c.k),'--pulse-step',str(c.delta)])
    return args
