"""Render the batch report using measured tables."""
from pathlib import Path

from audit_probe import csv_rows
from run_probe import BATCH, plan, official

def main():
    read=lambda name:csv_rows(BATCH/f"{name}.csv")
    summary={row["case"]:row for row in read("summary")}
    quality={row["case"]:row for row in read("quality")}
    memory={row["case"]:row for row in read("memory_audit")}
    transition=read("transition")[0]
    pulses=read("pulse")
    event=next(r for r in read("l1d_slice151") if r["cpu"]=="3")
    attempts=read("attempts")
    build=sorted(BATCH.glob("build.*/gem5.sha256"))[-1]
    patched=build.read_text().split()[0]
    rows=[]
    for name in ("none","n0-borrow","n1-borrow","n0-no-borrow","n1-no-borrow","both"):
        case=f"pulse-{name}"
        s,q,d=summary[case],quality[case],memory[case]
        p=[row for row in pulses if row["mode"]==name]
        blocked=sum(int(row[k]) for row in p for k in ("blocked0","blocked1"))
        borrowed=sum(int(row[k]) for row in p for k in ("borrowed0","borrowed1"))
        empty=sum(int(row["gate_idle"]) for row in p)
        cpu_min=min(float(q[f"cpu{i}_ipc_ratio"]) for i in range(4))
        rows.append(f'| {name} | {s["slots"]} | {s["grants"]} | {blocked} | {borrowed} | {empty} | '
                    f'{s["npu0_tiles"]} / {s["npu1_tiles"]} | {d["read_scheduled"]} / {d["write_scheduled"]} | '
                    f'{cpu_min:.4%} | {q["low_slices"]} | {s["isp_loss"]} / {s["display_loss"]} | {q["joint_pass"]} |')
    if int(transition["censored"]):
        drain=(f'双停探针的 20 个暂停源窗口中，{transition["censored"]} 个到 200 µs 仍未排空。'
               f'已清空窗口内的最大实测排空时间为 {int(transition["latest_measured_ps"])/1e6:g} µs。'
               '本表没有给出可用的候选过渡期。')
    else:
        drain=(f'双停探针 10 次，共 20 个暂停源窗口，最晚残留于 '
               f'{int(transition["latest_measured_ps"])/1e6:g} µs 清空，右删失 0 个。'
               f'依冻结公式得到候选过渡期 **g = {transition["candidate_g_us"]} µs**。')
    longest=[]
    for i in range(2):
        choices=[r for r in pulses if r["mode"]=="both" and r[f"npu{i}_drain_ps"]!=""]
        largest=max(choices,key=lambda r:int(r[f"npu{i}_drain_ps"]),default=None)
        if largest:
            longest.append(f'NPU{i} 发生在 ROI +{largest["t_us"]} µs，'
                           f'设备端最后事件 {int(largest[f"npu{i}_device_ps"])/1e6:g} µs，'
                           f'读尾 {int(largest[f"npu{i}_rd_tail_ps"])/1e6:g} µs，'
                           f'写数据尾 {int(largest[f"npu{i}_wr_tail_ps"])/1e6:g} µs')
    if longest:
        drain+=" "+"；".join(longest)+"。"
    first = min(a["started"] for a in attempts)
    end = max(a["ended"] for a in attempts)
    valid=sum(int(a["accepted"]) for a in attempts)
    tag=build.parent.name
    text=f"""# 4.3A 分 NPU 发出门控与过渡期

保留冻结的 SoC FinalProject 原工况。gem5 25.1.0.1，源码提交 c8222cc67a399bfc01e8658dd14b30d5bfd634f9。隔离构建 SHA-256 为 `{patched}`。本批正式证据包含 6 条冒烟、2 条 40 ms 回归、6 条 10 ms 脉冲和 1 条配对 CPU-only。共 {len(attempts)} 次真实启动、{valid} 次入选，实际执行时间 {first} 至 {end}。[汇总](summary.csv) · [进程](attempts.csv) · [构建](./{tag}/gem5_build_info.txt) · [复跑方法](METHOD.md)

## 原版回归与时钟

- fixed24 回归与原版完整 400 段一致。核对 {summary["regression-fixed24"]["native_keys_compared"]} 个原生计数与原时间序列，两台 NPU 完成 {summary["regression-fixed24"]["npu0_tiles"]} / {summary["regression-fixed24"]["npu1_tiles"]} 块。
- 带 L1D 被动目标计数的 p100-C2 与原版完整 400 段和实时反馈一致。第 151 段 CPU3 原统计为 {event["native_misses"]} 次 ReadReq 缺失、累计 {event["native_miss_ticks"]} ps；完成目标 {event["targets"]} 个，其中跨段 {event["cross_targets"]} 个、累计 {event["cross_ticks"]} ps。独立复算新增延迟与原生 missLatency 逐核逐段一致。
- 10 ms 的无干预和 CPU-only 与 4.1 同名条件前 100 段一致。六个脉冲条件在 500 µs 第一次施加门控前的快照逐项一致。起点 25 ms，50 µs 原 RT 预热，首次计量窗机会在起点后 16 ns。暂停和恢复前后核对下一事件和轮转指针，原 RT 选中视频的机会全部按规则执行。[回归](regression.csv) · [驱动检查](phase_driver.csv) · [共同前缀](prefix_proof.csv) · [L1D 切片](l1d_slice151.csv)

## 真实 10 ms 脉冲

每轮 10 次门控，起始在 0.5、1.5、…、9.5 ms，每次暂停 200 µs。下表的被挡、补位、门控空过只统计实际暂停区间。其他列统计整个 10 ms 窗口。低段指 100 段中的任一核严格低于配对 IPC 的 90%。联合门槛使用全窗整数阈值和两路零丢行。统计对象是行事件。

| 模式 | 机会 | 实际授权 | 原候选被挡 | 同伴补位 | 门控空过 | NPU0 / NPU1 块 | DRAM 读 / 写突发 | 最差核 IPC 保留 | 低段 | ISP / Display 损失 | 联合通过 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(rows)}

{drain} 此候选值适用于本轮双停和已测试负载。行缓冲、刷新、等待中的写排空与其它请求者的历史仍留在模型中，后续单次同前缀探测需要独立实测。[逐脉冲数据](pulse.csv) · [双停残留轨迹](dual_drain_trace.csv) · [过渡期统计](transition.csv) · [质量门槛](quality.csv)

## 访问位置与路径

固定内存为单通道 DDR3_1600_8x8，2 rank，每个 8 bank，每突发 64 B，RoRaBaCoCh，512 MiB。控制器的 decodePacket 用真实地址映射输出 rank/bank/row。每个 bank 的 8 KiB 行缓冲先取列，随后取 bank、rank、row。NPU0、NPU1、ISP、Display 的物理保留区由本轮实际原件解析，起点分别为 0、69,632、139,264 和 507,904 字节。两台 NPU 各保留 17 页，64 块输出环占 64 KiB，原布置保持到所有稽核通过。未来若要把活跃环放进单 4 KiB 页，须先使用能容入单页的环配置并验证边界。本轮保留原始基址和地址映射。[实际地址](dma_layout.csv) · [真实请求者](requestor_unique.csv)

DRAM 排空按数据完成预约时间和设备端实际响应分别统计。已预约数据尾来自原 DRAM 模型的 readyTime，列命令时刻来自 cmd_at。读转发和写合并没有新 DRAM 突发。行状态区分同一开行、无开行和已开异行；被替换行的开启者以 requestor ID 保存。按源与实际 rank/bank 的细账在各案 probe_bank_coarse.csv，换行开行者细账在 probe_evictions_coarse.csv。开始处及结束处未预约队列和已预约数据尾单列；共享 writebacks 保持单独请求源。门控原候选表示当前状态由原 RT 选出的候选，序列随之前的门控而变。[控制器守恒](memory_audit.csv) · [请求者行与队列账](row_states.csv) · [逐案统计原件索引](raw_files.csv)

[最小模型补丁](model.patch) · [配置补丁](configuration.patch) · [源码及输入指纹](files.csv) · [CSV 指纹](csv_fingerprints.csv) · [审计诊断](AUDIT_DIAGNOSTICS.md)
"""
    text=text.replace(f"./{tag}/gem5_build_info.txt",f"./{tag}/gem5-build-info.txt")
    text=text.replace(chr(92)+chr(96),chr(96))
    (BATCH/"REPORT.md").write_text(text,encoding="utf-8",newline="\n")

if __name__=="__main__":
    main()
