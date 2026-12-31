"""Render the Chinese experiment receipt using the audited output."""
import csv
from pathlib import Path

ROOT=Path(__file__).resolve().parent

def rows(name):
    with (ROOT/name).open(encoding="utf-8",newline="") as stream:
        return list(csv.DictReader(stream))

def percent(value):
    return f"{100*float(value):.3f}%"

def main():
    data=rows("summary.csv")
    mixed=[r for r in data if r["mode"]!="cpu-only"]
    live=[r for r in mixed if r["mode"] in ("c1","c2")]
    accepted=rows("run_receipts.csv")
    failed=rows("failed_receipts.csv")
    assert (len(data),len(mixed),len(live))==(24,21,6)
    passed=sum(r["quality_pass"]=="1" for r in mixed)
    worst=lambda r:min(float(r[f"cpu{i}_ratio"]) for i in range(4))
    comparisons=[]
    for phase in ("5000","500","100"):
        c1,c2=(next(r for r in live if r["mode"]==m and r["phase_us"]==phase) for m in ("c1","c2"))
        total=lambda r:int(r["npu0_tiles"])+int(r["npu1_tiles"])
        comparisons.append(f"- {phase} µs 的 C1 / C2 合计 {total(c1):,} / {total(c2):,} 块，"
                           f"最差核全窗 {percent(worst(c1))} / {percent(worst(c2))}，"
                           f"发出机会 {int(c1['slots']):,} / {int(c2['slots']):,}。")
    table="\n".join(
        f"| {r['phase_us']} | {r['mode']} | {percent(worst(r))} | {percent(r['worst_short'])} | "
        f"{r['low_slices']} | {r['npu0_tiles']} / {r['npu1_tiles']} | {r['max_gap0_us']} / {r['max_gap1_us']} | "
        f"{r['isp_loss']} / {r['display_loss']} | {r['slots']} / {r['grants']} | "
        f"{'通过' if r['quality_pass']=='1' else '未通过'} |" for r in mixed)
    feedback="\n".join(
        f"| {r['phase_us']} | {r['mode']} | {r['first_effective_us'] or '无'} | {r['up']} / {r['down']} | "
        f"{r['flips']} | {r['no_desired_phases']} | {r['longest_low_slices']} |" for r in live)
    calibration="\n".join(f"| {r['cpu']} | {r['misses']} | {r['wait_ticks']} | {r['mean_wait_ps']} |"
                          for r in rows("calibration.csv"))
    max_error=max(int(r["max_switch_error_ps"]) for r in data)/1000
    max_skew=max(int(r["max_switch_skew_ps"]) for r in data)/1000
    base_skew=max(int(r["max_switch_delta_vs_baseline_ps"]) for r in data)/1000
    out=f"""# 4.1 动态 CPU 负载实测

24 条主测全部完成，包含 3 条同程序同窗 CPU-only、15 条固定周期混跑和 6 条实际闭环混跑。21 条混跑中 **{passed} 条**联合通过。旧流式负载回归的 340 段反馈、207 项选定统计及设备端点均与封存结果一致，NPU0/1 完成 4,914 / 4,824 块，两路零损失。另有两条短探针及一条 10 ms 校准。凭据保存了 {len(accepted)} 次成功和 {len(failed)} 次失败尝试。[实测总表](summary.csv) · [回归](regression_audit.csv) · [进程凭据](run_receipts.csv) · [失败记录](failed_receipts.csv)

## 动态负载与观察点

4 个 1 GHz RISC-V O3 核、2 个 256 周期整块 NPU、75 Hz 原相位 ISP 和 Display、每路 3 行，使用 RT 优先级和旧内存控制器。核 0/2 运行旧追逐 ELF。核 1/3 完成初始化后，通过 m5_rpns 在同一模拟绝对 25 ms 起点开始计算，之后按 5,000、500 或 100 µs 的目标边界交替。gem5 pseudo_inst.cc 由 curTick 除以纳秒刻度返回时间。DMA 在起点前 50 µs 启动。CPU-only 保留相同的硬件对象和软件，四路 DMA 保持静止。

约 48 条寄存器运算或一条 64 B 流式循环之间检查一次时钟。切换事件含实际核号和相位序号，其间的伪指令与控制流都计入工作负载成本。标记后还有常数更新和分支。主测最大标记误差 {max_error:.3f} ns，两核最大标记间差 {max_skew:.3f} ns，同模式 CPU-only 对应边界的最大差 {base_skew:.3f} ns。两条 800 µs 探针证明真实切换及鲜明的读缺失差异。虚拟地址与三块各 2 MiB 流式缓冲见 ELF 检查。控制器 requester 统计用于归类流量，CPU 的逐指令物理地址未跟踪。[探针](probe_summary.csv) · [切换核验](switch_groups.csv) · [ELF、汇编和链接](build_workload.log)

## 反馈和验收

在线反馈每 100 µs 根据各核本段 L1D 读缺失等待均值除以独立校准，取有样本核的最大值。全空保持且清零连续计数。C1 一次、C2 连续两次超过 1.12 可加 4 周期，上限 68。低于 1.05 立即减 4 周期，下限 8。两种闭环从 24 开始，下段生效，已排定的下一机会延续。完整 400 段包含最后一次观察和建议。离线全窗逐核用同程同窗 CPU-only 及整数乘法验收 90%，并要求 ISP 溢出和 Display 欠载均为零。原始短段精确掩码另存。[闭环序列](governor_tracks.csv) · [短段掩码](low_masks.csv) · [按状态等待统计](phase_stats.csv)

| 核 | 校准读缺失次数 | 累计等待 ps | 平均等待 ps |
| --- | ---: | ---: | ---: |
{calibration}

## 40 ms 混跑

| 状态 µs | 模式 | 最差核全窗 | 最差单段 | 低段 | NPU0/1 块 | 最长停顿 µs | ISP/Display 丢行 | 机会/授予 | 联合门槛 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
{table}

{chr(10).join(comparisons)}

| 状态 µs | 模式 | 首次调整生效 µs | 加/减动作 | 方向翻转 | 无目标方向动作的状态数 | 最长连续低段 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
{feedback}

翻转按连续两次非零调整的方向计算。按相位看计算段的减周期和流式段的加周期，使用控制器作决策的采样段归属记录。首次生效时刻指周期应用边界。100 µs 状态的控制决定可能在下一状态才生效。[逐相位响应](phase_response.csv)

100 µs 的 C2 单例在 351/400 段采用 20 周期。其 148 个超上限采样中有 142 个落在计算状态，流式状态有 190/200 段保持信号；仅有 9 次实际增加周期。测量中核 0 和核 2 的全窗 IPC 分别为对应基线的 89.424% 和 89.459%，有 304 个低段；两路视频均交付 3,240 行且零失约。这个条件保留为未通过反例。三个固定 32 周期点的所有 100 µs 窗口都达到 90%，各完成 33,345 块。闭环在另外两种状态长度的对应结果见上表。
## 复核与复跑

每个 attempt 目录保存真实命令、stats.txt、simulation.log、config.ini、run.json、起止与退出。逐段表核对四核 CPU 整数、发出机会、四源授予、在途、重试、20 笔/块及两路视频到期与交付。MemCtrl 的入口和 DRAM 突发服务分别取数，按 requester 的计数与按入队队列抽样可查各 run 的 requestors_100us.csv 和 segments_100us.csv。[四源守恒](conservation.csv) · [DRAM 分状态汇总](dram_windows.csv) · [DMA 区间](dma_layout.csv) · [质量审计](quality_audit.csv) · [CSV 指纹](csv_fingerprints.csv)

首次预检漏复制 gem5 configs/common，4 次在载入配置时退出 1。补齐后 4 条全部退出 0；真实短测发现缺失为零的统计项可被 gem5 省略，动态反馈按零样本处理。原参数分支通过旧例回归。复跑与环境见 [实验记录](METHOD.md)。
"""
    (ROOT/"REPORT.md").write_text(out,encoding="utf-8")

if __name__=="__main__":
    main()
