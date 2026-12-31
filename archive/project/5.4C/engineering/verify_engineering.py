#!/usr/bin/env python3
"""SOC54C original readers only; no gem5/control imports or launches.

python3 engineering/verify_engineering.py run PATH/attempt-01
python3 engineering/verify_engineering.py batch
python3 engineering/verify_engineering.py sources
python3 engineering/verify_engineering.py binary
"""
from pathlib import Path
from datetime import datetime,timezone
import argparse
import csv
import gzip
import hashlib
import json
import re
import base

HERE=Path(__file__).resolve().parent
BATCH=HERE.parent
PROJECT=BATCH.parent
A=PROJECT/"5.4A"
B=PROJECT/"5.3B"
FROZEN=PROJECT/"5.1-5.2"
LAYOUTS={"B1024_000","B768_256","B512_512","B256_768","B000_1024"}
MODES={"cpu-only","fixed42","fixed40","fixed39","p40","p39","s40","s39","ps40","ps39","pm40","pm39"}
KEYS=("tick","cpu","npu","stream","gate","memory","banks","evict")
EPOCH=25_000_000_000
STEP=100_000_000
US=1_000_000

def sha(path):
    h=hashlib.sha256();n=0
    with path.open("rb") as f:
        for b in iter(lambda:f.read(4*1024*1024),b""):n+=len(b);h.update(b)
    return n,h.hexdigest()
def load(path):return json.loads(path.read_text())
def csvrows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def table(path,rows,fields=None):return base.write(path,rows,fields)
def raw(run,name):
    for p in (run/name,run/(name+".gz")):
        if p.is_file():return p
    raise FileNotFoundError(run/name)
def lines(run,name):
    p=raw(run,name);op=gzip.open if p.suffix==".gz" else open
    with op(p,"rt",encoding="utf-8") as f:
        for line in f:
            if line.strip():yield json.loads(line)
def points(run):
    pp=list(lines(run,"probe.jsonl"))
    return [p for p in pp if (p["tick"]-EPOCH)%STEP==0]
def done(run):
    return (run/"receipt.json").is_file() and load(run/"receipt.json").get("exit")==0 and load(run/"receipt.json").get("archive")=="verified"
def physical(p):return {k:p[k] for k in KEYS}
def resolve_program(path):
    p=Path(path)
    if p.is_file():return p
    for root in (BATCH,FROZEN):
        f=root/"inputs"/p.name
        if f.is_file():return f
    raise FileNotFoundError(path)

def binary():
    record=PROJECT/"5.3B/build_source/gem5.sha256"
    expected,path=record.read_text().strip().split(None,1)
    current=Path((BATCH/"new_binary.txt").read_text().strip());assert str(current)==path.strip()
    n,h=sha(current)
    row=dict(path=str(current),bytes=n,sha256=h,expected_sha256=expected,match=int(h==expected),checked_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    table(HERE/"binary_proof.csv",[row]);assert row["match"];return row

def sources():
    rows=[]
    for p in sorted((BATCH/"model").rglob("*")):
        if not p.is_file() or p.suffix not in (".cc",".hh",".py",".bin") or p.name=="check_isolation.py":continue
        rel=p.relative_to(BATCH);reference=FROZEN/rel
        assert reference.is_file() and p.read_bytes()==reference.read_bytes(),rel
        n,h=sha(p);rows.append(dict(path=rel.as_posix(),bytes=n,sha256=h,reference=reference.relative_to(PROJECT).as_posix(),match=1))
    table(HERE/"source_proof.csv",rows);return dict(files=len(rows),match=1)

def command_clock(run,pp,mode,initial,out):
    P=mode.startswith("p");S=mode.startswith(("s","ps","pm"))
    permitted={initial,initial+1} if S else {initial}
    decisions=list(lines(run,"switch_control.jsonl"));previous=-1;open_s=None;changes=[]
    for t,before,after in decisions:
        assert t>=previous and before[0]==after[0]==EPOCH+t*US;previous=t
        assert len(before)==len(after)==22
        assert all(x==y for i,(x,y) in enumerate(zip(before,after)) if i not in (1,5))
        assert before[2]==after[2]==0 and before[4]==after[4]
        assert before[1] in (0,1,2) and after[1] in (0,1,2)
        assert before[5] in permitted and after[5] in permitted
        if not P:assert before[1]==after[1]==0
        if before[1]!=after[1]:
            if after[1]:assert t%20==0 and after[1]==1<<((t//20)%2)
            else:assert t%20==4 or t%100==0
        if before[5]!=after[5]:
            assert S and t%100==0 and 500<=t<=(pp[-1]["tick"]-EPOCH)//US
            if after[5]==initial+1:assert open_s is None;open_s=t
            else:assert open_s is not None and t==open_s+100;open_s=None
        changes.append(dict(t_us=t,mask_before=before[1],mask_after=after[1],period_before=before[5],period_after=after[5],pending_before=before[4],pending_after=after[4],same_other_fields=1))
    if open_s is not None:assert open_s+100==(pp[-1]["tick"]-EPOCH)//US
    opening=list(lines(run,"openings.jsonl"));assert len(opening)==len(pp)-1
    op=[]
    for idx,(window,events) in enumerate(opening,1):
        assert window==idx
        if mode=="cpu-only":assert not events;continue
        assert len(events)==4
        assert events[0][0]==pp[idx-1]["gate"][4]
        for j,event in enumerate(events):
            assert len(event)==22 and pp[idx-1]["tick"]<event[0]<=pp[idx]["tick"]
            assert event[5]==pp[idx-1]["after_period"] and event[1]==pp[idx-1]["after"][0]
            assert event[4]==event[0]+event[5]*1000
            assert event[6]==pp[idx-1]["gate"][6]+j+1
            if j:assert event[0]==events[j-1][4]
        op.append(dict(slice=idx,previous_pending=pp[idx-1]["gate"][4],first_tick=events[0][0],period=events[0][5],mask=events[0][1],samples=4,match=1))
    blocked=[]
    for window,before,after in lines(run,"first_block.jsonl"):
        assert P and before[1] in (1,2) and before[2]==0
        assert after[0]==before[4] and EPOCH+window*US<after[0]<=EPOCH+(window+100)*US
        assert after[4]==after[0]+after[5]*1000 and before[5]==after[5]
        assert after[6]==before[6]+1 and after[7]==before[7] and after[9]==before[9]+1
        assert after[8]==before[8] and after[18:22]==before[18:22]
        assert sum(after[14:16])-sum(before[14:16])==1
        blocked.append(dict(window_begin_us=window,tick=after[0],mask=before[1],period=after[5],forced_idle_increment=1,match=1))
    table(out/"clock_commands.csv",changes,("t_us","mask_before","mask_after","period_before","period_after","pending_before","pending_after","same_other_fields"))
    table(out/"actual_openings.csv",op,("slice","previous_pending","first_tick","period","mask","samples","match"))
    table(out/"actual_blocks.csv",blocked,("window_begin_us","tick","mask","period","forced_idle_increment","match"))
    return len(decisions),len(op),len(blocked)

def inspect(run):
    run=run.resolve();receipt=load(run/"receipt.json");info=load(run/"run.json");mapping=load(run/"mapping.json")
    mode=receipt["mode"];layout=mapping["layout"]
    assert mode in MODES and layout in LAYOUTS and done(run)
    summary=base.inspect_engineering(run)
    reference=B/"runs"/f"e75{layout}-cpu-only/attempt-01"
    oldinfo=load(reference/"run.json")
    assert mapping==load(reference/"mapping.json")
    assert receipt["argv"][0]==(BATCH/"new_binary.txt").read_text().strip()==load(reference/"receipt.json")["argv"][0]
    for key in ("binaries","workbegin","workbegin_ticks","cpu_count","npu_count","memory_channels","dynamic_phase_us","dynamic_epoch_ns","blind_first_cpu3_us","mapping_layout","first_dma_bases"):
        assert info.get(key)==oldinfo.get(key),(key,info.get(key),oldinfo.get(key))
    manifest=csvrows(FROZEN/"run_inputs.csv");programs=[]
    for cpu,name in enumerate(info["binaries"]):
        p=resolve_program(name);copy=FROZEN/"inputs"/Path(name).name
        row=next(r for r in manifest if r["copy"]==copy.relative_to(FROZEN).as_posix())
        assert sha(copy)==(int(row["bytes"]),row["sha256"]) and p.read_bytes()==copy.read_bytes()
        programs.append(dict(cpu=cpu,path=name,sha256=sha(p)[1],expected_sha256=row["sha256"],match=1))
    assert info["roi_start"]==EPOCH and info["roi_end"]==EPOCH+info["roi_slices"]*STEP
    assert info["clock_period_ticks"]==1000 and info["ticks_per_second"]==10**12
    assert not info.get("feedback") and not info.get("replay_periods")
    assert "--feedback-baseline" not in receipt["argv"] and "--budget-track" not in receipt["argv"]
    initial=24 if mode=="cpu-only" else int(mode[-2:])
    assert info["budget_period"]==initial
    assert info["npu_start_ticks"]==([None,None] if mode=="cpu-only" else [24_950_000_000]*2)
    pp=points(run);assert len(pp)==info["roi_slices"]+1
    assert [p["tick"] for p in pp]==[EPOCH+i*STEP for i in range(len(pp))]
    assert load(run/"probe_schema.json")["interval"]=="(begin,end]"
    P=mode.startswith("p");S=mode.startswith(("s","ps","pm"));periods={initial,initial+1} if S else {initial}
    trans=[]
    for idx,(a,b) in enumerate(zip(pp,pp[1:]),1):
        assert a["gate"][2]==b["gate"][2]==0
        assert a["gate"][1] in (0,1,2) and b["gate"][1] in (0,1,2)
        if not P:assert a["gate"][1]==b["gate"][1]==a["after"][0]==b["after"][0]==0
        assert {a["gate"][5],b["gate"][5],a["after_period"],b["after_period"]}<=periods
        g=[y-x for x,y in zip(a["gate"],b["gate"])];assert g[6]==g[7]+g[8]+g[9]
        assert g[7]==sum(g[18:22]) and sum(g[14:16])==g[9] and sum(g[16:18])==0
        requests=[]
        for cpu in range(4):
            assert b["cpu"][cpu][1]-a["cpu"][cpu][1]==100000
            assert b["cpu"][cpu][3]==b["cpu"][cpu][7]
        for i in (0,1):
            x,y=a["npu"][i],b["npu"][i];new=y[5]-x[5];accepted=y[6]+y[7]-x[6]-x[7];responses=y[8]+y[9]-x[8]-x[9]
            assert new-accepted==y[1]-x[1] and accepted-responses==y[0]-x[0] and new==g[18+i]
            requests.append(new)
        for i in (0,1):
            x,y=a["stream"][i],b["stream"][i];new=y[13]-x[13];accepted=y[5]-x[5];responses=y[6]-x[6]
            assert new*64-accepted==y[12]-x[12] and accepted-responses==y[11]-x[11] and new==g[20+i]
            requests.append(new)
        trans.append(dict(slice=idx,slots=g[6],grants=g[7],natural=g[8],forced=g[9],npu0_requests=requests[0],npu1_requests=requests[1],isp_requests=requests[2],display_requests=requests[3],match=1))
    out=HERE/"run_audits"/receipt["case"]/run.name
    commands,openings,blocks=command_clock(run,pp,mode,initial,out)
    name="prr" if mode=="p40" else mode
    old=A/"runs"/f"e75{layout}-{name}/attempt-01"
    regression=[]
    if mode in ("cpu-only","fixed40","fixed42","p40") and done(old):
        before=points(old)
        if len(before)==len(pp):
            differences=[dict(snapshot=i,key=k) for i,(x,y) in enumerate(zip(before,pp)) for k in KEYS if x[k]!=y[k]]
            regression.append(dict(reference=old.relative_to(PROJECT).as_posix(),snapshots=len(pp),fields=8,differences=len(differences),first_difference="" if not differences else json.dumps(differences[0],separators=(",",":")),match=int(not differences)))
    prefix="NA";prefix_source=""
    if mode.startswith(("p","s")):
        local=BATCH/"runs"/f"e75{layout}-fixed{initial}/attempt-01"
        fallback=A/"runs"/f"e75{layout}-fixed{initial}/attempt-01"
        source=local if done(local) else fallback if done(fallback) else None
        if source:
            oldpoints=points(source)
            assert all(pp[i][k]==oldpoints[i][k] for i in range(min(6,len(pp))) for k in KEYS),(mode,"initial five open windows differ")
            prefix=1;prefix_source=source.relative_to(PROJECT).as_posix()
    table(out/"programs_frozen.csv",programs);table(out/"transport_100us.csv",trans)
    table(out/"regression.csv",regression,("reference","snapshots","fields","differences","first_difference","match"))
    summary.update(mode=mode,slices=len(trans),same_old_mapping=1,program_manifest_match=1,transport_match=1,
        start_tick=pp[0]["tick"],end_tick=pp[-1]["tick"],clock_commands=commands,opening_windows=openings,observed_first_blocks=blocks,
        initial_open_prefix=prefix,prefix_source=prefix_source,regression_match=regression[0]["match"] if regression else "NA",
        regression_differences=regression[0]["differences"] if regression else "NA")
    if regression and not regression[0]["match"]:summary["pass_engineering"]=0
    table(out/"summary.csv",[summary]);return summary

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("mode",choices=("run","batch","sources","binary"));ap.add_argument("run",nargs="?",type=Path);args=ap.parse_args()
    if args.mode=="binary":result=binary()
    elif args.mode=="sources":result=sources()
    elif args.mode=="run":
        assert args.run;result=inspect(args.run)
    else:
        rows=[];errors=[]
        for path in sorted((BATCH/"runs").glob("*/*/receipt.json")):
            try:
                if done(path.parent):rows.append(inspect(path.parent))
            except Exception as exc:errors.append(dict(run=path.parent.relative_to(BATCH).as_posix(),error=repr(exc)))
        table(HERE/"batch_engineering.csv",rows,list(rows[0]) if rows else ("case",));table(HERE/"batch_errors.csv",errors,("run","error"))
        result=dict(runs_checked=len(rows),errors=errors,regression_failures=sum(r["pass_engineering"]==0 for r in rows))
    print(json.dumps(result,indent=2))
    if result.get("errors") or result.get("regression_failures") or result.get("pass_engineering")==0:raise SystemExit(1)
if __name__=="__main__":main()
