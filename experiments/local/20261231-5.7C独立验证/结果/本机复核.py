"""5.7C 精简结果复核。只读已有数据，不启动模拟器。全量逐时段审计留在台式机。"""
from pathlib import Path
from itertools import product
from hashlib import sha256
import csv
if not __debug__:raise RuntimeError('请打开断言')
d=Path(__file__).resolve().parent
def read(name):
    with (d/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def table(name,col):
    rows=read(name)
    ret={r[col]:r for r in rows}
    assert len(ret)==len(rows)
    return ret
def h(fname):return sha256((d/fname).read_bytes()).hexdigest()
assert h('csv_fingerprints.csv')=='9703384bdd8034591a8ffc1dc3ba4a5d0d6031ac8dcd0664c2955839fe05657e'
assert h('package.csv')=='b1852ce357e33ea0ad5907793b2bc5ddbbc2f93a6f6087b4b214df86639f44e9'
for row in read('csv_fingerprints'):
    f=row['file'];assert h(f)==row['sha256'],f
    r=read(f[:-4]);assert len(r)==int(row['rows']) and len(r[0])==int(row['cols'])
assert h('台式机REPORT原文.txt')==table('evidence','file')['REPORT.md']['sha256']
p=read('package')[0]
assert p['crc']==p['fresh_verify']=='PASS' and p['sha256'] in (d/'台式机归档自检.txt').read_text(encoding='utf-8')
assert all(x['status']=='PASS' and x['actual']==x['expected'] for x in read('audit'))
reg=read('regression')
assert len(reg)==7 and sum(int(x['fields_checked']) for x in reg)==522067 and not any(int(x['mismatches']) for x in reg)
print('PASS: 11 CSV fingerprints, report, receipts and 7 regression records')
R=['F40','P40','P12','Boost','Joint']
A=table('inputs','input');S=table('summary','case')
assert len(A)==32 and {i+'-'+m for i,m in product(A,['U']+R)}==set(S)
def row(i,m):return S[i+'-'+m]
def total(i,m):
    x=row(i,m)
    return int(x['tiles0'])+int(x['tiles1'])
def low(i,m):return int(row(i,m)['low'])
def subset(group):return [i for i in A if group=='all' or A[i]['group']==group]
def ok(i,m,t=40):return low(i,m)<=t
for i,m in product(A,R):
    r=row(i,m);u=row(i,'U')
    assert all(10*int(r['i'+j])>=9*int(u['i'+j])>0 for j in '0123'),(i,m)
    assert int(r['isp_loss'])==int(r['display_loss'])==0
    assert int(r['w0'])+int(r['w4'])+int(r['w12'])==400
    assert all(int(r['pass'+str(t)])==int(ok(i,m,t)) for t in (20,40,80))
assert sum(not ok(i,m) for i,m in product(A,R))==57
for x in read('coverage'):
    g=x['group']; m=x['role']; l=subset(g)
    assert len(l)==int(x['inputs'])
    assert max(low(i,m) for i in l)==int(x['max_low'])
    assert all(sum(ok(i,m,t) for i in l)==int(x['pass'+str(t)]) for t in (20,40,80))
    assert {i for i in l if not ok(i,m)}==set(x['fail'].split('|'))-{'-'}
for g in ('chain','phase','stream','dual','all'):
    print(g,[sum(ok(i,m) for i in subset(g)) for m in R])
for x in read('paired'):
    ref=x['reference'];new=x['candidate'];l=subset(x['group'])
    a={i for i in l if ok(i,ref)};b={i for i in l if ok(i,new)}
    assert len(a&b)==int(x['both'])
    assert b-a==set(x['rescued'].split('|'))-{'-'} and a-b==set(x['lost'].split('|'))-{'-'}
    if not a&b:assert x['pct']=='NA';continue
    old,cur=[sum(total(i,m) for i in a&b) for m in (ref,new)]
    assert old==int(x['ref_tiles']) and cur==int(x['new_tiles']) and abs(100*(cur-old)/old-float(x['pct']))<1e-8
    if x['group']=='all':print(ref,'Joint matched',len(a&b),old,cur,round(100*(cur-old)/old,3))
detail=table('pair_detail','input')
for i,m in product(A,R[:-1]):
    status={(True,True):'both',(True,False):'lost',(False,True):'rescued',(False,False):'neither'}[ok(i,m),ok(i,'Joint')]
    assert detail[i][m+'_status']==status
    assert int(detail[i][m+'_dLow'])==low(i,'Joint')-low(i,m)
    if status=='both':assert int(detail[i][m+'_common_dTiles'])==total(i,'Joint')-total(i,m)
for i in subset('phase'):
    a=[r for r in read('phase') if r['case']==i+'-Joint']
    assert sum(int(r['n']) for r in a)==400
    assert sum(int(r['bad']) for r in a)==low(i,'Joint')
    assert sum(int(r['tiles0'])+int(r['tiles1']) for r in a)==total(i,'Joint')
    assert total(i,'Joint')>total(i,'Boost')
assert sum(low(i,'Joint')>low(i,'Boost') for i in subset('phase'))==7
for state,counts in [('compute',[460,454,4,2]),('stream',[464,460,0,4])]:
    a=[r for r in read('dynamic') if r['state']==state and r['case'].endswith('-Joint')]
    assert [sum(int(r[k]) for r in a) for k in ['episodes','entered','already','absent']]==counts
duals=[r for r in read('dual') if r['case'].endswith('-Joint')]
assert len(duals)==8 and sum(int(r['both']) for r in duals)==3160
none=[i for i in A if not any(ok(i,m) for m in R)]
assert len(none)==5 and set(none)=={i for i in A if not ok(i,'P12')}
print('None passed:',none)
for i in ['I32-H0-75','I40-H0-75','I48-H0-75']:
    print(i,'P40/Joint',low(i,'P40'),low(i,'Joint'),'w0',row(i,'Joint')['w0'])
for ref,new in [('P12','Boost'),('P40','Boost')]:
    g=[i for i in A if ok(i,ref) and ok(i,new)]
    a,b=[sum(total(i,m) for i in g) for m in (ref,new)]
    print(ref,new,len(g),a,b,100*(b-a)/a,'gained',sum(not ok(i,ref) and ok(i,new) for i in A),'lost',sum(ok(i,ref) and not ok(i,new) for i in A))
print('PASS: 192 roles, 160 mixed runs, coverage, intersections, 128 paired outcomes, phase and dual statistics')

