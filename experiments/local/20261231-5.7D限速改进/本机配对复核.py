"""核对已知反例并独立评价完整策略。在 5.7D 精简表回传前，默认只生成带旧批次标记的历史对照。"""
import csv, sys, hashlib
from pathlib import Path
if not __debug__: raise RuntimeError("核对需要启用断言")
d=Path(__file__).resolve().parent
c=d.parent/'20261231-5.7C独立验证'/'结果'
def rows(file):
    with file.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def table(file,key):
    a=rows(file); ret={r[key]:r for r in a}
    assert len(ret)==len(a)
    return ret
def save(file,rs):
    with file.open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.DictWriter(fp,fieldnames=rs[0].keys());w.writeheader();w.writerows(rs)
def hashfile(f):return hashlib.sha256(f.read_bytes()).hexdigest()
assert hashfile(c/'csv_fingerprints.csv')=='9703384bdd8034591a8ffc1dc3ba4a5d0d6031ac8dcd0664c2955839fe05657e'
for r in rows(c/'csv_fingerprints.csv'):assert hashfile(c/r['file'])==r['sha256']
inputs=table(c/'inputs.csv','input')
allc=table(c/'summary.csv','case')
roles=['F40','P40','P12','Boost','Joint']
old={m:{k:allc[k+'-'+m] for k in inputs} for m in roles}
def tiles(r):return int(r['tiles0'])+int(r['tiles1'])
def ok(r):return int(r['pass40'])==1
def measure(a,b):
    assert a.keys()==b.keys()
    common=[k for k in a if ok(a[k]) and ok(b[k])]
    gained=[k for k in a if not ok(a[k]) and ok(b[k])]
    lost=[k for k in a if ok(a[k]) and not ok(b[k])]
    x,y=(sum(tiles(t[k]) for k in common) for t in (a,b))
    return len(common),gained,lost,x,y
assert len(inputs)==32 and len(allc)==192
assert [sum(map(ok,old[r].values())) for r in roles]==[9,21,27,25,21]
assert measure(old['P40'],old['Joint'])[3:]==(292335,286425)
def issue(k):
    if all(not ok(old[r][k]) for r in roles):return '五种策略均未通过'
    if not ok(old['Joint'][k]):
        return 'Joint 放宽后退化' if ok(old['Boost'][k]) else '仅 P12 通过的双核输入'
    if inputs[k]['group']=='phase':return '保留交替负载的收益'
    return '其他已达标输入'
groups=['Joint 放宽后退化','仅 P12 通过的双核输入','五种策略均未通过','保留交替负载的收益','其他已达标输入']
assert [sum(issue(k)==g for k in inputs) for g in groups]==[4,2,5,8,13]
if len(sys.argv)==1:
    baseline=[]
    for t in groups:
        for k in inputs:
            if issue(k)!=t:continue
            r={'5.7C输入':k,'本轮复核关注点':t,'CPU核0程序':inputs[k]['program'],'核2程序':inputs[k]['cpu2_program'],'视频Hz':inputs[k]['hz']}
            for m in roles:r[m+'不达标时段数']=old[m][k]['low']
            for m in roles:r[m+'两台NPU完成块数']=tiles(old[m][k])
            baseline.append(r)
    save(d/'历史32组对照_仅5.7C实测.csv',baseline)
    print('Historical 5.7C only. Checked 192 runs; groups: 4 + 2 + 5 + 8 + 13.')
    sys.exit()
# 仅传入已确认同输入可比、按 5.7C 列名整理的本轮完整策略；回归、局部干预、额外程序另表。
file=Path(sys.argv[1]).resolve()
if file.is_relative_to(c) or hashfile(file)==hashfile(c/'summary.csv'):raise ValueError('不可将旧结果作新数据')
now={}
for r in rows(file):
    k,role=r['case'].rsplit('-',1)
    assert k in inputs and role not in ('U',*roles) and k not in now.setdefault(role,{})
    assert 0<=int(r['low'])<=400
    cpu=all(10*int(r['i'+str(j)])>=9*int(allc[k+'-U']['i'+str(j)]) for j in range(4))
    media=int(r['isp_loss'])==int(r['display_loss'])==0
    assert ok(r)==(cpu and media and int(r['low'])<=40)
    now[role][k]=r
out=[]
for role,results in now.items():
    assert results.keys()==inputs.keys(),(role,'缺少输入，禁止按完整矩阵比较')
    for m in roles:
        ref=old[m]
        for label,keys in [('完整32组',list(inputs))]+[(t,[k for k in inputs if issue(k)==t]) for t in groups]:
            a,b=({k:g[k] for k in keys} for g in [ref,results])
            n,add,drop,x,y=measure(a,b)
            out.append(dict(新方案=role,旧方案=m,分组=label,输入数=len(keys),旧通过=sum(map(ok,a.values())),新通过=sum(map(ok,b.values())),
                            共同通过=n,新增通过='|'.join(add),新增失败='|'.join(drop),共同通过旧计算块=x,共同通过新计算块=y,
                            共同通过吞吐变化百分比=round(100*(y-x)/x,3) if x else '无共同通过输入'))
assert out
save(file.parent/'5.7D全矩阵配对复核.csv',out)

