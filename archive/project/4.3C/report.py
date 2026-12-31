"""Write the Chinese 4.3C result narrative from the audited tables."""
import json
from statistics import median
from native_support import csv_rows
from plan import BATCH, INPUTS, ONLINE, REGULAR

def n(x,k):
    return int(x[k])

def totals(x):
    return n(x,"npu0_tiles")+n(x,"npu1_tiles")

def passes(x):
    return x["quality_pass"]=="1"

def main():
    summary=csv_rows(BATCH/"summary.csv")
    control=csv_rows(BATCH/"control.csv")
    cases=csv_rows(BATCH/"attempts.csv")
    effects=csv_rows(BATCH/"effect_decomposition.csv")
    aliases=csv_rows(BATCH/"aliases.csv")
    replays=csv_rows(BATCH/"schedule_replay.csv")
    clock=csv_rows(BATCH/"condition_clocks.csv")
    quality=csv_rows(BATCH/"condition_audit.csv")
    hs=csv_rows(BATCH/"hybrid_stops.csv")
    hybrid_pair=csv_rows(BATCH/"hybrid_comparison.csv")
    first=min(r["started"] for r in cases)
    last=max(r["ended"] for r in cases)
    accepted=sum(n(r,"accepted") for r in cases)
    lines=["# 4.3C 在线探测、混合采样与关闭动作对照","",
       f"本批 10 个输入、19 个角色，共 190 个条件。{len(aliases)} 个常规开发条件复用冻结原件，174 个主条件使用本批实测。实跑账本有 {len(cases)} 个进程，{accepted} 条入选，包含两条历史回归、两条标定和两条种子执行探针。上海时间 {first} 至 {last}。","",
       "## 在线规则与边界核验","",
       "所有仿真沿用 4.3A 的 RISCV gem5 25.1.0.1 和原 4 核 RT 系统。用 4.2V 校验过的动态 ELF、新种子 c/d，以及冻结的 75/90 Hz、S/A 配方。C2、C3+8 和按需触发使用原生 miss 分母，探测 E 资格与混合窗口结束条件使用入账目标数。两条信号口径分列。CPU-only 同窗 IPC 基准、相位标记和离线对照均留在审计路径。",
       "",
       f"实际先执行同 tick 事件，再读取并应用控制，按 (左,右] 计数。逐槽最大误差为 {max(n(r,'slot_max_difference') for r in quality)}。原生快照和门控、四源请求、重试、在途、两媒体行事件及控制器预约突发逐段核对。校准、标记、频率负对照和两个开发历史回归在相应 CSV 中。",
       "",
       "## 完整窗口和短段","",
       "| 角色 | 联合通过 /10 | 短段达标 /10 | NPU 合计块数中位数 | 低段数中位数 |",
       "|---|---:|---:|---:|---:|"]
    for m in (*REGULAR[1:],*ONLINE):
        r=[s for s in summary if s["mode"]==m]
        lines.append(f"| {m} | {sum(passes(x) for x in r)} | {sum(n(x,'low_slices')<=40 for x in r)} | "
                     f"{median(map(totals,r)):g} | {median(n(x,'low_slices') for x in r):g} |")
    lines.extend(["","短段目标是 400 段中最多 40 段至少有一核低于 90%。联合门槛单独使用四核全窗 IPC 和两路零丢行。表内是各角色的全部十个条件描述。配对性能结果只在双方都通过时提供吞吐比。",
      "","## 同输入的动作与成本","",
      "| 在线方案 | 成本对照 | online/cost 同时过门槛 | 探测块数差范围 | 调档块数差范围 | 总块数差范围 |",
      "|---|---|---:|---:|---:|---:|"])
    for policy in ("p500","p1000","p2000","demand","hybrid"):
        r=[s for s in effects if s["online"]==policy]
        interval=lambda column:f"{min(n(s,column) for s in r)} 至 {max(n(s,column) for s in r)}"
        lines.append(f"| {policy} | {r[0]['cost']} | {sum(s['cost_pass']==s['online_pass']=='1' for s in r)}/10 | "
             f"{interval('probe_delta_tiles')} | {interval('control_delta_tiles')} | {interval('total_delta_tiles')} |")
    active=[c for c in control if c["mode"] not in ("rd","rh","q500","q1000","q2000")]
    residual=sum(n(c,"residual") for c in control)
    same_tick=sum(int(r["same_tick_switch_slots"] or 0) for r in quality)
    widths={w:sum(n(r,"w")==w for r in hs) for w in (20,50,100)}
    count20=[int(r["count20"]) for r in hs if r["count20"]]
    count50=[int(r["count50"]) for r in hs if r["count50"]]
    by={(r["input"],r["mode"]):r for r in summary}
    matched=[(by[i,"demand"],by[i,"alert"]) for i in INPUTS]
    matched=[(a,b) for a,b in matched if passes(a) and passes(b)]
    differences=[totals(a)-totals(b) for a,b in matched]
    same=sum(r["equal_live_decisions"]=="1" and r["equal_live_native_segments"]=="400" for r in hybrid_pair)
    same_cost=sum(r["equal_cost_native_segments"]=="400" for r in hybrid_pair)
    lines.extend(["",
       f"在 {same}/10 个输入中，hybrid 与 demand 的真实启动、宽度、调档和 400 段统计都相同。rd/rh 的独立实跑在 {same_cost}/10 个输入逐段一致。20 µs 入账目标峰值为 {max(count20)}，50 µs 入账目标最小值为 {min(count50)}。"])
    if differences:
        lines.append(f"在 demand 与 alert 均通过的 {len(differences)} 个对应输入中，以 demand 减 alert，合计完成块数差为 {min(differences)} 至 {max(differences)}，低段差为 {min(n(a,'low_slices')-n(b,'low_slices') for a,b in matched)} 至 {max(n(a,'low_slices')-n(b,'low_slices') for a,b in matched)}。")
    lines.extend(["",
       f"6 个在线角色合计 {sum(n(c,'starts') for c in active)} 次触发，其中 {sum(n(c,'on32') for c in active)} 次产生非零 32 周期驻留。成本组也保留现场执行。全部角色观测到 {residual} 个过渡 10 µs 后仍有残留的脉冲，{same_tick} 个动作与已执行的门控槽位同 tick。混合采样的 20、50、100 µs 结束次数分别为 {widths[20]}、{widths[50]}、{widths[100]}。",
       "",
       f"{len(replays)} 条成本轨迹与其在线来源的 t 和 W' 完全对应。周期关闭动作对照 q 保持相同计划。按需成本差是冻结在线时间表之后的条件对照，包含后续状态相互影响。单次探测中的短窗口不代表独立完成的较短暂停。对照只适用于登记的八个留出和两个开发输入。",
       "",
       "## 复跑与数据","",
       "- [实验口径与命令](METHOD.md)、[诊断记录](DIAGNOSTICS.md)、[尝试凭据](attempts.csv)、[历史复用](aliases.csv)、[原件散列](raw_files.csv)、[依赖](dependencies.csv)、[最终审计](final-verification.log)。",
       "- [完整结果](summary.csv)、[四核低段位图](low_masks.csv)、[逐条件审核](condition_audit.csv)、[实际切换时刻摘要](condition_clocks.csv)、[两组开发回归](regression.csv)。",
       "- [控制时间表](control.csv)、[混合停止条件](hybrid_stops.csv)、[混合与固定宽度逐段对照](hybrid_comparison.csv)、[每核探测示例](probe_examples.csv)、[回放映射](schedule_replay.csv)、[配对分解](effect_decomposition.csv)、[同输入逐对比较](paired_results.csv)。",
       "- [固定口径校准](calibration.csv)、[实际 RV64 种子证据](seed_fingerprints.csv)、[CPU-only 负对照](baseline_negative_control.csv)、[C2/C3+8 生效轨迹](feedback_tracks.csv)、[CSV 指纹](csv_fingerprints.csv)。",""])
    (BATCH/"REPORT.md").write_text("\n".join(lines),encoding="utf-8",newline="\n")
if __name__=="__main__":
    main()
