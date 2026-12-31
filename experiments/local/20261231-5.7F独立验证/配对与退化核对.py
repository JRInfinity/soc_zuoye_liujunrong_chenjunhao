"""本机配对检查，仅读取表格。无参数只对 5.7E 做自检，不产生 5.7F 成绩。
使用方式：python 配对与退化核对.py 独立输入.csv 正式运行.csv
两个输入仅含本轮新测试，第一张含 input,group,hz 等元数据，第二张按5.7E字段导出，含 U。
首次正式统计时须检查预登记输入、参与角色、真实程序与物理分布，不用成绩挑选输入。
"""
from pathlib import Path
from itertools import product
import sys,hashlib,csv
if not __debug__:raise RuntimeError("请启用断言")
p=Path(__file__).resolve().parent
prior=p.parent/'20261231-5.7E多核保护'/'结果'
def read(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def keyed(path,k):
    v=read(path);out={r[k]:r for r in v};assert len(out)==len(v)>0,path
    return out
def write(file,data):
    with file.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=data[0].keys());w.writeheader();w.writerows(data)
def compare(m,ref,keys):
    a,b=({i for i in keys if obj[i][0]} for obj in (ref,m))
    both=a&b
    x,y=(sum(obj[i][2] for i in both) for obj in (ref,m))
    pc=[100*(m[i][2]-ref[i][2])/ref[i][2] for i in both if ref[i][2]]
    return dict(输入数=len(keys),参照达标=len(a),Multi12达标=len(b),共同通过=len(both),
        新通过='|'.join(sorted(b-a)),新退化='|'.join(sorted(a-b)),均未通过='|'.join(sorted(set(keys)-a-b)),
        共同通过参照块数=x,共同通过Multi12块数=y,
        共同通过完成量变化百分比=round((y-x)*100/x,4) if x else 'NA',
        最差单组变化百分比=round(min(pc),4) if pc else 'NA',
        最多CPU不达标时段=max(m[i][1] for i in keys))
def digest(file):return hashlib.sha256(file.read_bytes()).hexdigest()
def check_previous():
    file=prior/'comparisons.csv'
    assert digest(file)=='b71d261d32080bc5d5906995c2adbb5f81b09be3927636097800e6fedf7d922e'
    src=keyed(file,'input')
    vals=lambda r:{i:tuple(map(int,v[r].split('|'))) for i,v in src.items()}
    for r in ['Zero20','P12','F40']:
        out=compare(vals('Multi12'),vals(r),list(src))
        assert out['Multi12达标']==32 and not out['新退化']
        if r=='Zero20':
            assert out['共同通过']==30 and out['共同通过参照块数']==436157 and out['共同通过Multi12块数']==430229
            assert out['最差单组变化百分比']==-21.902
        if r=='P12':assert out['共同通过']==27 and out['共同通过参照块数']==378318
    # 构造一个反向对照以核实退化名单，禁止把旧成绩当作新一轮输入。
    rev=compare(vals('Zero20'),vals('Multi12'),list(src))
    assert set(rev['新退化'].split('|'))=={'I48-H0-XI48-75','I48-H0-XI32-75'}
    print('PASS: 5.7E historical self-test only, no 5.7F performance inferred.')
check_previous()
if len(sys.argv)==1:sys.exit()
assert len(sys.argv)==3
manifest,path=map(lambda x:Path(x).resolve(),sys.argv[1:])
assert not any(f.is_relative_to(prior) for f in (manifest,path))
meta=keyed(manifest,'input');runs=keyed(path,'case')
roles={k.rsplit('-',1)[1] for k in runs}
assert {'U','F40','Multi12','P12','Zero20'}<=roles
assert set(runs)=={i+'-'+r for i,r in product(meta,roles)}
assert set(meta).isdisjoint(keyed(prior/'case.csv','input')),'存在与开发集相同的输入名，须核实独立性'
assert all(x.get('kind','') not in ('regression','probe','smoke') for x in runs.values())
def score(i,r):
    a=runs[i+'-'+r];b=runs[i+'-U']
    whole=all(10*int(a['i'+j])>=9*int(b['i'+j])>0 for j in '0123')
    media=int(a['isp'])==int(a['display'])==0
    low=int(a['low']);assert 0<=low<=400
    if 'base_case' in a:assert a['base_case']==i+'-U'
    assert int(a['n0'])+int(a['n1'])==int(a['tiles'])
    ok=whole and media and low<=40
    assert int(a['pass40'])==int(ok)
    return ok,low,int(a['tiles'])
matrix={r:{i:score(i,r) for i in meta} for r in roles-{'U'}}
groups={'总计':list(meta)}
for i,row in meta.items():
    for col in ('group','hz'):groups.setdefault(col+'_'+row[col],[]).append(i)
out=[{'层次':g,'对照':r,**compare(matrix['Multi12'],matrix[r],ids)}
    for g,ids in groups.items() for r in sorted(roles-{'U','Multi12'})]
write(path.parent/'5.7F本机配对核对.csv',out)
print('PASS: results with matched U; raw event and control verification must be checked separately.')

