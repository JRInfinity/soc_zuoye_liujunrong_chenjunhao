#!/usr/bin/env python3
"""Adapt this project's previous independent checker into a self-contained tool.

Only this new engineering directory is written. Historical-chain commands are
removed; no old module is imported when the resulting checker executes.
"""
from pathlib import Path
import hashlib

here=Path(__file__).resolve().parent
old=here.parent.parent/"5.3B/engineering/verify_engineering.py"
raw=old.read_bytes();source=raw.decode()
text=source[:source.index("def historical():")]
text+=source[source.index("def resolve_input(value):"):source.index("def source_evidence():")]
text=text.replace("def inspect_run(run):","def inspect_engineering(run):",1)
text=text.replace("SOC53B independent engineering audit. No gem5 import or launches.","SOC54A independent engineering audit. No gem5 import or launches.")
text=text.replace('log=(run/"simulation.log").read_text();active={}', 'log=read_log(run);active={}')
text=text.replace('def quotas(layout):\n    assert layout in LAYOUTS,layout',
    'def quotas(layout):\n    assert layout in LAYOUTS,layout')
extra=r'''
PREVIOUS=PROJECT/"5.3B"
CURRENT_LAYOUTS={"B1024_000","B768_256","B512_512","B256_768","B000_1024"}
CURRENT_MODES={"cpu-only","fixed40","fixed42","alt","arr","prr","pd","prr80","prr90"}
STEP=100_000_000

def original_path(run,name):
    p=run/name
    if p.exists():return p
    p=run/(name+".gz")
    if p.exists():return p
    raise FileNotFoundError(run/name)

def point_iter(run):
    import gzip
    p=original_path(run,"probe.jsonl")
    op=gzip.open if p.suffix==".gz" else open
    with op(p,"rt",encoding="utf-8") as f:
        for line in f:
            row=json.loads(line)
            if (row["tick"]-25_000_000_000)%STEP==0:yield row

def read_log(run):
    import gzip
    p=original_path(run,"simulation.log")
    op=gzip.open if p.suffix==".gz" else open
    with op(p,"rt",encoding="utf-8") as f:return f.read()

def canonical(point):
    keys=("tick","cpu","npu","stream","gate","memory","banks","evict")
    return {k:point[k] for k in keys}

def source_proof():
    records=[]
    for path in sorted((BATCH/"model").rglob("*")):
        if not path.is_file() or path.suffix not in (".cc",".hh",".py",".bin"):continue
        if path.name=="check_isolation.py":continue
        rel=path.relative_to(BATCH);prior=OLD/rel
        assert prior.exists() and path.read_bytes()==prior.read_bytes(),("model changed",rel)
        records.append(dict(path=rel.as_posix(),bytes=path.stat().st_size,sha256=file_sha(path),
            reference=prior.relative_to(PROJECT).as_posix(),match=1))
    write(HERE/"source_proof.csv",records)
    return records

def current_checks(run):
    run=run.resolve();receipt=load(run/"receipt.json");info=load(run/"run.json");mp=load(run/"mapping.json")
    assert mp["layout"] in CURRENT_LAYOUTS and receipt["mode"] in CURRENT_MODES
    reference=PREVIOUS/"runs"/f"e75{mp['layout']}-cpu-only/attempt-01"
    assert receipt["argv"][0]==(BATCH/"new_binary.txt").read_text().strip()==load(reference/"receipt.json")["argv"][0]
    oldmp=load(reference/"mapping.json")
    fields=("layout","original","pool_base","pool_pages","npu_pool_pages","npu_pages","cpu_pages","cpu_va","cached","cpu_map_sha256")
    assert all(mp[k]==oldmp[k] for k in fields),(run,"mapping differs from frozen same-name layout")
    assert info["roi_start"]==25_000_000_000 and info["roi_end"]==info["roi_start"]+int(info["roi_slices"])*STEP
    assert info["dynamic_phase_us"]==500 and info["blind_first_cpu3_us"]==300
    assert info["clock_period_ticks"]==1000
    schema=load(run/"probe_schema.json");assert schema["interval"]=="(begin,end]" and schema["unit"]=="ps"
    points=list(point_iter(run));assert len(points)==info["roi_slices"]+1
    assert [p["tick"] for p in points]==[info["roi_start"]+i*STEP for i in range(len(points))]
    if receipt["mode"]=="cpu-only":assert info["npu_start_ticks"]==[None,None]
    else:assert info["npu_start_ticks"]==[24_950_000_000,24_950_000_000]
    def d(a,b):return b-a
    transports=[]
    for idx,(a,b) in enumerate(zip(points,points[1:]),1):
        g=[d(x,y) for x,y in zip(a["gate"],b["gate"])]
        assert g[6]==g[7]+g[8]+g[9] and g[7]==sum(g[18:22]),(idx,"slot balance",g)
        new=[]
        for cpu in range(4):
            assert b["cpu"][cpu][3]==b["cpu"][cpu][7],(idx,cpu,"target wait != native wait")
            assert all(y>=x for x,y in zip(a["cpu"][cpu],b["cpu"][cpu]))
            assert b["cpu"][cpu][1]-a["cpu"][cpu][1]==100000
        for n in (0,1):
            x,y=a["npu"][n],b["npu"][n]
            count=d(x[5],y[5]);accepted=d(x[6]+x[7],y[6]+y[7]);responses=d(x[8]+x[9],y[8]+y[9])
            assert count-accepted==d(x[1],y[1]) and accepted-responses==d(x[0],y[0]),(idx,n,"NPU transport")
            assert count==g[18+n]
            new.append(count)
        for n in (0,1):
            x,y=a["stream"][n],b["stream"][n]
            count=d(x[13],y[13]);accepted=d(x[5],y[5]);responses=d(x[6],y[6])
            assert accepted%64==responses%64==0
            assert count*64-accepted==d(x[12],y[12]) and accepted-responses==d(x[11],y[11]),(idx,n,"stream transport")
            assert count==g[20+n]
            new.append(count)
        transports.append(dict(slice=idx,slots=g[6],grants=g[7],natural=g[8],forced=g[9],
            npu0_requests=new[0],npu1_requests=new[1],isp_requests=new[2],display_requests=new[3],transport_match=1))
    first,last=points[0],points[-1]
    digest=sha(json.dumps([canonical(p) for p in points],separators=(",",":"),sort_keys=True).encode())
    old=PREVIOUS/"runs"/receipt["case"]/run.name
    regress=[]
    if (old/"receipt.json").exists():
        oldreceipt=load(old/"receipt.json")
        assert oldreceipt["exit"]==0
        before=list(point_iter(old))
        if len(before)==len(points):
            differences=[]
            for idx,(x,y) in enumerate(zip(before,points)):
                for k in canonical(x):
                    if x[k]!=y[k]:differences.append(dict(snapshot=idx,key=k))
            regress.append(dict(case=receipt["case"],reference=old.relative_to(PROJECT).as_posix(),snapshots=len(points),
                fields_per_snapshot=8,differences=len(differences),first_difference="" if not differences else json.dumps(differences[0],separators=(",",":")),match=int(not differences)))
        else:
            regress.append(dict(case=receipt["case"],reference=old.relative_to(PROJECT).as_posix(),snapshots=len(points),fields_per_snapshot=8,differences="different window",first_difference="",match="NA"))
    out=HERE/"run_audits"/receipt["case"]/run.name
    write(out/"transport_100us.csv",transports)
    write(out/"regression.csv",regress,("case","reference","snapshots","fields_per_snapshot","differences","first_difference","match"))
    ends=[]
    for label,p in (("start",first),("end",last)):
        ends.append(dict(case=receipt["case"],endpoint=label,tick=p["tick"],
            cpu_inst="|".join(str(c[0]) for c in p["cpu"]),cpu_cycles="|".join(str(c[1]) for c in p["cpu"]),
            slots=p["gate"][6],grants=p["gate"][7],completed="|".join(str(n[2]) for n in p["npu"]),
            inflight="|".join(str(n[0]) for n in p["npu"]),retained="|".join(str(n[1]) for n in p["npu"]),
            raster="|".join(str(s[0]) for s in p["stream"]),overflow=p["stream"][0][3],underflow=p["stream"][1][4]))
    write(out/"endpoints.csv",ends)
    return dict(same_old_mapping=1,slices_verified=len(transports),snapshots_sha256=digest,
        start_tick=first["tick"],end_tick=last["tick"],source_transport_match=1,
        regression_reference=regress[0]["reference"] if regress else "",
        regression_match=regress[0]["match"] if regress else "NA")

def inspect_run(run):
    base=inspect_engineering(run);extra=current_checks(run)
    base.update(extra)
    write(HERE/"run_audits"/base["case"]/base["attempt"]/"summary.csv",[base])
    return base

def main():
    p=argparse.ArgumentParser(description="SOC54A independent engineering checker; no simulation")
    p.add_argument("mode",choices=("run","batch","sources"));p.add_argument("run",nargs="?",type=Path)
    a=p.parse_args()
    if a.mode=="sources":result=dict(source_files=len(source_proof()))
    elif a.mode=="run":
        assert a.run is not None;result=inspect_run(a.run)
    else:
        result_rows=[];errors=[]
        for r in sorted((BATCH/"runs").glob("*/*/receipt.json")):
            try:
                if load(r).get("exit")!=0 or load(r).get("archive")!="verified":continue
                result_rows.append(inspect_run(r.parent))
            except Exception as exc:errors.append(dict(run=r.parent.relative_to(PROJECT).as_posix(),error=repr(exc)))
        write(HERE/"batch_engineering.csv",result_rows,list(result_rows[0]) if result_rows else ("case",))
        write(HERE/"batch_errors.csv",errors,("run","error"))
        result=dict(runs_checked=len(result_rows),errors=errors,
            regression_differences=sum(r["regression_match"]==0 for r in result_rows))
    print(json.dumps(result,indent=2))
    if result.get("errors") or result.get("regression_differences") or result.get("regression_match")==0:raise SystemExit(1)

if __name__=="__main__":main()
'''
text+=extra
target=here/"verify_engineering.py"
if target.exists():
    assert target.read_text()==text,"refusing to replace a different engineering tool"
else:target.write_text(text,encoding="utf-8")
(here/"engineering_tool_origin.txt").write_text("Self-contained adaptation of project's own previous independent checker.\n"
    +"source="+str(old)+"\nsource_sha256="+hashlib.sha256(raw).hexdigest()+"\n"
    +"result_sha256="+hashlib.sha256(text.encode()).hexdigest()+"\n",encoding="utf-8")
print(target)
