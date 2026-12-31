"""核查远端 5.7B 精简表和 5.7A 可比字段，不启动仿真，不把汇总表校验当作原始日志重放。"""
from pathlib import Path
import csv,hashlib,math
from fractions import Fraction
d=Path(__file__).resolve().parent
if not __debug__:raise RuntimeError('不得关闭断言')
def read(filename):
    with (d/filename).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def by(file,key='case'):
    data=read(file)
    a={r[key]:r for r in data}
    assert len(a)==len(data)
    return a
finger=read('csv_fingerprints.csv')
assert len(finger)==9
for row in finger:
    f=d/row['file']
    assert f.parent==d and hashlib.sha256(f.read_bytes()).hexdigest()==row['sha256']
    t=read(f)
    assert len(t)==int(row['rows']) and len(t[0])==int(row['cols'])
s=by('summary.csv'); assert len(s)==80 and s.keys()==by('../本机用例清单.csv','用例名').keys()
old=by('../../20261230-5.7A程序特征/结果/summary.csv')
assert len(old)==30 and old.keys()<=s.keys()
for k,r in old.items():
    for attr in s[k].keys() & r.keys():
        if attr in ('case','base_case','pass40'):assert r[attr]==s[k][attr]
        elif r[attr] or s[k][attr]:assert math.isclose(float(r[attr]),float(s[k][attr]),rel_tol=1e-10),(k,attr)
    assert int(r['gate_windows'])==400-int(s[k]['width0'])
print('PASS: 9 SHA-256; 80 cases; 30 matched 5.7A baselines')
def tiles(r):return int(r['npu0_tiles'])+int(r['npu1_tiles'])
def test(r,limit=40):
    return min(float(r[f'cpu{i}_ratio']) for i in range(4))>=0.9 and r['isp_loss']==r['display_loss']=='0' and int(r['low_slices'])<=limit
groups={}
for k,r in s.items():
    name,role=k.rsplit('-',1)
    assert r['base_case']==name+'-U'
    assert math.isclose(int(r['cpu0_inst'])/int(s[name+'-U']['cpu0_inst']),float(r['cpu0_ratio']),rel_tol=1e-9)
    assert sum(int(r[f'width{a}']) for a in (0,4,8,12))==400
    if role=='U':continue
    assert int(test(r))==int(r['pass40']) and test(r,400)
    groups.setdefault(role,{})[name]=r
assert len(groups)==7
strength=by('strength.csv','role')
for role,a in groups.items():
    assert len(a)==10
    for l in [20,40,80]:assert sum(test(v,l) for v in a.values())==int(strength[role][f'pass{l}'])
    print(role,sum(test(v) for v in a.values()),sum(tiles(v) for v in a.values()),'worst',max(int(v['low_slices']) for v in a.values()))
for row in read('paired.csv'):
    x,y=[groups[row[j]] for j in ('reference','candidate')]
    common=[k for k in x if test(x[k]) and test(y[k])]
    before,after=[sum(tiles(g[k]) for k in common) for g in [x,y]]
    assert (int(row['ref_tiles']),int(row['new_tiles']),int(row['both']))==(before,after,len(common))
    assert math.isclose((after/before-1)*100,float(row['pct']),abs_tol=1e-8)
    for tag,k1,k2 in [('rescued',x,y),('lost',y,x)]:
        assert {k for k in k1 if not test(k1[k]) and test(k2[k])}==set(row[tag].split('|'))-{'-'}
phase=read('phase.csv')
for k in [x for x in s if x.startswith('PHASE-')]:
    q={r['state']:r for r in phase if r['case']==k}
    assert len(q)==3 and sum(int(v['n']) for v in q.values())==400
    for a,b in [('bad','low_slices'),('tiles0','npu0_tiles'),('tiles1','npu1_tiles'),('w0','width0'),('w4','width4'),('w8','width8'),('w12','width12')]:
        assert sum(int(v[a]) for v in q.values())==int(s[k][b]),(k,a)
    if k.endswith('Joint'):assert q['compute']['w4']=='39' and q['compute']['w0']=='122' and q['stream']['w12']=='160'
    if k.endswith('P40'):assert q['compute']['w4']=='156'
for r in read('incremental.csv'):
    assert int(r['n'])==sum(int(r[a]) for a in ['TP','FP','FN','TN'])
    assert Fraction(r['auc_pair_weighted'])==Fraction(int(r['auc_num2']),int(r['auc_den2']))
a=read('audit.csv')[0]
assert a['reg_diffs']==a['exit_nonzero']==a['mismatches']=='0'
assert int(a['lock_after'])<int(a['regress_seq'])<int(a['stage2_dispatch'])
assert int(a['windows'])==80*400 and a['cells']=='6025600'
pack=read('package.csv')[0]
assert pack['crc']==pack['fresh_verify']=='PASS' and pack['sha256'] in (d/'台式机归档自检.txt').read_text(encoding='utf-8')
print('PASS: coverage, paired comparisons, phases, diagnostic arithmetic, remote audit and package receipt')
for task in ('CHASE','LIGHT','HEAVY','STREAM','PHASE'):
    sub=lambda r:[groups[r][f'{task}-H{i}'] for i in range(2)]
    print(task,*[([int(v['low_slices']) for v in sub(r)],sum(tiles(v) for v in sub(r))) for r in ('P40','P12','Boost','Joint')])

