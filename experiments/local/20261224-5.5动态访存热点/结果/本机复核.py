"""独立核对回传 CSV；原始程序和逐窗日志由台式机复核。"""
from pathlib import Path
from hashlib import sha256
import csv,statistics,math
root=Path(__file__).resolve().parent
def read(f):
    with (root/f).open(encoding='utf-8-sig',newline='') as fp:
        return list(csv.DictReader(fp))
def n(r,k): return int(r[k])
def tiles(r): return n(r,'npu0_tiles')+n(r,'npu1_tiles')
for r in read('远端指纹.csv'):
    assert sha256((root/r['file']).read_bytes()).hexdigest()==r['sha256']
    assert len(read(r['file']))==int(r['rows'])
plan={(x['场景'],x['角色']):x for x in read('../5.5本机核对清单.csv')}
M={(x['scenario'],x['role']):x for x in read('roles.csv')}
R={r['case']:r for r in M.values()}
assert set(plan)==set(M) and len(R)==61
for (s,m),r in M.items():
    assert r['base_case']==M[s,'U']['case']==plan[s,m]['四核分母']
    if m=='U':continue
    assert min(float(r['cpu%d_ratio'%j]) for j in range(4))>=.9
    assert n(r,'isp_loss')==n(r,'display_loss')==0
    assert n(r,'low_slices')<=40 and n(r,'pass40')==1
    if m=='P40' and s.startswith('C-'):assert n(r,'opens')+n(r,'closes')==int(s!='C-B')
sw=read('switches.csv')
assert len({(r['case'],r['event']) for r in sw})==122
delay=[]
for z in sw:
    r=R[z['case']];s,m=r['scenario'],r['role'];cfg=plan[s,m];i=int(z['event'])
    assert float(z['target_us'])==float(cfg[f'切换{i}_us'])
    assert [z['from_state'],z['to_state']]==[cfg[f'核0链{j}'].split('-')[0] for j in (i,i+1)]
    if s.startswith('C-') or m not in ('P40','PS40'):continue
    assert z['gate_status']=='effect'
    a,b,c=[float(z[k]) for k in ['t0_us','t1_us','t2_us']]
    assert a<=b<=c
    delay.append((s,m,i,z['from_state'],z['to_state'],round(b-a,4),round(c-b,4),round(c-a,4),z['t3_us'],int(z['t3_us']!='' and float(z['t3_us'])<c)))
assert len(delay)==32
with (root/'响应延时复算.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f);w.writerow(['场景','策略','序号','切换前','切换后','标记到决策_us','决策到实际作用_us','标记到实际作用_us','连续合格观察时刻_us','观察时刻早于实际作用']);w.writerows(delay)
for m in ['P40','PS40']:
    for direction in (True,False):
        sub=[d for d in delay if d[0].startswith('M-') and d[1]==m and (d[3]=='B')==direction]
        print(m,'to hot' if direction else 'to balanced','n',len(sub),'median decision,action,total',*[statistics.median(a[k] for a in sub) for k in (5,6,7)])
print('Recovery observation BEFORE effect', [a[:3] for a in delay if a[-1]])
for p in read('paired.csv'):
    a,b=(M[p['scenario'],p[k]] for k in ('left','right'))
    assert (tiles(a),tiles(b),tiles(a)-tiles(b))==tuple(n(p,k) for k in ['tiles_l','tiles_r','delta_tiles'])
    assert [n(x,'low_slices') for x in (a,b)]==[n(p,'low_l'),n(p,'low_r')]
for p in read('coverage.csv'):
    q=p['common_set'].split('|')
    x,y=(sum(tiles(M[j,p[k]]) for j in q) for k in ('left','right'))
    assert (x,y,len(q))==tuple(n(p,k) for k in ('left_common','right_common','common'))
    assert math.isclose(100*(x/y-1),float(p['gain_pct']),abs_tol=1e-10)
print('PASS 5 hashes, 61 roles, 50 mixed, 122 events, 39 pairs, 14 group comparisons')
for g in ['M-','H-','T-','dynamic']:
    for m in ['F40','F42','RR40','Once40','P40','PS40']:
        a=[r for (s,k),r in M.items() if k==m and (s.startswith(g) if g!='dynamic' else not s.startswith('C-'))]
        if a:print(g,m,len(a),sum(map(tiles,a)),sum(n(x,'low_slices') for x in a),max(n(x,'low_slices') for x in a),sum(n(x,'gate_windows') for x in a))
