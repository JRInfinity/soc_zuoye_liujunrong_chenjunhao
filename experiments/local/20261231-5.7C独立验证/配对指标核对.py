"""5.7C 配对指标核对工具。默认只用 5.7B 旧表自检，正式核对时传入已剔除回归和短测的新输入精简表。"""
import csv, hashlib, sys
from pathlib import Path
from decimal import Decimal
from itertools import product
if not __debug__: raise RuntimeError("不要禁用断言")
root=Path(__file__).resolve().parent
prior=root.parent/"20261230-5.7B实时访存反馈"/"结果"
roles=("U","F40","P40","P12","Boost","Joint")
def read(file):
    with file.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(file,rows):
    with file.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
def n(r):return int(r['npu0_tiles'])+int(r['npu1_tiles'])
def ok(r,limit=40):
    return (min(Decimal(r[f'cpu{i}_ratio']) for i in range(4))>=Decimal('0.90')
        and int(r['low_slices'])<=limit and int(r['isp_loss'])==int(r['display_loss'])==0)
def compare(records):
    d={}
    for r in records:
        key=r['case']
        case,role=key.rsplit('-',1)
        assert role in roles and (case,role) not in d,(key,'未知角色或重复记录')
        assert r['base_case']==case+'-U',key
        if role!='U':
            assert int(r['pass40'])==int(ok(r)),key
            assert 0<=int(r['low_slices'])<=400
            assert all(int(r[k])>=0 for k in ('npu0_tiles','npu1_tiles'))
        d[case,role]=r
    cases=sorted({k for k,v in d})
    assert cases and set(d)==set(product(cases,roles)),'每组应含同一程序的 U 和五种调度策略'
    out=[]
    for role in roles[1:-1]:
        old={k for k in cases if ok(d[k,role])}
        new={k for k in cases if ok(d[k,'Joint'])}
        both=old&new
        a,b=(sum(n(d[k,x]) for k in both) for x in (role,'Joint'))
        out.append(dict(对照策略=role,组数=len(cases),对照达标=len(old),Joint达标=len(new),
            共同达标=len(both),新增通过='|'.join(sorted(new-old)),新增失败='|'.join(sorted(old-new)),
            均未达标='|'.join(sorted(set(cases)-old-new)),对照共同达标块数=a,Joint共同达标块数=b,
            共同达标完成量变化百分比=round(100*(b-a)/a,4) if a else 'NA',
            对照最差单组不达标时段数=max(int(d[k,role]['low_slices']) for k in cases),
            Joint最差单组不达标时段数=max(int(d[k,'Joint']['low_slices']) for k in cases)))
    return out
for item in read(prior/'csv_fingerprints.csv'):
    file=prior/item['file']
    assert hashlib.sha256(file.read_bytes()).hexdigest()==item['sha256'],file
data=read(prior/'summary.csv')
src=[r for r in data if r['case'].rsplit('-',1)[1] in roles]
ref=compare(src)
assert [r['对照达标'] for r in ref]==[2,6,10,10]
assert [r['共同达标完成量变化百分比'] for r in ref]==[0,3.6526,22.48,2.982]
assert all(not r['新增失败'] for r in ref)
print('5.7B historical checks passed. 5.7C results require separate new data.')
if len(sys.argv)==1:
    write(root/'5.7B历史参照_不计入新仿真.csv',ref)
else:
    file=Path(sys.argv[1]).resolve()
    if file.is_relative_to(prior) or file.read_bytes()==(prior/'summary.csv').read_bytes():raise ValueError('不能将上一批数据当作新结果')
    result=compare(read(file))
    write(file.parent/'5.7C配对核对.csv',result)
    print(result)

