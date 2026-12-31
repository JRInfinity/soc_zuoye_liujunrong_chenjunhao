"""只读 5.7F 精简数据。核查指纹、配对、评分、分组、阶段数据和反例。"""
from pathlib import Path
import hashlib,csv
d=Path(__file__).resolve().parent
if not __debug__: raise RuntimeError("请启用断言")
def read(name):
    with (d/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def index(name,k):
    a=read(name);out={x[k]:x for x in a};assert len(out)==len(a)
    return out
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(d/'csv_fingerprints.csv')=='c3bf73a801816a844a8d2a23f43ddbe31c4de845f09c4e5b8e9b226069c4f0a9'
assert sha(d/'package.csv')=='74f13d02cfe6f9b6f75fa74ab68d90b9d390c8cc6d33873d957a3dd7e3fb1054'
for x in read('csv_fingerprints'):
    f=d/x['file'];assert f.parent==d and sha(f)==x['sha256'],f
    rows=read(f.stem)
    assert len(rows)==int(x['rows']) and len(rows[0])==int(x['cols'])
p=read('package')[0];assert p['crc']==p['fresh_verify']=='PASS' and p['sha256'] in (d/'台式机归档记录.txt').read_text(encoding='utf-8')
audit={x['check']:int(x['count']) for x in read('audit') if x['errors']=='0'}
assert len(audit)==31 and audit['launches']==153 and audit['cases']==144 and audit['reconciled_windows']==57600
reg=read('regression');assert len(reg)==8 and all(r['diff']=='0' and int(r['windows'])==400 for r in reg)
S=index('summary','case');A=index('inputs','input');Y=index('by_input','input')
R=('F40','P40','P12','Zero20','Multi12')
assert len(A)==24 and len(S)==144 and A.keys()==Y.keys()
assert {k+'-'+m for k in A for m in ('U',*R)}==set(S) and set(S).isdisjoint(r['case'] for r in reg)
assert len({k.rsplit('-',1)[0] for k in A})==12
def record(k,m):return S[k+'-'+m]
def val(k,m,f):return int(record(k,m)[f])
def tiles(k,m):return val(k,m,'tiles')
def low(k,m):return val(k,m,'low')
def cpu(k,m):return all(10*val(k,m,'i'+i)>=9*val(k,'U','i'+i)>0 for i in '0123')
def passed(k,m,cap=40):return cpu(k,m) and low(k,m)<=cap and val(k,m,'isp')==val(k,m,'display')==0
def subset(g):return [k for k,x in A.items() if g in ('all',x['hz'],x['stratum'])]
for k,x in A.items():
    mate=k.rsplit('-',1)[0]+('-75' if x['hz']=='90' else '-90')
    assert mate in A and all(x['ui'+j]==A[mate]['ui'+j]==record(k,'U')['i'+j] for j in '0123')
    for m in R:
        s=record(k,m);assert int(s['n0'])+int(s['n1'])==int(s['tiles'])
        assert val(k,m,'isp')==val(k,m,'display')==0
        assert 0<=low(k,m)<=400 and int(s['pass_unlimited'])==int(cpu(k,m))
        assert Y[k][m]==str(low(k,m))+'/'+str(int(passed(k,m)))
        for t in (20,40,80):assert val(k,m,'pass'+str(t))==int(passed(k,m,t))
for v in read('coverage'):
    keys=subset(v['group']);m=v['role']
    assert len(keys)==int(v['n'])==int(v['media_pass'])
    assert sum(cpu(k,m) for k in keys)==int(v['cpu_pass'])
    assert max(low(k,m) for k in keys)==int(v['worst_low'])
    for n in (20,40,80):assert sum(passed(k,m,n) for k in keys)==int(v['pass'+str(n)])
assert {k for k in A if not passed(k,'Multi12')}=={k for k in A if not any(passed(k,m) for m in R)}=={'K44-H0-XL36-H0-75','K44-H0-XL36-H0-90'}
print('PASS: 12 tables, 8 regressions, 12 frequency pairs, 144 roles, 120 scores')
for r in read('paired'):
    k,m=r['input'],r['ref'];a=passed(k,m);b=passed(k,'Multi12')
    assert r['state']=={(1,1):'both',(0,1):'gained',(1,0):'lost',(0,0):'neither'}[a,b]
    assert low(k,m)==int(r['low_ref']) and low(k,'Multi12')==int(r['low_multi'])
    if a and b:
        t=tiles(k,m);delta=tiles(k,'Multi12')-t
        assert delta==int(r['d_tiles']) and abs(100*delta/t-float(r['common_pct']))<1e-6
    else:assert r['d_tiles']==r['common_pct']=='NA'
for r in read('common'):
    m=r['ref'];K=subset(r['group']);a={k for k in K if passed(k,m)};b={k for k in K if passed(k,'Multi12')}
    assert [len(a&b),len(b-a),len(a-b),len(set(K)-a-b)]==[int(r[q]) for q in ('both','gained','lost','neither')]
    if not a&b:assert r['common_pct']=='NA';continue
    u,v=[sum(tiles(k,t) for k in a&b) for t in (m,'Multi12')]
    assert [u,v]==[int(r[q]) for q in ('tiles_ref','tiles_multi')]
    assert abs(100*(v-u)/u-float(r['common_pct']))<1e-6
    if r['group']=='all' or (r['group'] in ('75','90','dynamic') and m in ('Zero20','P12')):
        print(r['group'],m,'Multi12',len(a&b),len(b-a),len(a-b),u,v,round(100*(v-u)/u,3))
print('PASS: 96 pairs, 36 reference groups')
w=index('widths','case')
for t in w.values():assert sum(int(t['width'+str(n)]) for n in [0,4,12,20])==400
for t in read('branches'):
    assert t['missing']==t['zero']=='0'
    assert int(t['no_match'])+int(t['dense'])+int(t['multi'])+int(t['ordinary'])==395
    for z,n in [('dense',20),('multi',12),('ordinary',4)]:assert t[z]==w[t['case']]['width'+str(n)]
for k in subset('dynamic'):
    for m in ('P12','Multi12','Zero20'):
        a=[r for r in read('phase') if r['case']==k+'-'+m]
        assert len(a)==3 and sum(int(r['n']) for r in a)==400 and sum(int(r['low']) for r in a)==low(k,m)
        assert sum(int(r['tiles0'])+int(r['tiles1']) for r in a)==tiles(k,m)
lat=read('latency')
assert [sum(int(r[j]) for r in lat) for j in ('n','observed','already','missing')]==[690,682,4,4]
for k in subset('dual'):
    print(k,low(k,'Multi12'),[round(100*val(k,'Multi12','i'+j)/val(k,'U','i'+j),3) for j in '02'],w[k+'-Multi12']['width12'])
print('PASS: branches, phase, switching counts, package receipt')

