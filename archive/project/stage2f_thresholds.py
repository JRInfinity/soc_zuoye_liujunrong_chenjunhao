"""Reproduce historical IPC checks, then compare the exact integer threshold."""

import argparse
import math
import re
from collections import Counter, defaultdict
from datetime import datetime
from functools import lru_cache
from mmap import ACCESS_READ, mmap
from pathlib import Path

from media_crossover_report import configuration
from media_order_cross_metrics import same_cpu_pair
from memctrl_evidence_scan import CORES, PROJECT, STAGES, check, digest, info, relative, rows, table
from phase_reversal_stage1 import BASE
from phase_reversal_stage2_metrics import validate_hardware


EVIDENCE_2D = PROJECT/"runs/phase-reversal-memctrl-evidence.public"
ORDER = {"1":14,"2":8,"3":12,"4A":32,"4S":36,"4B":8,"1B":20,"4C":48,"1C":4,"3B":49,"4E":16}
DIRECTORIES = STAGES | {tag:PROJECT/"runs"/name for tag,name in (
    ("4B","phase-reversal-stage4b.public"), ("1B","phase-reversal-common-warmup.public"),
    ("4C","phase-reversal-stage4c-full.public"), ("1C","phase-reversal-stage1c.public"),
    ("3B","phase-reversal-stage3b.public"), ("4E","phase-reversal-stage4e.public"),
)}
STEP = 100_000_000
CPU_FIELDS = tuple(f"{name}_{field}" for name in CORES for field in ("inst","cycles"))
ARCHIVE_FIELDS = tuple(key for c in CORES for key in (f"system.{c}.commitStats0.numInsts",f"system.{c}.numCycles"))
MEDIA = ("system.stream0.overflowLines","system.stream1.underflowLines")
RAW_KEYS = (*ARCHIVE_FIELDS,*MEDIA,"simTicks")
PATTERN = re.compile(rb"(?m)^("+rb"|".join(re.escape(k.encode()) for k in RAW_KEYS)+rb")[ \t]+(\d+)(?=[ \t\r\n])")
SUMMARY = ("stage","case","segments","old_low_slices","old_low_core_slices","low_slices","low_core_slices","low0","low1",
           "low2","low3","equal_core_slices","pass_before","pass_after","low_mask")


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def key(row):
    return row["stage"],row["case"]


def select_columns(row, columns):
    return {k:row[k] for k in columns}


def split_files(batch,stem,entries,n,fields=None):
    for part,offset in enumerate(range(0,len(entries),n),1):
        path=batch/f"{stem}-part{part}.csv"
        table(path,entries[offset:offset+n],fields)
        check(len(path.read_text(encoding="utf-8"))<=13000,f"Terminal CSV exceeds 13000 characters: {path}")


@lru_cache(maxsize=None)
def source_hash(path):
    return digest(path)


def raw_counts(run):
    blocks = {}
    with (run/"stats.txt").open("rb") as stream, mmap(stream.fileno(),0,access=ACCESS_READ) as data:
        for m in PATTERN.finditer(data):
            stat,value = m[1].decode(),int(m[2])
            if stat=="simTicks":
                block={}
                blocks[value]=block
            block[stat]=value
    return list(blocks.values())


def extract_counts(run,path,format_,meta):
    items=raw_counts(run) if format_=="raw_stats" else rows(path)
    check(len(items)==meta["roi_slices"],f"Bad integer source sample count {path}")
    prior = (0,)*8
    out, losses = [],[]
    for number,row in enumerate(items,1):
        tick=meta["roi_start"]+number*STEP
        tick_field = "end_tick" if format_=="2D_increments" else "absolute_tick"
        if tick_field in row:
            check(int(row[tick_field])==tick,f"Invalid tick {path}/{number}")
        if "simTicks" in row:
            check(int(row["simTicks"])==number*STEP,f"Invalid ROI sample tick: {path}/{number}")
        if "slice" in row:
            check(int(row["slice"])==number,f"Wrong slice order: {path}/{number}")
        if format_=="2D_increments":
            counts=tuple(int(row[k]) for k in CPU_FIELDS)
            loss=tuple(int(row.get(k.removeprefix("system.")) or 0) for k in MEDIA)
        else:
            absolute=tuple(int(row[k]) for k in ARCHIVE_FIELDS)
            counts=tuple(a-b for a,b in zip(absolute,prior,strict=True))
            prior=absolute
            loss=tuple(int(row.get(k,0)) for k in MEDIA)
        check(all(a>0 for a in counts[::2]) and all(c==100000 for c in counts[1::2]), f"Inactive or altered CPU clock: {path}/{number}")
        out.append(counts)
        losses.append(loss)
    totals=tuple(map(sum,zip(*losses,strict=True))) if format_=="2D_increments" else losses[-1]
    check(meta["roi_end"]==meta["roi_start"]+len(out)*STEP,f"Snapshot length and effective ROI differ: {path}")
    return out,totals


def input_kind(stage,case,run,use_2d):
    tested = [(EVIDENCE_2D/"analysis"/stage/case/"increments_100us.csv","2D_increments")] if use_2d else []
    archive=(DIRECTORIES[stage]/"analysis"/case/"absolute_100us.csv") if stage in DIRECTORIES else run/"absolute_100us.csv"
    tested += [(archive,"archived_cumulative"),(run/"absolute_100us.csv","archived_cumulative")]
    return next(((p,k) for p,k in tested if p.is_file()),(run/"stats.txt","raw_stats"))


def provenance(run,path,kind,meta,prior,stem):
    stats=run/"stats.txt"
    length=stats.stat().st_size
    check(not prior or (prior["stats_path"]==relative(stats) and int(prior["stats_bytes"])==length and
                        int(prior["stats_mtime_ns"])==stats.stat().st_mtime_ns and prior["run_json_sha256"]==source_hash(run/"run.json")),
          f"2D provenance mismatch: {run}")
    cmd=(run/"command.txt").read_text(encoding="utf-8").strip()
    return {stem+k:v for k,v in dict(run=relative(run),integer_file=relative(path),integer_kind=kind,integer_bytes=path.stat().st_size,
            integer_sha256=source_hash(path),stats_path=relative(stats),stats_bytes=length,
            raw_stats_sha256=(prior["stats_sha256"] if prior else source_hash(stats) if kind=="raw_stats" else ""),
            run_json_sha256=source_hash(run/"run.json"),config_sha256=source_hash(run/"config.ini"),
            command_sha256=source_hash(run/"command.txt"),command=cmd,roi_start=meta["roi_start"],roi_end=meta["roi_end"],
            committed_elf_paths="|".join(meta["binaries"]),
            committed_elf_sha256="|".join(source_hash(Path(name)) for name in meta["binaries"])).items()}


def collect(batch):
    lookup2d={key(r):r for r in rows(EVIDENCE_2D/"raw_provenance.csv")}
    base2d={r["run"]:r for (stage,_),r in lookup2d.items() if stage=="base"}
    counts,bases,pairs,old = [],{},{},[]
    for stage,expected in ORDER.items():
        location=DIRECTORIES[stage]
        cases=rows(location/"results.csv")
        if stage=="4B":
            cases=[r for r in cases if r["window"]=="full68"]
        manifest={r["case"]:r for r in rows(location/"manifest.csv")}
        check(len(cases)==len({r["case"] for r in cases})==expected,f"Wrong {stage} population")
        for r in cases:
            case=r["case"]
            prior=lookup2d.get((stage,case))
            item=manifest.get(case,{})
            check(prior or item.get("status")=="complete",f"Missing original run {stage}/{case}")
            run=PROJECT/(prior["run"] if prior else item["run"])
            check((run/"status.txt").read_text(encoding="utf-8").strip()=="exit_code=0",f"Run did not exit cleanly: {run}")
            if prior:
                if item:
                    check(Path(item["run"])==run,f"2D alias changed: {stage}/{case}")
                base=PROJECT/next(z["run"] for z in base2d.values() if z["case"]==prior["baseline_case"])
                check(not item.get("baseline") or Path(item["baseline"])==base,f"Changed 2D denominator: {stage}/{case}")
            elif stage=="4B":
                base=Path(manifest["cpu-only"]["run"])
            else:
                base=Path(item["baseline"]) if item.get("baseline") else BASE
            if base not in bases:
                base_meta=info(base)
                base_old=base2d.get(relative(base))
                base_name=base_old["case"] if base_old else "stage4b-cpu-only-68ms"
                if base_old:
                    base_path,base_kind=input_kind("base",base_name,base,True)
                else:
                    check(stage=="4B",f"No paired 2D control for {base}")
                    base_path,base_kind=input_kind("4B","cpu-only",base,False)
                base_counts,base_loss=extract_counts(base,base_path,base_kind,base_meta)
                check(base_loss==(0,0) and base_meta["mode"]=="cpu-only",f"CPU-only baseline has video activity: {base}")
                bases[base]=(base_name,base_meta,base_counts,provenance(base,base_path,base_kind,base_meta,base_old,"base_"))
            baseline,base_data,base_cpu,base_sources=bases[base]
            data=info(run)
            n=680 if stage=="4B" else 340
            check(data["mode"]=="performance" and data["cpu_count"]==4 and data["roi_slices"]==n==len(base_cpu) and
                  same_cpu_pair(data,base_data) and data["roi_end"]==base_data["roi_end"] and
                  data["ticks_per_second"]==base_data["ticks_per_second"]==10**12,f"Paired ELF, core or ROI differs {stage}/{case}")
            validate_hardware(configuration(run),configuration(base))
            path,kind=input_kind(stage,case,run,bool(prior))
            values,losses=extract_counts(run,path,kind,data)
            check(losses==(int(r["isp_loss"]),int(r["display_loss"])),f"Archived media counters differ {stage}/{case}: {losses}")
            identity=dict(stage=stage,case=case,baseline_case=baseline)
            pairs[stage,case]=dict(**identity,segments=n,started=item.get("started") or (prior or {}).get("started",""),
                                  ended=item.get("ended") or (prior or {}).get("ended",""),
                                  **provenance(run,path,kind,data,prior,"mixed_"),**base_sources)
            counts.extend(dict(**identity,slice=i,end_tick=data["roi_start"]+i*STEP,**dict(zip(CPU_FIELDS,value,strict=True)))
                          for i,value in enumerate(values,1))
            old.append(dict(stage=stage,**r))
            print(now(),stage,case,kind,flush=True)
    check(len(old)==247 and len(bases)==11,"Wrong complete population")
    for name in ("windows","ipc_parts"):
        table(batch/f"stage4b_{name}_input.csv",rows(DIRECTORIES["4B"]/f"{name}.csv"))
    table(batch/"mixed_integers.csv",counts)
    table(batch/"baseline_integers.csv",[dict(baseline_case=name,slice=i,end_tick=metadata["roi_start"]+i*STEP,**dict(zip(CPU_FIELDS,value,strict=True)))
          for name,metadata,series,_ in bases.values() for i,value in enumerate(series,1)])
    table(batch/"case_pairing.csv",pairs.values())
    table(batch/"historic_results.csv",old)
    table(batch/"historic_inputs_sha256.csv",[dict(stage=stage,**{f"{name}_sha256":source_hash(directory/f"{name}.csv")
          for name in ("results","manifest")},folder=relative(directory)) for stage,directory in DIRECTORIES.items()])


def integer_series(path,index):
    out=defaultdict(list)
    for row in rows(path):
        value=tuple(int(row[k]) for k in CPU_FIELDS)
        series=out[index(row)]
        check(int(row["slice"])==len(series)+1 and all(a>0 for a in value[::2]) and all(c==100_000 for c in value[1::2]),f"Invalid thin integer input: {path}")
        series.append(value)
    return out


def cpu_values(a,b,cpu):
    x,y = (part[2*cpu:2*cpu+2] for part in (a,b))
    inst,cycles=x
    base_inst,base_cycles=y
    sign=10*inst*base_cycles-9*base_inst*cycles
    historical=(inst/cycles)/(base_inst/base_cycles)
    return sign,historical,dict(inst=inst,cycles=cycles,base_inst=base_inst,base_cycles=base_cycles)


def examine(stage,case,a,b,legacy,offset=0):
    losses=(int(legacy["isp_loss"]),int(legacy["display_loss"]))
    check(len(a)==len(b) and a,f"Unpaired integer slices {stage}/{case}")
    earlier,new,equals,differences,worst=[],[],[],[],math.inf
    for i,(x,y) in enumerate(zip(a,b,strict=True),1+offset):
        values=[cpu_values(x,y,cpu) for cpu in range(4)]
        old_mask=sum(1<<j for j,(_,f,_) in enumerate(values) if f<.90)
        new_mask=sum(1<<j for j,(sign,_,_) in enumerate(values) if sign<0)
        earlier.append(old_mask)
        new.append(new_mask)
        worst=min(worst,*[f for _,f,_ in values])
        for cpu,(sign,raw,record) in enumerate(values):
            bit=1<<cpu
            if sign==0:
                item=dict(stage=stage,case=case,slice=i,cpu=cpu,**record,old_mask=f"{old_mask:x}",new_mask=f"{new_mask:x}",
                          other_core_already_low=int(bool(new_mask&~bit)),old_ratio=raw)
                equals.append(item)
                if (old_mask&bit)!=(new_mask&bit):
                    differences.append(item)
            else:
                check((old_mask&bit)==(new_mask&bit),f"Non-equal short threshold difference in {case}/{i}/{cpu}: {record}")
    old_short=(sum(bool(v) for v in earlier),sum(v.bit_count() for v in earlier))
    check(old_short==(int(legacy["low_slices"]),int(legacy["low_core_slices"])) and math.isclose(worst,float(legacy["worst_slice_ipc"]),rel_tol=1e-13),
          f"Archived short thresholds do not reproduce: {stage}/{case} {old_short}")
    totals_a,totals_b=(tuple(map(sum,zip(*part,strict=True))) for part in (a,b))
    totals=[cpu_values(totals_a,totals_b,cpu) for cpu in range(4)]
    for i,(_,historical,_) in enumerate(totals):
        check(math.isclose(historical,float(legacy[f"cpu{i}_ratio"]),rel_tol=1e-13),f"Archived full IPC does not reproduce: {stage}/{case}/{i}")
    before=int(not any(losses) and all(f>=.90 for _,f,_ in totals))
    after=int(not any(losses) and all(sign>=0 for sign,_,_ in totals))
    check(before==int(legacy["passes"]),f"Historic joint gate does not reproduce: {stage}/{case}")
    result=dict(stage=stage,case=case,segments=len(a),old_low_slices=old_short[0],old_low_core_slices=old_short[1],
                low_slices=sum(bool(v) for v in new),low_core_slices=sum(v.bit_count() for v in new),
                **{f"low{i}":sum(bool(v&(1<<i)) for v in new) for i in range(4)},equal_core_slices=len(equals),
                pass_before=before,pass_after=after,low_mask="".join(f"{n:x}" for n in new))
    parts=[dict(stage=stage,case=case,cpu=i,**record,old_ratio=f,exact_sign=sign,isp_loss=losses[0],display_loss=losses[1],
                pass_before=before,pass_after=after) for i,(sign,f,record) in enumerate(totals)]
    return result,"".join(f"{o:x}" for o in earlier),equals,differences,parts


def verify_long(batch, mixed, base):
    archived={(r["case"],r["window"]):r for r in rows(batch/"stage4b_windows_input.csv")}
    integers={(r["case"],r["window"]):r for r in rows(batch/"stage4b_ipc_parts_input.csv")}
    newbase=base["stage4b-cpu-only-68ms"]
    check(newbase[:340]==base["baseline-f75-c0-cpu-only-w34000"],"68 ms CPU-only prefix differs from 34 ms counterpart")
    result=[]
    for (stage,case),active in mixed.items():
        if stage!="4B":
            continue
        check(active[:340]==mixed["3",case],f"68 ms mixed prefix differs {case}")
        for start,stop,window in ((0,680,"full68"),(0,340,"first34"),(340,680,"last34")):
            group=[active[start:stop],newbase[start:stop]]
            for name,piece in zip((case,"cpu-only"),group,strict=True):
                old=integers[name,window]
                check(tuple(int(old[k]) for k in CPU_FIELDS)==tuple(map(sum,zip(*piece,strict=True))),f"4B window integer split does not reproduce {name}/{window}")
            row,*_=examine(stage,case,*group,archived[case,window],offset=start)
            result.append(dict(window=window,begin_slice=start+1,end_slice=stop,baseline="stage4b-cpu-only-68ms",baseline_prefix_exact=1,mixed_prefix_exact=1,
                               **{k:v for k,v in row.items() if k!="low_mask"}))
    table(batch/"stage4b_window_checks.csv",result)


def recompute(batch):
    mixed=integer_series(batch/"mixed_integers.csv",key)
    base=integer_series(batch/"baseline_integers.csv",lambda r:r["baseline_case"])
    old=rows(batch/"historic_results.csv")
    pairing={key(r):r for r in rows(batch/"case_pairing.csv")}
    check(list(mixed)==list(pairing)==[key(r) for r in old] and Counter(r["stage"] for r in old)==ORDER,"Historic case ordering or population differs")
    metrics,historical,equalities,changes,endpoint=[],[],[],[],[]
    for row in old:
        stage,case=key(row)
        pair=pairing[stage,case]
        a,b=mixed[stage,case],base[pair["baseline_case"]]
        check(len(a)==int(pair["segments"])==len(b),f"Pairing segment count changed for {case}")
        summary,old_mask,eq,diff,totals=examine(stage,case,a,b,row)
        metrics.append(summary)
        historical.append(dict(stage=stage,case=case,baseline_case=pair["baseline_case"],old_float_mask=old_mask,
                               old_low_slices=summary["old_low_slices"],old_low_core_slices=summary["old_low_core_slices"],historic_float_matches=1))
        equalities.extend(eq)
        changes.extend(diff)
        endpoint.extend(totals)
    table(batch/"thresholds.csv",metrics,SUMMARY)
    split_files(batch,"thresholds",metrics,20,SUMMARY)
    table(batch/"historical_float.csv",historical)
    table(batch/"threshold_equalities.csv",equalities)
    table(batch/"threshold_differences.csv",changes)
    table(batch/"whole_window_cores.csv",endpoint)
    receipt=[]
    for stage in ORDER:
        group=[r for r in metrics if r["stage"]==stage]
        denom=Counter(pairing[key(r)]["baseline_case"] for r in group)
        receipt.append(dict(stage=stage,runs=len(group),slices=sum(r["segments"] for r in group),
                            historic_reproduced=len(group),baseline_cases="|".join(f"{k}:{n}" for k,n in denom.items()),
                            equal_core_slices=sum(r["equal_core_slices"] for r in group),
                            changed_core_slices=sum(r["old_low_core_slices"]-r["low_core_slices"] for r in group),
                            changed_low_slices=sum(r["old_low_slices"]-r["low_slices"] for r in group),
                            cases_with_changed_core_slices=sum(r["old_low_core_slices"]!=r["low_core_slices"] for r in group),
                            cases_with_changed_low_slices=sum(r["old_low_slices"]!=r["low_slices"] for r in group),
                            pass_before=sum(r["pass_before"] for r in group),pass_after=sum(r["pass_after"] for r in group),
                            pass_changed=sum(r["pass_before"]!=r["pass_after"] for r in group)))
    table(batch/"stage_threshold_audit.csv",receipt)
    verify_long(batch,mixed,base)
    print(now(),f"Verified {len(metrics)} primary cases, {len(changes)} floating bit differences; four-core full-window IPC and media gates audited",flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    parser.add_argument("--recompute",action="store_true",help="Read only the batch's saved thin tables")
    args=parser.parse_args()
    batch=args.batch.resolve()
    check(batch.parent==PROJECT/"runs" and batch.name.startswith("phase-reversal-stage2f."),"Choose an independent Stage 2F batch")
    if not args.recompute:
        collect(batch)
    recompute(batch)
