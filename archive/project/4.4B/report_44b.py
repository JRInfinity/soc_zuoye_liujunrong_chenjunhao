"""Render the Chinese report using saved, independently measured contrasts."""
from collections import Counter,defaultdict

from native_support import csv_rows,table
from runner_support import BATCH, ROOT, digest
from schedule import LAYOUTS, T

def read(n):
    return csv_rows(BATCH/(n+".csv"))

def select(rows,**kwargs):
    return [r for r in rows if all(r[k]==v for k,v in kwargs.items())]

def add(rows,k):
    return sum(int(r[k]) for r in rows)

def cpu_row(bank,l):
    r=select(bank,layout=l,src="c0")
    return len(r),add(r,"total"),add(r,"conflict")

def f(v):
    return f"{100*float(v):+.3f}"

def summarize():
    results,attempts,swaps=(read(s) for s in ("summary","attempts","swaps"))
    effects,service,banks,prefix=(read(s) for s in ("effects","service","bank_map","prefix"))
    passed=[r for r in results if r["kind"]!="U" and r["joint_pass"]=="1"]
    mixes=[r for r in results if r["kind"]!="U"]
    low=[r for r in mixes if r["short_target"]=="1"]
    worst=min(mixes,key=lambda r:float(r["min_ipc"]))
    worst_slice=min(mixes,key=lambda r:float(r["worst_100us"]))
    retained=[r for r in read("prefix_detail") if r["residual"]=="1"]
    cpu0=select(swaps,cpu="0")
    hd=select(cpu0,pair="HD")
    h=digest(ROOT/"gem5/build/RISCV/gem5.opt")[1]
    receipts=select(attempts,accepted="1",kind="main")+select(attempts,accepted="1",kind="baseline")
    controlled=[r for r in attempts if r["accepted"]=="1" and r["kind"] not in ("main","baseline")]
    service_groups=defaultdict(list)
    for r in service:
        service_groups[r["input"],r["t"],r["arm"],r["src"],r["rw"]].append(r)
    matrix=[]
    for (l,t,a,src,rw),rows in service_groups.items():
        d={k:add(rows,k) for k in ("total","hit","closed","conflict","wait_select_ps","wait_cmd_ps")}
        assert d["total"]==d["hit"]+d["closed"]+d["conflict"]
        matrix.append(dict(layout=l,t=t,arm=a,src=src,rw=rw,**d,
            conflict_per_1000=1000*d["conflict"]/d["total"],
            select_ns_per_burst=d["wait_select_ps"]/(1000*d["total"]),
            column_ns_per_burst=d["wait_cmd_ps"]/(1000*d["total"])))
    table(BATCH/"service_rates.csv",matrix)
    lines=[
        "# 4.4B NPU 页交换、可控 bank 分布与干扰方向","",
        f"完成 {len(receipts)} 条主测，包含 12 条 CPU-only。主测时段为 "
        f"{min(r['started'] for r in receipts)} 至 {max(r['ended'] for r in receipts)}。"
        f"启动账本共 {len(attempts)} 个 gem5 进程，其中 {len(controlled)} 个选为回归及功能证据。"
        f"{len(attempts)-len(receipts)-len(controlled)} 个尝试未入正式样本，原因与原件保留。","",
        f"{len(passed)}/{len(mixes)} 条混跑达到四核全窗各 ≥90% 且两路零丢行，{len(low)} 条达到短段研究目标。"
        f"最差全窗 {100*float(worst['min_ipc']):.3f}%（{worst['case']}），"
        f"最差 100 µs {100*float(worst_slice['worst_100us']):.3f}%（{worst_slice['case']}）。"
        f"ISP / Display 丢行合计 {add(mixes,'isp_loss')} / {add(mixes,'display_loss')}。"
        f"单停和双停共 {len(prefix)} 条与同布局 A 的干预前缀完全对应，过渡后仍见暂停源残留 {len(retained)} 条。","",
        "## 先验证干预地址真的进入了控制器","",
        "新二进制关闭映射和连续 17 页映射两组 10 ms 回归均与 4.3B 原件逐段一致。"
        "12 个布局均检查了两台各 64 个槽的实际输出字节及各 17 页的真实 DRAM 调度。"
        "S/H 的 65,536 个实际链节点顺序与独立 Fisher–Yates 重算完全一致。"
        "同 S 或 H 下，六份 CPU-only 的 100 段整数逐核一致。"
        "[回归](regression.csv) · [功能](functional.csv) · [负对照](negative.csv)","",
        "| 布局 | CPU0 数据读覆盖的 bank 数 | 安排突发 | 异行冲突/安排突发 | CPU0 全窗 IPC 保留 | NPU0 / NPU1 完成 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for l in LAYOUTS:
        n,total,conf=cpu_row(banks,l)
        a,=select(results,layout=l,arm="a")
        lines.append(f"| {l} | {n} | {total} | {conf}/{total} | {100*float(a['cpu0_ratio']):.3f}% | {a['npu0_tiles']} / {a['npu1_tiles']} |")
    if retained:
        e=next((r for r in retained if r["case"]=="SRn-b01-t1500"),retained[0])
        lines.extend(["",f"{e['case']} 的 g 后快照，NPU0/1 的待安排写突发为 "
            f"{e['g_npu0_wr_pending']} / {e['g_npu1_wr_pending']}，设备在途为 "
            f"{e['g_npu0_inflight']} / {e['g_npu1_inflight']}。"
            "有效期的因果差值保留这些尚未完成的历史请求。排空的预约数据尾保留为上界，"
            "队列最后一次非空采样和最后可能安排时刻另列。[残留和排空](prefix_detail.csv)"])
    lines.extend(["","两台 NPU 的主测正常轨迹各自只在登记的 rank/bank 服务。"
       "S/H 的 CPU0 使用相同虚拟页、同一物理 rank 和行号与页内偏移，按试验定义换 bank。"
       "R 的两个设备在同一逻辑页的位置同行，实际活动页随着分块进度变化。"
       "[页表](npu_pages.csv) · [CPU 页](cpu_pages.csv) · [正常 bank 图](bank_map.csv)","",
       "## 交换后 CPU 最受哪一台影响","",
        "X 为同窗 b0 与 b1 的提交指令差除以本布局的 CPU-only 指令，正值偏向暂停 NPU0。表中单位为百分点。"
       "布局 H、D 时热 bank 与 P 重合，n/s 分别让 NPU0/NPU1 使用 P。","",
       "| 布局对 | 起点 µs | CPU0 X(n) | CPU0 X(s) | 符号翻转 | 两向均超过 1 个百分点 |",
       "|---|---:|---:|---:|---:|---:|",
    ])
    for r in cpu0:
        lines.append(f"| {r['pair']} | {r['t']} | {f(r['x_n'])} | {f(r['x_s'])} | "
                     f"{r['sign_flip']} | {r['flip_gt_one_pp']} |")
    lines.extend(["",f"HD 上 CPU0 在 {add(hd,'sign_flip')}/2 个时点符号翻转，"
        f"{add(hd,'flip_gt_one_pp')}/2 个双向幅度都超过 1 个百分点。"
        f"全部布局和四核共有 {add(swaps,'sign_flip')}/{len(swaps)} 个符号翻转观测，"
        f"其中 {add(swaps,'flip_gt_one_pp')} 个双向幅度都超过 1 个百分点。"
        "符号、幅度与每核结果逐项保存，0 和反例原样保留。[原始指令](paired.csv) · [交换](swaps.csv) · [交互](effects.csv)","",
        "| 主布局组 | CPU0 有效窗 | G0 <0 | G1 <0 | 双停交互绝对值 >1 个百分点 | 背景 A 实际相位 |",
        "|---|---:|---:|---:|---:|---|"])
    for relation in ("SR","SC","SD","HR","HC","HD"):
        group=[r for r in effects if r["cpu"]=="0" and r["layout"].startswith(relation)]
        phase=Counter(r["phase_a"] for r in group)
        lines.append(f"| {relation} | {len(group)} | {sum(int(r['g0_num'])<0 for r in group)} | "
            f"{sum(int(r['g1_num'])<0 for r in group)} | "
            f"{sum(100*abs(int(r['interaction_num']))>int(r['denominator']) for r in group)} | "
            f"{', '.join(f'{k} × {v}' for k,v in sorted(phase.items()))} |")
    lines.extend(["",
        "HD 的 CPU0 在两种方向均保留实际服务和干预量，便于检查额外读突发与冲突率变化。","",
        "| 布局 | 起点 µs | 条件 | CPU0 读突发 | CPU0 异行冲突/千笔 | 入队到选择 ns/笔 | NPU 新授权 |",
        "|---|---:|---|---:|---:|---:|---:|"])
    doses=read("dose")
    for l in ("HDn","HDs"):
        for t in ("1500","6500"):
            for arm in ("a","b0","b1","b01"):
                m,=select(matrix,layout=l,t=t,arm=arm,src="c0",rw="R")
                d,=select(doses,input=l,t=t,arm=arm)
                lines.append(f"| {l} | {t} | {arm} | {m['total']} | {m['conflict_per_1000']:.2f} | "
                             f"{m['select_ns_per_burst']:.2f} | {int(d['n0'])+int(d['n1'])} |")
    lines.extend(["",
        "冲突率的分母为实际安排到 DDR 的同源同方向突发。暂停也改变总量、方向和队列，"
        "单个冲突数无法归因全部 CPU IPC 变化。这里的因果对照针对一次真实门控脉冲，并且同时保留实际空槽与排空。"
        "三个布局因素、时点和每核观察由同一套冻结程序产生，结果范围限于本模型与所测条件。"
        "[剂量](dose.csv) · [逐源服务](service.csv) · [逐 bank](service_banks.csv) · [开行替换](service_evictions.csv) · [恢复和在途](costs.csv)","",
        "## 复跑和验证","",
        f"独立二进制 SHA-256 为 {h}。编译命令、源文件、失败尝试与 4.3B 冻结引用均保留。"
        "目录内 bash rerun.sh 12 续跑并验证回归和主测，bash finish.sh 重算，python3 -B verify_44b.py 只读核验。"
        "主测及功能进程都在实际 gem5 时间推进，原始日志与统计可解压对 SHA。","",
        "[方法](METHOD.md) · [诊断](REPORT_NOTES.md) · [主结果](summary.csv) · [守恒](conservation.csv) · "
        "[进程](attempts.csv) · [原件](raw_files.csv) · [依赖](dependencies.csv) · [CSV 指纹](fingerprints.csv) · [验收](quality.csv)",
    ])
    (BATCH/"REPORT.md").write_text("\n".join(lines)+"\n",encoding="utf-8")

if __name__=="__main__":
    summarize()
