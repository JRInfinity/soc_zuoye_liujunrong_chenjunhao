"""Project the existing Stage 2D summaries without scanning gem5 stats again."""

import argparse
from collections import defaultdict
from pathlib import Path

from memctrl_evidence_scan import PROJECT, STAGES, check, rows, table
from stage2f_thresholds import EVIDENCE_2D, key, now, split_files


IDENTITY=("stage","case","baseline_case")
NAMES={"cpu0_rd":("cpu0.data","rd"),"cpu1_rd":("cpu1.data","rd"),"cpu2_rd":("cpu2.data","rd"),"cpu3_rd":("cpu3.data","rd"),
       "npu0_rd":("npu0","rd"),"npu1_rd":("npu1","rd"),"display_rd":("stream1","rd"),
       "wb_wr":("writebacks","wr"),"npu0_wr":("npu0","wr"),"npu1_wr":("npu1","wr"),"isp_wr":("stream0","wr")}
SOURCE_FIELDS={"bytes":"payload_bytes","accepted":"accepted_bursts","lat_ticks":"latency_ticks"}
INGRESS=("rd_accepted_bursts","wr_accepted_bursts","rd_accepted_bytes","wr_accepted_bytes","rd_pending_delta","wr_pending_delta",
         "rd_start_min","rd_start_max","wr_start_min","wr_start_max","rd_end_min","rd_end_max","wr_end_min","wr_end_max",
         "rd_enqueue_samples","wr_enqueue_samples","rd_enqueue_depth_sum","wr_enqueue_depth_sum",
         "cpu0_wait_ns","cpu1_wait_ns","cpu2_wait_ns","cpu3_wait_ns")


def require_one(records,case):
    same=[r for r in records if r["case"]==case]
    check(len(same)==1,f"Expected one source for {case}")
    return same[0]


def first_slice(batch,full,provenance):
    checked=[]
    pairs=(("2","original-original-rt","conservation.csv"),("3","confirm1-original-rt","conservation_details.csv"))
    for stage,case,proof_name in pairs:
        path=EVIDENCE_2D/"analysis"/stage/case/"increments_100us.csv"
        raw=rows(path)[0]
        source_proof=require_one(rows(STAGES[stage]/proof_name),case)
        archived=rows(STAGES[stage]/"analysis"/case/"increments_100us.csv")[0]
        nominal=full[stage,case]
        manifest=provenance[stage,case]
        check(raw["slice"]==archived["slice"]=="1" and int(raw["end_tick"])-100_000_000==int(manifest["roi_start"]),f"Misaligned first sample {case}")
        selected=("read_bytes","write_bytes","rd_bursts","wr_bursts","rd_accepted_bursts","wr_accepted_bursts","rd_accepted_bytes","wr_accepted_bytes",
                  "rd_forwarded","wr_merged","rd_pending_delta","wr_pending_delta","rd_retry","wr_retry","rd_queue_ticks","rd_den","rd_latency_ticks")
        values={k:raw[k] for k in selected}
        for direction in ("rd","wr"):
            delta=int(raw[f"{direction}_pending_delta"])
            bounds={f"{direction}_start_{side}":int(nominal[f"{direction}_start_{side}"]) for side in ("min","max")}
            values.update(bounds)
            values.update({f"{direction}_end_{side}":bounds[f"{direction}_start_{side}"]+delta for side in ("min","max")})
        for device in ("isp","display","npu0","npu1"):
            for state in ("inflight","retain"):
                values[f"{device}_{state}_start"]=source_proof[f"{device}_{state}_start"]
                values[f"{device}_{state}_end"]=archived[f"{device}_{state}_end"]
        values.update(dma_slots=raw["dma_budget.slots"],dma_grants=raw["dma_budget.grants"],first_gate_tick=archived["first_slot_tick"])
        checked.append(dict(stage=stage,case=case,slice=1,start_tick=manifest["roi_start"],end_tick=raw["end_tick"],**values,
                            source_projection=str(path.relative_to(PROJECT)),raw_stats_sha256=manifest["stats_sha256"]))
    excluded=("stage","case","source_projection","raw_stats_sha256")
    row,other=({k:v for k,v in r.items() if k not in excluded} for r in checked)
    check(row==other,"First read/write or device boundary differs between Stage 2 and 3")
    table(batch/"first100us_confirm1_original_rt.csv",[dict(**r,observed_equal=1) for r in checked])


def project(batch):
    index = rows(EVIDENCE_2D/"full_window.csv")
    full={key(r):r for r in rows(EVIDENCE_2D/"windows.csv") if r["window"]=="full34"}
    provenance={key(r):r for r in rows(EVIDENCE_2D/"raw_provenance.csv")}
    requestors=defaultdict(dict)
    for row in rows(EVIDENCE_2D/"requestors_34ms.csv"):
        group=requestors[key(row)]
        check(row["requestor"] not in group,f"Duplicated requestor {key(row)}/{row['requestor']}")
        group[row["requestor"]]=row
    check(len(index)==len(full)==len(provenance)==len(requestors)==106 and {key(r) for r in index}==set(full)==set(provenance)==set(requestors),
          "The 2D archived tables do not identify the same 106 windows")
    sources,ingress,other,reconciled=[],[],[],[]
    known=set(NAMES.values())
    extras=set()
    for top in index:
        id_=key(top)
        w,p,participants=full[id_],provenance[id_],requestors[id_]
        labels={k:w[k] for k in IDENTITY}
        check(w["baseline_case"]==p["baseline_case"] and all(r["baseline_case"]==w["baseline_case"] for r in participants.values()),
              f"Baseline label differs for {id_}")
        raw=PROJECT/p["stats_path"]
        check(raw==PROJECT/p["run"]/"stats.txt" and raw.stat().st_size==int(p["stats_bytes"]) and
              raw.stat().st_mtime_ns==int(p["stats_mtime_ns"]) and len(bytes.fromhex(p["stats_sha256"]))==32,
              f"Raw path or identity differs from 2D receipt: {id_}")
        receipts={}
        for direction,word in (("rd","read"),("wr","write")):
            aggregate={suffix:sum(int(r[f"{direction}_{metric}"]) for r in participants.values()) for suffix,metric in SOURCE_FIELDS.items()}
            check(aggregate["accepted"]==int(w[f"{direction}_accepted_bursts"]) and aggregate["bytes"]==int(top[f"{word}_bytes"])==
                  int(w[f"{word}_bytes"])==int(w[f"{direction}_bursts"])*int(p["burst_bytes"]),f"Directional totals differ {id_}/{direction}")
            if direction=="rd":
                check(aggregate["lat_ticks"]==int(w["rd_latency_ticks"]),f"Read latency does not reconcile {id_}")
            scheduled=int(w[f"{direction}_bursts"])
            delta=aggregate["accepted"]-scheduled
            removed=int(w["rd_forwarded" if direction=="rd" else "wr_merged"])
            check(delta-removed==int(w[f"{direction}_pending_delta"]),f"The queue start/end delta differs {id_}/{direction}")
            receipts.update({f"{direction}_{k}":v for k,v in dict(requestor_bytes=aggregate["bytes"],requestor_accepted=aggregate["accepted"],
                requestor_lat_ticks=aggregate["lat_ticks"],scheduled_bursts=scheduled,accepted_minus_scheduled=delta,
                accepted_bytes_minus_scheduled=int(w[f"{direction}_accepted_bytes"])-aggregate["bytes"],
                forward_or_merge=removed,pending_delta=int(w[f"{direction}_pending_delta"])).items()})
        source=labels.copy()
        for group,(requestor,direction) in NAMES.items():
            record=participants.get(requestor,{})
            source.update({group+"_"+suffix:record.get(f"{direction}_{metric}","") for suffix,metric in SOURCE_FIELDS.items()})
        for requestor,r in participants.items():
            for direction in ("rd","wr"):
                values={suffix:r[f"{direction}_{metric}"] for suffix,metric in SOURCE_FIELDS.items()}
                if (requestor,direction) not in known and any(int(v) for v in values.values()):
                    extras.add((requestor,direction))
                    other.append(dict(**labels,requestor=requestor,direction=direction,**values))
        sources.append(source)
        ingress.append(dict(**labels,**{k:w[k] for k in INGRESS},stats_sha256=p["stats_sha256"],stats_bytes=p["stats_bytes"]))
        reconciled.append(dict(**labels,**receipts,stats_path=p["stats_path"],stats_size_and_mtime_match=1,stats_sha256_2d=p["stats_sha256"]))
    if extras:
        by_case={(key(r),r["requestor"],r["direction"]):r for r in other}
        for item in sources:
            for tag,direction in sorted(extras):
                record=by_case.get((key(item),tag,direction),{})
                item.update({f"other_{tag}_{direction}_{suffix}":record.get(suffix,"") for suffix in SOURCE_FIELDS})
    table(batch/"sources.csv",sources)
    table(batch/"ingress.csv",ingress)
    table(batch/"additional_requestors.csv",other,(*IDENTITY,"requestor","direction",*SOURCE_FIELDS))
    table(batch/"source_reconciliation.csv",reconciled)
    split_files(batch,"sources",sources,24)
    split_files(batch,"ingress",ingress,24)
    first_slice(batch,full,provenance)
    print(now(),f"Projected {len(sources)} original 2D windows in order, other requestor-direction entries: {len(other)}",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("batch",type=Path)
    args=p.parse_args()
    batch=args.batch.resolve()
    check(batch.parent==PROJECT/"runs" and batch.name.startswith("phase-reversal-stage2f."),"Choose an independent Stage 2F batch")
    project(batch)
