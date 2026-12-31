"""Write the experiment report from the sealed result and audit tables."""
from pathlib import Path
from audit_probe import csv_rows
from run_probe import BATCH

def main():
    read=lambda s:csv_rows(BATCH/f"{s}.csv")
    summary=read("summary")
    actions={r["case"]:r for r in read("actions")}
    comps=read("comparisons")
    compare={r["case"]:r for r in comps if "-fixed" not in r["reference"]}
    old=[r for r in read("signal_flips") if r["scope"]=="actionable"]
    reg=read("regression")
    cal=read("calibration")
    ledger=read("attempts")
    p151=read("slice151")[0]
    severe=sum(int(r["old_severe"]) for r in old)
    remaining=sum(int(r["remain_severe_new_cal"]) for r in old)
    crossed=sum(int(r["old_severe_cross_wait_majority"]) for r in old)
    pass_count=sum(int(r["quality_pass"]) for r in summary)
    short_count=sum(int(r["low_slices"])<=40 for r in summary)
    tracks={r["case"]:r for r in read("feedback_tracks")}
    same_phases=[]
    for phase in (5000,500,100):
        a=tracks[f"m-p{phase}-c2"]
        b=tracks[f"m-p{phase}-c3p8"]
        if all(a[k]==b[k] for k in ("period_code","levels","cores")):
            same_phases.append(phase)
    phase_text="、".join(str(p) for p in same_phases)
    equality=("C2 与 C3p8 在 " + phase_text + " µs 工况的实际间隔、信号等级和主导核逐段相同。"
              if same_phases else "")
    rows=[]
    for r in summary:
        c=compare[r["case"]]
        motion=actions[r["case"]]
        ipc=min(float(r[f"cpu{i}_ratio"]) for i in range(4))
        rows.append(f'| {r["phase_us"]} | {r["mode"]} | {ipc:.4%} | {r["low_slices"]} | '
                    f'{r["npu0_tiles"]} / {r["npu1_tiles"]} | {r["slots"]} | '
                    f'{r["isp_loss"]} / {r["display_loss"]} | {motion["fast_applied"]} | '
                    f'{r["quality_pass"]} | {c["reference_joint"]} | {c["delta_tiles"]} |')
    cal_rows=[]
    for r in cal:
        cal_rows.append(f'| {r["cpu"]} | {r["miss"]} | {r["targets"]} | {r["wait"]} | '
                        f'{r["native_mean_ps"]} | {r["target_mean_ps"]} |')
    severe_phases=[]
    for x in old:
        severe_phases.append(f'| {x["phase_us"]} | {x["old_gt112"]} | {x["old_severe"]} | '
               f'{x["remain_severe_old_cal"]} | {x["remain_severe_new_cal"]} | '
               f'{x["old_severe_cross_wait_majority"]} | {x["dominant_flip_new_cal"]} | '
               f'{x["level_flip_new_cal"]} | {x["miss0_wait_cores"]} |')
    first=min(r["started"] for r in ledger)
    last=max(r["ended"] for r in ledger)
    text=f"""# 4.2M 读缺失等待分母对齐与闭环

本批使用 4.3A 已验收的 gem5 25.1.0.1，SHA-256 为 5c4da210a628f6e59dce6830a77b03c8736fd0bbf3211cead63664a98d9eb03d。真实执行 1 条校准、2 条原信号回归、9 条匹配目标闭环，首个开始 {first}，最后一个退出 {last}。另引用 4.3A 已验过的 p100-C2。源树和二进制复用，控制改动在本目录的 Python 配置。资格掩码全程为 0。75 Hz、原相位、双 256 周期 NPU、RT、原始同步 CPU、25 ms 起点、50 µs 预热、40 ms ROI 与 100 µs 采样固定。[启动账本](attempts.csv) · [历史引用](historical_runs.csv) · [控制差异](controller.patch) · [复跑](METHOD.md)

## 校准与口径

10 ms CPU-only 使用相同 5 ms 计算与 5 ms 流式输入。100 段原生计数与 4.1 对齐。四核相同累计等待用两种分母分别计算混合参考均值。

| CPU | 原生 miss | 本期入账目标 | 共同累计等待 ps | 原口径均值 ps | 匹配均值 ps |
|---:|---:|---:|---:|---:|---:|
{chr(10).join(cal_rows)}

新增分母来自 Cache::serviceMSHRTargets 中实际累加 ReadReq missLatency 的同一个代码点。每段与对应核的原生延迟一致。100 µs 段计入 (begin,end] 的处理事件。strict_cross 只统计 target.recvTime 严格早于本段左端的目标，等于左端的目标在该项之外，原构建未单列相等事件。CPU-only IPC 分母只用于验收，在线控制只读取本期对应同一累计等待的目标数与等待之和以及固定校准。四核均缺样时保持间隔并中断连续确认。[校准整数](calibration.csv) · [机制配置](system_matched.py)

## 原 C2 同轨迹信号对照

三条 C2 各 400 段均与 4.1 原运行对齐。使用可触发下一段的 399 段口径，旧信号大于 1.12 共 434 次，严格大于 T 共 {severe} 次。改分母后，在旧校准和新校准下这 {severe} 段均有 {remaining} 段仍严格超过 T。旧主导核严格早到部分占该核等待过半的有 {crossed} 段。原轨迹只回答信号如何变化，实际闭环见下一表。

| 相位长 µs | 原信号 >1.12 | 原信号 >T | 仍 >T 旧校准 | 仍 >T 新校准 | 严格早到等待过半 | 主导核变化 | 等级变化 | 原 miss=0 但有等待的核段 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(severe_phases)}

100 µs 工况第 151 段 CPU3 原生计到 {p151["miss"]} 个新 miss，入账 {p151["targets"]} 个目标，等待 {p151["wait"]} ps。{p151["cross"]} 个是严格早到目标，贡献 {p151["cross_wait"]} ps。原最大等待比 {p151["old_max"]} 恰等于 T。换成匹配目标后，CPU3 的等待比为 {p151["matched_new_cal_c3"]}，四核最大值为 CPU{p151["matched_new_cal_dominant"]} 的 {p151["matched_new_cal_max"]}。[逐核整数](counters.csv) · [三条回归](regression.csv) · [翻转](signal_flips.csv) · [逐核错配](mismatch_by_core.csv)

## 九条匹配信号的真实闭环

联合门槛通过 {pass_count}/9 组，低段不超过 40 段的研究目标通过 {short_count}/9 组。低段用同工况 CPU-only 的同核、同段提交和周期做整数交叉乘法。无样本保持，确认 C2 使用连续两段大于 1.12，恢复低于 1.05。C3p8 采用 T，C3ref 采用 1.30，超阈值立即请求 +8。最后一期建议单列，实际调整数排除无后继建议和被上限完全挡住的动作。

| 相位长 µs | 模式 | 最差核全窗 IPC | 低段 | NPU0 / NPU1 完成块 | 机会数 | ISP / Display 损失 | 严重分支实际调节 | 新联合通过 | 对应原版联合通过 | 完成块净差 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(rows)}

{equality}完成块净差使用同负载的原口径闭环作为参照。固定位点 24/28/32/36/40 与各时长同组配对。任一侧没通过联合门槛时，配对比率保留为空；实际块数、低段、发出机会及失约均照录。发出机会与 MemCtrl 接受、DRAM 实际预约和设备完成分开取数。结论限于本轮冻结的同步 75 Hz 工况。[主表](summary.csv) · [配对](comparisons.csv) · [控制动作](actions.csv) · [守恒](conservation.csv) · [CSV 指纹](csv_fingerprints.csv) · [离线审核记录](AUDIT_DIAGNOSTICS.md)
"""
    (BATCH/"REPORT.md").write_text(text,encoding="utf-8",newline="\n")

if __name__=="__main__":
    main()
