"""Find the specified archived runs and extract integer statistics without gem5."""

import argparse
import configparser
import csv
import hashlib
import json
import re
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from mmap import ACCESS_READ, mmap
from pathlib import Path

from phase_reversal_stage1 import BASE, CALIBRATION, GEM5_SHA, original


PROJECT = Path(__file__).resolve().parent
STAGES = {name: PROJECT/"runs"/directory for name, directory in (
    ("1", "phase-reversal-stage1.public"), ("2", "phase-reversal-stage2.public"),
    ("3", "phase-reversal-stage3.public"), ("4A", "phase-reversal-stage4a.public"),
    ("4S", "phase-reversal-stage4a-static.public"),
)}
SLICES, STEP, WINDOW = 340, 100_000_000, 34_000_000_000
MEM = "system.mem_ctrl."
DRAM = MEM+"dram."
GLOBAL = {
    "read_bytes": DRAM+"dramBytesRead", "write_bytes": DRAM+"dramBytesWritten",
    "rd_bursts": DRAM+"readBursts", "wr_bursts": DRAM+"writeBursts",
    "rd_hits": DRAM+"readRowHits", "wr_hits": DRAM+"writeRowHits",
    "rd_queue_ticks": DRAM+"totQLat", "rd_latency_ticks": DRAM+"totMemAccLat", "rd_bus_ticks": DRAM+"totBusLat",
    "rd_retry": MEM+"numRdRetry", "wr_retry": MEM+"numWrRetry",
    "rd_accepted_bursts": MEM+"readBursts", "wr_accepted_bursts": MEM+"writeBursts",
    "rd_forwarded": MEM+"servicedByWrQ", "wr_merged": MEM+"mergedWrBursts",
    "rd_forwarded_bytes": MEM+"bytesReadWrQ", "rd_accepted_bytes": MEM+"bytesReadSys", "wr_accepted_bytes": MEM+"bytesWrittenSys",
    "rd_accepted_requests": MEM+"readReqs", "wr_accepted_requests": MEM+"writeReqs",
}
CORES = tuple(f"cpu{i}" for i in range(4))
CPU = {**{f"{core}_inst": f"system.{core}.commitStats0.numInsts" for core in CORES},
       **{f"{core}_cycles": f"system.{core}.numCycles" for core in CORES},
       **{f"{core}_wait_ticks": f"system.{core}.dcache.ReadReq.missLatency::{core}.data" for core in CORES},
       **{f"{core}_misses": f"system.{core}.dcache.ReadReq.misses::{core}.data" for core in CORES}}
DEVICES = {"isp": "stream0", "display": "stream1", "npu0": "npu0", "npu1": "npu1"}
ACTIVITY = tuple(f"system.{device}.{field}" for source, device in DEVICES.items() for field in (
    ("newRequests", "rejected", "retries", "rasterLines", "deliveredLines", "overflowLines", "underflowLines", "issuedBytes", "responseBytes")
    if source in ("isp", "display") else
    ("newRequests", "rejected", "retries", "completedTiles", "readRequests", "writeRequests", "readResponses", "writeResponses")
)) + tuple("system.dma_budget."+tail for tail in ("slots", "grants", "mediaGuardOverrides"))
REQUESTORS = {"rd_payload_bytes":"requestorReadBytes", "wr_payload_bytes":"requestorWriteBytes",
              "rd_accepted_bursts":"requestorReadAccesses", "wr_accepted_bursts":"requestorWriteAccesses",
              "rd_latency_ticks":"requestorReadTotalLat", "wr_latency_ticks":"requestorWriteTotalLat"}
Q_SAMPLE = ("rdQLenPdf", "wrQLenPdf")
RAW_NAMES = tuple((*GLOBAL.values(), *CPU.values(), *ACTIVITY))
NAMES = rb"|".join(re.escape(name.encode()) for name in RAW_NAMES)
VECTORS = rb"|".join(re.escape((MEM+name).encode()) for name in (*REQUESTORS.values(), *Q_SAMPLE))
SCAN = re.compile(rb"(?m)^(simTicks|"+NAMES+rb"|(?:"+VECTORS+rb")::[\w.\-:<>+/]+)[ \t]+(\d+)(?=[ \t\r\n])")


def check(value, message):
    if not value:
        raise ValueError(message)


def rows(path):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


def table(path, values, fields=None):
    values = list(values)
    if fields is None:
        fields = list(dict.fromkeys(key for row in values for key in row))
    temporary = path.with_suffix(path.suffix+".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(values)
    temporary.replace(path)


def digest(path):
    hashed = hashlib.sha256()
    with path.open("rb") as stream:
        while part := stream.read(8*1024*1024):
            hashed.update(part)
    return hashed.hexdigest()


def info(run):
    return json.loads((run/"run.json").read_text(encoding="utf-8"))


def relative(path):
    return str(path.relative_to(PROJECT)) if path.is_relative_to(PROJECT) else str(path)


def manifest(directory):
    return {r["case"]: r for r in rows(directory/"manifest.csv")}


def discover(batch):
    found, bases = [], {}
    swapped = manifest(STAGES["2"])
    swapped_base = Path(swapped["swapped-baseline-34ms"]["run"])
    swapped_cal = Path(swapped["swapped-calibration-2ms"]["run"])
    for stage, directory in STAGES.items():
        index = manifest(directory)
        selected = 0
        for outcome in rows(directory/"results.csv"):
            case = outcome["case"]
            if stage == "1" and case[0] not in "AB":
                continue
            selected += 1
            calibration, base = CALIBRATION, BASE
            if stage == "2" and outcome["layout"] == "original":
                run = original(outcome["phase"],outcome["policy"])
            else:
                entry = index[case]
                check(entry["status"] == "complete", f"Run not complete: {case}")
                run = Path(entry["run"])
                if stage == "2":
                    calibration, base = swapped_cal, swapped_base
                if stage in ("4A","4S"):
                    calibration, base = (Path(entry[k]) for k in ("calibration","baseline"))
            base_case = base.parent.name if base.name.startswith("attempt-") else base.name
            check(base_case not in bases or bases[base_case] == base, f"Conflicting name for IPC base {base_case}")
            bases[base_case] = base
            found.append(dict(stage=stage,case=case,run=relative(run),baseline_case=base_case,calibration=relative(calibration),
                              archived_results=relative(directory/"results.csv")))
        check(selected == {"1":8,"2":8,"3":12,"4A":32,"4S":36}[stage], f"Unexpected Stage {stage} population: {selected}")
    found += [dict(stage="base",case=name,run=relative(base),baseline_case=name,calibration="",archived_results="")
              for name,base in bases.items()]
    check(len({row["run"] for row in found}) == len(found) and len(bases) == 10, "Unexpected duplicated path or IPC base count")
    table(batch/"input_plan.csv",found)
    return found


def hardware(path):
    params = configparser.ConfigParser(interpolation=None,strict=True)
    params.read(path/"config.ini",encoding="utf-8")
    ctrl,dram = params["system.mem_ctrl"],params["system.mem_ctrl.dram"]
    check(ctrl["type"] == "MemCtrl" and dram["type"] == "DRAMInterface" and
          [s for s in params.sections() if params[s].get("type") == "MemCtrl"] == ["system.mem_ctrl"], f"Wrong MemCtrl topology: {path}")
    sizes = {k:int(dram[k]) for k in ("device_bus_width","burst_length","devices_per_rank","ranks_per_channel","banks_per_rank",
                                       "read_buffer_size","write_buffer_size")}
    burst_bytes = sizes["device_bus_width"]*sizes["burst_length"]*sizes["devices_per_rank"]//8
    check(burst_bytes == params["system"].getint("cache_line_size") == 64 and params["system.membus"]["type"] == "CoherentXBar" and
          all(params[f"system.{c}"]["type"] == "BaseO3CPU" for c in CORES),f"Altered CPU, cache line or memory bus: {path}")
    return dict(cpu=params["system.cpu0"]["type"],burst_bytes=burst_bytes,dram_clock_ps=dram["tCK"],
                memory_ctrl_port=ctrl["port"],cache_port=params["system.l2cache"]["mem_side"],
                addr_mapping=dram["addr_mapping"],**sizes)


def counter_data(path, base):
    required = {"simTicks",*GLOBAL.values(),*CPU.values(),*(() if base else ACTIVITY)}
    with path.open("rb") as stream, mmap(stream.fileno(),0,access=ACCESS_READ) as buf:
        fingerprint = hashlib.sha256(buf).hexdigest()
        identified, duplicates, block = {},0,None
        for part in SCAN.finditer(buf):
            key,value = part[1].decode(),int(part[2])
            if key == "simTicks":
                if block is not None:
                    duplicates += store_snapshot(identified,block,required,path)
                block = {key:value}
            else:
                check(block is not None and key not in block,f"Bad snapshot or duplicated key: {path}/{key}")
                block[key] = value
        check(block is not None, f"No snapshots read: {path}")
        duplicates += store_snapshot(identified,block,required,path)
        check(list(identified) == list(range(STEP,WINDOW+1,STEP)),f"Unexpected active ROI slices: {path}")
        names = sorted({name for b in identified.values() for name in b if name not in RAW_NAMES and name != "simTicks"})
        return fingerprint,duplicates,[{**{name:0 for name in names},**snap} for snap in identified.values()]


def store_snapshot(snapshots, block, required, path):
    tick = block["simTicks"]
    check(required.issubset(block),f"Missing fields in {path}, simTicks={tick}: {sorted(required-block.keys())}")
    duplicate = tick in snapshots
    check(not duplicate or block == snapshots[tick],f"Same-tick integer snapshots diverged: {path}/{tick}")
    snapshots[tick] = block
    return duplicate


def collect(batch, entry):
    run = PROJECT/entry["run"]
    stage,case = (entry[k] for k in ("stage","case"))
    receipt = batch/"cache"/f"{stage}--{case}.json"
    check((run/"status.txt").read_text(encoding="utf-8").strip() == "exit_code=0",f"Failed original run: {run}")
    data = info(run)
    check(data["roi_slices"] == SLICES and data["ticks_per_second"] == 10**12 and data["roi_end"]-data["roi_start"] == WINDOW and
          data["cpu_count"] == 4 and data["clock_period_ticks"] == 1000 and data["mode"] == ("cpu-only" if stage == "base" else "performance"),
          f"Unexpected original ROI: {run}")
    stats = run/"stats.txt"
    state = stats.stat()
    if receipt.is_file():
        cached = json.loads(receipt.read_text(encoding="utf-8"))["receipt"]
        if (cached["stats_bytes"],cached["stats_mtime_ns"],cached["run"]) == (state.st_size,state.st_mtime_ns,entry["run"]):
            return "cached"
    chip = hardware(run)
    sha, duplicates, raw = counter_data(stats,stage=="base")
    commands = (run/"command.txt").read_text(encoding="utf-8").strip()
    before, after = (run/f"{s}.txt" for s in ("started","ended"))
    binaries = [Path(sh.split("gem5.opt")[0]+"gem5.opt") for sh in [commands] if "gem5.opt" in sh]
    check(len(binaries)==1 and binaries[0].is_file(),f"Cannot resolve producing simulator for {case}")
    evidence = dict(**entry,stats_path=relative(stats),stats_bytes=state.st_size,stats_mtime_ns=state.st_mtime_ns,stats_sha256=sha,
                    config_sha256=digest(run/"config.ini"),run_json_sha256=digest(run/"run.json"),command_sha256=digest(run/"command.txt"),
                    simulator=binaries[0].as_posix(),same_tick_duplicate_dumps=duplicates,roi_start=data["roi_start"],roi_end=data["roi_end"],
                    started=before.read_text().strip() if before.is_file() else "",ended=after.read_text().strip() if after.is_file() else "",
                    stats_modified=datetime.fromtimestamp(state.st_mtime).astimezone().isoformat(timespec="seconds"),command=commands,**chip)
    check(stats.stat().st_mtime_ns == state.st_mtime_ns and stats.stat().st_size == state.st_size,f"Original stats changed during read: {stats}")
    scratch = receipt.with_suffix(".tmp")
    scratch.write_text(json.dumps(dict(receipt=evidence,stats=raw),separators=(",",":")),encoding="utf-8")
    scratch.replace(receipt)
    return "read"


def scan(batch,jobs):
    (batch/"cache").mkdir(exist_ok=True)
    entries = discover(batch)
    failed = []
    with ProcessPoolExecutor(max_workers=jobs) as workers:
        futures = {workers.submit(collect,batch,entry):entry for entry in entries}
        for i,task in enumerate(as_completed(futures),1):
            entry=futures[task]
            try:
                print(i,entry["stage"],entry["case"],task.result(),flush=True)
            except Exception as exc:
                failed.append(dict(**entry,error=str(exc)))
                print("FAILED",entry["case"],exc,flush=True)
    table(batch/"scan_failures.csv",failed,("stage","case","run","baseline_case","calibration","archived_results","error"))
    check(not failed,f"Inspect {batch/'scan_failures.csv'}")
    evidence = [json.loads((batch/"cache"/f"{r['stage']}--{r['case']}.json").read_text(encoding="utf-8"))["receipt"] for r in entries]
    sims = {r["simulator"]:digest(Path(r["simulator"])) for r in evidence}
    check(set(sims.values()) == {GEM5_SHA}, f"Unexpected reference binaries: {sims}")
    table(batch/"raw_provenance.csv",[dict(**r,simulator_sha256=sims[r["simulator"]]) for r in evidence])
    print("INPUTS",dict(Counter(r["stage"] for r in evidence)),flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("batch",nargs="?",type=Path)
    parser.add_argument("--jobs",type=int,default=4)
    args=parser.parse_args()
    path = args.batch.resolve() if args.batch else Path(tempfile.mkdtemp(prefix="phase-reversal-memctrl-evidence.",dir=PROJECT/"runs"))
    check(path.parent == PROJECT/"runs" and path.name.startswith("phase-reversal-memctrl-evidence."),"Choose an independent evidence batch")
    check(1<=args.jobs<=8,"Use a bounded number of offline workers")
    print(f"BATCH {path}",flush=True)
    scan(path,args.jobs)
