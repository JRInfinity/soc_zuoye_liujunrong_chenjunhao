"""Preserve exact local source excerpts and index the offline deliverables."""

import argparse
import csv
import shlex
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from memctrl_evidence_scan import PROJECT, check, digest, relative, rows, table


EXCERPTS = {
    "src/mem/dram_interface.cc": ((358,433),(554,614),(1849,1894),(1939,1954)),
    "src/mem/mem_ctrl.cc": ((166,185),(195,304),(316,383),(436,486),(488,530),(622,652),(804,835),(1183,1250),(1346,1371)),
    "src/mem/mem_interface.cc": ((45,62),),
    "src/sim/system.cc": ((194,206),),
    "src/mem/cache/base.cc": ((1755,1777),),
    "src/mem/XBar.py": ((140,220),),
}


def git(source, *args):
    return subprocess.check_output(["git","--no-optional-locks","-C",str(source),*args],text=True).strip()


def excerpt(path, spans):
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n\n".join("\n".join(f"{i}: {lines[i-1]}" for i in range(first,min(last,len(lines))+1)) for first,last in spans)+"\n"


def source_evidence(batch):
    records = rows(batch/"raw_provenance.csv")
    examples = (records[0],next(r for r in records if r["case"]=="confirm1-original-rt"))
    argv = shlex.split(examples[1]["command"])
    source = Path(argv[argv.index("--gem5-source")+1])
    revision = git(source,"rev-parse","HEAD")
    check(not git(source,"diff","HEAD","--",*EXCERPTS),"Selected upstream MemCtrl provenance differs from checkout revision")
    target = batch/"source_evidence"
    target.mkdir(exist_ok=True)
    mapping = []
    for path,spans in EXCERPTS.items():
        filename = target/(Path(path).name+".lines.txt")
        filename.write_text(excerpt(source/path,spans),encoding="utf-8")
        mapping.append(dict(path=path,revision=revision,source_bytes=(source/path).stat().st_size,source_sha256=digest(source/path),excerpt_file=relative(filename),
                            lines="|".join(f"{a}-{b}" for a,b in spans)))
    for path,spans in [(Path(examples[1]["run"]).parents[2]/"system_confirm.py",((287,306),(337,365))),
                       (Path("system.py"),((145,175),(267,303),(311,367))),
                       (Path("npu/tile_npu.cc"),((60,70),(87,97),(382,392))),
                       (Path("npu/stream_dma.cc"),((43,50),(65,73),(216,235)))]:
        p=PROJECT/path
        out=target/(p.name+".lines.txt")
        out.write_text(excerpt(p,spans),encoding="utf-8")
        mapping.append(dict(path=str(path),revision="project archive",source_bytes=p.stat().st_size,source_sha256=digest(p),excerpt_file=relative(out),lines="|".join(f"{a}-{b}" for a,b in spans)))
    table(batch/"source_locations.csv",mapping)
    supplements = []
    for record in records:
        path = PROJECT/record["run"]/"simulation.log"
        prefix = path.read_bytes()[:65_536].decode("utf-8",errors="replace").splitlines()
        native = next((line.removeprefix("gem5 started ") for line in prefix if line.startswith("gem5 started ")),"")
        version = next((line.removeprefix("gem5 version ") for line in prefix if line.startswith("gem5 version ")),"")
        supplements.append(dict(stage=record["stage"],case=record["case"],log=relative(path),log_bytes=path.stat().st_size,log_sha256=digest(path),
                                gem5_version=version,gem5_log_start=native,harness_start=record["started"],harness_end=record["ended"],
                                stats_mtime_local=record["stats_modified"]))
    table(batch/"time_and_log_provenance.csv",supplements)
    table(batch/"calibration_provenance.csv",[dict(calibration=p,stats_bytes=(PROJECT/p/"stats.txt").stat().st_size,
          stats_sha256=digest(PROJECT/p/"stats.txt"),config_sha256=digest(PROJECT/p/"config.ini"))
          for p in dict.fromkeys(r["calibration"] for r in records if r["calibration"])])
    for tag,row in zip(("mixed","cpu_only"),(examples[1],next(r for r in records if r["stage"]=="base")),strict=True):
        path=PROJECT/row["run"]/"config.ini"
        relevant = {"system.mem_ctrl","system.mem_ctrl.dram","system.membus","system.l2cache","system.stream0","system.stream1",
                    "system.npu0","system.npu1","system.clk_domain",*(f"system.cpu{i}{tail}" for i in range(4) for tail in ("",".dcache",".workload"))}
        content,section=[],""
        for i,line in enumerate(path.read_text(encoding="utf-8").splitlines(),1):
            if line.startswith("["):
                section=line[1:-1]
            if section in relevant:
                content.append(f"{i}: {line}")
        (target/f"{tag}-config.ini.lines.txt").write_text("\n".join(content)+"\n",encoding="utf-8")
    return revision


def semantics(batch):
    sources = [
        ("read_bytes/write_bytes","dramBytesRead/dramBytesWritten","byte","dram_interface.cc:575–612; mem_interface.cc:57–58","按预约的 RD/WR 突发加整 64 B。"),
        ("rd_bursts/wr_bursts","dram.readBursts/dram.writeBursts","burst","dram_interface.cc:398–430, 575–612","列命令预约时记账，预约的 cmd_at 可能晚于统计更新时刻。"),
        ("rd_hits/wr_hits","dram.readRowHits/dram.writeRowHits","burst","dram_interface.cc:358–399, 575–612","判断选中的 bank 当时是否已有目标行打开。"),
        ("rd_queue_ticks","dram.totQLat","tick=ps","dram_interface.cc:586–588, 1944","每个已选 DRAM 读突发的 cmd_at 减 entryTime 后累加。含等待总线、bank 时序与刷新等影响。"),
        ("rd_den","dram.readBursts","burst","dram_interface.cc:1944–1946","读队列及读访问均值的分母。"),
        ("rd_latency_ticks","dram.totMemAccLat","tick=ps","dram_interface.cc:428, 586, 1946","读 readyTime 减 entryTime 的总和。含 DRAM 到数据就绪，端口响应出队和 CPU 端返还在其后。"),
        ("rd_bus_ticks","dram.totBusLat","tick=ps","dram_interface.cc:588, 1945","对已选读突发累计 tBURST。"),
        ("rd_retry/wr_retry","numRdRetry/numWrRetry","rejection","mem_ctrl.cc:444–480","控制器队列满，接收入口返回 false。相同事务可能多次被拒。"),
        ("rd_accepted_bursts/wr_accepted_bursts","readBursts/writeBursts","burst","mem_ctrl.cc:195–304, 316–383","系统接口受理后按突发拆分，包含后续转发和合并。"),
        ("rd_forwarded/wr_merged","servicedByWrQ/mergedWrBursts","burst","mem_ctrl.cc:225–238, 353–369","写队提供的读和已排队写的合并，按删除的 DRAM 访问计。"),
        ("rd_accepted_bytes/wr_accepted_bytes","bytesReadSys/bytesWrittenSys","byte","mem_ctrl.cc:441–480","成功受理的原始系统接口请求有效负载。"),
        ("rd_pending_delta/wr_pending_delta","accepted − forwarded/merged − scheduled","burst","mem_ctrl.cc:166–182, 195–383, 804–833","只估计待选队列的净变化。边界绝对占用未保存，按有限容量给区间。"),
        ("rd/wr_enqueue_depth","rdQLenPdf/wrQLenPdf","entry/sample","mem_ctrl.cc:269, 342","入队前取样的事件加权平均，读样本含 respQueue。"),
        ("requestor payload","requestorReadBytes/requestorWriteBytes","byte","mem_ctrl.cc:824–831, 1348–1357","发出路径按请求者累计有效字节。保留实际名字。"),
        ("requestor accepted","requestorReadAccesses/requestorWriteAccesses","burst","mem_ctrl.cc:215–216, 321–322","已受理拆分的 burst，包含转发或合并。"),
        ("requestor latency total","requestorReadTotalLat/requestorWriteTotalLat","tick=ps","mem_ctrl.cc:824–831, 1368–1371","预约时累加 readyTime − entryTime。原生平均除以接口受理计数，分子和分母在窗边界或转发/合并时不一一对应。"),
        ("requestor DRAM row hit / retries / queue wait","","","mem_ctrl.cc; dram_interface.cc","原数据没有这些逐请求者计数，保留未观测。"),
        ("actual RESP callback and absolute queue endpoints","","","mem_ctrl.cc:488–530, 622–652","没有全窗请求时间戳或绝对队列快照。"),
        ("L1D wait","dcache.ReadReq.missLatency / misses","tick/miss","system_confirm.py:337–365","按核 L1D 缺失等待，包含从 L1D 向下经历的路径。"),
    ]
    table(batch/"stat_semantics.csv",[dict(zip(("field","original_stat","unit","source_lines","meaning"),r,strict=True)) for r in sources])


def csv_index(batch):
    index=batch/"csv_sha256_and_headers.csv"
    entries=[]
    for f in sorted(batch.rglob("*.csv")):
        if f==index:
            continue
        with f.open(encoding="utf-8-sig",newline="") as stream:
            reader=csv.reader(stream)
            header=next(reader,[])
            count=sum(1 for _ in reader)
        entries.append(dict(path=str(f.relative_to(batch)),rows=count,bytes=f.stat().st_size,sha256=digest(f),header=",".join(header)))
    table(index,entries)


def verify_exports(batch, revision):
    counts = rows(batch/"full_window.csv")
    group = Counter(r["stage"] for r in counts)
    check(group=={"1":8,"2":8,"3":12,"4A":32,"4S":36,"base":10},"Full window population differs")
    counted = {(r["stage"],r["case"]):r for r in counts}
    check(len(counted)==106,"Duplicate full-window observation")
    for line in rows(batch/"stage2_dram_graph.csv"):
        ref = counted["2",line["case"]]
        for key in ("read_bytes","write_bytes","rd_queue_ticks","rd_den"):
            observed = list(map(int,line[key].split("|")))
            check(len(observed)==340 and sum(observed)==int(ref[key]),f"Plot data differs from the archived full window: {line['case']}/{key}")
    raw_cpu = rows(batch/"stage2_cpu_increments.csv")
    check(len(raw_cpu)==20 and all(len(r["inst"].split("|"))==340 and r["cycles"]=="100000" for r in raw_cpu),"CPU export is incomplete")
    masks = rows(batch/"low_masks.csv")
    check(len(masks)==96 and {r["baseline_case"] for r in masks}=={r["case"] for r in counts if r["stage"]=="base"},"Missing low mask or denominator")
    for mask in masks:
        values=list(map(lambda x:int(x,16),mask["low_mask"]))
        check(len(values)==340 and all(sum(bool(v&(1<<i)) for v in values)==int(mask[f"low{i}"]) for i in range(4)) and
              sum(bool(v) for v in values)==int(mask["low_slices"]) and sum(v.bit_count() for v in values)==int(mask["low_core_slices"]),
              f"Short-period IPC encoding differs: {mask['case']}")
    limits = {}
    for stem in ("full-window","low-masks","stage2-dram-graph","stage2-cpu-increments"):
        parts=sorted(batch.glob(f"{stem}-part*.csv"),key=lambda p:int(p.stem.split("part")[-1]))
        limits[stem] = max(len(p.read_text(encoding="utf-8")) for p in parts)
        check(limits[stem]<=14_000,f"Terminal CSV exceeds user limit: {stem}")
    comparison=defaultdict(list)
    for r in rows(batch/"matched_comparisons.csv"):
        if r["window"]=="full34":
            comparison[r["comparison"]].append(r)
    def bounds(set_,key):
        values=[float(r[key]) for r in set_]
        return {key+"_min":min(values),key+"_max":max(values)}
    table(batch/"comparison_bounds.csv",[dict(comparison=label,pairs=len(group),**{k:v for metric in
          ("delta_read_MBps","delta_write_MBps","delta_rd_queue_ns","delta_wr_retry") for k,v in bounds(group,metric).items()})
          for label,group in sorted(comparison.items())])
    provenance=rows(batch/"raw_provenance.csv")
    audit=rows(batch/"audit_cases.csv")
    table(batch/"delivery_receipt.csv",[dict(batch=batch.name,mixed=96,cpu_only=10,segments=sum(int(r["slices"]) for r in audit),
          stats_bytes=sum(int(r["stats_bytes"]) for r in provenance),revision=revision,simulator_sha256=provenance[0]["simulator_sha256"],
          exact_c1_pairs=len(rows(batch/"historical_c1_regression.csv")),stage2_ledgers=len(rows(batch/"stage2_four_source.csv")),
          threshold_ties=len(rows(batch/"ipc_exact_threshold_ties.csv")),**{stem.replace("-","_")+"_max_chars":width for stem,width in limits.items()})])


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    args=parser.parse_args()
    revision=source_evidence(args.batch)
    print("Source revision",revision)
    semantics(args.batch)
    verify_exports(args.batch,revision)
    csv_index(args.batch)
