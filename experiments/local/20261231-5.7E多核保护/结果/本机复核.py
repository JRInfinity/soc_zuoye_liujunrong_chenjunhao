"""5.7E 仅核对回传精简表，不改动 gem5 和旧记录。"""
from pathlib import Path
import csv,hashlib
d=Path(__file__).resolve().parent
if not __debug__:raise RuntimeError("必须启用断言")
def read(n):
    with (d/(n+'.csv')).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def index(n,k):
    a=read(n);b={r[k]:r for r in a}
    assert len(a)==len(b),n
    return b
def sha(f):return hashlib.sha256(f.read_bytes()).hexdigest()
assert sha(d/'csv_fingerprints.csv')=='35fcc7141de3675d69dee35ebc5b237463d44684a0bec71b0621187933cfa5af'
assert sha(d/'package.csv')=='c822e76d25a4a487eaad5ac6bcc9b6494cf5f6a1933cef199029c578cc88608b'
meta=read('csv_fingerprints')
assert len(meta)==14
for x in meta:
    p=d/x['file'];assert p.parent==d and sha(p)==x['sha256'],p
    a=read(p.stem);assert (len(a),len(a[0]))==(int(x['rows']),int(x['cols']))
p=read('package')[0]
assert p['crc']==p['fresh_verify']=='PASS' and p['sha256'] in (d/'台式机归档记录.txt').read_text(encoding='utf-8')
audit={r['check']:int(r['count']) for r in read('audit') if r['errors']=='0'}
assert len(audit)==20 and audit['commands']==40 and audit['historical_roles']==256
assert (audit['independent_windows'],audit['independent_decisions'])==(12800,12640)
assert len(read('regression'))==8 and all(int(r['diff'])==0 and int(r['windows'])==400 for r in read('regression'))
print('PASS: 14 fingerprints, 8 regressions, audit and archive receipts.')
A=index('case','input');M=index('comparisons','input');W=index('widths','case');S=index('summary','case')
assert len(A)==32 and set(M)==set(A) and set(S)==set(W)=={k+'-Multi12' for k in A}
def v(k,r):return tuple(map(int,M[k][r].split('|')))
def group(g):return [k for k in A if A[k]['group']==g or g=='all']
old=d.parents[1]/'20261231-5.7D限速改进'/'结果'
if old.exists():
    assert sha(old/'comparisons.csv')=='9a8753877c91c2b8b91a0d05ef2bdb9033966365253e7faa03433590210c2baa'
    with (old/'comparisons.csv').open(encoding='utf-8-sig') as f:
        known={r['input']:r for r in csv.DictReader(f)}
    for k in A:
        for r in ('F40','P40','P12','Boost','Joint','Zero12','Zero20'):assert M[k][r]==known[k][r]
    print('PASS: all 224 prior mixed-run triples match 5.7D.')
changes=[]
for k in A:
    key=k+'-Multi12';r=S[key];w=W[key];a=A[k]
    assert all(10*int(r['i'+x])>=9*int(a['ui'+x])>0 for x in '0123')
    assert r['isp']==r['display']=='0'
    assert int(r['n0'])+int(r['n1'])==int(r['tiles'])
    assert v(k,'Multi12')==(int(r['pass40']),int(r['low']),int(r['tiles']))
    assert sum(int(w['width'+x]) for x in ('0','4','12','20'))==400
    assert int(w['no_sample'])==0
    if int(w['changed']):
        changes.append(k)
        assert int(w['changed'])==int(w['branch12'])==int(w['width12'])==395
        assert int(w['first_diff'])==6 and A[k]['group']=='dual'
    else:assert v(k,'Multi12')==v(k,'Zero20')
assert len(changes)==4
for row in read('groups'):
    g=group(row['group']);r=row['role']
    assert len(g)==int(row['n'])==int(row['media_pass'])==int(row['cpu_pass'])
    for t in (20,40,80):assert sum(v(k,r)[1]<=t for k in g)==int(row['pass'+str(t)])
    assert max(v(k,r)[1] for k in g)==int(row['worst_low'])
    if row['group']=='all':print(r,row['pass40'],row['worst_low'])
for x in read('paired'):
    g=group(x['group']);ref=x['ref'];new=x['candidate']
    a={k for k in g if v(k,ref)[0]};b={k for k in g if v(k,new)[0]}
    assert (len(g),len(a&b),len(b-a),len(a-b),len(set(g)-a-b))==tuple(int(x[z]) for z in ['n','both','rescued','lost','neither'])
    if not a&b:assert x['tiles_a']==x['tiles_b']=='NA';continue
    ta,tb=[sum(v(k,m)[2] for k in a&b) for m in [ref,new]]
    assert (ta,tb)==(int(x['tiles_a']),int(x['tiles_b']))
    if x['group']=='all':print(ref,'to Multi12:',len(a&b),ta,tb,round(100*(tb/ta-1),3))
for k,x in index('mechanism','input').items():
    oldrow=v(k,'Zero20');newrow=v(k,'Multi12')
    assert int(x['matched2'])==395
    assert oldrow[1]-int(x['rescued_windows'])+int(x['new_low_windows'])==newrow[1]
    assert int(x['changed'])==int(W[k+'-Multi12']['changed'])
    if k in changes:
        assert (x['first_width_old'],x['first_width'],x['branch12'])==('4','12','395')
        print(k,oldrow,newrow,'tile delta',newrow[2]-oldrow[2])
for x in read('dual'):
    k,r=x['case'].rsplit('-',1);assert tuple(map(int,(x['pass40'],x['low_slices'])))==v(k,r)[:2]
for x in read('hard'):
    k,r=x['case'].rsplit('-',1)
    assert (int(x['pass40']),int(x['low_slices']),int(x['npu0_tiles'])+int(x['npu1_tiles']))==v(k,r)
for k in group('phase'):
    rows=[x for x in read('phase') if x['case']==k+'-Multi12']
    assert sum(int(x['n']) for x in rows)==400
    assert sum(int(x['low']) for x in rows)==v(k,'Multi12')[1]
    assert sum(int(x['tiles0'])+int(x['tiles1']) for x in rows)==v(k,'Multi12')[2]
assert all(int(x['n'])==sum(int(x[k]) for k in ('already','entered','absent')) for x in read('latency'))
print('PASS: 32 Multi12 runs, 35 matched comparisons, activity, phase, dual and hard subsets.')


