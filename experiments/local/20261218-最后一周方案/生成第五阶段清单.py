"""只生成计划表，不调用 gem5。已知参考值来自 4.4C；不以旧统计替代新观测。"""
import csv
from collections import Counter
from pathlib import Path

folder = Path(__file__).resolve().parent
source = folder.parent / '20261216-调度算法验证/实测与复核/复算/44C/逐例指标.csv'
with source.open(encoding='utf-8-sig', newline='') as f:
    old = {r['case']: r for r in csv.DictReader(f)}
assert len(old) == 260

def export(name, rows):
    assert len({r['计划编号'] for r in rows}) == len(rows)
    with (folder/name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(name, len(rows), Counter(r['策略'] for r in rows))

def entry(tag, seed, hz, layout, state, sync, role):
    condition = f'{tag}-{seed}-{hz}-{layout}-{state}-{sync}'
    return {'计划编号':condition+'-'+role,'输入配对号':condition,'策略':role,'种子代号':seed,
            '视频Hz':hz,'物理布局或切换':layout,'核1和3状态持续us':state,
            '两核首次流式时刻us':'50/50' if sync=='sync' else '50/300',
            '计量ms':40,'离线评分窗口us':100,'配对分母':condition+'-U','状态':'未运行'}

dev = []
for layout,state,sync,extra in [
    ('O',500,'async',[24,26]),('SDn',500,'async',[32,34]),
    ('HDn',500,'async',[42,44]),('HDs',500,'async',[42,44]),
    ('O',100,'sync',[24,32]),('O',500,'sync',[24,32])]:
    roles = ['U'] + ['fixed'+str(t) for t in sorted([28,36,40]+extra)]
    if layout in ['HDn','HDs']:
        roles += ['gate0','gate1','alt']
    for role in roles:
        row = entry('dev','e',75,layout,state,sync,role)
        key = 'e75'+layout+'-'+role
        ref = old.get(key) if sync=='async' else None
        gate = role in ('gate0','gate1','alt')
        row.update({'授权间隔周期':40 if gate else role[5:] if role.startswith('fixed') else '',
                    '每20us禁发us':4 if gate else 0, '旧参考例':ref['case'] if ref else '',
                    '旧参考低段数':ref['low'] if ref else '', '旧参考完成块':ref['tiles'] if ref else ''})
        dev.append(row)
assert len(dev)==42
export('第五阶段首批42次.csv',dev)

test=[]
for seed in ['g','h']:
    for hz in [75,90]:
        for layout,state,sync in ([(v,500,'async') for v in ['O','SDn','SDs','HDn','HDs']]+
                                  [('O',100,'sync'),('O',500,'sync'),('S-H-S',500,'async'),('H-S-H',500,'async')]):
            for role in ['U','fixed28','Fstar','once','simple','full']:
                test.append(entry('test',seed,hz,layout,state,sync,role))
assert len(test)==216
for group in [test,dev]:
    keys = {r['计划编号'] for r in group if r['策略']=='U'}
    assert all(r['配对分母'] in keys for r in group)
export('第五阶段留出验证模板.csv',test)
