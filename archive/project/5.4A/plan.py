"""SOC54A fixed input manifest. No online reads of validation runs."""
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
BINARY=Path((BATCH/'new_binary.txt').read_text().strip())
CAL_OLD=T=None
US=1000000
EPOCH=25_000*US
from bank_control import ACTIVE
ONLINE=('alt',)+ACTIVE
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
    def input(self):
        return f'e{self.hz}{self.addr}'+(f'S{self.phase}' if self.layout=='S' else '')
    @property
    def name(self):
        return self.input+'-'+self.mode+('-8us' if self.block==8 else '')+('-smoke' if self.kind=='smoke' else '')
    @property
    def base_case(self):
        return self.input+'-cpu-only'
    @property
    def period(self):
        return int(self.mode[5:]) if self.mode.startswith('fixed') else (28 if self.mode=='force' else 40 if self.mode in ONLINE else 24)

from schedule import B2,key,counts
LAYOUTS=tuple(key(*pair) for pair in B2)
OLD=PROJECT/'5.3B'
PRIMARY=('cpu-only','fixed40','fixed42','alt','arr','prr','pd')
EXTRA=('prr80','prr90')
def mains():
    return [Case(x,m,kind='sensitivity' if m in EXTRA else 'main') for x in LAYOUTS for m in PRIMARY+EXTRA]
def probes():
    return [Case(LAYOUTS[j],m,kind='smoke',window_us=1000) for j,m in [(0,'pd'),(4,'pd'),(2,'prr'),(2,'arr'),(0,'alt')]]
def preflights():return []
def all_cases():return probes()+mains()
def historical(c):
    if c.kind=='smoke' or c.mode in ACTIVE:return None
    d=OLD/'runs'/c.name/'attempt-01'
    return d if (d/'receipt.json').is_file() else None
def arguments(c,dest):
    raw=shlex.split((OLD/'runs'/('e75'+c.addr+'-fixed40')/'attempt-01/command.txt').read_text())
    assert raw[0]==str(BINARY)
    raw[1]='--outdir='+str(dest);raw[2]=str(BATCH/'system_direction.py')
    for k,v in [('--layout',c.addr),('--mode','cpu-only' if c.mode=='cpu-only' else 'performance'),('--roi-slices',c.window_us//100),('--roi-ticks',c.window_us*US),('--budget-period',c.period)]:
        assert raw.count(k)==1
        raw[raw.index(k)+1]=str(v)
    if c.mode in ONLINE:raw+=['--direction-mode',c.mode]
    return raw
