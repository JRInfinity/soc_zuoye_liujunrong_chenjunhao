"""SOC54C fixed input manifest. No online reads of validation runs."""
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
        return int(self.mode[5:]) if self.mode.startswith('fixed') else (int(self.mode[-2:]) if self.mode in ONLINE else 24)

from schedule import B2,key,counts
LAYOUTS=tuple(key(*pair) for pair in B2)
OLD=PROJECT/'5.4A'
PRIMARY=('cpu-only','fixed42','fixed40','p40','s40','ps40','fixed39','p39','s39','ps39')
EXTRA=('pm40','pm39')
def mains():return [Case(x,m,kind='control' if m in EXTRA else 'main') for x in LAYOUTS for m in PRIMARY+EXTRA]
def probes():return [Case(LAYOUTS[j],'ps40',kind='smoke',window_us=2000) for j in (0,2)]
def preflights():return []
def all_cases():return probes()+mains()
def historical(c):
    if c.kind=='smoke' or c.mode not in ('cpu-only','fixed40','fixed42','p40'):return None
    return OLD/'runs'/(c.input+'-'+('prr' if c.mode=='p40' else c.mode))/'attempt-01'
def pm_path(c):return BATCH/'pm'/(c.name+'.json')
def arguments(c,dest):
    raw=shlex.split((OLD/'runs'/('e75'+c.addr+'-fixed40')/'attempt-01/command.txt').read_text())
    assert raw[0]==str(BINARY)
    raw[1]='--outdir='+str(dest);raw[2]=str(BATCH/'system_direction.py')
    for k,v in [('--layout',c.addr),('--mode','cpu-only' if c.mode=='cpu-only' else 'performance'),('--roi-slices',c.window_us//100),('--roi-ticks',c.window_us*US),('--budget-period',c.period)]:
        assert raw.count(k)==1
        raw[raw.index(k)+1]=str(v)
    if c.mode in ONLINE:raw+=['--direction-mode',c.mode]
    if c.mode in EXTRA:
        f=pm_path(c)
        import hashlib
        assert hashlib.sha256(f.read_bytes()).hexdigest()==f.with_suffix('.sha256').read_text().split()[0]
        raw+=['--pm-windows',','.join(map(str,json.loads(f.read_text())['windows'])) or 'none']
    return raw
