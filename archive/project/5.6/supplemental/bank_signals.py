#!/usr/bin/env python3
"""Extract and verify the portable 5.6 P/S evidence using only Python's stdlib."""

import argparse
from collections import Counter, deque
from contextlib import ExitStack, contextmanager
import csv
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


HERE = Path(__file__).resolve().parent
STEP_PS = 100_000_000
WINDOWS = 400
SOURCE_NAMES = [f"cpu{i}.data" for i in range(4)] + ["npu0", "npu1"]
BANK_COLUMNS = [f"{prefix}_banks" for prefix in ("cpu0_rd", "cpu1_rd", "cpu2_rd", "cpu3_rd", "npu0_rw", "npu1_rw")]
WAIT_FIELDS = ("targets", "target_ticks", "cross_targets", "cross_ticks")
CPU_COLUMNS = [f"cpu{i}_{field}" for i in range(4) for field in WAIT_FIELDS]
FIELDS = ["case", "stage", "role", "slice", "begin_ps", "end_ps", *BANK_COLUMNS, *CPU_COLUMNS]
ORIGIN_FIELDS = ["case", "stage", "role", "source_case", "attempt", "epoch_tick", "raw_probe_bytes", "raw_probe_sha256", "schema_sha256", "command_sha256"]
STAGE_COUNTS = {"A": 24, "B": 8, "R": 8, "C": 100, "D": 112}


def require(ok, *detail):
    if not ok:
        raise ValueError(detail)


def open_csv(path):
    return (gzip.open if path.suffix == ".gz" else Path.open)(path, "rt", encoding="utf-8-sig", newline="")


def read_csv(path):
    with open_csv(path) as handle:
        reader = csv.DictReader(handle)
        require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), path, "invalid CSV headers")
        for index,row in enumerate(reader,2):
            require(None not in row and all(v is not None for v in row.values()), path,index,"CSV row width")
            yield row


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


@contextmanager
def atomic_text(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=path.name+".", delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        op=gzip.open if path.suffix==".gz" else Path.open
        with op(temp_path, "wt", encoding="utf-8", newline="") as handle:
            yield handle
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def writer(output, fields):
    w=csv.DictWriter(output,fields,lineterminator="\n")
    w.writeheader()
    return w


def find_attempt(root, case):
    for directory in sorted((root/"runs"/case).glob("attempt-*"),reverse=True):
        path=directory/"receipt.json"
        if path.is_file():
            r=load(path)
            if r["exit"]==0 and r["archive"]=="verified":
                return directory,r
    raise ValueError((root,case,"missing verified attempt"))


def registry(batch,groups):
    rows=list(read_csv(batch/"manifest.csv"))
    old=batch.parent/"5.5"
    for r in rows:
        if r["kind"]=="main" and r["group"] in groups:
            yield r["case"],r["group"],r["role"],batch,r["case"],int(r["epoch_ms"])*1_000_000_000
    if "B" in groups:
        # `results.refs()` aliases these actual historical cases as B-<layout>-<role> in the published timeline.
        for r in rows:
            if r["group"]=="B" and r["role"]=="shift100":
                for role in ("U","P40"):
                    yield f"{r['input']}-{role}","R",role,old,f"{r['layout']}-{role}",int(r["epoch_ms"])*1_000_000_000


def probe_path(folder):
    for name in ("probe.jsonl","probe.jsonl.gz"):
        p=folder/name
        if p.is_file():
            return p
    raise ValueError((folder,"missing native probe JSONL"))


def provenance(receipt, name):
    match=[r for r in receipt.get("raw",[]) if r["raw_file"]==name]
    require(len(match)==1,receipt.get("case"),name,"raw file registration")
    return match[0]


def snapshot(q, sources, bank_positions, waits):
    vectors=[[0]*16 for _ in SOURCE_NAMES]
    seen=set()
    for row in q["banks"]:
        src,rw,rank,bank,n=(row[i] for i in bank_positions)
        require(all(type(v) is int for v in (src,rw,rank,bank,n)) and 0<=src<len(sources) and rw in (0,1) and
                rank in (0,1) and 0<=bank<8 and n>=0,q["tick"],"invalid actual bank accounting",row)
        key=(src,rw,rank,bank)
        require(key not in seen,q["tick"],"duplicate bank entry",key)
        seen.add(key)
        name=sources[src]
        if name in SOURCE_NAMES and (name[:3]=="npu" or rw==0):
            vectors[SOURCE_NAMES.index(name)][rank*8+bank]+=n
    cpu=q["cpu"]
    require(len(cpu)==4 and all(len(x)==2+len(waits) for x in cpu),q["tick"],"CPU and L1D field layout")
    return vectors,[[x[2+waits.index(k)] for k in (*WAIT_FIELDS,"native_miss_ticks")] for x in cpu]


def write_case(w, spec):
    case,stage,role,root,source_case,epoch=spec
    folder,receipt=find_attempt(root,source_case)
    schema_raw=(folder/"probe_schema.json").read_bytes()
    schema=json.loads(schema_raw)
    schema_hash=sha256(schema_raw).hexdigest()
    raw_schema=provenance(receipt,"probe_schema.json")
    require((len(schema_raw),schema_hash)==(int(raw_schema["raw_bytes"]),raw_schema["raw_sha256"]),case,"archived schema fingerprint")
    require(schema["unit"]=="ps" and schema["interval"]=="(begin,end]" and schema["startup_tick"]==epoch,case,"post-event windows and physical epoch")
    require(set(SOURCE_NAMES).issubset(schema["requestors"]) and len(set(schema["requestors"]))==len(schema["requestors"]),case,"exact requestor enumeration")
    bank_positions=[schema["bank"].index(a) for a in ("requestor","direction","rank","bank","scheduled")]
    d=sha256()
    count=0
    point=0
    previous=None
    file=probe_path(folder)
    with (gzip.open if file.suffix==".gz" else Path.open)(file,"rb") as data:
        for binary in data:
            d.update(binary)
            count+=len(binary)
            q=json.loads(binary)
            if "banks" not in q:
                continue
            t=q["tick"]
            require(t==epoch+point*STEP_PS,case,"actual boundary tick",point,t)
            values, waits=snapshot(q,schema["requestors"],bank_positions,schema["l1d"])
            if point:
                v0,w0=previous
                vectors=[[b-a for a,b in zip(u,v,strict=True)] for u,v in zip(v0,values,strict=True)]
                inc=[[b-a for a,b in zip(u,v,strict=True)] for u,v in zip(w0,waits,strict=True)]
                require(all(x>=0 for line in vectors for x in line) and all(all(type(x) is int and x>=0 for x in line) and
                        line[1]==line[4] and line[2]<=line[0] and line[3]<=line[1] for line in inc),case,point,"monotone bank/L1D deltas and matched cohort")
                row=dict(case=case,stage=stage,role=role,slice=point,begin_ps=t-STEP_PS,end_ps=t)
                row.update(zip(BANK_COLUMNS,("|".join(map(str,v)) for v in vectors),strict=True))
                row.update(zip(CPU_COLUMNS,(x for line in inc for x in line[:len(WAIT_FIELDS)]),strict=True))
                w.writerow(row)
            previous=values,waits
            point+=1
    expected=provenance(receipt,"probe.jsonl")
    require(point==WINDOWS+1 and (count,d.hexdigest())==(int(expected["raw_bytes"]),expected["raw_sha256"]),case,"archived source bytes, SHA and snapshot count")
    return dict(case=case,stage=stage,role=role,source_case=source_case,attempt=folder.name,epoch_tick=epoch,
                raw_probe_bytes=count,raw_probe_sha256=d.hexdigest(),schema_sha256=schema_hash,
                command_sha256=sha256((folder/"command.txt").read_bytes()).hexdigest())


def export(batch,groups,dest,origins):
    selected=list(registry(batch,groups))
    require(len({s[0] for s in selected})==len(selected)>0,groups,"unique actual case roster")
    with atomic_text(dest) as out, atomic_text(origins) as provenance_table:
        signals=writer(out,FIELDS)
        logged=writer(provenance_table,ORIGIN_FIELDS)
        for spec in selected:
            logged.writerow(write_case(signals,spec))
    print(f"EXPORTED cases={len(selected)} windows={len(selected)*WINDOWS} path={dest} sources={origins}")


def case_blocks(rows):
    seen=set()
    case=None
    records=[]
    for r in rows:
        key=r["case"]
        if key!=case:
            if records:
                require(len(records)==WINDOWS,case,"case windows",len(records))
                yield case,records
            require(key not in seen,key,"noncontiguous or duplicated case")
            seen.add(key)
            records=[]
            case=key
        require(int(r["slice"])==len(records)+1,key,"ordered contiguous slice",r["slice"])
        records.append(r)
    if records:
        require(len(records)==WINDOWS,case,"case windows",len(records))
        yield case,records


def merged(parts,dest,origins=None,origin_parts=None):
    identities={}
    with ExitStack() as stack:
        out=writer(stack.enter_context(atomic_text(dest)),FIELDS)
        for part in parts:
            for case,series in case_blocks(read_csv(part)):
                require(case not in identities,case,"duplicate case across parts")
                identities[case]=(series[0]["stage"],series[0]["role"])
                out.writerows(series)
        require(identities,"empty merged inputs")
        if origins:
            require(origin_parts and len(parts)==len(origin_parts),"one provenance table per part")
            origin_table=writer(stack.enter_context(atomic_text(origins)),ORIGIN_FIELDS)
            seen=set()
            for p in origin_parts:
                for row in read_csv(p):
                    case=row["case"]
                    require(case not in seen and identities.get(case)==(row["stage"],row["role"]),p,case,"unique matching provenance")
                    seen.add(case)
                    origin_table.writerow(row)
            require(seen==identities.keys(),"merged provenance case coverage")
    print(f"MERGED parts={len(parts)} cases={len(identities)} windows={len(identities)*WINDOWS} path={dest}")


def calibrate(path):
    rows=list(read_csv(path))
    require([r["cpu"] for r in rows]==[str(i) for i in range(4)],path,"four independent calibration coefficients")
    ref=[(int(x["targets"]),int(x["wait"])) for x in rows]
    require(all(min(pair)>0 for pair in ref),path,"positive measurements")
    return ref


def exact(cell):
    return Fraction(cell) if cell else None


def parts_of_sample(r):
    vectors=[[int(n) for n in r[k].split("|")] for k in BANK_COLUMNS]
    require(all(len(v)==16 and min(v)>=0 for v in vectors),r["case"],r["slice"],"six nonnegative rank*8+bank vectors")
    cohorts=[[int(r[f"cpu{i}_{field}"]) for field in WAIT_FIELDS] for i in range(4)]
    require(all(min(c)>=0 and c[2]<=c[0] and c[3]<=c[1] and (c[0] or not c[1]) and (c[2] or not c[3]) for c in cohorts),
            r["case"],r["slice"],"matched target cohorts")
    return vectors,cohorts


def recompute(history,cal):
    if len(history)<5:
        return None,None
    vectors=[[sum(sample[0][i][b] for sample in history) for b in range(16)] for i in range(6)]
    size=[sum(v) for v in vectors]
    p=max((Fraction(sum(c*n for c,n in zip(vectors[i],vectors[j],strict=True)),size[i]*size[j])
           for i in range(4) for j in (4,5) if min(size[i],size[4],size[5])>=32),default=None)
    s=max((Fraction(w*ref_n,n*ref_w) for (n,w,*_), (ref_n,ref_w) in zip(history[-1][1],cal,strict=True) if n>=32),default=None)
    return p,s


def check_case(case, evidence_rows, timeline, cal, source_identity):
    stage,role=(evidence_rows[0][k] for k in ("stage","role"))
    epoch=int(evidence_rows[0]["begin_ps"])
    if source_identity:
        require((stage,role,epoch)==(source_identity["stage"],source_identity["role"],int(source_identity["epoch_tick"])),
                case,"source identity")
    evidence_role={"U","F40","F42","RR40","Once40","P40","PS40","shift100","shift198"}
    require(role in evidence_role and stage in STAGE_COUNTS,case,"registered role and stage")
    base=24 if role=="U" else 42 if role=="F42" else 40
    history=deque(maxlen=5)
    budget=set()
    last_pulse=0
    gate=role=="RR40"
    observed_bits=[]
    scores=Counter()
    for j,(raw,row) in enumerate(zip(evidence_rows,timeline,strict=True),1):
        loc=(case,j)
        require(raw["stage"]==stage and raw["role"]==row["role"]==role,loc,"same role and stage")
        require((int(raw["begin_ps"]),int(raw["end_ps"]))==(epoch+(j-1)*STEP_PS,epoch+j*STEP_PS),loc,"actual epoch and elapsed interval")
        require((int(row["begin_us"]),int(row["end_us"]))==((j-1)*100,j*100),loc,"published wall-time interval")
        p,s=recompute(history,cal)
        require(p==exact(row["P_exact"])==exact(row["P"]),loc,"exact P from previous five completed windows",p,row["P_exact"],row["P"])
        require(s==exact(row["S_exact"])==exact(row["S"]),loc,"exact S from immediately previous completed window",s,row["S_exact"],row["S"])
        p_high=p is not None and p>Fraction(17,20)
        s_high=s is not None and s>Fraction(28,25)
        require(row["P_high"]==("" if p is None else str(int(p_high))) and int(row["S_high"])==int(s_high) and
                int(row["invalid"])==int(j>=6 and p is None),loc,"strict thresholds and missing value handling")
        if p is not None and (role in ("P40","PS40") or role=="Once40" and j==6):
            gate=p_high
        actual_gate=int(row["gate"])
        require(actual_gate in (0,1) and ((j>=6 and role.startswith("shift")) or actual_gate==int(gate)),loc,"gate versus past-only control")
        observed_bits.append(actual_gate)
        pulse=0
        bucket=(j-6)//10
        if role=="PS40" and s_high and len(budget)<40 and bucket not in budget and (not last_pulse or j-last_pulse>=5):
            pulse=1
            budget.add(bucket)
            last_pulse=j
        require(int(row["pulse"])==pulse and int(row["period"])==base+pulse,loc,"pulse, period, spacing and budget")
        values=parts_of_sample(raw)
        c0=values[0][0]
        require([int(row[k]) for k in ("c0_b0","c0_b1","c0_total")]==[c0[0],c0[1],sum(c0)],loc,"independent actual CPU0 service and timeline")
        require(all(raw[k]==row[k] for k in CPU_COLUMNS),loc,"native L1D per-window integers and timeline")
        history.append(values)
        scores["p_valid"]+=p is not None
        scores["s_valid"]+=s is not None
        scores["decisions"]+=j>=6
    return stage,role,observed_bits,scores


def verify(signals,timeline,calibration,source_manifest,full):
    cal=calibrate(calibration)
    sources={}
    if source_manifest:
        for r in read_csv(source_manifest):
            c=r["case"]
            require(c not in sources and int(r["raw_probe_bytes"])>0 and all(
                len(r[k])==64 and all(x in "0123456789abcdef" for x in r[k])
                for k in ("raw_probe_sha256","schema_sha256","command_sha256")),source_manifest,c,"complete source anchors")
            sources[c]=r
    require(not full or sources,"full verification requires the source anchors")
    totals=Counter()
    counts=Counter()
    settings={}
    for (lhs,es),(rhs,ts) in zip(case_blocks(read_csv(signals)),case_blocks(read_csv(timeline)),strict=True):
        require(lhs==rhs,"case order in evidence and timeline differs",lhs,rhs)
        require(not sources or lhs in sources,lhs,"missing source anchor")
        stage,role,bits,scores=check_case(lhs,es,ts,cal,sources.get(lhs))
        settings[lhs]=(stage,role,bits)
        counts[stage]+=1
        totals.update(scores)
    require(settings,"no compared cases")
    require(not sources or sources.keys()==settings.keys(),"all declared source anchors checked")
    shifts=0
    for case,(stage,role,bits) in settings.items():
        if role.startswith("shift"):
            k=int(role.removeprefix("shift"))
            ref=case.removesuffix(role)+"P40"
            require(ref in settings and settings[ref][:2]==("R","P40"),case,ref,"required original P40")
            original=settings[ref][2]
            shifted=original[:5]+original[-k:]+original[5:-k]
            require(original[:5]==[0]*5 and shifted==bits,case,"exact original P40 shutter plan, rotated only windows 6–400")
            shifts+=1
    if full:
        require(counts==STAGE_COUNTS and shifts==8,"full 244+8 coverage",counts,shifts)
    print(f"PASS cases={len(settings)} windows={len(settings)*WINDOWS} decisions={totals['decisions']} "
          f"P_defined={totals['p_valid']} S_defined={totals['s_valid']} shifted={shifts} stages={dict(counts)}")
    print("PASS exact P/S, thresholds, pulse budget, gate states, CPU0 service and target cohorts")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    cmd=parser.add_subparsers(dest="command",required=True)
    e=cmd.add_parser("export",help="derive evidence from actual accepted native probe files")
    e.add_argument("--batch",type=Path,default=HERE.parent)
    e.add_argument("--groups",required=True)
    e.add_argument("--out",type=Path,required=True)
    e.add_argument("--origins",type=Path,required=True)
    m=cmd.add_parser("merge",help="stream the per-stage outputs into one portable evidence table")
    m.add_argument("--parts",type=Path,nargs="+",required=True)
    m.add_argument("--out",type=Path,required=True)
    m.add_argument("--origins",type=Path)
    m.add_argument("--origin-parts",nargs="+",type=Path)
    v=cmd.add_parser("verify",help="read-only exact arithmetic audit in the portable archive")
    v.add_argument("--evidence",type=Path,required=True)
    v.add_argument("--timeline",type=Path,required=True)
    v.add_argument("--calibration",type=Path,required=True)
    v.add_argument("--origins",type=Path)
    v.add_argument("--full",action="store_true")
    a=parser.parse_args()
    if a.command=="export":
        require(all(c in "ABCD" for c in a.groups),a.groups,"A/B/C/D export groups")
        export(a.batch,a.groups,a.out,a.origins)
    elif a.command=="merge":
        merged(a.parts,a.out,a.origins,a.origin_parts)
    else:
        verify(a.evidence,a.timeline,a.calibration,a.origins,a.full)


if __name__=="__main__":
    try:
        main()
    except (ValueError,OSError,KeyError,IndexError,csv.Error) as error:
        print(f"FAIL {error}",file=sys.stderr)
        raise SystemExit(1)
