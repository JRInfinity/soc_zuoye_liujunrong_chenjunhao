"""Registered layouts and independent halves of the intervention tree."""
from dataclasses import dataclass
from itertools import product

G=10
HOLD=G+100
ROI=10000
ARM={"a":(0,False),"b0":(1,False),"b1":(2,False),"b01":(3,False)}
WINDOWS=(100,)
T=(1500,6500)
# Keep all D observation anchors from the prior driver, including otherwise unused landmarks.
ONSETS={"D":(500,1500,2500,3500,4500,4950,5000,5500,6500,7500,8500,9500)}
LAYOUTS=tuple("".join(x) for x in product("SH","RCD","ns"))

@dataclass(frozen=True)
class Case:
    name:str
    layout:str
    kind:str
    onset_us:int=0
    arm:str="a"
    window_us:int=ROI
    probe:str=""
    @property
    def input(self):
        return "D"
    @property
    def reference(self):
        return "p5000-cpu-only" if self.kind=="U" else "p5000-fixed24"
    @property
    def mode(self):
        return {"U":"cpu-only","A":"none","B":self.arm}[self.kind]

def plan():
    return [Case(f"{p}-U" if k=="U" else f"{p}-{arm}" if not t else f"{p}-{arm}-t{t:04d}",p,k,t,arm)
            for p in LAYOUTS for k,arm,t in [("U","u",0),("A","a",0),
                 *(("B",arm,t) for t in T for arm in ("b0","b1","b01"))]]

def extra():
    return [
       Case("regression-off","off","A"),Case("regression-contiguous","contiguous","A"),
       *(Case(f"ring-{p}",p,"A",window_us=300,probe="ring") for p in LAYOUTS),
       *(Case(f"chain-{c}",c+"Dn","U",window_us=200,probe="chain") for c in "SH"),
    ]

def sample_offsets(input_name, window=ROI):
    hard=set(range(0,window+1,100))
    fine=set()
    for t in ONSETS[input_name]:
        hard.update((t-100,t,t+G,t+HOLD,t+G+200))
        for w in (20,50,100):
            fine.update((t-w,t+G+w))
        fine.update(t+d for d in range(1,G))
    hard={t for t in hard if 0<=t<=window}
    return hard,{t for t in fine if 0<=t<=window}-hard
