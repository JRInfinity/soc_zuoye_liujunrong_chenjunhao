"""SOC53B fixed input manifest. No online reads of validation runs."""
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
ONLINE=('one0','one1','alt','force')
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

from schedule import B1,B2,key,LAYOUTS
OLD=BATCH.parent/'5.1-5.2'
def roles():
    for part,ab,ms in [('B1',B1,['cpu-only','fixed28','fixed36','fixed40','fixed42']),('B2',B2,['cpu-only','fixed40','one0','one1','alt'])]:
        for a,b in ab:
            for m in ms:yield part,Case(key(a,b),m)
def mains():
    cs=list(dict.fromkeys(c for _,c in roles()))
    assert len(cs)==48 and len(set(c.name for c in cs))==48
    return cs
def probes():
    return [Case(ks,'fixed28',kind='smoke',window_us=200) for ks in ['B1024_000','B000_1024','B064_064']]
def preflights():return []
def all_cases():return probes()+mains()
def historical(c):
    a={'B1024_000':'HDn','B128_128':'SDn'}.get(c.addr)
    f=OLD/'runs'/c.name.replace(c.addr,a or 'unavailable')/'attempt-01'
    return f if a and (f/'receipt.json').exists() else None
def arguments(c,dest):
    raw=shlex.split((OLD/'runs/e75HDn-fixed40/attempt-01/command.txt').read_text())
    raw[1]='--outdir='+str(dest);raw[2]=str(BATCH/'system_direction.py')
    assert raw[0]==str(BINARY)
    for k,v in [('--layout',c.addr),('--mode','cpu-only' if c.mode=='cpu-only' else 'performance'),('--roi-slices',c.window_us//100),('--roi-ticks',c.window_us*US),('--budget-period',c.period)]:
        assert raw.count(k)==1
        raw[raw.index(k)+1]=str(v)
    if c.mode in ONLINE:raw+=['--direction-mode',c.mode]
    if c.kind=='smoke':raw+=['--map-probe','ring']
    return raw
