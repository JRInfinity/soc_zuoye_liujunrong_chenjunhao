"""Generate the headline and Chinese report from exact saved counts."""
from collections import Counter
from fractions import Fraction
from statistics import median
from native_support import csv_rows, table
from runner_support import BATCH

def rows(name):
    return csv_rows(BATCH/(name+".csv"))

def select(rows_, **keys):
    return [r for r in rows_ if all(r[k]==v for k,v in keys.items())]

def nums(rs,k):
    return [int(r[k]) for r in rs]

def metric(rs,k):
    return sum(nums(rs,k))

def build_report():
    summary,attempts,prefix,dose,contrast=(rows(n) for n in ("summary","attempts","prefix","dose","contrasts"))
    new=select(summary,origin="new")
    mixed=[r for r in summary if r["kind"]!="U"]
    timing,sub,memory,costs,bank=(rows(n) for n in ("prediction_summary","substitution","service","costs","bank_map"))
    service_totals=[]
    for key in dict.fromkeys((r["input"],r["arm"],r["src"],r["rw"]) for r in memory):
        base=dict(zip(("input","arm","src","rw"),key,strict=True))
        group=select(memory,**base)
        sums={k:metric(group,k) for k in ("total","hit","closed","conflict","wait_select_ps","wait_cmd_ps")}
        service_totals.append(dict(**base,**sums,conflict_per_1000=1000*sums["conflict"]/sums["total"],
            select_ns_per_burst=sums["wait_select_ps"]/(1000*sums["total"]),
            cmd_ns_per_burst=sums["wait_cmd_ps"]/(1000*sums["total"])))
    table(BATCH/"service_totals.csv",service_totals)
    headline=[]
    for i in ("D","V"):
        for arm in ("a","b0","b1","r0","r1","b01"):
            d=select(dose,input=i,arm=arm)
            s=select(summary,input=i,arm=arm)
            assert len(d)==12
            headline.append(dict(input=i,arm=arm,dose_windows=len(d),runs=len(s),
                joint_pass=metric(s,"joint_pass"),short_target=metric(s,"short_target"),
                **{k:metric(d,k) for k in ("slots","video","n0","n1","blocked","replaced","forced_idle","residual","tiles0","tiles1")},
                max_gap0_ps=max(nums(s,"npu0_max_gap_ps")),max_gap1_ps=max(nums(s,"npu1_max_gap_ps"))))
    table(BATCH/"headline.csv",headline)
    effects=[]
    for i in ("D","V"):
        for policy in ("no_borrow","borrow"):
            for w in ("20","50","100"):
                for cpu in ("all","0","1","2","3"):
                    c=select(contrast,input=i,policy=policy,w=w)
                    if cpu!="all":
                        c=select(c,cpu=cpu)
                    assert len(c)==(48 if cpu=="all" else 12)
                    d=Counter(r["direction"] for r in c)
                    iv=[Fraction(int(r["interaction_num"]),int(r["denominator"])) for r in c if r["denominator"]!="0"]
                    x=[Fraction(int(r["x_num"]),int(r["denominator"])) for r in c if r["denominator"]!="0"]
                    effects.append(dict(input=i,policy=policy,w=w,cpu=cpu,observations=len(c),
                       pref0=d["0"],ambiguous=d["ambiguous"],pref1=d["1"],unavailable=d["na"],same_state=metric(c,"same_state"),
                       neg_g0=sum(float(r["g0"])<0 for r in c if r["g0"]!=""),
                       neg_g1=sum(float(r["g1"])<0 for r in c if r["g1"]!=""),
                       median_x_pp=100*float(median(x)),min_x_pp=100*float(min(x)),max_x_pp=100*float(max(x)),
                       median_interaction_pp=100*float(median(iv)),min_interaction_pp=100*float(min(iv)),
                       max_interaction_pp=100*float(max(iv)),interaction_gt_1pp=sum(abs(v)>Fraction(1,100) for v in iv)))
    table(BATCH/"direction_summary.csv",effects)
    totals=[]
    for i in ("D","V"):
        for arm in ("b0","b1","r0","r1","b01"):
            for scope in ("pause","recovery","full"):
                sample=select(costs,input=i,arm=arm,window=scope,device="total")
                assert len(sample)==12
                r=dict(input=i,arm=arm,scope=scope,windows=len(sample))
                for field in ("tiles","req","retry","rd_scheduled","wr_scheduled","isp_loss","display_loss","isp_delivered","display_delivered"):
                    delta=[int(x["b_"+field])-int(x["a_"+field]) for x in sample]
                    r.update({field+"_delta_sum":sum(delta),field+"_delta_min":min(delta),field+"_delta_max":max(delta)})
                totals.append(r)
    table(BATCH/"cost_summary.csv",totals)
    accepted=select(attempts,accepted="1")
    stats=select(rows("raw_files"),raw_file="stats.txt")
    clocks=rows("clock_audit")
    assert len(clocks)==len(summary)
    same_dose=sum(r["total_npu_borrow"]==r["total_npu_a"] for r in sub)
    delta=nums(sub,"borrow_minus_no_borrow")
    count_exact=sum(r["borrow_minus_no_borrow"]==r["replaced"] for r in sub)
    lines=[
        "# 4.4A 单台暂停、同伴替代和设备间非线性","",
        f"真实执行 {len(attempts)} 个新 gem5 进程，选用 {len(accepted)} 条单停轨迹。"
        f"实际启动和收尾时间为 {min(r['started'] for r in accepted)} 至 {max(r['ended'] for r in accepted)}。"
        "直接引用 4.3B 的两条 CPU-only、两条正常轨迹和 24 条双停。","",
        f"{metric(new,'joint_pass')}/{len(new)} 条新轨迹同时满足四核全窗 IPC 各保留至少 90% 和视频零丢行。"
        f"{metric(new,'short_target')}/{len(new)} 的低于 90% 短段占比至多 10%。"
        f"全部 122 条有 DMA 的角色中 {metric(mixed,'joint_pass')}/122 联合通过，"
        f"ISP 与 Display 分别累计 {metric(mixed,'isp_loss')} 和 {metric(mixed,'display_loss')} 行损失。","",
        f"所有单停均与正常轨迹和对应双停的暂停前缀精确一致，覆盖 {metric(prefix,'prefix_shots'):,} 个事件前快照，"
        f"其中 {metric(prefix,'prefix_hard'):,} 个含完整 bank 观测。"
        f"过渡 g=10 µs 后仍见暂停源残留的单停有 {metric(prefix,'residual')} 条。"
        f"原统计 {metric(stats,'raw_bytes'):,} B 无损保存为 {metric(stats,'archive_bytes'):,} B。"
        f"同刻事件前后观测计数最多相差 {max(nums(clocks,'post_minus_pre_max'))} 次门控，全部按真实 next_slot 核对。","",
        "## 同伴替代与服务剂量","",
        f"48 个相同输入、起点和暂停对象的配对中，允许补位后同伴实际授权在 {sum(x>0 for x in delta)} 对增加。"
        f"跨运行增量中位数 {median(delta):g} 笔，范围 {min(delta)} 至 {max(delta)} 笔，"
        f"其中 {count_exact} 对与该轨迹内部的补位次数相等。补位次数按干预后当时可见的合格及轮转状态记录。"
        f"允许补位时有 {same_dose}/48 对保持与正常 A 相同的 NPU 总授权。"
        "两条运行后续的资格、队列和仲裁状态可以分叉，因此跨运行差值另存。[同伴授权](substitution.csv)","",
        "D 在 500 µs 时点的 100 µs 有效窗，下面按实际授权和已完成块数列出。 [全部有效窗](dose.csv)","",
        "| 条件 | NPU0 授权 | NPU1 授权 | 补位 | 因屏蔽空槽 | NPU0 完成 | NPU1 完成 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    lines.extend(f"| {r['arm']} | {r['n0']} | {r['n1']} | {r['replaced']} | {r['forced_idle']} | {r['tiles0']} | {r['tiles1']} |"
                 for r in select(dose,input="D",t="500"))
    example_cpu,=select(rows("paired"),input="D",t="500",w="100",cpu="0")
    am,rm0,rm1=(select(memory,input="D",t="500",arm=a,src="c0",rw="R")[0] for a in ("a","r0","r1"))
    lines.extend(["",
        f"同窗正常、允许补位停 0、允许补位停 1 的 CPU0 提交分别为 {example_cpu['a']}、{example_cpu['r0']}、{example_cpu['r1']}。"
        f"三者的 NPU 合计授权一致，CPU0 数据读的预约突发分别为 {am['total']}、{rm0['total']}、{rm1['total']}，"
        f"入队到选择累计等待分别为 {am['wait_select_ps']}、{rm0['wait_select_ps']}、{rm1['wait_select_ps']} ps。"
        "这是相同总授权下仍可观察到服务构成及 CPU 进展差异的一例。","",
        "完整暂停 110 µs、恢复后的 100 µs 和全 10 ms 均按实际时钟配对正常轨迹。"
        "两个短宽度是同一干预的前缀。全窗最长间隔含两端，子窗保存采样可证明的上下界。"
        "[各设备成本与端点](costs.csv) · [成本摘要](cost_summary.csv)","",
        "## 单台收益方向与交互","",
        "G 的分母为同输入同核同窗 CPU-only 提交指令，X=G0−G1，绝对值 ≤1 个百分点记作难分。"
        "交互为 G01−G0−G1。允许补位和禁止补位各自使用实测单停轨迹，并共用对应双停参照。","",
        "| 输入 | 补位 | 偏向停 0 / 难分 / 偏向停 1 | 负 G0 / 负 G1 | X 范围（百分点） | 交互范围（百分点） | 交互绝对值 >1 pp |",
        "|---|---|---:|---:|---:|---:|---:|",
    ])
    for r in effects:
        if r["w"]=="100" and r["cpu"]=="all":
            lines.append(f"| {r['input']} | {'允许' if r['policy']=='borrow' else '禁止'} | "
                f"{r['pref0']} / {r['ambiguous']} / {r['pref1']} | {r['neg_g0']} / {r['neg_g1']} | "
                f"{r['min_x_pp']:+.2f} 至 {r['max_x_pp']:+.2f} | "
                f"{r['min_interaction_pp']:+.2f} 至 {r['max_interaction_pp']:+.2f} | {r['interaction_gt_1pp']}/48 |")
    lines.extend(["","方向保留精确整数分子、分母和实际 CPU1/3 切换标记。"
        "[测量窗提交整数](paired.csv) · [逐核交互](contrasts.csv) · [方向摘要](direction_summary.csv)","",
        "方向预测用前 20/50 µs，分别和同一次余下的 80/50 µs、以及下一登记时点完整 100 µs 比较。"
        "吻合包含难分与难分，另列双边都可区分的命中。","",
        "| 比较 | 补位 | 前窗 µs | 完整有效窗重叠 | 吻合/可判 | 双边有方向吻合/数量 |",
        "|---|---|---:|---:|---:|---:|",
    ])
    for r in timing:
        lines.append(f"| {r['comparison']} | {r['policy']} | {r['w']} | {r['effective100_overlap']} | "
                     f"{r['correct']}/{int(r['total'])-int(r['unavailable'])} | {r['correct_directional']}/{r['both_directional']} |")
    lines.extend(["",
        "D 的 4,950→5,000 µs 两次干预各从独立运行开始，其 100 µs 有效窗重叠 50 µs，"
        "前 20/50 µs 与下一起点有效窗本身不重叠。同一脉冲的前缀和余段共享干预历史。"
        "上述均为描述性配对观察。[预测明细](predictions.csv)","",
        "## DRAM 已安排突发","",
        "真实事件前快照按 [t+10,t+110) 求增量。等待为入队到选择以及所预约列命令时刻的累计 ps。"
        "开行命中、无开行、异行冲突分列，写合并、读转发和尾时刻单独保留。"
        "总线尾取仪器的预约数据尾时刻上界。下表每行合计该输入的 12 个有效窗。","",
        "| 输入 | 条件 | 读突发 | 写突发 | 读冲突/读突发 | 写冲突/写突发 |",
        "|---|---|---:|---:|---:|---:|",
    ])
    for i in ("D","V"):
        for a in ("a","b0","b1","r0","r1","b01"):
            rr,ww=(select(memory,input=i,arm=a,rw=k) for k in ("R","W"))
            rt,wt=(metric(r,"total") for r in (rr,ww))
            rc,wc=(metric(r,"conflict") for r in (rr,ww))
            lines.append(f"| {i} | {a} | {rt} | {wt} | {rc}/{rt} | {wc}/{wt} |")
    lines.append("")
    for i in ("D","V"):
        for src in ("n0","n1"):
            b=select(bank,input=i,src=src)
            lines.append(f"{i} 正常全 10 ms 的 {src} 共安排 {metric(b,'total'):,} 笔，覆盖 {len(b)} 个 rank/bank 组合。")
    lines.extend(["","[逐源等待和冲突](service.csv) · [原映射](bank_map.csv) · [逐 bank](service_banks.csv) · "
        "[入队、转发与尾](service_sources.csv) · [前开行替换](service_evictions.csv) · [原生核对](memory_checks.csv)","",
        "## 原件与复跑","",
        "采用 4.3A gem5 25.1.0.1，二进制 SHA-256 为 "
        "5c4da210a628f6e59dce6830a77b03c8736fd0bbf3211cead63664a98d9eb03d。"
        "续跑命令为 bash rerun.sh --jobs 12，离线重算命令为 bash finish.sh，只读核查为 python3 -B verify_44a.py。","",
        "[方法](METHOD.md) · [进程](attempts.csv) · [历史原件](reuse.csv) · [端点来源](case_map.csv) · "
        "[原件散列](raw_files.csv) · [依赖](dependencies.csv) · [实测时钟](clock_audit.csv) · [验收](quality.csv) · [CSV 指纹](terminal/fingerprints.csv)",
    ])
    (BATCH/"REPORT.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(f"{len(accepted)} selected, {len(attempts)} real processes, {len(summary)} total roles.")

if __name__=="__main__":
    build_report()
