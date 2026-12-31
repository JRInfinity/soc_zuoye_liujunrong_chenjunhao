
"""Render Chinese conclusions from the audited matched population."""
from collections import Counter
from prepare import DIR, read_csv, write_csv

def main():
    rows=read_csv(DIR/"summary.csv")
    cases=[r for r in rows if r["mode"]!="cpu-only"]
    display_events=sum(int(r["display_loss"]) for r in cases)
    isp_events=sum(int(r["isp_loss"]) for r in cases)
    mode=read_csv(DIR/"policy_quality.csv")
    pairs=read_csv(DIR/"paired_quality.csv")
    clocks=read_csv(DIR/"condition_clocks.csv")
    receipt=read_csv(DIR/"startup_ledger.csv")
    dominant_conditions=read_csv(DIR/"condition_quality.csv")
    valid=[r for r in cases if r["quality_pass"]=="1"]
    goal=[r for r in valid if int(r["low_slices"])<=40]
    nmax=max(int(r["max_error_ps"]) for r in clocks)
    skew=max(int(r["max_residual_skew_ps"]) for r in clocks)
    clock_mix=sorted({(r["layout"],r["min_mixed_slices"],r["max_mixed_slices"]) for r in clocks})
    result=["# 4.2V 独立输入盲测","",
        f"80 条 40 ms 主测完成，含 8 条配对 CPU-only 与 72 条混跑。另有 2 条种子探针、2 条时钟探针、"
        f"2 条 10 ms 校准和 1 条 400 段原工况回归。{len(valid)} 条混跑联合达标，{len(goal)} 条同时达到低段不超过 10% 的研究目标。"
        f"全批发生 {isp_events} 次 ISP 溢出行事件和 {display_events} 次 Display 欠载行事件。"
        "短段目标单列，性能未通过的正常仿真进入全部统计。 [总表](summary.csv) · [启动账本](startup_ledger.csv)","",
        "## 输入独立性与时钟",
        "",
        "两个新指针种子各自形成完整单环。使用同一汇编、链接器选项和原 ELF 布局。整文件对比只允许位于 0x10130 "
        "的最后一条种子 ADDI 修改立即数字段。无插桩主测 ELF 保留。带导出分支的独立 RISC-V 探针确实遍历了 65,536 个节点，"
        "环闭合，按小端 u32 编码的逐节点序列与独立 Fisher–Yates 算法逐字节相同。"
        "链的索引和 ELF 虚拟布局不证明 DRAM 物理地址。核 0、2 是独立 gem5 SE Process，使用同种子。"
        "核 1、3 从同一 25 ms 绝对模拟起点开始计算，S 的首次流式同为 50 µs，A 的核 3 为 300 µs，此后每 500 µs 翻转。"
        "每核目标计算和流式各 20 ms，命令按标记计时的实际时长分别报告。"
        f"每个用例的每个动态核有 81 个区内标记。最大标记误差 {nmax/1000:g} ns，扣除 A 布局预设时间差后的最大核间误差 {skew/1000:g} ns。"
        "段内出现真实切换标记时将该段记为 mixed，核处于不同稳定状态时记为 staggered。"
        "区起初等待首次标记的时间单列。四个同种子同布局的 75/90 Hz CPU-only 对照在全部 400 段、16 项四核整数和标记上相同。"
        "两套视频对象留在配置中，CPU-only 四个 DMA 源均无活动。 [种子](seed_fingerprints.csv) · "
        "[时钟明细](case_clocks.csv) · [CPU-only 负对照](baseline_negative_control.csv) · [旧例](regression_audit.csv)","",
        "## 策略覆盖","",
        "| 策略 | 联合通过 / 8 | 低段目标 / 8 | 两项均达 / 8 | 最差全窗核 | 最大低段数 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for r in mode:
        result.append(f"| {r['mode']} | {r['joint']} | {r['low_goal']} | {r['both']} | {float(r['min_cpu_ratio']):.3%} | {r['max_low_slices']} |")
    result+=["","每个策略在相同的八个坐标上运行。策略表的联合门槛由四核全窗整数判定及两路视频零损失组成。"
              "逐段 IPC 也按混跑和同输入同采样 CPU-only 的每核整数交叉乘法判定。"
              "在线控制只使用本段 L1D 读缺失计数与等待累计值以及对应种子独立 10 ms 校准。"
              "C1/C2/C3 阈值、确认及错误截断沿用开发设置。75/90 Hz 间隔上限分别为 68/56。"
              "两路媒体的失约是行事件。全部逐段审计区分总发出机会、四源获准、总线接受、响应和 DRAM 实际突发。"
              "[逐条件核验](condition_quality.csv) · [逐组明细](case_quality.csv) · [守恒](conservation.csv) · [DRAM](dram_windows.csv)","",
              "## 在相同条件下比较",""]
    for r in pairs:
        if r["reference_mode"] not in ("c2","fixed32"):
            continue
        result.append(f"- {r['mode']} 与 {r['reference_mode']} 同条件的 8 对中，双方联合达标 {r['both_pass']} 对，"
                    f"只前者达标 {r['candidate_only']} 对，只后者达标 {r['reference_only']} 对，"
                    f"两者均未达标 {r['neither_pass']} 对，同机会 {r['same_slots']} 对。"+
                    (f"共同达标的同一批坐标上，前者减后者的合计 NPU 块差为 {int(r['paired_delta_blocks']):+,}，"
                     f"合计低段差为 {int(r['paired_delta_low_slices']):+,}。" if r["both_pass"]!="0" else ""))
    result+=["","[全部逐对比较](paired_policy.csv) 保存每个冻结固定间隔各自的配对结果和发出机会差。"
              "[配对汇总](paired_quality.csv) 按配对后的共同通过坐标计算块差，并列各坐标标识。"
              "没有使用各策略各自通过子集的均值来计算配对收益。不同机会或间隔轨迹的闭环结果依赖本轮同步或交错工作负载与共享控制器。"
              "应用范围限于本轮冻结输入矩阵及模型。",
              "","## 实际过程与复跑","",
              f"入选 {sum(int(r['accepted']) for r in receipt)} 条进程，保留 {sum(not int(r['accepted']) for r in receipt)} 条未入选尝试。"
              f"仿真实际最早开始 {min(r['started'] for r in receipt)}，最晚退出 {max(r['ended'] for r in receipt)}。"
              "所有原始 gem5 数据留在本批 runs 中。 [原件索引](raw_files.csv) · [校准整数](calibration.csv) · "
              "[低段掩码](low_masks.csv) · [反馈编码](feedback_tracks.csv) · [CSV 指纹](csv_fingerprints.csv) · [复跑方法](METHOD.md)"]
    (DIR/"REPORT.md").write_text("\n".join(result)+"\n")

if __name__=="__main__":
    main()
