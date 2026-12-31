"""Preflight only, never substitutes final whole-matrix assertions."""
from contrastD import *
import contrastD as c
import offlineD as o
c.T=Path(sys.argv[1])
s=o.keyed(c.T/'summary.csv')
ms=o.keyed(c.T/'low_masks.csv')
print(len(s),'input tables')
o.scores(s,ms,['baseline/C.csv.gz','baseline/B.csv.gz',c.T/'windows.csv.gz'])
v=Counter()
for name,w in c.groups():
    r=s[name]
    if r['role']=='U':continue
    t=Counter()
    for z in rows(Path('pressureD')/(name+'.csv.gz')):
        t[z['src']+'_'+z['rw']]+=int(z['total'])
    for i in range(4):assert t[f'cpu{i}.data_R']==sumi(w,f'reads{i}'),name
    assert sum(1 for a,b in zip(w,w[1:]) if a['width']!=b['width'])==int(r['width_changes'])
    if r['group']=='phase' and r['role'] in ('Joint','Boost','Zero12','Zero20'):
        ev=list(timeline(r,w))
        assert len(ev)==int(r['cpu0_marks'])-1
        for e in ev:v[e['state'],e['status']]+=1
        assert sum(x['cpu0_state'] in ('compute','stream','mixed') for x in w)==400
print('PASS preliminary pressure and transition accounting',v)
