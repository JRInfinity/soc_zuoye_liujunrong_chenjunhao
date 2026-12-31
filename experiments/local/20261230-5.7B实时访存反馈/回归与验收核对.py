"""5.7B 的本机复核。无参数时只从 5.7A 生成预期表。输入新汇总表后检查基线与候选，绝不调用仿真器。"""
from pathlib import Path
import csv, hashlib, sys, itertools
from decimal import Decimal
if not __debug__: raise RuntimeError('请不要使用 -O')
out = Path(__file__).resolve().parent
old = out.parent / '20261230-5.7A程序特征' / '结果'

def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))
def write(name,r):
    with (out/name).open('w',encoding='utf-8-sig',newline='') as f:
        tab=csv.DictWriter(f,fieldnames=list(r[0]))
        tab.writeheader()
        tab.writerows(r)
def keyed(rs):
    d={r['case']:r for r in rs}
    assert len(d)==len(rs),'有同名用例，先处理重试记录'
    return d
def num(r,k):return int(r[k])
def passed(r):
    return (min(Decimal(r[f'cpu{i}_ratio']) for i in range(4)) >= Decimal('0.90')
            and num(r,'low_slices') <= 40 and num(r,'isp_loss')==num(r,'display_loss')==0)
def tiles(r):return sum(num(r,f'npu{i}_tiles') for i in range(2))

tasks=('CHASE','LIGHT','HEAVY','STREAM','PHASE')
pairs=[f'{t}-H{b}' for t,b in itertools.product(tasks,(0,1))]
roles=('U','F40','P40')
for idx in rows(old/'csv_fingerprints.csv'):
    assert hashlib.sha256((old/idx['file']).read_bytes()).hexdigest()==idx['sha256']
s=keyed(rows(old/'summary.csv'));wk=keyed(rows(old/'work.csv'))
assert set(s)==set(wk)=={case+'-'+role for case in pairs for role in roles}
baseline=[]
for pair in pairs:
    u,f,p=(s[pair+'-'+role] for role in roles)
    assert f['base_case']==p['base_case']==u['case']
    assert passed(f)==bool(num(f,'pass40')) and passed(p)==bool(num(p,'pass40'))
    baseline.append(dict(旧批次输入=pair,U核0提交=u['cpu0_inst'],F40未达标时段=f['low_slices'],P40未达标时段=p['low_slices'],
                         F40完成块数=tiles(f),P40完成块数=tiles(p),P40限速时段=p['gate_windows'],
                         P40距离40上限_正数为余量=40-num(p,'low_slices'),P40达标=int(passed(p)),
                         核0有效工作量单位=wk[p['case']]['unit'],P40核0有效工作量=wk[p['case']]['useful']))
assert sum(x['P40达标'] for x in baseline)==6
write('5.7A基线预期_非新仿真.csv',baseline)
print('5.7A reference verified: 30 roles / 10 pairs. No 5.7B results inferred.')
if len(sys.argv)==1:sys.exit(0)

# 新批次须先按同名列及 程序-H0或H1-策略 格式导出。此处仅查精简表，逐窗整数仍须在台式机独立核对。
d=keyed(rows(Path(sys.argv[1])))
assert set(s)<=set(d),'未收齐30个基线'
for k,r in s.items():
    for field in ('cpu0_inst','low_slices','isp_loss','display_loss','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests','gate_windows'):
        assert num(r,field)==num(d[k],field),(k,field,r[field],d[k][field])
print('5.7B matched the 5.7A baseline summary fields')
candidates={}
for name,r in d.items():
    task,bank,role=name.split('-',2)
    pair=task+'-'+bank
    assert pair in pairs
    if role=='U': continue
    assert r['base_case']==pair+'-U' and int(passed(r))==num(r,'pass40')
    assert 0<=num(r,'low_slices')<=400
    if role!='P40':candidates.setdefault(role,{})[pair]=r
report=[]
for role,current in sorted(candidates.items()):
    matching={x:d[x+'-P40'] for x in current}
    common=[x for x,r in current.items() if passed(r) and passed(matching[x])]
    added=[x for x,r in current.items() if passed(r) and not passed(matching[x])]
    lost=[x for x,r in current.items() if not passed(r) and passed(matching[x])]
    before=sum(tiles(matching[x]) for x in common)
    after=sum(tiles(current[x]) for x in common)
    report.append(dict(对照P40的方案=role,实际覆盖=len(current),达标组数=sum(map(passed,current.values())),
                       新增达标='|'.join(added),原可达标现超限='|'.join(lost),共同达标='|'.join(common),
                       共同达标组完成量变化百分比=round(100*(after-before)/before,4) if before else 'NA',
                       未测输入='|'.join(sorted(set(pairs)-set(current)))))
write('5.7B配对复核.csv',report)
print('Rechecked',len(report),'policies against the new P40 runs.')

