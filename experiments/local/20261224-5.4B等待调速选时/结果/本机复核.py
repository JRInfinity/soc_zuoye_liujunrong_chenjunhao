"""从远端精简表复核干预、组内配对与对照；不将多条独立运行当成一次闭环。"""
from pathlib import Path
from collections import Counter
from math import isclose
import csv,hashlib
root=Path(__file__).resolve().parent
def read(name):
    with (root/name).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))
def h(name):return hashlib.sha256((root/name).read_bytes()).hexdigest()
for r in read('校验指纹.csv'):
    assert h(r['file'])==r['sha256']
    assert len(read(r['file']))==int(r['rows'])
assert h('selection.csv')=='f896be6fe66eae22bd3c7ee2f4b53b0f29be02082954fb799dc4eb8e4951bc45'
R={r['case']:r for r in read('roles.csv')}
W={(r['case'],int(r['span'])):r for r in read('effects.csv')}
S=read('selection.csv')
T={r['pair']:r for r in read('timing.csv')}
assert (len(R),len(W),len(S),len(T))==(56,144,24,24)
def n(r,k):return int(r[k])
def tiles(r):return n(r,'npu0_tiles')+n(r,'npu1_tiles')
passed=0
for r in R.values():
    if r['mode']=='cpu-only':continue
    ref=R[r['input']+'-hold']
    assert R[r['base_case']]['input']==r['input']
    assert min(float(r[f'cpu{i}_ratio']) for i in range(4))>.9
    assert n(r,'isp_loss')==n(r,'display_loss')==0
    assert n(ref,'pass40')==n(r,'pass40')==int(n(r,'low_slices')<=40)
    passed+=n(r,'pass40')
assert passed==26
for (key,span),r in W.items():
    assert n(r,'d_low')==n(r,'actual_low')-n(r,'hold_low')==n(r,'added')-n(r,'removed')
    assert n(r,'d_tiles')==n(r,'d_t0')+n(r,'d_t1')
    assert n(r,'d_npu_grants')==n(r,'d_n0_new')+n(r,'d_n1_new')
    assert n(r,'k')==n(R[key],'k') and n(r,'d_isp_loss')==n(r,'d_display_loss')==0
paired=[]
for s in S:
    k=s['pair'];t=T[k];u=s['signal'];v=s['control']
    assert all(s[c]==t[c] for c in ('quality','k','m'))
    assert (s['phase_k']==s['phase_m'])==(s['quality']=='0')
    assert (n(R[u],'k'),n(R[v],'k'))==(n(s,'k'),n(s,'m'))
    assert n(R[u],'delta')==n(R[v],'delta')==(-1 if s['action']=='fast' else 1)
    assert R[u]['input']==R[v]['input']==s['input']
    hold=R[s['input']+'-hold']
    for attr in ('low','tiles','npu_grants','worst_pp'):
        a,b=[float(W[id,5]['d_'+attr]) for id in (u,v)]
        assert isclose(float(t['signal_'+attr]),a,abs_tol=1e-10)
        assert isclose(float(t['neutral_'+attr]),b,abs_tol=1e-10)
        assert isclose(float(t['diff_'+attr]),a-b,abs_tol=1e-10)
    for span in (1,3,5,400):
        def effect(case):
            if span!=400:return n(W[case,span],'d_low'),n(W[case,span],'d_tiles')
            return n(R[case],'low_slices')-n(hold,'low_slices'),tiles(R[case])-tiles(hold)
        a,b=effect(u),effect(v)
        paired.append(dict(pair=k,action=s['action'],quality=s['quality'],input=s['input'],span=span,signal_low=a[0],neutral_low=b[0],diff_low=a[0]-b[0],signal_tiles=a[1],neutral_tiles=b[1],diff_tiles=a[1]-b[1]))
with (root/'分时长配对复算.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(paired[0]));w.writeheader();w.writerows(paired)
print('PASS hashes, frozen selection, 56 roles, 144 effects, 24 matched contrasts, 26/52 pass, zero flips')
pulses=[R[x] for x,i in W if i==5]
diff=[n(r,'low_slices')-n(R[r['input']+'-hold'],'low_slices')-n(W[r['case'],5],'d_low') for r in pulses]
print('post 5 nonzero',sum(d!=0 for d in diff),min(diff),max(diff),'prefix',sum(n(r,'k') for r in pulses))
for action in ('fast','slow'):
    for span in (1,3,5,400):
        p=[r for r in paired if r['action']==action and r['span']==span and r['quality']=='0']
        sums=[sum(r[k] for r in p) for k in ('signal_low','neutral_low','diff_low','signal_tiles','neutral_tiles','diff_tiles')]
        print(action,span,len(p),sums,[sum((r['diff_low']>0)-(r['diff_low']<0)==i for r in p) for i in (-1,0,1)])
        if span in (5,400):
            for a in sorted({r['input'] for r in p}):
                print(' ',a,[sum(r[k] for r in p if r['input']==a) for k in ['signal_low','neutral_low','diff_low','signal_tiles']])
