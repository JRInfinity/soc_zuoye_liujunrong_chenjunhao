"""5.7A 本机独立核对。历史数据仅作对照，绝不填作新仿真。"""
from pathlib import Path
from itertools import product
from hashlib import sha256
import csv, sys
HERE = Path(__file__).resolve().parent
OLD = HERE.parent / '20261225-5.6独立验证' / '结果'
def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))
def save(name,rows):
    with (HERE/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

programs=dict(CHASE='单链指针追逐',LIGHT='同链加少量寄存器运算',HEAVY='同链加大量寄存器运算',
              STREAM='连续读写',PHASE='计算与访存交替')
strategies=dict(U='只运行四核 CPU，作为同程序性能基准',F40='固定 40 周期',P40='按访问重合度交替限速')
plan=[]
for task,bank,role in product(programs,['H0','H1'],strategies):
    plan.append(dict(本机配对键=f'{task}-{bank}-{role}',程序=programs[task],CPU0数据位置=bank,
                     视频设定='关闭' if role=='U' else '75 Hz',角色=role,运行方式=strategies[role],
                     配对基准=f'{task}-{bank}-U',时段数=400,每段微秒=100))
assert len(plan)==len({r['本机配对键'] for r in plan})==30
assert {r['配对基准'] for r in plan}=={r['本机配对键'] for r in plan if r['角色']=='U'}
save('5.7A本机核对清单.csv',plan)
print('PLAN: 5 programs x 2 mappings x 3 roles. 10 matched groups, 30 roles, no run status inferred.')

index=read(OLD/'csv_fingerprints.csv')
assert sha256((OLD/'csv_fingerprints.csv').read_bytes()).hexdigest()==read(OLD/'总表指纹.csv')[0]['sha256']
def prior(name):
    q=OLD/name
    assert sha256(q.read_bytes()).hexdigest()==next(x['sha256'] for x in index if x['file']==name)
    rows=read(q)
    assert len(rows)==len({x['case'] for x in rows})==24
    return {x['case']:x for x in rows}
x=prior('A_roles.csv')
hist=prior('A_history.csv')
out=[]
for test,bank,role in product(['A2','A3'],['H0','H1'],['U','F40','P40']):
    k=f'{test}-{bank}-{role}'
    r=x[k]; h=hist[k]
    assert h['epoch_ms']=='30'
    assert r['base_case']==f'{test}-{bank}-U'
    inst=int(r['cpu0_inst']); read_count=int(h['c0_data'])
    assert inst>0 and read_count==int(h['c0_b'+bank[1]])
    if role!='U':
        ok = int(r['low_slices'])<=40 and all(float(r[f'cpu{j}_ratio'])>=.90 for j in range(4)) and int(r['isp_loss'])==int(r['display_loss'])==0
        assert bool(int(r['pass40']))==ok
    out.append(dict(旧批次用例=k,CPU0提交指令数=inst,CPU0已安排数据读服务数=read_count,
                    每千指令DRAM数据读服务数=round(1000*read_count/inst,4),
                    每微秒DRAM数据读服务数=round(read_count/40000,5),
                    每千指令L1D读目标数_仅作对照=round(float(h['targets_per_ki']),4),
                    CPU不达标时段数=r['low_slices'],额外限速时段数=r['gate_windows'],
                    完成块数=int(r['npu0_tiles'])+int(r['npu1_tiles'])))
save('5.6A历史对照_不计入新仿真.csv',out)
print('HISTORY: 12 old rows, checksums and role pairings verified.')
for row in out:
    if row['旧批次用例'].endswith('H0-F40'):print(row)

