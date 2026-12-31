"""Read instantiated hardware, actual workload arguments and bank matrices."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import configparser
import json
from pathlib import Path
import re
import shlex

from audit_originals import HERE, ROOT, SPECS, records, write, choose, launch_row, rel, frozen_launches
from reproduce import sha

FIELDS = ("cpu_count cpu_types cpu_clock_ps l1i_bytes l1d_bytes line_bytes l2_bytes shared_l2 "
          "channels mem_bytes dram_type addr_mapping ranks banks_per_rank row_buffer_size "
          "dram_tck_ps dram_tcl_ps dram_trcd_ps dram_trp_ps dram_tras_ps dram_tburst_ps "
          "dram_read_queue dram_write_queue npu_count cycles0 cycles1 ring0 ring1 "
          "flight0 flight1 reserved0 reserved1 media_count isp_fps display_fps "
          "isp_lines display_lines media_width media_height rt initial_period "
          "effective_policy feedback cap sampling_us roi_us").split()

def joined(entries,field):
    return "|".join(x.get(field,"") for x in entries)

def cfg(path):
    result=configparser.ConfigParser(interpolation=None,strict=False, delimiters=("=",))
    result.optionxform=str
    with path.open(encoding="utf-8") as stream:
        result.read_file(stream)
    return result

def mode_groups(spec,summary):
    roles={}
    for row in summary:
        key=row["case"]
        if spec["stage"]=="44A" and row.get("origin","") not in ("","new","fresh","local","actual","run") and not (ROOT/spec["batch"]/"runs"/key).is_dir():
            continue
        roles[key]=row
    return roles

def load_one(item):
    spec,case,attempt,folder,row,summary=item
    stage=spec["stage"]
    mode=choose(summary,"mode","role","arm","kind") or choose(row,"mode","role","kind")
    group="support"
    if choose(row,"accepted","selected")!="1":
        group="excluded"
    elif mode.lower() in ("cpu-only","baseline","u","cpu_only") or row.get("kind")=="baseline":
        group="cpu-only"
    elif summary:
        if stage=="43A" and ("regression" in case or "smoke" in case):
            group="support"
        else:
            group="mixed"
    p=folder/"config.ini"
    if not p.is_file():
        return [stage,case,attempt,group,mode,rel(folder),"","missing",*[""]*len(FIELDS)]
    r=folder/"run.json"
    run=json.loads(r.read_text()) if r.is_file() else {}
    c=cfg(p)
    cmd=folder/"command.txt"
    argv=shlex.split(cmd.read_text()) if cmd.is_file() else []
    args={}
    dup=Counter()
    for i,v in enumerate(argv):
        if v.startswith("--"):
            if "=" in v:
                k,value=v.split("=",1)
            else:
                k=v
                value=argv[i+1] if i+1<len(argv) and not argv[i+1].startswith("--") else ""
            args[k]=value
            dup[k]+=1
    sec=lambda key:c[key] if key in c else {}
    sys=sec("system")
    cpus=[sec(k) for k in sorted(c) if re.fullmatch(r"system\.cpu(?:[0-9]+)?",k)]
    npu=[sec(k) for k in sorted(c) if re.fullmatch(r"system\.npu(?:[0-9]+)?",k)]
    streams=[sec(k) for k in sorted(c) if re.fullmatch(r"system\.stream(?:[0-9]+)?",k)]
    isp=next((x for x in streams if x.get("read")=="false"),{})
    display=next((x for x in streams if x.get("read")=="true"),{})
    l2=sec("system.l2cache")
    drams=[sec(k) for k in sorted(c) if re.fullmatch(r"system\.mem_ctrl[0-9]*\.dram",k)]
    dram=drams[0] if drams else {}
    dm=sec("system.dma_budget")
    clocks="|".join(sec(cpu.get("clk_domain","")).get("clock","") for cpu in cpus)
    l1i="|".join(sec(k).get("size","") for k in sorted(c) if re.fullmatch(r"system\.cpu[0-9]*\.icache",k))
    l1d="|".join(sec(k).get("size","") for k in sorted(c) if re.fullmatch(r"system\.cpu[0-9]*\.dcache",k))
    total_mem=0
    for part in sys.get("mem_ranges","").split():
        lo,hi=part.split(":",1)
        total_mem+=int(hi)-int(lo)
    n0=(npu+[{},{}])[0]
    n1=(npu+[{},{}])[1]
    roi=(run["roi_end"]-run["roi_start"])/1e6 if isinstance(run.get("roi_end"),int) and isinstance(run.get("roi_start"),int) else ""
    vals=(len(cpus),joined(cpus,"type"),clocks,l1i,l1d,sys.get("cache_line_size",""),l2.get("size",""),
          int(bool(l2) and len(cpus)>1 and "system.l2bus" in c),len(drams) if drams else "",
          total_mem or "", *(dram.get(k,"") for k in
          ("type","addr_mapping","ranks_per_channel","banks_per_rank","device_rowbuffer_size",
           "tCK","tCL","tRCD","tRP","tRAS","tBURST","read_buffer_size","write_buffer_size")),
          len(npu),n0.get("compute_cycles",""),n1.get("compute_cycles",""),
          n0.get("output_ring_tiles",""),n1.get("output_ring_tiles",""),
          n0.get("max_in_flight",""),n1.get("max_in_flight",""),
          n0.get("reserved_pages",""),n1.get("reserved_pages",""),
          len(streams),isp.get("fps",""),display.get("fps",""),isp.get("buffer_lines",""),
          display.get("buffer_lines",""),isp.get("width",""),isp.get("height",""),
          dm.get("real_time",""),dm.get("period_cycles",""),run.get("dma_policy",args.get("--dma-policy","")),
          int(bool(run.get("feedback"))) if "feedback" in run else "",args.get("--feedback-max-period",""),
          run.get("feedback_sample_us",args.get("--feedback-sample-us","")),roi)
    assert len(vals)==len(FIELDS)
    notes=[]
    for i,n in enumerate(npu[:2]):
        k="--compute-cycles"+("-second" if i else "")
        if args.get(k) and args[k]!=n.get("compute_cycles"):
            notes.append(k)
    if run.get("cpu_count",len(cpus))!=len(cpus):
        notes.append("cpu_count")
    if run.get("memory_channels",len(drams))!=len(drams):
        notes.append("memory_channels")
    if run.get("budget_period") is not None and dm.get("period_cycles") and str(run["budget_period"])!=dm["period_cycles"]:
        notes.append("initial_period")
    if args.get("--stream-fps") and streams and any(s.get("fps")!=args["--stream-fps"] for s in streams):
        notes.append("fps")
    if run.get("dma_policy") and args.get("--dma-policy") and run["dma_policy"]!=args["--dma-policy"]:
        notes.append("dma_policy")
    if group=="mixed":
        mapping=dict(zip(FIELDS,vals))
        for field,value in {"cpu_count":4,"cpu_clock_ps":"1000|1000|1000|1000","line_bytes":"64",
                            "channels":1,"npu_count":2,"cycles0":"256","cycles1":"256",
                            "ring0":"64","ring1":"64","flight0":"8","flight1":"8",
                            "media_count":2,"rt":"true","isp_lines":"3","display_lines":"3"}.items():
            if mapping[field]!=value:
                notes.append(f"{field}={mapping[field]}")
    return [stage,case,attempt,group,mode,rel(folder),
            "|".join(k for k in sorted(dup) if dup[k]>1),";".join(notes),*vals]

def banks():
    batch=ROOT / SPECS[-1]["batch"]
    selected=[r for r in records(batch/"mapping_service.csv") if r["case"].endswith("-fixed28")]
    counts=defaultdict(lambda:[0]*16)
    for row in records(batch/"dram_banks_full.csv"):
        case,src=row["case"],row["source"]
        if not case.endswith("-fixed28") or src not in {"cpu0.data","cpu2.data","npu0","npu1"}:
            continue
        if src.startswith("cpu") and row["rw"]!="R":
            continue
        counts[case,src][int(row["rank"])*8+int(row["bank"])]+=int(row["scheduled"])
    fields="case,source,actual,expected_banks,scheduled,outside".split(",")
    assert len(selected)==len(counts)==80
    assert len({r["case"] for r in selected})==20
    for row in selected:
        vec=counts[row["case"],row["source"]]
        assert vec==list(map(int,row["actual"].split("|")))
        assert sum(vec)==int(row["scheduled"])
        if row["expected_banks"]:
            expected=set(map(int,row["expected_banks"].split("|")))
            assert sum(value for i,value in enumerate(vec) if i not in expected)==int(row["outside"])
        else:
            assert not row["outside"]
    write(HERE/"fixed28_banks.csv",fields,([r[k] for k in fields] for r in selected))

def main():
    items=[]
    core_results=[]
    for spec in SPECS:
        stage=spec["stage"]
        batch=ROOT/spec["batch"]
        summary=list(records(batch/"summary.csv"))
        roles=mode_groups(spec,summary)
        role_col=next((c for c in ("quality_pass","joint_pass") if c in summary[0]),"")
        mixed=[r for r in summary if choose(r,"mode","arm","role","kind").lower() not in
               ("cpu-only","baseline","u","cpu_only","regression","smoke")]
        cpu=[r for r in summary if r not in mixed]
        core_results.append((stage,len(summary),len(mixed),len(cpu),
          sum(str(r.get(role_col)).lower() in ("1","true") for r in mixed) if role_col else "",
          sum(int(r.get("isp_loss") or 0)>0 or int(r.get("display_loss") or 0)>0 for r in mixed),
          role_col))
        for row in frozen_launches(spec):
            _,case,attempt,folder,_=launch_row(row,spec)
            items.append((spec,case,attempt,folder,row,roles.get(case,{})))
    with ThreadPoolExecutor(5) as workers:
        results=list(workers.map(load_one,items))
    header="stage case attempt group mode run repeated_argv_flags notes".split()+FIELDS
    write(HERE/"hardware_runs.csv",header,results)
    group=Counter(tuple(r[i] for i in (0,3,7,*range(8,len(header)))) for r in results)
    write(HERE/"hardware_groups.csv",[header[i] for i in (0,3,7,*range(8,len(header)))]+["runs"],
          ((*k,count) for k,count in sorted(group.items(),key=lambda x:tuple(map(str,x[0])))))
    audit=[]
    for spec in SPECS:
        stage=spec["stage"]
        data=[dict(zip(header,r)) for r in results if r[0]==stage]
        mixed=[r for r in data if r["group"]=="mixed"]
        def values(col):
            return "/".join(sorted(set(str(r[col]) for r in mixed)))
        audit.append((stage,len(data),len(mixed),sum(r["group"]=="cpu-only" for r in data),
                      sum(r["group"]=="support" for r in data),sum(r["group"]=="excluded" for r in data),
                      sum(r["notes"]=="missing" for r in data),sum(bool(r["notes"]) for r in mixed),
                      values("cpu_count"),values("cpu_clock_ps"),values("line_bytes"),values("l2_bytes"),
                      values("channels"),values("cycles0"),values("cycles1"),values("ring0"),values("ring1"),
                      values("flight0"),values("flight1"),values("isp_fps"),values("display_fps"),
                      values("rt"),values("initial_period"),values("roi_us")))
    write(HERE/"hardware_audit.csv","stage,runs,main_mixed,cpu_only,support,excluded,config_missing,mixed_notes,cores,clock_ps,line_bytes,l2_bytes,channels,cycles0,cycles1,ring0,ring1,flight0,flight1,isp_fps,display_fps,rt,period,roi_us",audit)
    write(HERE/"core_summary.csv","stage,summary_rows,mixed_rows,baseline_or_support_rows,joint_pass,media_loss_cases,pass_field",core_results)
    banks()
    print("hardware",len(results),"config rows; bank matrix",80)

if __name__=="__main__":
    main()
