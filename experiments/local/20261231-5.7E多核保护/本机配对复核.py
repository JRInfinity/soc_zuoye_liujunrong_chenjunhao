"""5.7E 汇总复核。默认只核对 5.7D 参照。第二步读取 5.7E 新仿真的标准化汇总表，不从旧策略拼接预测。"""
import csv,hashlib,sys
from pathlib import Path
if not __debug__: raise RuntimeError('请启用断言')
d=Path(__file__).resolve().parent
old=d.parent/'20261231-5.7D限速改进'/'结果'
def read(p):
    with p.open(encoding='utf-8-sig',newline='') as fp:return list(csv.DictReader(fp))
def table(p,column):
    x=read(p);a={r[column]:r for r in x}
    assert len(x)==len(a),'重复用例'
    return a
def write(p,rows):
    with p.open('w',encoding='utf-8-sig',newline='') as fp:
        f=csv.DictWriter(fp,fieldnames=rows[0].keys());f.writeheader();f.writerows(rows)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
assert sha(old/'csv_fingerprints.csv')=='2a042f3fba8acd2925ea94cef5ae45112976d5f5cb20937ba2041911c1935c06'
for x in read(old/'csv_fingerprints.csv'):
    assert sha(old/x['file'])==x['sha256']
all_inputs=table(old/'case.csv','input')
meta={k:r for k,r in all_inputs.items() if r['group']!='heavy'}
obs=table(old/'comparisons.csv','input')
widths=table(old/'widths.csv','case')
roles=['Zero20','P12','Zero12','Boost','Joint','P40','F40']
ref={r:{k:tuple(map(int,obs[k][r].split('|'))) for k in meta} for r in roles}
def classify(k):
    v=meta[k]
    if v['group']=='dual' and 'V2' not in (v['program'],v['cpu2_program']):
        return '双核中等读活动·'+v['hz']+'Hz'
    if 'P16' in v['roles']:return '旧五个困难点'
    if v['group']=='phase':return '计算和读写交替'
    if not ref['Joint'][k][0] and ref['Boost'][k][0]:return '原Joint错误放宽'
    return '其余输入'
def matched(keys,base,new):
    a={k for k in keys if base[k][0]}
    b={k for k in keys if new[k][0]}
    both=a&b
    u,v=(sum(s[k][2] for k in both) for s in (base,new))
    return dict(组数=len(keys),原通过=len(a),新通过=len(b),共同通过=len(both),
                新增达标='|'.join(sorted(b-a)),新增失败='|'.join(sorted(a-b)),
                共同达标原块数=u,共同达标新块数=v,完成量变化百分比=round(100*(v-u)/u,4) if u else '无交集')
assert len(meta)==32 and sum(r[0] for r in ref['Zero20'].values())==30
assert set(k for k in meta if not ref['Zero20'][k][0])=={'I48-H0-XI48-75','I48-H0-XI32-75'}
assert matched(meta,ref['P12'],ref['Zero20'])['共同通过']==25
assert sum(classify(k)=='旧五个困难点' for k in meta)==5
assert sum(classify(k)=='原Joint错误放宽' for k in meta)==4
if len(sys.argv)==1:
    out=[]
    for k in meta:
        z=ref['Zero20'][k];p=ref['P12'][k];w=widths[k+'-Zero20']
        out.append(dict(历史用例=k,检查重点=classify(k),Zero20未达标时段=z[1],P12未达标时段=p[1],
            Zero20原始完成块数=z[2],P12原始完成块数=p[2],Zero20普通4微秒时段=w['width4'],Zero20加强20微秒时段=w['width20']))
    write(d/'5.7D历史参照_非本轮结果.csv',out)
    print('已核对 5.7D 历史参照 32 组。本步骤不产生 5.7E 新成绩。')
    sys.exit()
# 正式使用前按台式机列名适配。仅输入候选的 32 组，排除回归、旧结果和单独诊断。
file=Path(sys.argv[1]).resolve()
assert not file.is_relative_to(old)
runs=table(file,'input');assert runs.keys()==meta.keys()
new={}
for k,x in runs.items():
    assert x['role']=='Multi12'
    n=int(x['low'])
    assert 0<=n<=400 and sum(int(x['width'+t]) for t in ['0','4','12','20'])==400
    whole=all(10*int(x['i'+j])>=9*int(meta[k]['ui'+j])>0 for j in '0123')
    ok=whole and int(x['isp'])==int(x['display'])==0 and n<=40
    assert int(x['pass40'])==int(ok)
    new[k]=int(ok),n,int(x['tiles'])
out=[]
for r in roles:
    for label in ['全体']+sorted({classify(k) for k in meta}):
        subset=[k for k in meta if label=='全体' or classify(k)==label]
        out.append({'参照':r,'分组':label,**matched(subset,ref[r],new)})
write(file.parent/'5.7E配对核对.csv',out)
print('新输入精简表核对完成。完整执行时序与逐时段评分以台式机独立复核为准。')

