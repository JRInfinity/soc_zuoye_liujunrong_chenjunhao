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
def mains():
    r=[]
    for v in [1,4,2,3]:
        for i in range(2):
            l=(('B1024_000','B000_1024')[i] if v<=2 else 'C-H'+str(i))
            for m in ['U','F40','P40']:r.append(Case('A',f'A{v}-H{i}',m,l,v))
    for l in ('M-B-H0','M-H0-B','M-B-H1','M-H1-B'):
        for m in ('shift100','shift198'):r.append(Case('B','B-'+l,m,l,4))
    for g in ('C','D'):
        for seed in 'gh':
            for hz in [75,90]:
                if g=='C':
                    for a,b in B2:
                        l=key(a,b)
                        for m in ['U','F40','F42','P40','PS40']:r.append(Case(g,f'C-{seed}{hz}-{l}',m,l,1,seed,hz))
                else:
                    for l in ('M-B-H0','M-H0-B'):
                        for t in [50,180]:
                            for m in ['U','F40','F42','RR40','Once40','P40','PS40']:r.append(Case(g,f'D-{seed}{hz}-{l[2:]}-{t}',m,l,4,seed,hz,t))
    assert len(r)==len({x.name for x in r})==244
    return r
def probes():
    return [Case('X','X-e90-D180','PS40','M-B-H0',4,'e',90,180,'timing'),Case('X','X-e90-C','PS40','B768_256',1,'e',90,50,'timing',6000)]
def historical(c):return c.reference
def preflights():return []
def arguments(c,dest):
    d=OLD/'runs/e75B512_512-fixed40/attempt-01'
    raw=shlex.split((d/'command.txt').read_text())
    raw[0]=str(BINARY);raw[1]='--outdir='+str(dest);raw[2]=str(BATCH/'system_direction.py')
    vals={'--layout':c.layout,'--mode':'cpu-only' if c.role=='U' else 'performance','--roi-slices':c.window_us//100,'--roi-ticks':c.window_us*US,'--budget-period':c.period,'--gem5-source':BINARY.parents[2],'--stream-fps':c.hz,'--dynamic-epoch-ns':c.epoch_ms*1000000,'--blind-first-cpu3-us':c.first3_us,'--feedback-max-period':68 if c.hz==75 else 56}
    if c.epoch_ms==30:vals['--binary-second']=Path('build-work').resolve()/PREV.name/'phase-main'
    if c.first1_us==180:vals['--binary-second']=ROOT/'firmware/phase-offset'
    if c.version>=3:vals['--cpu0-binary']=ROOT/'firmware/e-A3' if c.version==3 else Path('build-work').resolve()/PREV.name/'dual-main'
    if c.seed!='e':
        vals['--binary']=ROOT/'firmware'/(c.seed+'-O')
        vals['--cpu0-binary']=ROOT/'firmware'/(c.seed+('-SH' if c.version==1 else '-dual'))
    for k,v in vals.items():
        assert raw.count(k)==1,k
        raw[raw.index(k)+1]=str(v)
    if c.mode in ACTIVE:raw+=['--direction-mode',c.mode]
    if c.group=='B':
        bits=(BATCH/'inputs'/(c.name+'.bits')).read_text().strip()
        assert len(bits)==400 and bits[:5]=='00000'
        raw+=['--pm-windows',','.join(str(j) for j,b in enumerate(bits,1) if b=='1') or 'none']
    return raw
if __name__=='__main__':
    for f,cs in [('manifest.csv',mains()),('diagnostics.csv',probes())]:
        with open(f,'x') as fp:
            w=csv.DictWriter(fp,fieldnames=cs[0].record(),lineterminator='\n');w.writeheader();w.writerows(x.record() for x in cs)
