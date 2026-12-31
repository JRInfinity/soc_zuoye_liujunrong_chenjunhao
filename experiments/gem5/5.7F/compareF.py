"""Within-input contrast only. Reports failures even for empty common sets."""
import csv,gzip,hashlib,sys,os
from pathlib import Path
from collections import defaultdict,Counter
from statistics import median
from itertools import groupby
from fractions import Fraction as Fr
R=Path(__file__).resolve().parent
NA='NA'
def read(p):
    with Path(p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(p,rows):
    assert rows
    with Path(p).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader();w.writerows(rows)
def fmt(v):return round(v,7)
def pct(b,a):return fmt((b-a)*100/a) if a else NA
def diff(a,b,key):return int(b[key])-int(a[key])
def flows(x):return int(x['npu0_requests'])+int(x['npu1_requests'])
def passed(row):return row['pass40']=='1'
def compute(root,strict=True):
    data=read(root/'summary.csv')
    keys={s['input']:s for s in read(R/'inputs.csv')}
    roles=['F40','P40','P12','Zero20','Multi12']
    refroles=['Zero20','P12','P40','F40']
    by=defaultdict(dict)
    for a in data:
        assert a['role'] not in by[a['input']]
        by[a['input']][a['role']]=a
    if strict:assert len(by)==24 and len(data)==144
    strata=defaultdict(list)
    for i,g in by.items():
        assert set(g)==set(roles+['U'])
        for q in ['all',keys[i]['stratum'],keys[i]['hz']]:strata[q].append(i)
    cp=[];pairs=[];agg=[];c0=[];cases=[];status=[]
    for label,ids in strata.items():
        for role in roles:
            rs=[by[i][role] for i in ids]
            failures=[r['input'] for r in rs if not passed(r)]
            worst=max(int(z['low_slices']) for z in rs)
            cp.append(dict(group=label,role=role,n=len(rs),**{k:sum(int(r[k]) for r in rs) for k in ('cpu_pass','media_pass','pass20','pass40','pass80','pass_unlimited')},
                worst_low=worst,longest=max(int(r['longest_low_slices']) for r in rs),
                worst_ratio=min(float(r['min_ipc']) for r in rs),
                max_gap_us=max(max(float(r['max_gap0_us']),float(r['max_gap1_us'])) for r in rs),
                failed='|'.join(failures)))
        for role in refroles:
            outcomes=defaultdict(list);twins=[]
            for i in ids:
                a,b=by[i][role],by[i]['Multi12']
                outcome=('both' if passed(a) else 'gained') if passed(b) else 'lost' if passed(a) else 'neither'
                outcomes[outcome].append(i)
                common=outcome=='both'
                if common:twins.append((a,b))
                if label!='all':continue
                num=diff(a,b,'tiles')
                pairs.append(dict(input=i,group=a['group'],hz=a['hz'],ref=role,state=outcome,low_ref=a['low_slices'],low_multi=b['low_slices'],d_low=diff(a,b,'low_slices'),
                         d_grants=flows(b)-flows(a),d_grant_pct=pct(flows(b),flows(a)),d_tiles=num if common else NA,
                         common_pct=pct(int(b['tiles']),int(a['tiles'])) if common else NA,
                         **{f'd_n{j}':diff(a,b,f'npu{j}_tiles') if common else NA for j in range(2)},
                         **{f'd_gap{j}_us':fmt(float(b[f'max_gap{j}_us'])-float(a[f'max_gap{j}_us'])) if common else NA for j in range(2)},
                         **{f'd_cpu{j}_pp':fmt(100*(float(b[f'cpu{j}_ratio'])-float(a[f'cpu{j}_ratio']))) for j in range(4)},
                         unit0=a['unit'],d_work0=diff(a,b,'useful'),unit2=a['unit2'],d_work2=diff(a,b,'useful2'),d_mul2=diff(a,b,'cpu2_mult'),
                         over40=int(passed(a) and passed(b) and num<0 and int(a['low_slices'])<=40)))
            row=dict(group=label,ref=role,n=len(ids),**{k:len(outcomes[k]) for k in ('both','gained','lost','neither')})
            for key in ['tiles','npu0_tiles','npu1_tiles','low_slices']:
                for j,suf in enumerate(['ref','multi']):
                    row[key+'_'+suf]=sum(int(t[j][key]) for t in twins) if twins else NA
            for u,suf in enumerate(['ref','multi']):
                row['max_gap_'+suf]=max(max(float(t[u]['max_gap0_us']),float(t[u]['max_gap1_us'])) for t in twins) if twins else NA
            row.update(common_pct=pct(row['tiles_multi'],row['tiles_ref']) if twins else NA,**{k+'_ids':'|'.join(outcomes[k]) for k in ['gained','lost','neither']})
            agg.append(row)
    for i,g in by.items():
        u=g['U'];st={'input':i,'base_case':u['case'],'group':keys[i]['stratum']}
        for role in roles:st[role]=g[role]['low_slices']+'/'+g[role]['pass40']
        st.update(passed=sum(passed(g[r]) for r in roles),all_fail=int(not any(passed(g[r]) for r in roles)))
        status.append(st)
    for x,r in [('coverage',cp),('paired',pairs),('common',agg),('by_input',status)]:write(root/(x+'.csv'),r)
    if strict:assert len(pairs)==96
    print('PASS comparisons:',len(by),'inputs',len(pairs),'pairs',len(cp),'group summaries')
if __name__=='__main__':compute(Path(sys.argv[1]) if len(sys.argv)>1 else R/'tables',len(sys.argv)==1)
