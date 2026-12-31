#!/usr/bin/env python3
"""Independent read-only 4.2M calibration audit; writes only to this evidence dir.

Full raw check: python3 evidence/verify_calibration.py --project /path/FinalProject
Portable check: python3 evidence/verify_calibration.py --portable
No gem5 import, simulator execution, or old-file writes.
"""
from __future__ import annotations
import argparse
import configparser
import csv
import gzip
import hashlib
import json
from pathlib import Path

OLD = "4.2M"
INSTRUMENT = "4.3A"
TEST = "5.1-5.2"
CORE = ("inst", "cycles", "targets", "target_ticks", "cross_targets", "cross_ticks", "native_misses", "native_miss_ticks")
START, STEP = 25_000_000_000, 100_000_000


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def table(path, data, fields=None):
    data = list(data)
    if fields is None:
        fields = list(data[0])
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fields, lineterminator="\n")
        w.writeheader()
        w.writerows(data)


def sha_file(path, decoded=False):
    h, n = hashlib.sha256(), 0
    opener = gzip.open if decoded and path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
            n += len(b)
    return n, h.hexdigest()


def config(path):
    c = configparser.ConfigParser(interpolation=None, strict=False)
    c.optionxform = str
    c.read(path, encoding="utf-8")
    return c


def native_stats(path):
    wanted = {"simTicks", "finalTick"}
    for i in range(4):
        prefix = f"system.cpu{i}."
        wanted.update((prefix + "commitStats0.numInsts", prefix + "numCycles",
            prefix + f"dcache.ReadReq.misses::cpu{i}.data",
            prefix + f"dcache.ReadReq.missLatency::cpu{i}.data"))
    result, duplicate, buf = {}, 0, {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            if line.startswith("---------- Begin"):
                buf = {}
            elif line.startswith("---------- End"):
                if "simTicks" in buf:
                    tick = buf["simTicks"]
                    if tick in result:
                        assert result[tick] == buf, ("unequal duplicate stats", tick)
                        duplicate += 1
                    result[tick] = dict(buf)
            else:
                fields = line.split(None, 2)
                if len(fields) >= 2 and fields[0] in wanted:
                    assert fields[1].isdigit(), (lineno, fields)
                    buf[fields[0]] = int(fields[1])
    return result, duplicate


def build_l1d(probe):
    snaps = []
    with gzip.open(probe, "rt", encoding="utf-8") as f:
        for line in f:
            snaps.append(json.loads(line))
    assert len(snaps) == 101
    assert [s["tick"] for s in snaps] == [START + i * STEP for i in range(101)]
    out = []
    for idx, (a, b) in enumerate(zip(snaps, snaps[1:]), 1):
        for cpu in range(4):
            diff = [y-x for x,y in zip(a["cpu"][cpu], b["cpu"][cpu])]
            assert len(diff) == len(CORE) and min(diff) >= 0
            d = dict(zip(CORE, diff))
            assert d["target_ticks"] == d["native_miss_ticks"]
            assert d["cross_targets"] <= d["targets"] and d["cross_ticks"] <= d["target_ticks"]
            assert d["cycles"] == 100000
            out.append(dict(slice=idx, cpu=cpu, end_tick=b["tick"], **d))
    for s in snaps:
        assert s["gate"][6:8] == [0,0]
        assert all(v == 0 for v in s["stream"][0]) and all(v == 0 for v in s["stream"][1])
        assert all(v == 0 for n in s["npu"] for v in n[:14])
    return snaps, out


def aggregate(data):
    result, phases = [], []
    for cpu in range(4):
        selected = [r for r in data if r["cpu"] == cpu]
        total = lambda k: sum(r[k] for r in selected)
        result.append(dict(cpu=cpu, targets=total("targets"), wait=total("target_ticks"),
            native_misses=total("native_misses"), native_wait=total("native_miss_ticks"),
            strict_early_targets=total("cross_targets"), strict_early_wait=total("cross_ticks"),
            inst=total("inst"), cycles=total("cycles"), window_ps=100*STEP))
        for half, begin, end in (("first5ms",1,50),("last5ms",51,100)):
            chunk = [r for r in selected if begin <= r["slice"] <= end]
            get = lambda k: sum(r[k] for r in chunk)
            phases.append(dict(cpu=cpu, half=half, begin_slice=begin, end_slice=end,
                workload="pointer_chase" if cpu % 2 == 0 else "compute" if begin==1 else "stream",
                targets=get("targets"), wait=get("target_ticks"), native_misses=get("native_misses"),
                strict_early_targets=get("cross_targets"), strict_early_wait=get("cross_ticks"),
                zero_target_slices=sum(r["targets"] == 0 for r in chunk), inst=get("inst"), cycles=get("cycles")))
    return result, phases


def hardware(root, raw, out):
    old = config(raw / "config.ini")
    specs = {
        "system": ("cache_line_size", "mem_mode", "mem_ranges"),
        "system.clk_domain": ("type", "clock"),
        "system.l2cache": ("type", "size", "assoc", "mshrs", "tgts_per_mshr", "tag_latency", "data_latency", "response_latency"),
        "system.l2bus": ("type", "width", "frontend_latency", "forward_latency", "response_latency"),
        "system.membus": ("type", "width", "frontend_latency", "forward_latency", "response_latency"),
        "system.mem_ctrl": ("type", "min_reads_per_switch", "min_writes_per_switch", "write_high_thresh_perc", "write_low_thresh_perc"),
    }
    for i in range(4):
        specs[f"system.cpu{i}"] = ("type", "numThreads", "fetchWidth", "decodeWidth", "renameWidth", "dispatchWidth", "issueWidth", "wbWidth", "commitWidth", "numROBEntries", "numIQEntries", "clk_domain")
        for cache in ("dcache", "icache"):
            specs[f"system.cpu{i}.{cache}"] = ("type", "size", "assoc", "mshrs", "tgts_per_mshr", "tag_latency", "data_latency", "response_latency")
    specs["system.mem_ctrl.dram"] = tuple(old["system.mem_ctrl.dram"])
    evidence, mismatches = [], []
    selected = [r for r in rows(root / TEST / "summary.csv") if r["mode"] == "cpu-only" or r["mode"].startswith("fixed")]
    for test in selected:
        path = root / TEST / test["run"] / "config.ini"
        new = config(path)
        diffs = []
        checked = 0
        for sec, keys in specs.items():
            for key in keys:
                a, b = old.get(sec,key,fallback="<absent>"), new.get(sec,key,fallback="<absent>")
                checked += 1
                if a != b:
                    diffs.append(dict(case=test["case"], section=sec, key=key, calibration=a, test=b))
        mismatches.extend(diffs)
        evidence.append(dict(case=test["case"], input=test["input"], mode=test["mode"], config=str(path.relative_to(root)),
            config_sha256=sha_file(path)[1], fields_checked=checked, mismatches=len(diffs)))
    table(out / "hardware_matches.csv", evidence)
    table(out / "hardware_differences.csv", mismatches, ("case","section","key","calibration","test"))
    assert not mismatches, mismatches[:10]
    return len(evidence), evidence[0]["fields_checked"]


def wsl_sources(root,out):
    expected={r["path"]:r for r in rows(root/OLD/"input_files.csv")}
    paths=[
        ("old_pointer",(Path('build-work').resolve() / "4.1/workload/pointer_chase"),
         expected["WORK_ROOT/4.1/workload/pointer_chase"]["sha256"]),
        ("old_phase5000",(Path('build-work').resolve() / "4.1/workload/phase5000"),
         expected["WORK_ROOT/4.1/workload/phase5000"]["sha256"]),
        ("old_cache",(Path('build-work').resolve())/INSTRUMENT/"gem5/src/mem/cache/cache.cc",
         sha_file(root/INSTRUMENT/"source-after/gem5/src/mem/cache/cache.cc")[1]),
        ("new_cache",(Path('build-work').resolve())/TEST/"gem5/src/mem/cache/cache.cc",
         sha_file(root/TEST/"model/mem/cache/cache.cc")[1]),
    ]
    result=[]
    for label,path,h in paths:
        if path.exists():
            n,actual=sha_file(path)
            assert actual==h,(label,h,actual)
            result.append(dict(label=label,path=str(path),bytes=n,sha256=actual,reference_sha256=h,match=1))
        else:
            result.append(dict(label=label,path=str(path),bytes="",sha256="",reference_sha256=h,match="unavailable"))
    table(out/"wsl_sources.csv",result)
    return all(r["match"]==1 for r in result)


def full(root, out):
    raw = root / OLD / "runs/m-calibration/attempt-01"
    receipt = json.loads((raw / "receipt.json").read_text())
    provenance = []
    for item in receipt["raw"]:
        p = raw / item["file"]
        n,h = sha_file(p, decoded=item["codec"]=="gzip")
        assert (n,h) == (item["raw_bytes"], item["raw_sha256"]), item["file"]
        provenance.append(dict(source=str(p.relative_to(root)), stored_bytes=p.stat().st_size,
            raw_bytes=n, raw_sha256=h, receipt_match=1, codec=item["codec"]))
    for name in ("command.txt", "receipt.json", "probe_l1d_coarse.csv", "system_used.py"):
        p = raw / name
        n,h = sha_file(p)
        provenance.append(dict(source=str(p.relative_to(root)), stored_bytes=n, raw_bytes=n,
            raw_sha256=h, receipt_match="" if name != "command.txt" else int(h==rows(root/OLD/"attempts.csv")[0]["command_sha256"]),codec="identity"))
    command_hash = sha_file(raw/"command.txt")[1]
    assert command_hash == rows(root/OLD/"attempts.csv")[0]["command_sha256"]
    for rel in ((Path(INSTRUMENT)/"source-after/gem5/src/mem/cache/cache.cc"),
                (Path(INSTRUMENT)/"source-after/gem5/src/mem/cache/cache.hh"),
                (Path(TEST)/"model/mem/cache/cache.cc"),
                (Path(OLD)/"probe_driver.py")):
        n,h = sha_file(root/rel)
        provenance.append(dict(source=rel.as_posix(),stored_bytes=n,raw_bytes=n,raw_sha256=h,receipt_match="",codec="identity"))
    assert sha_file(root/INSTRUMENT/"source-after/gem5/src/mem/cache/cache.cc") == sha_file(root/TEST/"model/mem/cache/cache.cc")
    snaps, data = build_l1d(raw / "probe.jsonl.gz")
    stats, duplicates = native_stats(raw / "stats.txt.gz")
    assert sorted(stats) == [i * STEP for i in range(1,101)]
    native, omitted_zeros = [], []
    for idx, s in enumerate(snaps[1:],1):
        p = stats[idx*STEP]
        assert p.get("finalTick", s["tick"]) == s["tick"]
        for cpu in range(4):
            prefix=f"system.cpu{cpu}."
            keys=[prefix+"commitStats0.numInsts",prefix+"numCycles",
                prefix+f"dcache.ReadReq.misses::cpu{cpu}.data",
                prefix+f"dcache.ReadReq.missLatency::cpu{cpu}.data"]
            for key,index in zip(keys,(0,1,6,7)):
                if key not in p:
                    # gem5 suppresses zero vector subnames.  Independent live
                    # snapshot must confirm zero; never default a nonzero one.
                    assert s["cpu"][cpu][index] == 0, (idx,key,"missing nonzero stat")
                    omitted_zeros.append(dict(slice=idx,cpu=cpu,stat=key,snapshot_value=0))
            values=[p.get(key,0) for key in keys]
            assert values == [s["cpu"][cpu][i] for i in (0,1,6,7)], (idx,cpu,values,s["cpu"][cpu])
            native.append(dict(slice=idx,cpu=cpu,simTicks=idx*STEP,finalTick=s["tick"],
                inst=values[0],cycles=values[1],native_misses=values[2],native_wait=values[3]))
    former=rows(raw / "probe_l1d_coarse.csv")
    assert len(former)==len(data)==400
    for old,new in zip(former,data):
        for key in ("slice","cpu",*CORE):
            assert int(old[key]) == new[key], (old,new,key)
    calibration, phases=aggregate(data)
    previous=rows(root/OLD/"calibration.csv")
    for a,b in zip(calibration,previous):
        assert a["cpu"]==int(b["cpu"]) and a["targets"]==int(b["targets"]) and a["wait"]==int(b["wait"])
    run=json.loads((raw/"run.json").read_text())
    assert run["roi_start"]==START and run["roi_end"]==START+100*STEP and run["clock_period_ticks"]==1000
    assert run["mode"]=="cpu-only" and run["npu_start_ticks"]==[None,None]
    assert receipt["exit"]==0
    out.mkdir(parents=True,exist_ok=True)
    portable=out/"portable"
    portable.mkdir(exist_ok=True)
    for name in ("probe.jsonl.gz","probe_schema.json","run.json","switches.tsv","config.ini","command.txt","receipt.json"):
        (portable/name).write_bytes((raw/name).read_bytes())
    table(portable/"native_stats_extract.csv",native)
    table(out/"calibration.csv",calibration)
    table(out/"calibration_phases.csv",phases)
    table(out/"calibration_segments.csv",data)
    table(out/"stats_zero_omissions.csv",omitted_zeros,("slice","cpu","stat","snapshot_value"))
    table(out/"raw_provenance.csv",provenance)
    count,fields=hardware(root,raw,out)
    wsl_checked=wsl_sources(root,out)
    switches=[]
    with (raw/"switches.tsv").open(newline="") as f:
        for r in csv.DictReader(f,delimiter="\t"):
            switches.append({k:int(v) if v.isdigit() else v for k,v in r.items()})
    table(out/"clock_offsets.csv",switches)
    excerpts=[]
    for rel,start,end in ((Path(INSTRUMENT)/"source-after/gem5/src/mem/cache/cache.cc",701,718),
            (Path(INSTRUMENT)/"source-after/gem5/src/mem/cache/cache.cc",824,859),
            (Path(OLD)/"probe_driver.py",34,57), (Path(OLD)/"probe_driver.py",105,121)):
        text=(root/rel).read_text().splitlines()
        excerpts += [f"SOURCE {rel.as_posix()} LINES {start}-{end}\n"]
        excerpts += [f"{idx}: {text[idx-1]}\n" for idx in range(start,end+1)]
    (out/"source_excerpts.txt").write_text("".join(excerpts),encoding="utf-8")
    proof=dict(raw_checks=len(provenance),receipt_raw_files=len(receipt["raw"]),native_stats_points=100,
        duplicate_identical_stats_blocks=duplicates,probe_snapshots=101,segments=100,core_segments=400,
        native_wait_exact_core_segments=400,coarse_csv_exact_core_segments=400,stats_zero_omissions=len(omitted_zeros),hardware_cases=count,
        hardware_fields_per_case=fields,hardware_mismatches=0,cache_source_byte_identical=True,wsl_sources_checked=wsl_checked,
        calibration_compatible=True,limitations=["种子、地址布局、动态首次流式和后续相位与测试不同，作为冻结混合参考，非每输入重标定",
            "strict_early只含recvTime严格小于左界；等于左界未单列", "portable核验复核已抽取原生统计，不代表再次读全65MB stats"],
        raw_stats_bytes=sha_file(raw/"stats.txt.gz",decoded=True)[0],raw_stats_sha256=sha_file(raw/"stats.txt.gz",decoded=True)[1])
    (out/"calibration_audit.json").write_text(json.dumps(proof,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return proof


def portable(out):
    p=out/"portable"
    snaps,data=build_l1d(p/"probe.jsonl.gz")
    native=rows(p/"native_stats_extract.csv")
    assert len(native)==400
    for r in native:
        idx,cpu=int(r["slice"]),int(r["cpu"])
        s=snaps[idx]
        assert [int(r[k]) for k in ("inst","cycles","native_misses","native_wait")] == [s["cpu"][cpu][i] for i in (0,1,6,7)]
    actual,_=aggregate(data)
    expected=rows(out/"calibration.csv")
    for a,b in zip(actual,expected):
        assert all(str(a[k])==b[k] for k in a)
    return dict(portable_pass=True,core_segments=400,calibration_cores=4)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",type=Path)
    p.add_argument("--portable",action="store_true")
    args=p.parse_args()
    out=Path(__file__).resolve().parent
    if args.portable:
        proof=portable(out)
    else:
        root=(args.project or out.parents[1]).resolve()
        proof=full(root,out)
    print(json.dumps(proof,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
