from plan import *
import run
from schedule import target_times,SCENES
EPOCH=0
ONLINE=ACTIVE
def refs():
    return [Case('R',c.input,r,c.layout,4,kind='reference') for c in mains() if c.role=='shift100' for r in ['U','P40']]
def all_cases():return mains()+probes()+refs()
def official(c):
    if c.group=='R':return PREV/'runs'/(c.layout+'-'+c.role)/'attempt-01'
    return run.official(c)
def historical(c):return PRIOR/'runs'/('A2-'+c.input.split('-')[1]+'-'+c.role)/'attempt-01' if c.input.startswith('CHASE-') else None
Case.block=4
