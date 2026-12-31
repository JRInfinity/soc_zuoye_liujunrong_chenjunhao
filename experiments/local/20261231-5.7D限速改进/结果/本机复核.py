"""5.7D 精简结果独立核对。运行只读 CSV，不重新仿真。若 5.7C 本机原表可用，另作跨批核对。"""
from pathlib import Path
import hashlib,csv
if not __debug__:raise RuntimeError('请启用断言')
d=Path(__file__).resolve().parent
def read(n):
    with (d/(n+'.csv')).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def index(n,k):
    rows=read(n);a={q[k]:q for q in rows}
    assert len(rows)==len(a),n
    return a
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(d/'csv_fingerprints.csv')=='2a042f3fba8acd2925ea94cef5ae45112976d5f5cb20937ba2041911c1935c06'
assert digest(d/'package.csv')=='0b48eb9d1d323f06006ed81aaec78efc64aa7ab3c4d4af6ec08ebeacac5557ea'
for r in read('csv_fingerprints'):
    path=d/r['file'];assert path.parent==d and digest(path)==r['sha256']
    a=read(path.stem);assert len(a)==int(r['rows']) and len(a[0])==int(r['cols'])
p=read('package')[0]
assert p['crc']==p['fresh_verify']=='PASS' and p['sha256'] in (d/'台式机归档与复核节选.txt').read_text(encoding='utf8')
audit={x['check']:int(x['count']) for x in read('audit') if x['errors']=='0'}
assert len(audit)==17 and audit['new_configs']==84 and audit['independent_windows']==30400 and audit['independent_decisions']==30020
reg=read('regression')
assert len(reg)==8 and all(x['diff']=='0' and x['windows']=='400' for x in reg)
a=index('case','input');s=index('summary','case');w=index('widths','case');m=index('comparisons','input')
assert len(a)==34 and a.keys()==m.keys()
assert len(s)==76 and s.keys()==w.keys()=={k+'-'+r for k,x in a.items() for r in x['roles'].split('|')}
main=[k for k in a if a[k]['group']!='heavy']
hard=[k for k in a if 'P16' in a[k]['roles']]
def vals(k,r):
    if r in ('P16','P20'):
        c=s[k+'-'+r]
        return int(c['pass40']),int(c['low']),int(c['tiles'])
    return tuple(map(int,m[k][r].split('|')))
def group(g):return main if g=='all' else hard if g=='hard' else [k for k,x in a.items() if x['group']==g]
assert len(main)==32 and len(hard)==5
for name,r in s.items():
    k,rid=name.rsplit('-',1)
    assert sum(int(w[name]['width'+u]) for u in ('0','4','12','16','20'))==400
    assert 0<=int(r['low'])<=400 and int(r['tiles'])==int(r['n0'])+int(r['n1'])
    assert int(r['isp'])==int(r['display'])==0
    assert all(10*int(r['i'+n])>=9*int(a[k]['ui'+n])>0 for n in '0123')
    for t in (20,40,80):assert int(r['pass'+str(t)])==int(int(r['low'])<=t)
    assert vals(k,rid)==(int(r['pass40']),int(r['low']),int(r['tiles']))
old=d.parents[1]/'20261231-5.7C独立验证'/'结果'/'summary.csv'
if old.exists():
    assert digest(old)=='488ff967cb2683c43541f2f9bb6df6690039872c9f9dfbb4e802de3a70e6d4d8'
    with old.open(encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            k,rid=r['case'].rsplit('-',1)
            if rid=='U':assert all(int(a[k]['ui'+n])==int(r['i'+n]) for n in '0123')
            else:assert vals(k,rid)==(int(r['pass40']),int(r['low']),int(r['tiles0'])+int(r['tiles1']))
    print('5.7C: all 192 historical rows matched.')
for r in read('groups'):
    g=r['group']; role=r['role']; rows=[vals(k,role) for k in group(g)]
    assert len(rows)==int(r['n']) and max(x[1] for x in rows)==int(r['worst_low'])
    for t in (20,40,80):assert sum(v[1]<=t for v in rows)==int(r['pass'+str(t)])
    if g=='all':print(role,r['pass40'],r['pass20'],r['max_gap_us'])
for x in read('paired'):
    init=group(x['group']);u=x['ref'];v=x['candidate']
    first={k for k in init if vals(k,u)[0]};second={k for k in init if vals(k,v)[0]}
    overlap=first&second
    assert [len(first),len(second),len(overlap),len(second-first),len(first-second),len(set(init)-first-second)]==[int(x[j]) for j in ('passed_a','passed_b','both','rescued','lost','neither')]
    if not overlap:
        assert x['tiles_a']==x['tiles_b']=='NA';continue
    b,e=[sum(vals(k,r)[2] for k in overlap) for r in (u,v)]
    assert [b,e]==[int(x['tiles_a']),int(x['tiles_b'])]
    if x['group'] in ('all','phase','heavy'):print(x['group'],u,'->',v,len(overlap),b,e,round(100*(e-b)/b,3))
for k in hard:
    assert vals(k,'P12')==vals(k,'Zero12') and vals(k,'Zero20')==vals(k,'P20')
    assert w[k+'-Zero20']['width20']=='395'
for x in read('hard'):
    k,r=x['case'].rsplit('-',1)
    assert vals(k,r)==(int(x['pass40']),int(x['low']),int(x['tiles']))
for x in read('dual'):
    name=x['case'];assert s[name]['low']==x['low_slices'] and x['both']=='395'
    if s[name]['pass40']=='0':
        if name.endswith('Zero20'):
            assert x['dense0']==x['dense2']=='0' and w[name]['width4']=='395'
            print('miss',name,x['low_slices'])
phase=read('phase')
for k in group('phase'):
    for r in ['Zero12','Zero20']:
        name=k+'-'+r;sub=[q for q in phase if q['case']==name]
        assert len(sub)==3 and sum(int(q['n']) for q in sub)==400
        assert sum(int(q['low']) for q in sub)==int(s[name]['low'])
        assert sum(int(q['tiles0'])+int(q['tiles1']) for q in sub)==int(s[name]['tiles'])
for x in read('latency'):assert sum(int(x[k]) for k in ('already','entered','absent'))==int(x['n'])
fail={k for k in main if not vals(k,'Zero20')[0]}
assert fail=={'I48-H0-XI48-75','I48-H0-XI32-75'}
assert all(vals(k,'P12')[1]==21 for k in fail)
print('PASS: 12 tables, receipt, 8 regressions, 76 new tests, 32 main pairs, 5 hard controls, dual and phase summaries.')

