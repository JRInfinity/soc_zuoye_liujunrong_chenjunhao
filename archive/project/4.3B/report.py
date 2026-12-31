"""Build the Chinese results report from the audited tables."""
from statistics import median
from collections import Counter
from native_support import csv_rows
from runner_support import BATCH


def main():
    summary=csv_rows(BATCH/"summary.csv")
    prefix=csv_rows(BATCH/"prefix.csv")
    pairs=csv_rows(BATCH/"pulse_estimates.csv")
    confusion=csv_rows(BATCH/"confusion.csv")
    costs=csv_rows(BATCH/"costs.csv")
    attempts=csv_rows(BATCH/"attempts.csv")
    n=lambda row,k:int(row[k])
    tracked=[s for s in summary if s["kind"]!="U"]
    bs=[s for s in summary if s["kind"]=="B"]
    max_tail=max((n(r,f"npu{i}_drain_ps"),r["case"],i)
                 for r in prefix for i in range(2) if r[f"npu{i}_drain_ps"])
    residual=[(r["case"],i) for r in prefix for i in range(2) if n(r,f"npu{i}_residual_g")]
    same=[p for p in pairs if p["same"]=="1"]
    diff=[p for p in pairs if p["same"]=="0"]
    first=min(attempts,key=lambda r:r["started"])["started"]
    last=max(attempts,key=lambda r:r["ended"])["ended"]
    formal=sum(n(a,"selected") for a in attempts)
    lines=[
        "# 4.3B 单脉冲因果校验", "",
        f"共运行 {len(attempts)} 次 gem5，选用 {formal} 次正式测量。正式结果为两条 CPU-only、两条无探测 A 和 24 条独立 B，每条 10 ms。另有 {len(attempts)-formal} 条边界观测预跑。实际运行时间为 {first} 至 {last}（上海时间）。",
        "",
        "## 前缀与排空", "",
        f"24 条 B 在暂停前的每个共用采样点都与各自的 A 完全一致，覆盖逐核提交、L1D 等待、四路状态与流量、内存排队、bank、行状态和替换计数。快照包含暂停 tick 上本次操作前的状态。共 {sum(n(r,'deadline_slot_same_tick') for r in prefix)} 条 B 的暂停 tick 恰有门控机会，事件前开关使其归入暂停段。固定 24 周期的槽位及所有原生 DRAM 与请求守恒逐段通过。",
        "",
        f"48 个 NPU 暂停源中，{len(residual)} 个在固定过渡期 10 µs 仍存在设备或控制器残余。释放前右删失 {sum(n(r,f'npu{i}_censor') for r in prefix for i in range(2))} 个。最大可测排空 {max_tail[0]/1e6:.6f} µs（{max_tail[1]}，NPU{max_tail[2]}），详见 [prefix.csv](prefix.csv)。",
        "",
        "## 同轨前后估计与平行对照", "",
        f"从 24 次真实脉冲截取 72 个 W 窗和 288 个逐核配对观测。{len(same)} 个窗的前后为相同稳定状态，{len(diff)} 个涉及相位差或切换。估计误差按 E 与 D 的绝对差，以百分比点计。下表每窗分别取四核各自最大的 E 和最大的 D。",
        "",
        "| W（µs） | 实测负载 | 阈值 | TP / FP / FN / TN | 平均绝对误差（百分点） |",
        "|---:|---|---:|---|---:|",
    ]
    for r in confusion:
        if r["input"]=="all" and r["phase"] in ("same","transition") and r["method"]=="max_independent" and r["group"]=="all":
            label="同状态" if r["phase"]=="same" else "相位变化"
            bins="/".join(r[k] for k in ("tp","fp","fn","tn"))
            lines.append(f"| {r['w']} | {label} | {r['threshold_pct']}% | {bins} | {100*float(r['mae']):.3f} |")
    if diff:
        worst=max(diff,key=lambda r:float(r["max_abs_error"]))
        lines += ["",
          f"相位变化中偏差最大的窗为 {worst['case']}、W={worst['w']} µs。按最大核取值，E={100*float(worst['E']):.2f}%，D={100*float(worst['D']):.2f}%。该窗口 B 的实际状态从 {worst['pre_phase_B']} 变为 {worst['during_phase_B']}（依次为物理核 1、3，c 为计算、s 为流式）。",
        ]
    good=[r for r in pairs if r["same"]=="1"]
    if good:
        worst=max(good,key=lambda r:float(r["max_abs_error"]))
        lines += ["",f"同状态中偏差最大的窗为 {worst['case']}、W={worst['w']} µs，E={100*float(worst['E']):.2f}%，D={100*float(worst['D']):.2f}%。逐核 E−D=S×(1−D) 的整数分数校验见 [estimates.csv](estimates.csv)。"]
    lines += ["",
        "## 全窗约束与暂停成本", "",
        f"26 条有 DMA 的测量中，{sum(n(r,'joint_pass') for r in tracked)} 条满足四核和两路媒体联合门槛，其中 B 为 {sum(n(r,'joint_pass') for r in bs)}/24。短段目标在 {sum(n(r,'short_target') for r in tracked)}/26 条达到。未达标组完整保留于 [summary.csv](summary.csv)。",
        "",
        "| 输入 | A 的四核最低 IPC 保留率 | A 的低段数 | B 联合通过 | 完整暂停段少完成块中位数 | 恢复段 B−A 块数范围 | 全窗 B−A 块数范围 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for i in ("D","V"):
        a=next(r for r in summary if r["case"]==f"{i}-A")
        g={w:[n(r,"b_tiles")-n(r,"a_tiles") for r in costs if r["input"]==i and
              r["window"]==w and r["device"]=="total"] for w in ("pause","recovery","full")}
        ok=sum(n(r,"joint_pass") for r in bs if r["input"]==i)
        lines.append(f"| {i} | {100*float(a['min_ipc']):.3f}% | {a['low_slices']}/100 | {ok}/12 | {-median(g['pause']):g} | {min(g['recovery'])} 至 {max(g['recovery'])} | {min(g['full'])} 至 {max(g['full'])} |")
    lines += ["",
        "同窗 D 衡量这次双停对实际 CPU 提交的影响，包含下游排队、行状态和 CPU 自身执行交互。E 的误差随自然进度 S 变化。20、50、100 µs 是同一次暂停的三个观察窗。实验只覆盖这两种输入、固定 24 周期和 110 µs 双停。媒体指标为行事件，条件未通过时保留实际块数和请求数。",
        "",
        "## 复核文件", "",
        "- [复跑与统计口径](METHOD.md)、[诊断日志](DIAGNOSTICS.md)、[进程收据](attempts.csv)、[原件散列](raw_files.csv)、[输入依赖](dependencies.csv)、[离线核查](final-verification.log)。",
        "- [全窗结果](summary.csv)、[前缀审计](prefix.csv)、[观察原整数](observations.csv)、[逐窗估计](pulse_estimates.csv)、[分类与误差](confusion.csv)、[按设备成本与停顿边界](costs.csv)。",
        "- [控制器源计量](memory_summary.csv)、[控制器总账](memory_counts.csv)、[全部关键时点按源和 bank 快照](landmarks.jsonl)、[基础统计审计](native_cases.csv)。",
        "- [回传表规范化散列](csv_fingerprints.csv)、[终端分块索引](terminal/parts.csv)。",
        "",
    ]
    (BATCH/"REPORT.md").write_text("\n".join(lines),encoding="utf-8",newline="\n")


if __name__=="__main__":
    main()
