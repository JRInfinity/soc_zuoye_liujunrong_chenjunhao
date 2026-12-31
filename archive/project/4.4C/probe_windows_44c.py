"""Compare the actual phase in each probe window and retain per-source service counts."""
import csv
from collections import Counter
import json

from plan import BATCH,EPOCH,US,mains
from run import official
from audit_44c import get_logs
from native_support import csv_rows,table

POLICIES=("active","neutral","probe")


def by_core(run):
    result={1:[],3:[]}
    with (run/"switches.tsv").open(newline="") as f:
        for r in csv.DictReader(f,delimiter="\t"):
            result[int(r["cpu"])].append((int(r["actual_tick"]),r["state"]))
    return result


def phase_trace(marks,begin,end):
    initial=next((label for t,label in reversed(marks) if t<=begin),"prestart")
    return [initial,*[s for t,s in marks if begin<t<=end]]


def run_windows(case):
    run=official(case)
    edges={e[0]:e for e in get_logs(run,"edges.jsonl")}
    votes=get_logs(run,"votes.jsonl")
    marks=by_core(run)
    stats=Counter()
    out=[]
    for k,vote in enumerate(votes):
        base=k*1000
        for i in range(2):
            device=(k+i)%2
            onset=base+(60 if i==0 else 180)
            edge={t:edges[onset+t] for t in (-50,0,10,60)}
            assert edge[0][2]==edge[10][2]==(1<<device)
            assert edge[10][4]==vote["residual"][device]
            t0,t1,t2,t3=[EPOCH+(onset+t)*US for t in (-50,0,10,60)]
            before,after,gap=(
                [phase_trace(ms,x,y) for ms in marks.values()] for x,y in ((t0,t1),(t2,t3),(t1,t2)))
            cross_pre=int(any(len(x)>1 for x in before))
            cross_post=int(any(len(x)>1 for x in after))
            cross_gap=int(any(len(x)>1 for x in gap))
            pair_cross=int(bool(cross_pre or cross_post or cross_gap))
            boundary_delta={}
            for lo,hi,tag in ((0,60,"pause"),(10,60,"during"),(-50,0,"pre")):
                left,right=edge[lo][1],edge[hi][1]
                for indexes,name in (([6],"slots"),([18],"n0"),([19],"n1"),([20],"isp"),([21],"display"),
                                     ([9],"blocked"),([8],"natural")):
                    boundary_delta[f"{tag}_{name}"]=sum(right[j]-left[j] for j in indexes)
            assert boundary_delta[f"pause_n{device}"]==boundary_delta[f"during_n{device}"]==0
            label=("first","second")[i]
            stats[f"{label}_cross_pair"]+=pair_cross
            stats[f"dev{device}_cross_gap"]+=cross_gap
            stats[f"{label}_cross_gap"]+=cross_gap
            stats[f"dev{device}_cross_pair"]+=pair_cross
            out.append(dict(case=case.name,k=k,order=i,device=device,onset_us=onset,
                       begin_pre_ps=t0,end_pre_ps=t1,begin_during_ps=t2,end_during_ps=t3,
                       phase_pre_c1="|".join(before[0]),phase_pre_c3="|".join(before[1]),
                       phase_post_c1="|".join(after[0]),phase_post_c3="|".join(after[1]),
                       cross_pre=cross_pre,cross_post=cross_post,cross_gap=cross_gap,cross_probe=pair_cross,
                       residual=int(any(edge[10][4])),**boundary_delta))
    assert len(out)==80
    return out,dict(stats)


def main():
    summary={r["case"]:r for r in csv_rows(BATCH/"probe_diagnostics.csv")}
    out=[]
    for case in mains():
        if case.mode not in POLICIES:
            continue
        rows,extra=run_windows(case)
        out.extend(rows)
        summary[case.name].update(extra)
    assert len(out)==4800 and len(summary)==60
    table(BATCH/"probe_windows.csv",out)
    table(BATCH/"probe_diagnostics.csv",summary.values())
    print("4800 actual pause windows with phase boundaries and source grants PASS",flush=True)

if __name__=="__main__":
    main()

