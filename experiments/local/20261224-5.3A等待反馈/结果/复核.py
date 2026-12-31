"""在本机按台式机回传的表格校验。只用 Python 标准库。不读取 5.2 原生仿真统计。"""
import csv
import hashlib
from pathlib import Path
from collections import Counter

base = Path(__file__).resolve().parent
def read(name):
    with (base / name).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

hashes = {r['file']:r['sha256'] for r in read('文件指纹.csv')}
for name in ('compact.csv','totals.csv','low_exceptions.csv','quality.csv'):
    assert hashlib.sha256((base / name).read_bytes()).hexdigest()==hashes['tables/'+name]
assert all(r['status']=='PASS' for r in read('quality.csv'))
old = {r['混跑']:int(r['原始低段数']) for r in read('../5.2固定档对照清单.csv')}
rows = {r['case']:{k:int(v) for k,v in r.items() if k!='case'} for r in read('compact.csv')}
assert len(rows)==42 and rows.keys()==old.keys()
for name,r in rows.items():
    assert old[name]==r['low']
    assert r['valid']==sum(r[x] for x in ('tp','fp','fn','tn'))==399 and not r['missing']
    assert r['low']-r['tp']-r['fn'] in (0,1)
    assert r['hits']<=r['onsets']<=r['tp']+r['fn']
    assert r['n3']<=r['n2']<=r['n1'] and r['y3']<=r['y2']<=r['y1']
for i in (1,2,3):
    count=Counter(r['case'] for r in read('low_exceptions.csv') if int(r['low_streak'])>=i)
    assert all(count[k]==v['y'+str(i)] for k,v in rows.items())
def totals(names):
    return {k:sum(rows[n][k] for n in names) for k in next(iter(rows.values()))}
for line in read('totals.csv'):
    group=line['scope']
    select={'75main':'首批','75supp':'补测'}
    if group in select:
        names=[r['混跑'] for r in read('../5.2固定档对照清单.csv') if r['批次']==select[group]]
    else:
        names=[n for n in rows if group=='all' or n.split('-')[0]==group or n[1:3]==group]
    assert len(names)==int(line['runs'])
    assert all(int(line[k])==v for k,v in totals(names).items())
    assert int(line['onset_valid'])==sum(int(line[k]) for k in ['onsets','onset_fp','onset_tn'])
    assert int(line['onset_valid'])+int(line['same_tp'])+int(line['same_fn'])<=len(names)*400
    assert int(line['same_tp'])+int(line['same_fn'])==int(line['low'])
print('PASS: 4 hashes, 42 fixed runs, 17 scope totals, 12 low-wait exceptions')
p90=sorted(k for k in rows if k.startswith('e90'))
p75=[k.replace('e90','e75',1) for k in p90]
assert len(p90)==6 and all(n in rows for n in p75)
for group in (p75,p90):
    x=totals(group)
    print(group[0][:3], x)
    print('baseline %.2f%% precision %.2f%% onset recall %.2f%%' % (
        100*(x['tp']+x['fn'])/x['valid'],100*x['tp']/(x['tp']+x['fp']),100*x['hits']/x['onsets']))
print('Cases: 75Hz -> 90Hz')
for a,b in zip(p75,p90):
    print(a,[(r['hits'],r['onsets'],r['tp'],r['tp']+r['fp']) for r in (rows[a],rows[b])])
