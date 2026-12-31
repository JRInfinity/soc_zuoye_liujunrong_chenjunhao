"""SOC51-52 fixed input manifest. No online reads of validation runs."""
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
def mains():
    rows=[]
    for addr in ('HDn','HDs','SDn','O'):
        periods={'O':[28,26,24,36,40],'SDn':[28,32,34,36,40]}.get(addr,[40,42,44,28,36])
        for m in ['cpu-only',*['fixed'+str(x) for x in periods],*(['one0','one1','alt'] if addr.startswith('H') else [])]:
            rows.append(Case(addr,m))
    for p in [100,500]:
        for m in ('cpu-only','fixed24','fixed28','fixed32','fixed36','fixed40'):
            rows.append(Case('O',m,'S',p))
    assert len(rows)==len(set(c.name for c in rows))==42
    return rows
def preflights(): return [Case('O','force',kind='interface')]
def probes(): return [Case(k,'fixed28',kind='smoke',window_us=200) for k in ('HDn','O')]
def supplements():
    f=BATCH/'supplement.json'
    return [Case(**row) for row in json.loads(f.read_text())] if f.exists() else []
def all_cases():
    a=mains()+preflights()+probes()+supplements()
    assert len(set(c.name for c in a))==len(a) and len(supplements())<=30
    return a
def historical(c):return C44/'runs'/c.name/'attempt-01'
def arguments(c,dest):
    donor=C44/'runs'/f'e75{c.addr}-fixed28'/'attempt-01'
    args=shlex.split((donor/'command.txt').read_text())[3:]
    # collapse duplicate template flags, last assignment wins
    inp=Path('build-work').resolve()/C44.name/'inputs/e'
    streams=Path('build-work').resolve()/BLIND.name/'inputs'
    opts={'--compute-cycles':256,'--compute-cycles-second':256,'--dma-policy':'rt',
          '--gem5-source':BINARY.parents[2],'--mode':'cpu-only' if c.mode=='cpu-only' else 'performance',
          '--roi-slices':c.window_us//100,'--roi-ticks':c.window_us*US,'--stream-fps':c.hz,
          '--feedback-max-period':68 if c.hz==75 else 56,'--binary':inp/'pointer-O',
          '--cpu0-binary':inp/'pointer-SH' if c.addr!='O' else None,
          '--binary-second':streams/('blind-A' if c.layout=='A' else 'blind-S') if c.phase==500 else ROOT/'inputs/blind-S100',
          '--dynamic-phase-us':c.phase,'--blind-first-cpu3-us':300 if c.layout=='A' else 50,
          '--budget-period':c.period,'--direction-mode':c.mode if c.mode in ONLINE else None,'--block-us':c.block}
    for k,v in opts.items():
        while k in args:
            i=args.index(k); del args[i:i+2]
        if v is not None: args.extend([k,str(v)])
    if c.kind=='smoke': args.extend(['--map-probe','ring'])
    return [str(BINARY),'--outdir='+str(dest),str(BATCH/'system_direction.py'),*args]
