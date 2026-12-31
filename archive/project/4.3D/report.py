"""Write the Chinese report using only the sealed campaign tables."""
from collections import Counter
import json
from native_support import csv_rows
from plan import BATCH, INPUTS, LIVE

def span(a):
    return f"{min(a):,} 至 {max(a):,}"

def main():
    read=lambda name:csv_rows(BATCH/(name+".csv"))
    result=read("summary")
    controls=read("control")
    widths=read("widths")
    quality=read("condition_audit")
    eq=read("equivalence")
    effects=read("effects")
    attempts=read("attempts")
    aliases=read("aliases")
    online=[x for x in result if x["mode"] in LIVE]
    totals=Counter({w:sum(int(x[f"w{w}"]) for x in widths if x["mode"].startswith("h")) for w in (20,50,100)})
    output = [
        "# 4.3D 混合采样分支与固定等宽对照",
        "",
        f"本批真实启动 {len(attempts)} 个进程，{sum(r['accepted']=='1' for r in attempts)} 个经技术审核选入，"
        f"24 个在线用例均单独实跑。24 个成本回放角色中 {len(aliases)} 个引用已验收的同输入同遮挡时间表。"
        f"四个 CPU-only 分母引用 4.3C 已核验原件。启动区间为 {min(r['started'] for r in attempts)} 至 "
        f"{max(r['ended'] for r in attempts if r['ended'])}。",
        "",
        "只使用 D5、D1、cA75、dS90 四个已用输入。实测检验混合采样停止分支和参数灵敏度。原 320 阈值及原结果已冻结。"
        "本批未重编 gem5。运行参数和原始文件逐案用进程清单定位。",
        "",
        "## 停止分支与等宽逐段检查",
        "",
        f"四种混合策略合计在 20、50、100 µs 分别结束 {totals[20]}、{totals[50]}、{totals[100]} 次。"
        "20/50 µs 停止要求选定核的入账目标数达到阈值。100 µs 是上限，保留未达到阈值或无合格计数核的情形。"
        "独立审核从运行快照复算核选择、采样宽度、E、动作和冷却。固定等宽策略也统一保留 110 µs 启动余量。",
        "",
        "| 模式 | 测试数 | 20 µs 结束 | 50 µs 结束 | 100 µs 结束 | 全窗达标 | 低段目标 | NPU 块数范围 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    tiles=lambda row:sum(int(row[f"npu{i}_tiles"]) for i in range(2))
    for m in LIVE:
        a=[r for r in online if r["mode"]==m]
        w=[r for r in widths if r["mode"]==m]
        output.append(f"| {m} | {len(a)} | " + " | ".join(str(sum(int(r[f"w{k}"]) for r in w)) for k in (20,50,100))
                      +f" | {sum(r['quality_pass']=='1' for r in a)}/{len(a)} | "
                       f"{sum(int(r['low_slices'])<=40 for r in a)}/{len(a)} | {span([tiles(r) for r in a])} |")
    output += ["", "等宽对照核对 400 段原生 CPU、设备和门控计数，401 个共享硬采样点的逐源/Bank 数据、"
               "逐段控制器数据和端点。对照规则按整个轨迹唯一宽度确定，混合宽度另保留逐案数据。","",
               "| 比较 | 唯一宽度 µs | 槽和设备差段 | DRAM 差行 | 控制决策相同 |",
               "|---|---:|---:|---:|---:|"]
    for r in eq:
        output.append(f"| {r['case']} 对 {r['reference']} | {r['width_us']} | {r['device_diff_slices']} | "
                      f"{r['dram_diff_rows']} | {r['decisions_match']} |")
    same_tick=sum(int(json_data["same_tick_switch_slots"]) for r in attempts if r["accepted"]=="1"
                  for json_data in [json.loads((BATCH/r["path"]/"audit.json").read_text())])
    output += ["","## 代价与适用范围","",
               "以下配对均保持输入不变。固定 24 到同时间表成本回放的差包含遮挡，"
               "成本回放到真实在线的差包含探测后调档及其对后续状态的影响。",
               "", "| 模式 | 探测块数差范围 | 调档块数差范围 | 总块数差范围 |",
               "|---|---:|---:|---:|"]
    for m in LIVE:
        rows=[r for r in effects if r["case"].split("-",1)[1]==m]
        output.append(f"| {m} | "+" | ".join(span([int(r[key]) for r in rows])
              for key in ("probe_delta_tiles","adjustment_delta_tiles","total_delta_tiles"))+" |")
    comparison=read("comparison")
    output += ["", "| 模式 | 相对原 320 阈值块数差 | 相对固定 28 周期块数差 |",
               "|---|---:|---:|"]
    for m in LIVE:
        rows=[r for r in comparison if r["mode"]==m]
        output.append(f"| {m} | " + " | ".join(span([int(r["delta_tiles"]) for r in rows
            if r["reference"].endswith("-"+reference)]) for reference in ("hybrid","fixed28"))+" |")
    loses=[r["case"] for r in result if r["quality_pass"]=="0"]
    invalid=sum(int(x["invalid"]) for x in controls if x["mode"] in LIVE)
    tail=sum(int(x["residual"]) for x in controls if x["mode"] in LIVE)
    output += ["",
        f"24 个在线用例合计 {invalid} 次没有 E 合格核，{tail} 次在 10 µs 过渡后仍有残留。"
        f"实际新运行中有 {same_tick} 个控制改变发生在已经执行门控事件的同一 tick。"
        f"逐段实际槽和按排队时刻复算的最大差为 {max(int(r['max_slot_difference']) for r in quality)}。"
        f"全窗未达联合门槛的用例为 {'、'.join(loses) if loses else '无'}。",
        "", "全窗联合门槛为逐核 IPC 至少 90% 且视频两路零丢行。100 µs 低段占比的 10% 目标独立报告。"
        "统计窗口计入了探测和掩码开销。Python 控制计算在同一模拟 tick 内，缺少硬件控制计算延迟模型。"
        "四个输入都来自开发矩阵，结论限于本轮设置。",
        "", "## 复核入口","",
        "- [复跑方法](METHOD.md)、[差异](configuration.patch)、[过程与排查](DIAGNOSTICS.md)、[自检输出](final-verification.log)。",
        "- [全表](summary.csv)、[逐核低段](low_masks.csv)、[在线及回放轨迹](control.csv)、"
        "[停止计数](hybrid_stops.csv)、[前后配对原例](probe_examples.csv)、[等宽核验](equivalence.csv)。",
        "- [进程凭据](attempts.csv)、[运行原件索引](raw_files.csv)、[依赖散列](dependencies.csv)、"
        "[回放复用](aliases.csv)、[参考组](references.csv)、[配对比较](comparison.csv)、[CSV 指纹](csv_fingerprints.csv)、[终端分块](terminal/parts.csv)。",
    ]
    (BATCH/"REPORT.md").write_text("\n".join(output)+"\n",encoding="utf-8",newline="\n")

if __name__=="__main__":
    main()
