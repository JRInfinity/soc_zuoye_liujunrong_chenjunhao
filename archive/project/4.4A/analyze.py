"""Paired integer observations, causal contrasts, residuals and operating costs."""
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil

from audit_cases import START, marks, read_early
from native_support import (US, BANK_FIELDS, csv_rows, drain, get_snapshots, residual, table)
from runner_support import BATCH, official
from schedule import G, HOLD, ROI, WINDOWS, plan

RECOVERY=100


def series(c):
    run=official(c)
    coarse=get_snapshots(run)
    schema=json.loads((run/"probe_schema.json").read_text())
    return coarse, read_early(run,schema,coarse[0]), marks(run), schema


def slice_counts(series,a,b,cpu):
    first,last=(series[START+x*US]["cpu"][cpu] for x in (a,b))
    return last["inst"]-first["inst"]


def phase_at(changes,window,key):
    a,b=(START+t*US for t in window)
    descriptions=[]
    for cpu in (1,3):
        points=[r for r in changes if r["cpu"]==cpu]
        state=next((m["state"][0] for m in reversed(points) if m[key]<=a),"c")
        later=[m["state"][0] for m in points if a<m[key]<b]
        descriptions.append(state+"".join(later))
    return "/".join(descriptions)


def phase_flags(series,pre,during,post,key):
    windows=(pre,during,post)
    values=[tuple(phase_at(m,w,key) for w in windows) for m in series]
    crosses=[sum((1<<j) for j,p in enumerate(part) if any(len(s)>1 for s in p.split("/"))) for part in values]
    different=len({p for group in values for p in group[:2]})!=1
    same=not different and all(not (x&3) for x in crosses)
    return values,crosses,int(same)


def frac(n,d):
    return Fraction(n,d) if d else None


def contrast(row):
    a0,a1,b0,b1,u1=(row[k] for k in ("a0","a1","b0","b1","u1"))
    e,d,s,l=(frac(b1-b0,b1),frac(b1-a1,b1),frac(a1-a0,a1),frac(u1-a1,u1))
    if all(x is not None for x in (e,d,s)):
        assert a0==b0 and e-d==s*(1-d)
    return e,d,s,l


def printable(value):
    return "" if value is None else repr(float(value))


def effects(obs):
    levels=(("5",Fraction(1,20)),("10",Fraction(1,10)))
    pair=defaultdict(list)
    for row in obs:
        pair[row["case"],row["w"]].append((row,contrast(row)))
    grouped = defaultdict(list)
    per_pair=[]
    for _, rows in pair.items():
        sample=rows[0][0]
        populations={"core":[(r["cpu"],*v) for r,v in rows]}
        valid=[(r,v) for r,v in rows if v[0] is not None and v[1] is not None]
        if valid:
            er,ev=max(valid,key=lambda x:(x[1][0],-x[0]["cpu"]))
            dr,dv=max(valid,key=lambda x:(x[1][1],-x[0]["cpu"]))
            populations["max_independent"]=[(-1,ev[0],dv[1],ev[2],dv[3])]
            populations["estimated_core"]=[(er["cpu"],*ev)]
            per_pair.append(dict(case=sample["case"],input=sample["input"],t=sample["t"],w=sample["w"],
                       same=sample["actual_same"],pre_phase_B=sample["b_pre_phase"],during_phase_B=sample["b_during_phase"],
                       E_core=er["cpu"],D_core=dr["cpu"],E=printable(ev[0]),D=printable(dv[1]),
                       D_at_E=printable(ev[1]),E_at_D=printable(dv[0]),S_at_E=printable(ev[2]),
                       L_at_D=printable(dv[3]),max_abs_error=printable(abs(ev[0]-dv[1]))))
        phase_type="same" if sample["actual_same"] else "transition"
        for method, values in populations.items():
            for cpu,e,d,s,l in values:
                for inp in (sample["input"],"all"):
                    for ph in (phase_type,"all"):
                        grouped[inp,sample["w"],ph,"all",method].append((e,d))
                        if ph=="same":
                            grouped[inp,sample["w"],ph,sample["b_pre_phase"],method].append((e,d))
                        if method=="core":
                            grouped[inp,sample["w"],ph,f"cpu{cpu}",method].append((e,d))
    confusion=[]
    for (inp,w,phase,group,method),samples in sorted(grouped.items()):
        both=[(e,d) for e,d in samples if e is not None and d is not None]
        error=[abs(e-d) for e,d in both]
        for name,limit in levels:
            tp=sum(e>=limit and d>=limit for e,d in both)
            fp=sum(e>=limit and d<limit for e,d in both)
            fn=sum(e<limit and d>=limit for e,d in both)
            tn=sum(e<limit and d<limit for e,d in both)
            assert tp+fp+fn+tn==len(both)
            confusion.append(dict(input=inp,w=w,phase=phase,group=group,method=method,threshold_pct=name,
                  valid=len(both),missing=len(samples)-len(both),tp=tp,fp=fp,fn=fn,tn=tn,
                  mae=printable(frac(sum(error),len(error))), max_abs=printable(max(error,default=None))))
    return per_pair,confusion


def gap_bounds(points,device):
    """Bounds for clipped completion gaps using all visible snapshots in one interval."""
    occupancy=[]
    left,right = points[0]["tick"],points[-1]["tick"]
    previous=points[0]
    tile=lambda s:s["npu"][device]["complete_lifetime"]
    for point in points[1:]:
        count=tile(point)-tile(previous)
        assert count>=0
        if count:
            occupancy.append((previous["tick"],point["tick"],count))
        previous=point
    if not occupancy:
        return right-left,right-left
    lower=max(
        [occupancy[0][0]-left,right-occupancy[-1][1],
         ceil(Fraction(right-left,tile(points[-1])-tile(points[0])+1))] +
        [b[0]-a[1] for a,b in zip(occupancy,occupancy[1:])])
    upper=max([occupancy[0][1]-left,right-occupancy[-1][0]]+
              [y-x for x,y,_ in occupancy]+
              [b[1]-a[0] for a,b in zip(occupancy,occupancy[1:])])
    assert 0<=lower<=upper<=right-left
    return lower,upper


def window_device(points, i, whole_gap=None):
    a,b=points[0],points[-1]
    sa,sb=a["npu"][i],b["npu"][i]
    start,end=residual(a,i),residual(b,i)
    names=("inflight","retained","rd_pending","wr_pending","rd_col_left","wr_col_left","rd_tail_left","wr_tail_left")
    lo,hi=(whole_gap,whole_gap) if whole_gap is not None else gap_bounds(points,i)
    result=dict(tiles=sb["complete_lifetime"]-sa["complete_lifetime"],
        req=sb["new"]-sa["new"],retry=sb["retries"]-sa["retries"],gap_lo_ps=lo,gap_hi_ps=hi)
    for k in ("rd_accepted","wr_accepted","rd_returned","wr_returned","rejected"):
        result[k]=sb[k]-sa[k]
    result.update({f"{k}0":v for k,v in zip(names,start)})
    result.update({f"{k}1":v for k,v in zip(names,end)})
    for d,dname in enumerate(("rd","wr")):
        p=("npu"+str(i),d)
        for k in ("scheduled","ingress","useful_bytes","burst_bytes"):
            result[f"{dname}_{k}"]=b["source"][p][k]-a["source"][p][k]
    return result


def cost_cases(c, all_series, native):
    a,b=(all_series[k] for k in (f"{c.input}-A",c.name))
    ranges={"pause":(c.onset_us,c.onset_us+HOLD),
            "recovery":(c.onset_us+HOLD,c.onset_us+HOLD+RECOVERY),"full":(0,ROI)}
    for tag,(begin,end) in ranges.items():
        lo,hi=(START+x*US for x in (begin,end))
        # For the full run use audited native post-tick endpoints, as in the full-window ROI.
        begin_end=[x[0] if tag=="full" else [s for t,s in x[1].items() if lo<=t<=hi] for x in (a,b)]
        for series in begin_end:
            assert (series[0]["tick"],series[-1]["tick"])==(lo,hi)
        rows=[]
        for i in range(2):
            row=dict(case=c.name,input=c.input,t=c.onset_us,window=tag,device=f"npu{i}")
            for label,key,points in zip(("a","b"),(f"{c.input}-A",c.name),begin_end,strict=True):
                gap=native[key][f"npu{i}_max_gap_ps"] if tag=="full" else None
                row.update({f"{label}_{k}":v for k,v in window_device(points,i,gap).items()})
            rows.append(row)
            yield row
        common=dict(case=c.name,input=c.input,t=c.onset_us,window=tag,device="total")
        for label,points in zip(("a","b"),begin_end,strict=True):
            start,stop=points[0],points[-1]
            for k in ("slots","grants","gate_idle","natural_idle"):
                common[f"{label}_{k}"]=stop["gate"][k]-start["gate"][k]
            for m,kind,loss in ((0,"isp","overflow"),(1,"display","underflow")):
                for k in ("new","raster","delivered",loss,"accepted_bytes","response_bytes","rejected","retries","buffered_bytes","queued_lines","inflight_bytes","retained_bytes"):
                    v0,v1=(point["stream"][m][k] for point in (start,stop))
                    if k in ("buffered_bytes","queued_lines","inflight_bytes","retained_bytes"):
                        common[f"{label}_{kind}_{k}0"]=v0
                        common[f"{label}_{kind}_{k}1"]=v1
                    else:
                        common[f"{label}_{kind}_{'loss' if k==loss else k}"]=v1-v0
            for i in range(4):
                common[f"{label}_cpu{i}_inst"]=stop["cpu"][i]["inst"]-start["cpu"][i]["inst"]
            for k in rows[0]:
                if k.startswith(f"{label}_") and "gap" not in k and "tail_left" not in k and "col_left" not in k:
                    common[k]=sum(r[k] for r in rows)
        yield common


def grade(c, native, run, base):
    total=0
    full_ratios=[]
    ratios=[]
    masks=[]
    assert len(run)==len(base)==100
    for a,b in zip(run,base,strict=True):
        assert (a["begin"],a["end"])==(b["begin"],b["end"])
        core=[]
        for i in range(4):
            inst,cycles,ui,uc=[int(row[f"cpu{i}_{key}"]) for row in (a,b) for key in ("inst","cycles")]
            val=Fraction(inst*uc,ui*cycles)
            core.append(val)
        ratios+=core
        masks.append(sum(1<<i for i,ratio in enumerate(core) if ratio<Fraction(9,10)))
    row=native[c.name]
    for i in range(4):
        bi,bc=[sum(int(r[f"cpu{i}_{key}"]) for r in base) for key in ("inst","cycles")]
        ni,nc=(row[f"cpu{i}_{k}"] for k in ("inst","cycles"))
        full_ratios.append(Fraction(ni*bc,bi*nc))
    total=sum(x>0 for x in masks)
    return dict(case=c.name,input=c.input,kind=c.kind,t=c.onset_us or "",base_case=f"{c.input}-U",
       slots=row["slots"],grants=row["grants"],gate_idle=row["gate_idle"],natural_idle=row["natural_idle"],
       **{f"cpu{i}_ratio":printable(r) for i,r in enumerate(full_ratios)},min_ipc=printable(min(full_ratios)),
       worst_100us=printable(min(ratios)),low_slices=total,low_core_slices=sum(x.bit_count() for x in masks),
       low_mask="".join(f"{x:x}" for x in masks),
       **{k:row[k] for k in ("npu0_tiles","npu1_tiles","npu0_max_gap_ps","npu1_max_gap_ps",
            "isp_due","display_due","isp_delivered","display_delivered","isp_loss","display_loss",
            "isp_end_buffered","display_end_buffered","isp_end_queued","display_end_queued")},
       joint_pass=(int(min(full_ratios)>=Fraction(9,10) and row["isp_loss"]==row["display_loss"]==0)
                   if c.kind!="U" else ""),
       short_target=(int(total<=10) if c.kind!="U" else ""))


def validate_prefix(c,a,b,r):
    t=START+c.onset_us*US
    pa,pb=a[1],b[1]
    keys=[k for k in pa if k<=t]
    assert keys==[k for k in pb if k<=t]
    h=sha256()
    for k in keys:
        aa,bb=({k:v for k,v in x[k].items() if k not in ("edge","after")} for x in (pa,pb))
        assert aa==bb, (c.name,k,[p for p in aa if aa[p]!=bb[p]])
        h.update(repr(aa).encode("ascii"))
    ncoarse=sum(p["tick"]<t for p in a[0])
    assert a[0][:ncoarse]==b[0][:ncoarse]
    assert [m for m in a[2] if m["actual_tick"]<t]==[m for m in b[2] if m["actual_tick"]<t]
    g=pb[t+G*US]
    before=pb[t]
    release=pb[t+HOLD*US]
    record=dict(case=c.name,input=c.input,t=c.onset_us,prefix_shots=len(keys),prefix_coarse=ncoarse,
        prefix_hard=sum(pa[k]["hard"] for k in keys),prefix_sha256=h.hexdigest(),prefix_match=1,
        first_slot_offset_ps=before["gate"]["next_slot"]-t,
        release_slot_offset_ps=release["gate"]["next_slot"]-release["tick"],
        deadline_slot_same_tick=int(before["gate"]["next_slot"]==t),
        gate_idle=release["gate"]["gate_idle"]-before["gate"]["gate_idle"],
        isp_due=r["isp_due"],display_due=r["display_due"],
        isp_loss=r["isp_loss"],display_loss=r["display_loss"],joint_pass=r["joint_pass"])
    points=[p for k,p in pb.items() if t<=k<=release["tick"]]
    for i in range(2):
        d=drain(points,i,True)
        record.update({f"npu{i}_{k}":d[k] for k in ("censor","drain_ps","rd_tail_ps","wr_tail_ps")})
        record.update({f"npu{i}_residual_t":int(any(residual(before,i))),
                       f"npu{i}_residual_g":int(any(residual(g,i))),
                       f"npu{i}_residual_release":int(any(residual(release,i))),
                       f"npu{i}_retained_t":before["npu"][i]["retained"],
                       f"npu{i}_inflight_t":before["npu"][i]["inflight"]})
    return record


def memory_summary(c, coarse, run):
    a,b=coarse[0],coarse[-1]
    sources=csv_rows(run/"dram_sources_100us.csv")
    banks=csv_rows(run/"dram_banks_100us.csv")
    totals=defaultdict(lambda:defaultdict(int))
    for row in sources:
        key=row["requestor"],int(row["direction"])
        for k in ("ingress","merged_or_forwarded","rejected","scheduled","useful_bytes","burst_bytes"):
            totals[key][k]+=int(row[k])
    for row in banks:
        key=row["requestor"],int(row["direction"])
        for k in set(BANK_FIELDS)-{"scheduled","useful_bytes"}:
            totals[key][k]+=int(row[k])
    for key,v in totals.items():
        if any(v.values()) or any(s["source"][key]["pending"] for s in (a,b)):
            yield dict(case=c.name,input=c.input,requestor=key[0],write=key[1],
                       pending0=a["source"][key]["pending"],pending1=b["source"][key]["pending"],
                       data_end_left_ps=max(0,b["source"][key]["data_end_max"]-b["tick"]),**v)


def json_keyed_window(r):
    return [[list(k),v] for k,v in r.items()]


def main():
    cases=plan()
    all_series={c.name:series(c) for c in cases}
    runs={c.name:official(c) for c in cases}
    native={k:json.loads((v/"audit.json").read_text()) for k,v in runs.items()}
    segments={k:csv_rows(v/"segments_100us.csv") for k,v in runs.items()}
    summaries=[grade(c,native,segments[c.name],segments[f"{c.input}-U"]) for c in cases]
    summary_dict={r["case"]:r for r in summaries}
    observations,calculated,prefixes,costs,source_totals=[],[],[],[],[]
    with (BATCH/"landmarks.jsonl").open("w",encoding="utf-8") as out:
        for c in cases:
            measured=all_series[c.name]
            source_totals.extend(memory_summary(c,measured[0],runs[c.name]))
            if c.kind!="B":
                continue
            t=c.onset_us
            aa,bb,uu=(all_series[k] for k in (f"{c.input}-A",c.name,f"{c.input}-U"))
            prefixes.append(validate_prefix(c,aa,bb,summary_dict[c.name]))
            costs.extend(cost_cases(c,all_series,native))
            for label,s in zip(("A","B","U"),(aa,bb,uu)):
                for moment in (t-100,t,t+G,t+HOLD,t+G+200):
                    p=s[1][START+moment*US]
                    assert p["hard"]
                    record={**p,"event":c.name,"run":label,"t_us":moment,
                        **{k:json_keyed_window(p[k]) for k in ("source","bank","evict")}}
                    out.write(json.dumps(record,separators=(",",":"))+"\n")
            for w in WINDOWS:
                windows=((t-w,t),(t+G,t+G+w),(t+HOLD,t+HOLD+RECOVERY))
                actual,actual_cross,actual_same=phase_flags([s[2] for s in (aa,bb,uu)],*windows,"actual_tick")
                nominal,nominal_cross,nominal_same=phase_flags([s[2] for s in (aa,bb,uu)],*windows,"target_tick")
                assert nominal_cross[0]==nominal_cross[1]==nominal_cross[2]
                for i in range(4):
                    v={f"{label}{j}":slice_counts(s[1],x,y,i)
                       for label,s in zip(("a","b","u"),(aa,bb,uu))
                       for j,(x,y) in enumerate(windows[:2])}
                    assert v["a0"]==v["b0"]
                    row=dict(case=c.name,input=c.input,t=t,w=w,cpu=i,**v,
                      nominal_cross=nominal_cross[0],actual_cross_a=actual_cross[0],
                      actual_cross_b=actual_cross[1],actual_cross_u=actual_cross[2],
                      nominal_same=nominal_same,actual_same=actual_same,
                      b_pre_phase=actual[1][0],b_during_phase=actual[1][1],b_post_phase=actual[1][2])
                    observations.append(row)
                    e,d,s,l=contrast(row)
                    calculated.append(dict(**row,**{k:printable(v) for k,v in zip(("E","D","S","L"),(e,d,s,l))},
                        identity_checked=int(all(x is not None for x in (e,d,s))),zero_denominator=int(None in (e,d,s,l)),
                        target_phases="|".join(":".join(x) for x in nominal),
                        actual_phases="|".join(":".join(x) for x in actual)))
    pairs,confusion=effects(observations)
    assert (len(pairs),len(observations),len(prefixes),len(costs))==(72,288,24,216)
    outputs={"summary":summaries,"prefix":prefixes,"observations":observations,"estimates":calculated,
             "costs":costs,"pulse_estimates":pairs,"confusion":confusion,"memory_summary":source_totals}
    for name,rows in outputs.items():
        table(BATCH/f"{name}.csv",rows)
    print("PASS exact prefix, windows, E-D identity, paired IPC and pulse accounting",flush=True)


if __name__=="__main__":
    main()
