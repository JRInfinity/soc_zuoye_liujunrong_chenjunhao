#!/usr/bin/env python3
"""SOC54B independent engineering reader. Never launches gem5.

python3 engineering/verify_engineering.py run RUN/attempt-01
python3 engineering/verify_engineering.py batch
python3 engineering/verify_engineering.py binary
Only this engineering directory is written; all past and run originals read-only.
"""
from pathlib import Path
import argparse
import configparser
import csv
import gzip
import hashlib
import json
import re
from datetime import datetime,timezone

HERE=Path(__file__).resolve().parent
BATCH=HERE.parent
PROJECT=BATCH.parent
OLD=PROJECT/"5.1-5.2"
PROFILE={"e75O":25,"e75OS500":25,"e75SDn":33,"e75HDn":40}
STEP=100_000_000
EPOCH=25_000_000_000
CORE_KEYS=("tick","cpu","npu","stream","gate","memory","banks","evict")

def sha(path):
    h=hashlib.sha256();n=0
    with path.open("rb") as f:
        for b in iter(lambda:f.read(4*1024*1024),b""):h.update(b);n+=len(b)
    return n,h.hexdigest()
def load(path):return json.loads(path.read_text())
def csvrows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def table(path,rows,fields=None):
    rows=list(rows);path.parent.mkdir(parents=True,exist_ok=True)
    fields=fields or list(rows[0])
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fields,lineterminator="\n");w.writeheader();w.writerows(rows)
def cfg(path):
    c=configparser.ConfigParser(interpolation=None,strict=False);c.optionxform=str
    c.read(path,encoding="utf-8");return c
def raw_path(run,name):
    for p in (run/name,run/(name+".gz")):
        if p.is_file():return p
    raise FileNotFoundError(run/name)
def text(run,name):
    p=raw_path(run,name);op=gzip.open if p.suffix==".gz" else open
    with op(p,"rt",encoding="utf-8") as f:return f.read()
def points(run):
    p=raw_path(run,"probe.jsonl");op=gzip.open if p.suffix==".gz" else open
    out=[]
    with op(p,"rt",encoding="utf-8") as f:
        for line in f:
            r=json.loads(line)
            if (r["tick"]-EPOCH)%STEP==0:out.append(r)
    return out
def profile(receipt):
    for key in sorted(PROFILE,key=len,reverse=True):
        if receipt.get("input")==key or receipt["case"].startswith(key+"-"):return key
    raise ValueError(("unknown profile",receipt.get("input"),receipt["case"]))
def resolve_binary(value):
    p=Path(value)
    if p.is_file():return p
    for root in (BATCH,OLD):
        candidate=root/"inputs"/p.name
        if candidate.is_file():return candidate
    raise FileNotFoundError(value)
def decode(pa):return pa>>17,(pa>>16)&1,(pa>>13)&7,pa&8191
def arg(argv,flag):
    i=len(argv)-1-argv[::-1].index(flag)
    return argv[i+1]

def hardware(new,old):
    sections=[s for s in old.sections() if re.fullmatch(r"system.cpu[0-3](?:\.(?:dcache|icache))?",s)]
    sections += ["system.clk_domain","system.l2cache","system.l2bus","system.membus","system.mem_ctrl","system.mem_ctrl.dram"]
    n=0
    for section in sections:
        for key,val in old[section].items():
            assert new[section].get(key)==val,(section,key,val,new[section].get(key));n+=1
    assert new["system"]["cache_line_size"]=="64" and new["system"]["mem_mode"]=="timing"
    assert new["system.dma_budget"]["real_time"]=="true"
    assert new["system.dma_budget"]["dynamic"]=="false"
    assert new["system.dma_budget"]["npu_round_robin"]=="false" and new["system.dma_budget"]["media_guard_tail"]=="0"
    for i in (0,1):
        np=new[f"system.npu{i}"];s=new[f"system.stream{i}"]
        assert [np[k] for k in ("compute_cycles","output_ring_tiles","reserved_pages","max_in_flight")]==["256","64","17","8"]
        assert [s[k] for k in ("fps","width","height","pixel_bytes","buffer_lines")]==["75","1920","1080","3","3"]
    return n

def binary():
    expected_file=PROJECT/"5.3B/build_source/gem5.sha256"
    expected,path=expected_file.read_text().strip().split(None,1)
    actual=Path((BATCH/"new_binary.txt").read_text().strip())
    assert str(actual)==path.strip()
    n,h=sha(actual)
    row=dict(binary=str(actual),bytes=n,sha256=h,expected_sha256=expected,match=int(h==expected),checked_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    table(HERE/"binary_proof.csv",[row]);assert row["match"]
    return row

def timing_checks(run,receipt,info,pp,T,u,out):
    argv=receipt["argv"];k=int(arg(argv,"--pulse-k")) if "--pulse-k" in argv else 0
    step=int(arg(argv,"--pulse-step")) if "--pulse-step" in argv else 0
    assert (k==0 and step==0) or (5<=k and k+1<=info["roi_slices"] and step in (-1,1))
    openings=[json.loads(s) for s in text(run,"openings.jsonl").splitlines() if s]
    assert len(openings)==info["roi_slices"]
    rows=[]
    for expected_idx,(idx,events) in enumerate(openings,1):
        assert idx==expected_idx
        if u:
            assert not events;continue
        assert 4<=len(events)<=64
        left=pp[idx-1]["tick"];pending=pp[idx-1]["gate"][4]
        assert events[0][0]==pending and pending>left
        wanted=T+(step if idx==k+1 else 0)
        for j,e in enumerate(events):
            at,next_due,p,slots,grants,*source=e
            assert left<at<left+5_000_000 and p==wanted and next_due==at+p*1000
            assert slots==pp[idx-1]["gate"][6]+j+1
            if j:assert at==events[j-1][1] and grants-events[j-1][4] in (0,1)
        rows.append(dict(slice=idx,first_pending=pending,first_executed=events[0][0],period=wanted,
            samples=len(events),last_tick=events[-1][0],next_due=events[-1][1],preserved_pending=1))
    decisions=[json.loads(s) for s in text(run,"switch_control.jsonl").splitlines() if s]
    assert len(decisions)==(2 if k and not u else 0)
    changes=[]
    for index,(t,before,after) in enumerate(decisions):
        assert t==(k+index)*100 and before==pp[k+index]["gate"]
        expected=before.copy();expected[5]=T+step if index==0 else T
        assert after==expected
        changes.append(dict(t_us=t,old_period=before[5],new_period=after[5],pending_before=before[4],pending_after=after[4],same_other_fields=1))
    bins=[json.loads(s) for s in text(run,"bins.jsonl").splitlines() if s]
    expected=list(range(1,info["roi_slices"]+1)) if not k else list(range(k+1,min(k+5,info["roi_slices"])+1))
    if u:expected=[]
    assert [b[0] for b in bins]==expected
    binrows=[]
    for idx,marks in bins:
        assert len(marks)==200 and all(len(m)==2 for m in marks)
        previous=[n[2] for n in pp[idx-1]["npu"]]
        for m in marks:assert all(y>=x for x,y in zip(previous,m));previous=m
        assert marks[-1]==[n[2] for n in pp[idx]["npu"]]
        binrows.append(dict(slice=idx,bins=200,width_ps=500000,first0=marks[0][0],first1=marks[0][1],last0=marks[-1][0],last1=marks[-1][1],endpoint_match=1))
    table(out/"opening_proof.csv",rows,("slice","first_pending","first_executed","period","samples","last_tick","next_due","preserved_pending"))
    table(out/"period_changes.csv",changes,("t_us","old_period","new_period","pending_before","pending_after","same_other_fields"))
    table(out/"bin_proof.csv",binrows,("slice","bins","width_ps","first0","first1","last0","last1","endpoint_match"))
    return k,step,len(rows),len(binrows)

def inspect(run):
    run=run.resolve();r=load(run/"receipt.json");info=load(run/"run.json");mp=load(run/"mapping.json")
    assert r["exit"]==0 and r["archive"]=="verified"
    pr=profile(r);T=PROFILE[pr];u=info["mode"]=="cpu-only"
    reference=OLD/"runs"/(pr+("-cpu-only" if u else f"-fixed{T}"))/"attempt-01"
    oldr=load(reference/"receipt.json");oldinfo=load(reference/"run.json");oldmap=load(reference/"mapping.json")
    assert mp==oldmap,(pr,"mapping differs from exact frozen source case")
    assert r["argv"][0]==oldr["argv"][0]==(BATCH/"new_binary.txt").read_text().strip()
    c=cfg(run/"config.ini");fields=hardware(c,cfg(reference/"config.ini"))
    assert int(c["system.dma_budget"]["period_cycles"])==int(arg(r["argv"],"--budget-period"))
    assert int(c["system.dma_budget"]["period_cycles"])==(int(oldinfo["budget_period"]) if u else T)
    assert "--feedback-baseline" not in r["argv"] and "--budget-track" not in r["argv"]
    assert not info.get("feedback") and not info.get("replay_periods") and info.get("mapping_probe","")==""
    for key in ("binaries","workbegin","workbegin_ticks","cpu_count","npu_count","memory_channels","clock_period_ticks","ticks_per_second","dynamic_phase_us","dynamic_epoch_ns","blind_first_cpu3_us","mapping_layout","first_dma_bases"):
        assert info.get(key)==oldinfo.get(key),(pr,key,info.get(key),oldinfo.get(key))
    assert info["roi_start"]==EPOCH and info["roi_end"]==EPOCH+info["roi_slices"]*STEP
    assert info["npu_start_ticks"]==oldinfo["npu_start_ticks"]
    programs=[]
    manifest=csvrows(OLD/"run_inputs.csv")
    for cpu,(current,previous) in enumerate(zip(info["binaries"],oldinfo["binaries"])):
        actual=resolve_binary(current);prior=OLD/"inputs"/Path(previous).name
        assert prior.is_file(),("missing frozen ELF copy",prior)
        expected=next(x for x in manifest if x["copy"]==prior.relative_to(OLD).as_posix())
        assert sha(prior)==(int(expected["bytes"]),expected["sha256"])
        assert actual.read_bytes()==prior.read_bytes()
        n,h=sha(actual);programs.append(dict(cpu=cpu,actual_path=current,read_path=str(actual),bytes=n,sha256=h,
            source_path=previous,frozen_copy=prior.relative_to(PROJECT).as_posix(),expected_sha256=expected["sha256"],match=1))
    for flag,name in (("--input","matrices.in.bin"),("--input-second","matrices1.in.bin")):
        p=Path(arg(r["argv"],flag))
        if not p.exists():p=BATCH/"model/input"/name
        assert p.read_bytes()==(OLD/"model/input"/name).read_bytes()
    all_pages=[p for group in mp["npu_pages"] for p in group]+mp["cpu_pages"]
    assert len(set(all_pages))==len(all_pages) and all(p%4096==0 for p in all_pages)
    log=text(run,"simulation.log");observed={}
    for name,base,seq in re.findall(r"NPU_DMA_ACTIVE name=(\S+) base=(\d+) pages=([\d,]+)",log):
        observed[name]=[int(x) for x in seq.split(",") if x];assert observed[name][0]==int(base)
    if mp["layout"]!="off":
        for i in (0,1):assert observed[f"system.npu{i}"]==mp["npu_pages"][i]
        assert mp["cached"] and mp["cpu_va"]==0x60000000 and len(mp["cpu_pages"])==1024
    else:
        regions=re.findall(r"NPU_DMA_REGION base=(\d+) bytes=(\d+) name=(\S+)",log)
        assert len(regions)==2
        for base,size,name in regions:
            i=int(name[-1]);assert int(base)==mp["npu_pages"][i][0] and int(size)==17*4096
    for base,size,name in re.findall(r"STREAM_DMA_REGION base=(\d+) bytes=(\d+) name=(\S+)",log):
        assert all(not(int(base)<=p<int(base)+int(size)) for p in all_pages),(name,"video alias")
    requests=0
    for line in log.splitlines():
        if not line.startswith("NPU_REQUEST "):continue
        q=dict(x.split("=",1) for x in line.split()[1:]);i=int(q["source"][-1]);tile=int(q["tile"]);slot=int(q["slot"]);j=int(q["line"])
        offset=64*j if q["kind"]=="weight" else 256*(1+slot)+64*j if q["kind"]=="input" else 1024*(1+tile%64)+64*j
        assert int(q["addr"])==mp["npu_pages"][i][offset//4096]+offset%4096
        requests+=1
    pp=points(run);assert len(pp)==info["roi_slices"]+1
    assert [p["tick"] for p in pp]==[EPOCH+i*STEP for i in range(len(pp))]
    out=HERE/"run_audits"/r["case"]/run.name
    k,delta,opening_windows,bin_windows=timing_checks(run,r,info,pp,T,u,out)
    transactions=[]
    for idx,(a,b) in enumerate(zip(pp,pp[1:]),1):
        assert a["gate"][1:3]==b["gate"][1:3]==[0,0],(idx,"additional gate or borrow")
        assert a.get("after",[0,0])==b.get("after",[0,0])==[0,0]
        periods={a["gate"][5],b["gate"][5]};assert periods<=({oldinfo["budget_period"]} if u else {T-1,T,T+1})
        g=[y-x for x,y in zip(a["gate"],b["gate"])];assert g[9]==sum(g[14:18])==0
        assert g[6]==g[7]+g[8] and g[7]==sum(g[18:22])
        for cpu in range(4):
            assert b["cpu"][cpu][1]-a["cpu"][cpu][1]==100000
            assert b["cpu"][cpu][3]==b["cpu"][cpu][7]
        counts=[]
        for i in (0,1):
            x,y=a["npu"][i],b["npu"][i];new=y[5]-x[5];acc=y[6]+y[7]-x[6]-x[7];resp=y[8]+y[9]-x[8]-x[9]
            assert new-acc==y[1]-x[1] and acc-resp==y[0]-x[0] and new==g[18+i]
            counts.append(new)
        for i in (0,1):
            x,y=a["stream"][i],b["stream"][i];new=y[13]-x[13];acc=y[5]-x[5];resp=y[6]-x[6]
            assert new*64-acc==y[12]-x[12] and acc-resp==y[11]-x[11] and new==g[20+i]
            counts.append(new)
        transactions.append(dict(slice=idx,period=a["gate"][5],slots=g[6],grants=g[7],npu0_requests=counts[0],npu1_requests=counts[1],isp_requests=counts[2],display_requests=counts[3],match=1))
    oldpp=points(reference);limit=min(len(pp),len(oldpp));changes=[]
    for idx,(a,b) in enumerate(zip(oldpp[:limit],pp[:limit])):
        for key in CORE_KEYS:
            if a[key]!=b[key]:changes.append(dict(snapshot=idx,key=key))
    hold=u or r.get("mode") in ("hold",f"fixed{T}") or "-hold" in r["case"]
    assert all(pp[0][k]==oldpp[0][k] for k in CORE_KEYS),(pr,"initial state differs from frozen source")
    if k:
        for idx in range(k+1):assert all(pp[idx][key]==oldpp[idx][key] for key in CORE_KEYS),(pr,idx,"pulse prefix differs")
    regression=dict(case=r["case"],reference=reference.relative_to(PROJECT).as_posix(),strict_hold_or_u=int(hold),
        compared_snapshots=limit,differences=len(changes),first_difference="" if not changes else json.dumps(changes[0],separators=(",",":")),match=int(not changes) if hold else "pulse_expected_to_differ")
    table(out/"programs.csv",programs);table(out/"transport_100us.csv",transactions);table(out/"regression.csv",[regression])
    result=dict(case=r["case"],attempt=run.name,profile=pr,source_case=reference.parent.name,mode=r.get("mode",""),
        run=run.relative_to(BATCH).as_posix(),config_sha256=sha(run/"config.ini")[1],mapping_sha256=sha(run/"mapping.json")[1],
        hardware_fields=fields,same_mapping=1,programs_match=1,actual_request_records=requests,slices=len(transactions),
        no_extra_gate=1,start_tick=pp[0]["tick"],end_tick=pp[-1]["tick"],source_transport_match=1,
        pulse_k=k,pulse_delta=delta,opening_windows=opening_windows,bin_windows=bin_windows,pulse_prefix_match=1,
        strict_regression=int(hold),regression_differences=len(changes),regression_match=int(not changes) if hold else "NA",pass_engineering=int(not hold or not changes))
    table(out/"summary.csv",[result]);return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("mode",choices=("binary","run","batch"));p.add_argument("run",nargs="?",type=Path);a=p.parse_args()
    if a.mode=="binary":result=binary()
    elif a.mode=="run":
        assert a.run;result=inspect(a.run)
    else:
        rows=[];errors=[]
        for path in sorted((BATCH/"runs").glob("*/*/receipt.json")):
            try:
                r=load(path)
                if r.get("exit")==0 and r.get("archive")=="verified":rows.append(inspect(path.parent))
            except Exception as exc:errors.append(dict(run=path.parent.relative_to(BATCH).as_posix(),error=repr(exc)))
        table(HERE/"batch_engineering.csv",rows,list(rows[0]) if rows else ("case",));table(HERE/"batch_errors.csv",errors,("run","error"))
        result=dict(runs_checked=len(rows),errors=errors,strict_regression_failures=sum(r["pass_engineering"]==0 for r in rows))
    print(json.dumps(result,indent=2))
    if result.get("errors") or result.get("strict_regression_failures") or result.get("pass_engineering")==0:raise SystemExit(1)
if __name__=="__main__":main()
