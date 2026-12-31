from verify import *
from statistics import median
def report():
    def read(f):return rows(R/(f+'.csv'))
    def tbl(cols,data):
        return '| '+' | '.join(cols.split())+' |\n|'+'---|'*len(cols.split())+'\n'+''.join('| '+' | '.join(str(x) for x in line)+' |\n' for line in data)
    s=read('summary');mixed=[x for x in s if x['role']!='U'];a=read('coverage')
    tr=read('transitions');d=read('direction');health=read('launches')
    lo=[z for z in mixed if z['pass40']=='0']
    def cond(label):
        rs=[r for r in a if r['group']==label]
        return tbl('策略 达标/计划 ≤20窗 低窗合计 最多低窗 最差全窗核 块数合计',[(r['role'],r['pass40']+'/'+r['n'],r['pass20'],r['low_slices'],r['worst_low'],f"{float(r['worst_ratio']):.3%}",r['tiles']) for r in rs])
    hot=[]
    for x in mixed:
        if x['group'] not in ('B','C-high','C-offset'):continue
        parts=[r for r in read('regions') if r['case']==x['case'] and r['area']=='all' and r['state']!='B']
        hot.append((x['scenario'],x['role'],sum(int(v['n']) for v in parts),sum(int(v['low']) for v in parts),max(int(v['longest']) for v in parts),
                  f"{min(float(v['minimum']) for v in parts):.3%}",x['low_slices'],x['longest_low_slices']))
    hot_tbl=tbl('场景 策略 集中窗 其中低窗 集中最长连低 最差集中区间核 全程低窗 全程最长连低',hot)
    states=read('startup');mt=[float(t['delay_us']) for t in tr]
    cases=read('cursor')
    p=[r for r in tr if r['role']=='P40' and r['from_state']!=r['to_state']]
    v=[r for r in tr if r['role']=='PS40' and r['from_state']!=r['to_state']]
    status=lambda r:dict(collections.Counter(x['gate_status'] for x in r))
    table=tbl('分组 方向 次数 实际生效 决策延迟μs 决定至作用μs 首十低窗合计 恢复/未低/未恢复',[(r['group'],r['direction'],r['n'],r['effect'],r['detect_us_min']+'–'+r['detect_us_max'],r['effect_us_min']+'–'+r['effect_us_max'],r['first10_low'],r['recovered']+'/'+r['no_low']+'/'+r['unrecovered']) for r in d if r['role']=='P40' and r['group']!='A'])
    assert status(p)==status(v)=={'effect':16} and not lo
    out=f"""# 5.5　热点变了，门控跟得上吗？

**四个 5.5B 主测里，P40 跟上了全部 8 次实际换链。固定 F40 也全部达标，且每个主测都更快。** P40 相对 Once40 只多完成 39 块，合计低速窗反而多 4 个。结论限于当前 e 种子、异步流式时序、75 Hz 视频与固定物理分布。不能据此声称周期更新在整组中带来吞吐优势。

[协议](PROTOCOL.md) · [时钟修订](EPOCH.md) · [角色原值](summary.csv) · [覆盖](coverage.csv) · [同场景配对](pairs.csv) · [事件明细](transitions.csv) · [逐窗](timeline.csv) · [计量释义](TABLES.md)

## 设计与有效性

实际执行 {len(health)} 个 gem5 进程，{sum(r['exit']!='0' for r in health)} 个非零退出。正式 61 个均为新启动，包括 11 个各自配对的 U 和 50 个混跑，性能联合通过 {len(mixed)-len(lo)}/50。全部混跑 ISP 溢出和 Display 欠载合计分别为 {sum(int(r['isp_loss']) for r in mixed)}、{sum(int(r['display_loss']) for r in mixed)} 行。验收要求四核各自全程保留率 ≥90%，两路零行损失，且任一核严格低于 90% 的窗不超过 40/400。低窗不重复计核。实际程序标记、跨界和冷启动全部计分。

两链准备后，正式四核就绪最晚为 {max(int(r['ready_ps']) for r in states)/1e9:.6f} ms。原 25 ms 的 24.95 ms 预热起点不够，因此对全部用例包括 U 统一后移 5 ms，绝对计量 30–70 ms。核 0 运行两条独立 4 MiB 依赖环，各 1024 页、同一 65,536 节点排列，第一条先暖遍。B 各有一半页与两台 NPU 同 bank，H0/H1 只集中在对应设备的 bank。NPU 没有换页。核 0 轮询模拟时钟，实际标记相对目标延迟 {min(mt):g}–{max(mt):g} µs，中位数 {median(mt):g} µs。核 1/3 在 50/300 µs 开始流式，此后每 500 µs 切换。门控仅读已结束窗的服务分布，PS40 另读已入账的读目标等待。

切到第二条链后，第一笔可见读位于排列起点的运行数为 {sum(r['cold_pos']=='0' for r in cases)}/61。切回首链，有 {sum(r['from_old_pre']=='1' for r in cases)} 例从标记前最后一次可见读的下一节点恢复可见，有 {sum(r['from_old_pre']=='2' for r in cases)} 例相距两步。两个标记后合计观察到 {sum(int(x['old_selected_after']) for x in tr)} 笔旧链读仍被选择，其中 {sum(int(x['queued_before']) for x in tr)} 笔在标记时已经入队。另有 {sum(int(x['service_tail']) for x in tr)} 笔在标记前已安排但预计数据尾晚于标记。暂停不取消在途请求。标记在程序调换游标前发出，控制器只看得到穿过缓存的请求。实际页位与节点验证见 [游标](cursor.csv)、[物理服务](service_at_marks.csv) 和 [启动](startup.csv)。

## 5.5A 同类换链

{cond('A')}
均衡组 P40 保持全开，与 F40 均为 17 个低窗。H0、H1 的 P40 从第六窗起保持门控，分别为 24、22 个低窗，F40 为 32、36。两个方法都通过。两次换链都换了物理行，但没有观察到同类 P40 误翻转。即便服务分布不变，仍有低速窗；不能把每个低窗都归因于切换。

## 5.5B 主测

{cond('B')}
这些合计来自同一组四个 40 ms 场景。表中的 ≤20 是附加严格门槛的通过数，不替换主判据。单次启动与完整策略区别可查 [启动对照](static_comparison.csv) 及 [共同前缀](prefixB.csv)。

- B 起步时 Once40 始终开放，与 F40 的实测计数相同。P40 在集中段轮换门控，两场景各少完成 1,033 块，低窗分别从 24 降到 21 和 20。
- H0/H1 起步时 Once40 开启后锁定。P40 在均衡阶段解除门控，分别多完成 1,053、1,052 块，但低窗从 19、17 升至 23、24。RR40 比 Once40 提前门控 500 µs，这期间已多空过 524、525 次。
- 四场景合计 P40 79,300 块，Once40 79,261，差 +0.049%。两种顺序下的得失基本相抵。F40 达标且合计 83,379 块，P40 低 4.89%。P40 对 F42 和 RR40 的共同达标优势分别为 7.37% 和 5.68%。主测 P40 两台最长无完成时间最大为 19.962、20.121 µs，F40 为 8.805、8.885 µs。
- PS40 各场景执行 39 个单窗脉冲，较 P40 合计少 448 块，低窗从 88 减到 80。更严格的 ≤20 窗条件下，RR40 为 4/4，PS40 为 3/4，P40 为 1/4，F40 为 0/4。PS 的价值取决于低窗代价，不能单凭告警次数判定。

![均衡起步](figures/M-B-H0_timeline.svg)

![集中起步](figures/M-H0-B_timeline.svg)

## 从程序到实际空过

以 M-B-H0-P40 首次换链为例。实际标记在 10,000.564 µs，第一笔新链服务在 10,000.600 µs 被控制器选中。10,300 µs 的五窗重合度为 683/864，未越线。当窗核 0 只保留 89.855%，计为低窗。10,400 µs 上一批五窗的 Bank0/1 分别有 2,991 和 351 笔核 0 读，P=997/1114，严格超过 0.85。此时启用门控，首个实际空过发生在 10,402.400 µs，候选为 NPU0。窗口共空过 90 次，10,700 µs 首次形成连续三个合格窗。后者是恢复观察点，不是因果证明。见 [实测教学表](lesson.csv)。

返回均衡时，程序标记在 30,000.812 µs，30,200 µs 决定关闭，30,220.080 µs 才首次有按旧掩码会受限的请求实际获准。这里只比较该次候选的局部资格，没有把另一路完整轨迹当作事实。

![首个换链](figures/first_switch_zoom.svg)

![决定与实际作用](figures/decision_effect.svg)

## 转换方向与恢复

在全部动态场景中，P40 的 {len(p)} 次转换和 PS40 的 {len(v)} 次转换均确认真实作用。以下每对以标记 t0 后第一次方向正确的变化定位 t1，t2 为真实候选的首次作用。恢复列要求低窗出现后连续三个全核合格窗，若未低另行统计。主测约 400/200 µs 的检测时间符合原先的简化预测；核间竞争、读服务数量和半开时间边界仍然重要。

{table}
## 5.5C 集中时长和错位

高压场景将集中时间提高到 30 ms。表中按输入重叠的实际角色分组，不把 C 当成另一份独立训练集。错位仅测试 10.37、30.37 ms 两个位置。每例第 104 和 304 窗包含实际切换，均保留，按右端分段。

{cond('C-high')}
高压组 P40 的低窗合计 39，F40 为 57。P40 少完成 3,082 块，差 −7.39%。和 Once40 比，P40 少 9 个低窗也少 1,023 块。PS40 比 P40 再少 219 块，反而多 2 个低窗。预期的等待分支收益在这里没有重现。

{cond('C-offset')}
错位组 P40 比 Once40 多 22 块，低窗从 43 减到 37。F40 仍满足门槛，合计多于 P40 2,038 块。PS40 相对 P40 没有减少低窗，但少 225 块。P40 的进入集中决定约晚 429 µs，退出约晚 229 µs；相对应的首次作用只再等 80 和 40 ns。这个相位改变了候选出现的时刻，不能据此假定固定的决定到执行延迟。

各策略的逐场景分母、增加的失败及共同通过差额见 [共同通过](pair_totals.csv) 和 [分区明细](regions.csv)。下表把集中部分单独列出，两段集中时，最长连续低窗和最差核均分别在连续区域计算再取最差值。表中的集中窗以真实标记为界，在网格上按右端分配。过渡和稳定期的拆分保留在原表，不把额外汇总当独立重复。

{hot_tbl}
![全场景覆盖](figures/scenario_coverage.svg)

## 证据边界

每个配置一次确定性执行，同一输入的时刻相关，不能把 400 个窗当成独立重复。两种起始方向的门控总时长不同，不能从 P40 对 Once40 的差值完全识别选时效应。严格遵守 61 个正式角色，没有新增错时回放、改历史长度或尝试其他参数。下一步若另获授权，建议保留 F40 强基线，先用相同门控总时长的预定错位对照区分总量与时机，另按冻结的新种子和相位验证。当前批次未启动任何后续实验。
"""
    (R/'REPORT.md').write_text(out,encoding='utf8')
if __name__=='__main__':report()
