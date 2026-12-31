"""Generate the 4.4C report from frozen summary rows."""
from collections import Counter,defaultdict
from pathlib import Path
from statistics import median

from plan import BATCH,REGULAR,ONLINE
from native_support import csv_rows,table


def integer(row,name):
    return int(row[name])


def min_ipc(row):
    return min(float(row[f"cpu{i}_ratio"]) for i in range(4))


def tiles(row):
    return sum(integer(row,f"npu{i}_tiles") for i in range(2))


def modes(summary):
    output=[]
    for m in (*REGULAR[1:],*ONLINE):
        rows=[r for r in summary if r["mode"]==m]
        assert len(rows)==20
        output.append(dict(mode=m,conditions=20,joint=sum(integer(r,"quality_pass") for r in rows),
              short_target=sum(integer(r,"low_target") for r in rows),
              both_targets=sum(integer(r,"quality_pass")*integer(r,"low_target") for r in rows),
              video_loss_conditions=sum(integer(r,"isp_loss")+integer(r,"display_loss")>0 for r in rows),
              worst_min_ipc=min(map(min_ipc,rows)),median_min_ipc=median(map(min_ipc,rows)),
              median_low_slices=median(integer(r,"low_slices") for r in rows),
              npu_tiles_min=min(map(tiles,rows)),npu_tiles_median=median(map(tiles,rows)),
              npu_tiles_max=max(map(tiles,rows))))
    return output



def comparisons_by_input(summary):
    cases={(r["input"],r["mode"]):r for r in summary}
    alt=sorted(r["input"] for r in summary if r["mode"]=="alt")
    result=[]
    for new,ref in (("bank","alt"),("active","neutral"),("active","alt"),("bank","fixed36"),
                    ("active","fixed36"),("alt","fixed36"),("both","fixed36"),("fixed36","fixed40")):
        positions={}
        for key in alt:
            a,b=cases[key,new],cases[key,ref]
            pairs=positions.setdefault(key[3:],[])
            pairs.append((a,b))
        for scope,pairs in [("all",[p for pairs in positions.values() for p in pairs]),*positions.items()]:
            common=[(a,b) for a,b in pairs if a["quality_pass"]==b["quality_pass"]=="1"]
            whole=[(a,b) for a,b in common if a["low_target"]==b["low_target"]=="1"]
            result.append(dict(new=new,reference=ref,addr=scope,conditions=len(pairs),
                both_joint=len(common),both_joint_and_short=len(whole),
                gain_any=sum(tiles(a)>tiles(b) for a,b in common),
                loss_any=sum(tiles(a)<tiles(b) for a,b in common),
                common_median_delta_tiles=median(tiles(a)-tiles(b) for a,b in common) if common else "",
                common_median_delta_pct=median(100*(tiles(a)-tiles(b))/tiles(b) for a,b in common) if common else "",
                common_short_delta=median(integer(a,"low_slices")-integer(b,"low_slices") for a,b in common) if common else ""))
    return result

def report():
    summary=csv_rows(BATCH/"summary.csv")
    attempts=csv_rows(BATCH/"attempts.csv")
    contrast=csv_rows(BATCH/"contrasts.csv")
    swap=csv_rows(BATCH/"swap_direction.csv")
    prefix=csv_rows(BATCH/"prefix.csv")
    checks=csv_rows(BATCH/"quality.csv")
    diag=csv_rows(BATCH/"probe_diagnostics.csv")
    modes_table=modes(summary)
    table(BATCH/"modes.csv",modes_table)
    groups=defaultdict(list)
    for r in summary:
        if r["mode"]!="cpu-only":
            groups[r["addr"],r["mode"]].append(r)
    strata=[dict(addr=addr,mode=m,conditions=len(rs),
                 joint=sum(integer(r,"quality_pass") for r in rs),short_target=sum(integer(r,"low_target") for r in rs),
                 video_loss=sum(integer(r,"isp_loss")+integer(r,"display_loss") for r in rs),
                 median_min_ipc=median(map(min_ipc,rs)),median_tiles=median(map(tiles,rs))) for (addr,m),rs in groups.items()]
    table(BATCH/"address_strata.csv",strata)
    by_pair=defaultdict(list)
    for r in contrast:
        by_pair[r["new"],r["reference"]].append(r)
    contrasts=[dict(new=a,reference=b,conditions=len(rs),
                   flow_close=sum(integer(r,"npu_requests_within_1pct") for r in rs),
                   common_pass=sum(integer(r,"both_pass") for r in rs),
                   gain=sum(integer(r,"tiles0_delta") for r in rs),
                   gain_peer=sum(integer(r,"tiles1_delta") for r in rs),
                   median_total_delta=median(integer(r,"total_tiles_delta") for r in rs),
                   median_min_ipc_delta=median(float(r["min_ipc_delta"]) for r in rs),
                   median_short_delta=median(integer(r,"low_slice_delta") for r in rs),
                   median_gap0_delta_us=median(float(r["gap0_delta_us"]) for r in rs),
                   median_gap1_delta_us=median(float(r["gap1_delta_us"]) for r in rs),
                   both_pass_win=sum(integer(r,"both_pass") and integer(r,"total_tiles_delta")>0 for r in rs),
                   both_pass_loss=sum(integer(r,"both_pass") and integer(r,"total_tiles_delta")<0 for r in rs))
               for (a,b),rs in by_pair.items()]
    table(BATCH/"contrast_totals.csv",contrasts)
    joint_comparisons=comparisons_by_input(summary)
    table(BATCH/"common_pass.csv",joint_comparisons)
    votes={}
    for role in ("bank","active"):
        values=csv_rows(BATCH/f"{role}_votes.csv")
        counts=defaultdict(Counter)
        for r in values:
            inp=r["case"].removesuffix("-"+role)
            addr=inp[3:]
            counts[addr][r["choice"]]+=1
        votes[role]=counts
    for mode in ("active","neutral","probe"):
        valid=[r for r in diag if r["case"].endswith("-"+mode)]
        assert len(valid)==20 and sum(integer(r,"mask0")+integer(r,"mask1") for r in valid)==1600
    moment_b=Counter(r["contrast"] for r in prefix)
    stable={}
    for addr in ("SD","HD"):
        subset=[r for r in swap if r["layout"]==addr and r["cpu"]=="0"]
        assert len(subset)==4
        stable[addr]=(sum(integer(r,"reverse") for r in subset),sum(integer(r,"both_over_1pp") for r in subset))
    start=min(r["started"] for r in attempts if r["kind"]=="main")
    end=max(r["ended"] for r in attempts if r["kind"]=="main")
    mixed=[r for r in summary if r["mode"]!="cpu-only"]
    source=f"""# 4.4C 地址与负载留出实验

本批完成了 20 个输入 × 14 个角色，共 280 条实际 40 ms gem5 主测。20 条 CPU-only 分母独立执行，260 条混跑含 100 条固定档和 160 条暂停及在线策略。主测在 {start} 至 {end} 执行。全部结果按四核同窗独立分母和视频行事件复算。混跑中 {sum(integer(r,"quality_pass") for r in mixed)} 条全窗联合通过，{sum(integer(r,"low_target") for r in mixed)} 条达到短段目标。两路合计 {sum(integer(r,"isp_loss") for r in mixed)} 次 ISP 溢出、{sum(integer(r,"display_loss") for r in mixed)} 次 Display 欠载，均为行事件。可逐案读取 [主表](summary.csv)、[低段位图](low_masks.csv)、[启动收据](attempts.csv) 和 [剂量](dose.csv)。

## 所有输入上的约束与进度

| 角色 | 全窗联合通过 / 20 | 短段达标 / 20 | 同时通过 / 20 | 最差全窗核 | 400 段中低段中位数 | 两台块数中位数 / 40 ms |
|---|---:|---:|---:|---:|---:|---:|
"""
    for row in modes_table:
        source+=f'| {row["mode"]} | {row["joint"]} | {row["short_target"]} | {row["both_targets"]} | {100*row["worst_min_ipc"]:.3f}% | {row["median_low_slices"]:g} | {row["npu_tiles_median"]:g} |\n'
    source+="\n以上每行使用相同 20 个输入。probe 与 neutral 是消融。各布局分开列于 [分层结果](address_strata.csv)。\n"
    source+="\n## 相同限制时间、真实发出量与定向效果\n\n"
    for a,b in (("probe","fixed24"),("neutral","probe"),("active","neutral"),("neutral","alt"),
                ("active","alt"),("bank","alt"),("one0","one1"),("both","alt")):
        r=next(x for x in contrasts if x["new"]==a and x["reference"]==b)
        source+=f'- {a} 相对 {b}，NPU 总授权差在参考值 ±1% 内有 {r["flow_close"]}/20 个输入，联合共同通过 {r["common_pass"]}/20。全 20 输入的两台合计完成量差中位数为 {r["median_total_delta"]:+g} 块，最差全窗核差的中位数为 {100*r["median_min_ipc_delta"]:+.3f} 个百分点，低段差中位数为 {r["median_short_delta"]:+g} 段。\n'
    source+="\n每项变化是同一输入的原始差，完整逐项比较含授权差、各台完成量、约束和可比百分比。该表不给未共同达标的配对报加速比。[逐条件对照](contrasts.csv) · [对照汇总](contrast_totals.csv)\n"

    source+="\n\n| 配对 | 全窗共同通过 / 20 | 全窗与短段均共同通过 / 20 | 共同通过配对的合计块数差中位数 |\n|---|---:|---:|---:|\n"
    for row in joint_comparisons:
        if row["addr"]=="all":
            new,ref=row["new"],row["reference"]
            delta=row["common_median_delta_tiles"]
            units=f"{delta:+g}" if delta!="" else "—"
            source+=f"| {new} − {ref} | {row['both_joint']} | {row['both_joint_and_short']} | {units} |\n"
    source+="\n共同通过与块数差按同一输入成对检查。短段约束为 400 段中最多 40 段任一核低于 90%。[同输入通过配对](common_pass.csv)\n"
    source+=f'\nCPU0 全窗单停方向随 n/s 换页的次数在 SD 为 {stable["SD"][0]}/4，在 HD 为 {stable["HD"][0]}/4。翻转且两侧幅度均超过 1 个百分点分别为 {stable["SD"][1]}/4 和 {stable["HD"][1]}/4。该比较是 40 ms 内重复单停的全窗提交指令差除以本输入 CPU-only 提交量。各核精确整数、未翻转反例见 [页归属交换](swap_direction.csv)。O 的结果按原映射单独解释。\n'
    source+="\n## 选择、前缀与局限\n\n"
    for role in ("bank","active"):
        for addr,cts in votes[role].items():
            source+=f'- {role} 在 {addr} 的决定数为挡 0 共 {cts["0"]}、挡 1 共 {cts["1"]}、弃权共 {cts["a"]}。bank 的第一个周期按 alt，未记入投票表。\n'
    for mode in ("active","neutral","probe"):
        values=[r for r in diag if r["case"].endswith("-"+mode)]
        residual=sum(integer(r,"res0")+integer(r,"res1") for r in values)
        cross=sum(integer(r,"cross0")+integer(r,"cross1") for r in values)
        source+=f'- {mode} 的 1,600 次实际暂停中，过渡期后仍有残留的暂停 {residual} 次，至少一个计量窗跨实际 CPU 相位的暂停 {cross} 次。两项均保留在分母中。\n'
    source+=f"""
各输入的 bank/alt 首 1 ms 与 active/neutral/probe 首 240 µs 共 {moment_b["bank-initial"]+moment_b["active-neutral-initial"]+moment_b["active-probe-initial"]} 对精确匹配。有 {moment_b["identical-schedule"]} 对完整控制序列相同并复核 CPU、设备、内存服务和端点。已安排发出槽的同 tick 归属可从 [质量清单](quality.csv) 与各案 edges.jsonl 查证。最大实测切换误差 {max(integer(r,"max_switch_error_ps") for r in summary)} ps。两个冻结历史对照逐段复现，六个真实 RV64 遍历探针分别验证原地址、均匀和集中地址形式。[回归](regression.csv) · [种子](seed_fingerprints.csv) · [前缀](prefix.csv) · [暂停诊断](probe_diagnostics.csv)

本批采用单通道、固定运行的 75/90 Hz、4 KiB 页可控映射与合成 256 周期 NPU。周期暂停和可观测信号共同决定真实效果。按源按 bank 的冲突率以实际安排的突发作分母，排队、命令预约和 DMA 回调分别保存，不能从授权量单独推断 DRAM 时延。两次 50 µs 探测可能来自不同时段，作用顺序和残余仍可能影响表决。此处的控制效果需要按布局与各核检查，不对其他地址映射、软件状态或平台作泛化。

[方法与复跑](METHOD.md) · [四源和时间守恒](conservation.csv) · [依赖散列](dependencies.csv) · [终端分块](terminal/parts.csv) · [自检收据](final-verification.log)
"""
    (BATCH/"REPORT.md").write_text(source)
    print(f"{len(summary)} rows, {len(attempts)} actual attempts, {sum(integer(r,'quality_pass') for r in mixed)} joint passes",flush=True)


if __name__=="__main__":
    report()

