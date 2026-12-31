"""核对台式机导出的紧凑表，不代替原始日志和逐窗口审核。运行 python -X utf8 本机复核.py"""
import csv, hashlib, datetime, math
from pathlib import Path
from collections import Counter

dest=Path(__file__).resolve().parent
def read(p):
    with (dest/p).open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def n(r,k):return int(r[k])
def tiles(r):return n(r,'npu0_tiles')+n(r,'npu1_tiles')
def sha(p):return hashlib.sha256((dest/p).read_bytes()).hexdigest()
index=read('csv_fingerprints.csv')
assert len(index)==19 and sha('csv_fingerprints.csv')==read('总表指纹.csv')[0]['sha256']
for r in index:
    assert sha(r['file'])==r['sha256'] and len(read(r['file']))==n(r,'rows')
    assert len(read(r['file'])[0])==n(r,'cols')
frozen=read('frozen.csv')
launch={r['group']:r for r in read('launch_proof.csv')}
assert len({r['frozen_sha256'] for r in frozen})==len({r['commands_sha256'] for r in frozen})==1
assert max(r['frozen_at'] for r in frozen)<min(launch[k]['started'] for k in ('C','D'))
assert all(n(r,'match') and n(r,'unique_nodes')==65536 for r in read('chains.csv'))
assert len({r['observed_chain_sha256'] for r in frozen})==2
print('19 normalized hashes; freeze before C/D; two unique shuffled orders: PASS')
def plan_key(r):
    g=r['分组'][0];a=r['链模式'];first=r['核1首次流式us'];role=r['角色'].lower()
    if g=='A': v={'原单链':1 if r['计量起点ms']=='25' else 2,'双链不换游标':3,'同布局换链':4}[r['程序']];layout=('B1024_000' if a=='H0' else 'B000_1024') if v<=2 else 'C-'+a
    elif g=='C':
        v=1;b=int(a.split('页')[0]);layout=f'B{b:03}_{1024-b:03}'
    else:v=4;layout='M-'+'-'.join(a.split('-')[:2])
    return g,r['种子代号'],r['视频Hz'],first+'/'+r['核3首次流式us'],layout,str(v),role
plan=Counter(plan_key(r) for r in read('../5.6本机核对清单.csv'))
observed=Counter()
old={r['case']:r for r in read('../../20261224-5.5动态访存热点/结果/roles.csv')}
allrows={}
audit={r['group']:r for r in read('acceptance.csv')}
for g in 'ABCD':
    values=read(g+'_roles.csv')
    R={r['case']:r for r in values}
    assert len(R)==len(values)==n(audit[g],'main')
    allrows[g]=R
    for r in values:
        observed[(g,r['seed'],r['hz'],r['phase'],r['layout'],r['version'],r['role'].lower())]+=1
        u=old[r['layout']+'-U'] if g=='B' else R[r['base_case']]
        assert u['role']=='U'
        if g!='B':assert u['input']==r['input']
        if g!='B':
            assert abs(n(r,'cpu0_inst')/n(u,'cpu0_inst')-float(r['cpu0_ratio']))<1e-9
        else:
            assert n(u,'low_slices')==0 and r['base_case']=='B-'+u['case']
        if r['role']=='U':continue
        mc=min(float(r[f'cpu{i}_ratio']) for i in range(4))
        assert abs(mc-.90)>1e-8
        full=mc>=.90 and n(r,'isp_loss')==n(r,'display_loss')==0
        assert full==n(r,'pass_unlimited')
        for cap in [20,40,80]: assert int(full and n(r,'low_slices')<=cap)==n(r,'pass'+str(cap))
    assert sum(int(r['pass40'] or 0) for r in values)==n(audit[g],'passed40')
assert observed==plan and sum(plan.values())==244
assert sum(n(audit[g],'dual_windows') for g in 'ABCD')==97600
print('244 plan keys, CPU0/U for A/C/D; B with historical U by ID only; per-role criteria and pass totals: PASS')
for r in read('A_endpoints.csv'):
    a=allrows['A'][r['case']]
    assert n(r,'errors')==0 and n(r,'low')==n(r,'old_low')==n(a,'low_slices') and n(r,'tiles')==tiles(a)
rows=read('B_timing.csv')
for mode in ['P40','shift100','shift198']:
    a=[r for r in rows if r['role']==mode]
    print('B',mode, 'hot low / total low / blocks',*[sum(n(r,k) for r in a) for k in ['hot_low','low_slices','tiles']])
    for r in a:
        v=old[r['case'][2:]] if mode=='P40' else allrows['B'][r['case']]
        assert tiles(v)==n(r,'tiles') and n(v,'low_slices')==n(r,'low_slices')
        assert n(r,'gate_windows')==n(old[v['layout']+'-P40'],'gate_windows') if mode!='P40' else n(v,'gate_windows')==n(r,'gate_windows')
for g in 'CD':
    m={(r['input'],r['role']):r for r in allrows[g].values()}
    for x in read(g+'_coverage.csv'):
        a=[r for (i,k),r in m.items() if k==x['role']]
        for k in ['pass20','pass40','pass80','pass_unlimited','low_slices']:assert n(x,k)==sum(n(r,k) for r in a)
        assert n(x,'raw_tiles')==sum(map(tiles,a)) and n(x,'worst_low')==max(n(r,'low_slices') for r in a)
    for x in read(g+'_common.csv'):
        q=[(r,m[i,x['right']]) for (i,k),r in m.items() if k==x['left']]
        ok=[(a,b) for a,b in q if n(a,'pass40') and n(b,'pass40')]
        l,r=[sum(tiles(p[j]) for p in ok) for j in (0,1)]
        assert (len(q),len(ok),l,r)==tuple(n(x,k) for k in ('n','common','left_common','right_common'))
        assert abs((l/r-1)*100-float(x['gain_pct']))<1e-7
    for a,b in [('P40','F40'),('P40','F42'),('PS40','P40')]+([('P40','Once40')] if g=='D' else []):
        q=[(r,m[i,b]) for (i,k),r in m.items() if k==a]
        print(g,a,b,'all low W/T/L',*[sum((n(y,'low_slices')>n(x,'low_slices'))-(n(y,'low_slices')<n(x,'low_slices'))==t for x,y in q) for t in (1,0,-1)])
        if g=='D' and b=='Once40':
            for name in ['M-B-H0','M-H0-B']:
                z=[(x,y) for x,y in q if x['layout']==name]
                print(name,'tiles/low delta',sum(tiles(x)-tiles(y) for x,y in z),sum(n(x,'low_slices')-n(y,'low_slices') for x,y in z))
print('PASS 12 A endpoints, 12 B results, 10 coverage and 14 matched throughput comparisons')
