"""Markdown numeric extracts. No recalculation of an online schedule."""
from verify import *
S=bycase('summary.csv')
names={'fixed40':'固定 40','fixed42':'固定 42','alt':'全程轮换','arr':'A-RR','prr':'P-RR','pd':'P-D','prr80':'P-RR 0.80','prr90':'P-RR 0.90'}
def display(addr):return '/'.join(str(int(x)) for x in addr[1:].split('_'))
def make():
    buf=[]
    def row(*s):buf.append('| '+' | '.join(str(x) for x in s)+' |')
    def header(*s):
        row(*s);row(*(['---']*len(s)))
    buf.append('## 逐布局证据\n')
    buf.append('每项均为 40 ms，同一布局各有一条四核 CPU-only 分母。低段数按 CPU0 在 Bank0/1 的页数顺序填写。右侧块数为五次等长运行的描述性总和，未覆盖全部布局的组不能据此报告全组提升。\n')
    header('组别','≤20','≤40','≤80','不限低段','低段数，1024/0 到 0/1024','NPU0 + NPU1','总块数')
    for z in get('coverage.csv'):
        row(names[z['mode']],*(str(z[k])+'/5' for k in ['pass20','pass40','pass80','pass_unlimited']),z['low_by_layout'].replace('|',' / '),f"{int(z['npu0_tiles']):,} + {int(z['npu1_tiles']):,}",f"{int(z['tiles']):,}")
    buf.append('\n见 [逐例汇总](summary.csv) 与 [门槛统计](coverage.csv)。每个达标计数均同时检查整窗各核与视频。\n')
    buf.append('### 同一输入下的对照\n')
    header('方案','对照','共同通过','方案块数','对照块数','共同点差额','相对变化')
    for z in get('contrast.csv'):
        row(names[z['mode']],names[z['ref']],z['common']+'/5',f"{int(z['common_tiles']):,}",f"{int(z['ref_tiles']):,}",z['delta'],f"{float(z['common_ratio_delta']):+.3%}" if z['common_ratio_delta'] else '—')
    buf.append('\n只纳入同布局、双方都满足主约束的行。分母为对照在这些布局下的总完成量。不能把不同子集的百分比直接排序。见 [逐对记录](pairs.csv)。\n')
    buf.append('### 定向与轮换的机会成本\n')
    header('Bank0/1 页','反馈','开启窗','低段','核 0 保留率','两台授权','两台完成','NPU0 份额','最长空档 μs')
    for y in S.values():
        if y['mode'] in ('prr','pd'):
            row(display(y['addr']),names[y['mode']],y['gate_windows'],y['low_slices'],f"{float(y['cpu0_ratio']):.3%}",y['npu0_requests']+' / '+y['npu1_requests'],y['npu0_tiles']+' / '+y['npu1_tiles'],f"{float(y['npu0_share']):.2%}",y['max_gap0_us']+' / '+y['max_gap1_us'])
    buf.append('\n最长空档按每台设备独立计算，计入 ROI 两端。NPU0 份额按完成量计算。见 [定向代价](direction_cost.csv) 和 [实际受挡机会](exposure.csv)。\n')
    buf.append('### 过去五窗的峰值重合度 P\n')
    header('Bank0/1 页','固定 40 的范围','A-RR 的范围','P-RR 的范围','P-D 的范围')
    e=bycase('exposure.csv')
    for y in S.values():
        if y['mode']!='fixed40':continue
        vals=[e[y['input']+'-'+m] for m in ('fixed40','arr','prr','pd')]
        row(display(y['addr']),*(f"{float(v['P_min']):.4f}–{float(v['P_max']):.4f}" for v in vals))
    buf.append('\n各范围对应 395 个有后继决策的边界。固定 40 列只是从本次固定档实测提取的描述量。精确分数在 [逐决策记录](rolling.csv)。\n')
    (R/'TABLES.md').write_text('\n'.join(buf),encoding='utf-8')
if __name__=='__main__':make()
