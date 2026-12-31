"""只复算历史观测和验收敏感性，不推算未运行的闭环表现。"""
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / '20261216-调度算法验证' / '实测与复核' / '复算'


def read(rel):
    with (ROOT/rel).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


lines = ['# 参数依据与敏感性复算', '',
         '## 允许的低速段数改变后，哪一档能覆盖同类全部输入', '',
         '使用 [4.4C 逐例表](../20261216-调度算法验证/实测与复核/复算/44C/逐例指标.csv)。每次均要求四核全窗达标、视频零丢行。表内填该布局全部输入都能通过的最小实测间隔，单位为周期。空缺表示五档均未完整覆盖。仅讨论原有 20 组，不能外推到连续最优值。', '',
         '|每 400 段允许的低速段数|原始 4 组|均匀 8 组|集中 8 组|',
         '|---|---|---|---|']
cases = read('44C/逐例指标.csv')
for cap in [0, 20, 40, 80, 400]:
    row = ['只验全窗和视频' if cap == 400 else str(cap)]
    for g, size in [('O',4), ('SD',8), ('HD',8)]:
        feasible = []
        for period in [24,28,32,36,40]:
            r = [x for x in cases if x['series']==g and x['mode']==f'fixed{period}']
            assert len(r) == len({x['condition'] for x in r}) == size
            if all(int(x['primary']) and int(x['low'])<=cap for x in r):
                feasible.append(period)
        row.append(str(min(feasible)) if feasible else '—')
    lines.append('|'+'|'.join(row)+'|')

lines += ['', '## 旧 C2 记录中，等待偏低能否预示下一窗仍达标', '',
          '使用 [4.2M 逐段记录](../20261216-调度算法验证/实测与复核/复算/42M/决策复算.csv) 中修正计数的三条 C2 实跑。每条 400 段，前 399 段有下一窗。D、H、U 对应 S < 1.05、1.05 ≤ S ≤ 1.12、S > 1.12。低速段指任一核 IPC 保留率低于 90%。', '',
          '|状态持续时间|本窗信号|窗口数|本窗低速|下一窗低速|实际改档次数|',
          '|---|---|---:|---:|---:|---:|']
rows = read('42M/决策复算.csv')
for phase in [100,500,5000]:
    r = [x for x in rows if x['case']==f'm-p{phase}-c2']
    assert len(r)==400 and all(int(x['idx'])==i+1 and x['level'] in 'UDH' for i,x in enumerate(r))
    assert all(r[i]['next_low']==r[i+1]['low'] for i in range(399))
    for label in ['全部','D','H','U','连续三次 D']:
        selected = [x for i,x in enumerate(r[:-1]) if label=='全部' or label==x['level']
                    or (label=='连续三次 D' and i>=2 and all(z['level']=='D' for z in r[i-2:i+1]))]
        counts = [len(selected), sum(int(x['low']) for x in selected),
                  sum(int(x['next_low']) for x in selected), sum(int(x['executed'])!=0 for x in selected)]
        lines.append(f'|{phase} μs|{label}|'+'|'.join(map(str,counts))+'|')
lines += ['', '连续三次 D 按重叠三窗统计，属于 D 的子集，仅表示旧轨迹上满足这个条件的位置。旧 C2 使用一次 D 就尝试提速、连续两次 U 才尝试降速。下一窗同时受到动作和负载变化影响，不能把跨窗差异归因于动作本身。窗口之间相关，三个切换周期各只有一条对应轨迹。替换规则后必须重新仿真。']
(HERE/'参数敏感性复算.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
