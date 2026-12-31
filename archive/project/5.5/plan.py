"""SOC55 fixed input manifest. No online reads of validation runs."""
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
BINARY=ROOT/'gem5/build/RISCV/gem5.opt'
CAL_OLD=T=None
US=1000000
EPOCH=30_000*US
from bank_control import ACTIVE
ONLINE=ACTIVE
REGULAR=('cpu-only',)+tuple('fixed'+str(i) for i in range(24,49))
SEEDS={'e':0x69da093c113d3b59}
@dataclass(frozen=True)
class Case:
    addr:str
    mode:str
    layout:str="A"
    phase:int=500
    hz:int=75
    block:int=4
    kind:str="main"
    window_us:int=40000
    seed:str="e"
    @property
    def input(self):return self.addr
    @property
    def role(self):return ALIASES[self.mode]
    @property
    def name(self):return self.addr+'-'+self.role+('' if self.kind=='main' else '-'+self.kind)
    @property
    def base_case(self):return self.addr+'-U'
    @property
    def period(self):return 42 if self.mode=='fixed42' else (24 if self.mode=='cpu-only' else 40)
from schedule import SCENES,LAYOUTS,target_times
OLD=PROJECT/'5.4C'
OLD_BIN=Path((OLD/'new_binary.txt').read_text().strip())
ALIASES={'cpu-only':'U','fixed40':'F40','fixed42':'F42','rr40':'RR40','once40':'Once40','p40':'P40','ps40':'PS40'}
MODES=list(ALIASES)
def modes(a):
    return [m for m in MODES if not (a.startswith('C-') and m not in ('cpu-only','fixed40','p40') or a.startswith('T-') and m in ('fixed42','rr40'))]
def mains():return [Case(a,m) for a in LAYOUTS for m in modes(a)]
def probes():return [Case('H-B-H0','ps40',kind=k,window_us=6000) for k in ('smoke','reference30')]+[Case(a,'p40',kind='smoke',window_us=6000) for a in ('C-H0','C-H1')]
def preflights():return []
def all_cases():return probes()+mains()
def historical(c):return None
def arguments(c,dest):
    raw=shlex.split((OLD/'runs/e75B512_512-fixed40/attempt-01/command.txt').read_text())
    assert raw[0]==str(OLD_BIN)
    raw[0]=str(OLD_BIN if c.kind=='reference30' else BINARY)
    raw[1]='--outdir='+str(dest);raw[2]=str(BATCH/'system_direction.py')
    for k,v in [('--layout',c.addr),('--mode','cpu-only' if c.mode=='cpu-only' else 'performance'),('--roi-slices',c.window_us//100),('--roi-ticks',c.window_us*US),('--budget-period',c.period),('--cpu0-binary',ROOT/'dual-main'),('--gem5-source',ROOT/'gem5'),('--binary-second',ROOT/'phase-main'),('--dynamic-epoch-ns',30000000)]:
        assert raw.count(k)==1
        raw[raw.index(k)+1]=str(v)
    if c.mode in ONLINE:raw+=['--direction-mode',c.mode]
    return raw
