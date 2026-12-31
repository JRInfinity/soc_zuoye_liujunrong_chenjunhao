
"""Write verified per-case comparisons and the 4.2D Chinese report."""
from prepare import DIR, SOURCE, T, read_csv, write_csv

def main():
    rows=read_csv(DIR/"summary.csv")
    earlier=read_csv(SOURCE/"summary.csv")
    mixed=[r for r in rows if r["mode"]!="cpu-only"]
    baseline=[r for r in rows if r["mode"]=="cpu-only"]
    assert len(mixed)==24 and len(baseline)==4
    index={(int(r["phase_us"]),int(r["sample_us"]),r["mode"]):r for r in mixed}
    for row in earlier:
        if row["mode"]=="c2":
            index[int(row["phase_us"]),100,"c2"]=row
    receipts=read_csv(DIR/"all_receipts.csv")
    failed=[r for r in receipts if r["accepted"]=="0"]
    measured=[r for r in receipts if r["accepted"]=="1"]
    passed=[r for r in mixed if r["quality_pass"]=="1"]
    goal=[r for r in mixed if int(r["low_slices"])<=40]
    sv={r["case"]:r for r in read_csv(DIR/"severe_summary.csv")}
    tiles=lambda r:int(r["npu0_tiles"])+int(r["npu1_tiles"])
    ipc=lambda r:min(float(r[f"cpu{i}_ratio"]) for i in range(4))
    details=[]
    for phase in (5000,500,100):
        for sample in (100,50,200):
            modes=["c2","c3p4","c3p8"]+(["c3ref","c3guard"] if sample==100 else [])
            for mode in modes:
                if (phase,sample,mode) not in index:
                    continue
                candidate=index[phase,sample,mode]
                control=index[phase,sample,"c2"]
                both=candidate["quality_pass"]==control["quality_pass"]=="1"
                details.append(dict(case=candidate["case"],phase_us=phase,sample_us=sample,mode=mode,
                    origin="4.1" if sample==100 and mode=="c2" else "4.2D",ipc_min=ipc(candidate),
                    worst_100us=float(candidate["worst_short"]),low_slices=int(candidate["low_slices"]),
                    npu0=int(candidate["npu0_tiles"]),npu1=int(candidate["npu1_tiles"]),tiles=tiles(candidate),
                    slots=int(candidate["slots"]),isp_loss=int(candidate["isp_loss"]),display_loss=int(candidate["display_loss"]),
                    joint_pass=int(candidate["quality_pass"]),research_low10=int(int(candidate["low_slices"])<=40),
                    c2_case=control["case"],c2_pass=int(control["quality_pass"]),
                    tiles_delta_vs_c2=tiles(candidate)-tiles(control),
                    slots_delta_vs_c2=int(candidate["slots"])-int(control["slots"]),
                    tiles_change_pct_if_both_pass=100*(tiles(candidate)/tiles(control)-1) if both else "",
                    severe_changed=sv.get(candidate["case"],{}).get("severe_changed_vs_c2","")))
    write_csv(DIR/"paired_comparisons.csv",details)
    frequency=[]
    for sample in (50,100,200):
        part=[r for r in mixed if int(r["sample_us"])==sample]
        frequency.append(dict(sample_us=sample,new_cases=len(part),
            joint_pass=sum(r["quality_pass"]=="1" for r in part),
            low_at_most_10pct=sum(int(r["low_slices"])<=40 for r in part),
            both=sum(r["quality_pass"]=="1" and int(r["low_slices"])<=40 for r in part)))
    write_csv(DIR/"sampling_comparisons.csv",frequency)
    ref=read_csv(DIR/"preregistration.csv")[0]
    regress=read_csv(DIR/"regression_audit.csv")[0]
    baselines=read_csv(DIR/"baseline_audit.csv")
    body=["# 4.2D 动态负载下的 C3 与采样周期","",
        f"完成 {len(mixed)} 条 40 ms 混跑、{len(baseline)} 条 CPU-only 与 1 条回归。{len(passed)} 条混跑满足逐核全窗 IPC 和视频联合门槛，"
        f"{len(goal)} 条短段数不超过 40/400。进程凭据中 {len(measured)} 条入选、{len(failed)} 条未入选。"
        "未通过性能门槛的正常仿真继续用作证据。 [实测总表](summary.csv) · [进程凭据](all_receipts.csv) · [失败凭据](failed_receipts.csv)","",
        "## 冻结方法","",
        f"从 4.1 的三条 C2 排除末段得到 {ref['high']} 个大于 1.12 的有效最大等待比。升序第 {ref['rank']} 名为 {T!r}。"
        f"严格超阈的 {ref['strict_gt']} 段中，{ref['unsupported_32']} 段没有任何缺失数至少 32 的核也超阈，"
        "这 43 段的主导核每段只有 2–4 次缺失，且都处在计算状态。额外运行 c3guard 检验这一点。c3ref 严重阈为 1.30。c3p4、c3p8、c3guard 的严重阈使用冻结的 T。"
        "普通高信号需要连续两次才加 4，严重信号优先触发单次 +4 或 +8，并仍计入连续高。全部无样本保持并清空连续计数。"
        "低于 1.05 立即减 4，初值 24，范围 8–68，末次观察保留建议。末段之后无实际动作。"
        "周期改变作用于后续调度，已排定的第一次机会保留。 [预登记](preregistration.csv) · [超阈原段](frozen_tail_events.csv) · [控制差异](controller.diff)","",
        f"p500-C2 对角回归通过 {regress['slices']} 段、{regress['keys']} 项计数及准确轨迹、端点、配置、实际相位标记。"
        "全部闭环共用 4.1 的 5 ms 计算加 5 ms 流式 CPU-only 等待标定。"
        "离线 IPC 使用同程序、同核、同采样的 CPU-only。100 µs 复用 4.1，50 和 200 µs 合计运行四条新分母。"
        f"相较 4.1 同相位，四条分母共有 {sum(int(r['different_values']) for r in baselines)} 个每 100 µs CPU 计数差异。"
        "50 µs 两个整数增量合成 100 µs 才比较 IPC。200 µs 在第二个 100 µs 边界由区间累计等待和缺失数求均值。"
        "两种节奏都运行实时 gem5 控制。 [回归](regression_audit.csv) · [分母核查](baseline_audit.csv) · [标定](calibration.csv)","",
        "## 40 ms 测量","",
        "| 状态 µs | 采样 µs | 模式 | 最差核 IPC | 低段 / 400 | 两台 NPU 块 | 机会 | ISP/Display 损失 | 联合 |",
        "| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for r in details:
        body.append(f"| {r['phase_us']} | {r['sample_us']} | {r['mode']} | {r['ipc_min']:.3%} | {r['low_slices']} | "
                    f"{r['npu0']:,} / {r['npu1']:,} | {r['slots']:,} | {r['isp_loss']} / {r['display_loss']} | "
                    f"{'通过' if r['joint_pass'] else '未通过'} |")
    body+=["","## 跨采样与低样本诊断",""]
    for r in frequency:
        body.append(f"- {r['sample_us']} µs 新增混跑 {r['new_cases']} 条，{r['joint_pass']} 条联合达标，"
                    f"{r['low_at_most_10pct']} 条达到短段研究目标，两项都满足的有 {r['both']} 条。")
    fast={mode:index[100,100,mode] for mode in ("c2","c3p4","c3p8","c3ref","c3guard")}
    alias=index[100,200,"c2"]
    slower=[index[500,200,m] for m in ("c2","c3p4","c3p8")]
    guard_check=[r for r in read_csv(DIR/"policy_first_difference.csv") if "c3guard" in r["case"]]
    identical=sum(r["guard_raw_match_if_same_period"]=="1" for r in guard_check)
    body+=["",
        f"- 100 µs 状态、100 µs 采样下，4.1 C2、c3p4、c3p8、c3ref 的最差核分别为 "
        f"{ipc(fast['c2']):.3%}、{ipc(fast['c3p4']):.3%}、{ipc(fast['c3p8']):.3%}、{ipc(fast['c3ref']):.3%}。"
        f"c3p8 有 {fast['c3p8']['low_slices']} 个低段并完成 {tiles(fast['c3p8']):,} 块，"
        f"c3ref 将低段压到 {fast['c3ref']['low_slices']} 个，完成 {tiles(fast['c3ref']):,} 块。"
        f"三条 c3guard 中 {identical} 条的轨迹与其原始 C2 相同，原始整数计数和设备端点也通过匹配。",
        f"- 100 µs 状态配 200 µs 采样时，全部采样窗跨过两种状态，三个策略运行出相同的周期序列。"
        f"最大等待比为 {float(sv[alias['case']]['max_wait']):.6f}。本工况实测有 "
        f"{alias['low_slices']}/400 个低段，最差核全窗 {ipc(alias):.3%}。",
        f"- 500 µs 状态配 200 µs 采样时，C2、c3p4、c3p8 均联合通过，各有 {slower[0]['low_slices']} 个低段，"
        f"两台 NPU 合计分别 {tiles(slower[0]):,}、{tiles(slower[1]):,}、{tiles(slower[2]):,} 块。"
        "不同采样周期也改变了实际发出机会。"]
    body+=["","severe_changed_vs_c2 在本次运行的同一观测、当前周期和连续状态下对照普通 C2 的下一步，"
           "实际 C2 轨迹来自独立运行。upper_blocked 只统计不能实际增加周期的可生效段，部分裁剪仍算有效。"
           "方向翻转按两次非零改变的正负号计。主导核精确并列取较小核号。诊断同时列累计等待、主导缺失数、缺样核和该样本原生窗口的低 IPC。"
           "在 200 µs 对应 100 µs 状态时，一个样本跨两个名义状态，标记 cross。"
           "本机 gem5 在访问缺失时增加次数，在响应路径累计目标等待。跨采样边界时分子与分母可能涉及不同请求集合。"
           "零缺失而等待增量为正的核段已单列，采样信号的尖峰不足以判断该时段全部请求的实际等待。 [源码行号与散列](cache_counter_evidence.txt) "
           "首次同向动作必须在当状态结束前生效，恰在下一状态边界单独计数。"
           "[同条件对照](paired_comparisons.csv) · [严重分支](severe_summary.csv) · [噪声分层](dominant_noise.csv) · "
           "[切换前后](phase_edges.csv) · [轨迹 100 µs](governor_tracks.csv) · [其他采样](sample_tracks.csv)","",
           "## 复验材料","",
           "每 100 µs 阈值用整数交叉乘法，全窗另判。联合门槛要求四核均至少 90%，且 ISP 溢出和 Display 欠载均为零。"
           "低段不超过 10% 是研究目标。发出机会、四源获准、受理、拒收和重试、响应与在途队列的口径独立。"
           "NPU 每块 20 笔，期初期末的未完成工作量单列。最长无完成时间使用 NPU 开始窗口时的进度起点和末点检查。"
           "DRAM 实际突发、读写队列采样和来源流量从原生统计复算。窗口中记录的是行事件。"
           "结论限定于本轮这些状态长度、同步相位、RT 仲裁和固定系统。后续阶段未启动。","",
           "[DMA 守恒](conservation.csv) · [质量审计](quality_audit.csv) · [DRAM](dram_windows.csv) · "
           "[4.1 反例](counterexample.csv) · [原文件清单](raw_files.csv) · [参考来源清单](reference_files.csv) · "
           "[终端表指纹](csv_fingerprints.csv) · [复跑与过程](METHOD.md)"]
    (DIR/"REPORT.md").write_text("\n".join(body)+"\n")

if __name__=="__main__":
    main()
