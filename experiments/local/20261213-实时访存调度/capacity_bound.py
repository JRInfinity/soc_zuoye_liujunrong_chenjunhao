"""Certify a lower bound on media losses under a *given* DMA slot trace.

Each observed subwindow is the delta between two cumulative gem5 snapshots.
No per-device grants or observed failures enter the bound. All opportunities
are generously made available to the two media sources. We may use disjoint
intervals only when combining lower bounds.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate,product
from random import Random

from audit import rows
from compare import write
from timing import Timing,FRAGMENTS,HEIGHT,CLOCK_NS

RATES=(60,75,90,105,120)
BUFFER=3
STEP=4
SEGMENT_US=100


def ceiling(fps):
    return min(96,10**9 // (CLOCK_NS*STEP*2*FRAGMENTS*HEIGHT*fps) * STEP)


@dataclass(frozen=True)
class Witness:
    start:int
    stop:int
    isp:int
    display:int
    slots:int
    forced:int

    def row(self):
        return dict(begin_us=self.start*SEGMENT_US,end_us=self.stop*SEGMENT_US,
                    isp_arrivals=self.isp,display_deadlines=self.display,slots=self.slots,
                    forced_line_events=self.forced)


def bound(isp,display,slots,buffer=BUFFER,fragments=FRAGMENTS):
    required=max(0,isp-buffer)+max(0,display-buffer)
    return max(0,required-slots//fragments)


def certificate(isp,display,slots,buffer=BUFFER,fragments=FRAGMENTS):
    n=len(slots)
    assert len(isp)==len(display)==n and n>0 and buffer>=0 and fragments>0
    assert all(isinstance(x,int) and x>=0 for seq in (isp,display,slots) for x in seq)
    a,b,s=(list(accumulate(seq,initial=0)) for seq in (isp,display,slots))
    # Higher loss bound is better. Break ties with fewer disjoint witnesses,
    # then a shorter sum of lengths. A run may have no positive certificate.
    best=[(0,0,0)]
    choice=[None]
    single=None
    for j in range(1,n+1):
        score=best[-1]
        winner=None
        for i in range(j):
            x,y,z=a[j]-a[i],b[j]-b[i],s[j]-s[i]
            q=bound(x,y,z,buffer,fragments)
            if not q:
                continue
            if single is None or (q,i-j)>(single.forced,single.start-single.stop):
                single=Witness(i,j,x,y,z,q)
            p,k,h=best[i]
            candidate=(p+q,k-1,h+i-j)
            if candidate>score:
                score=candidate
                winner=Witness(i,j,x,y,z,q)
        best.append(score)
        choice.append(winner)
    picked=[]
    j=n
    while j:
        w=choice[j]
        if w is None:
            j-=1
        else:
            picked.append(w)
            j=w.start
    picked.reverse()
    assert sum(w.forced for w in picked)==best[-1][0]
    assert all(x.stop<=y.start for x,y in zip(picked,picked[1:]))
    assert single is None or single.forced<=best[-1][0]
    return best[-1][0],picked,single


def self_test():
    assert [ceiling(f) for f in RATES]==[84,68,56,48,40]
    for f in RATES:
        assert Timing(f,ceiling(f)).mean_load<=1<Timing(f,ceiling(f)+STEP).mean_load
    assert bound(81,81,13158)==10
    assert bound(81,81,14040)==0
    assert bound(1,3,0)==0 and bound(4,3,89)==1
    assert certificate([4,0,4],[4,0,4],[0,1000,0])[0]==4
    # On short traces, compare the DP to every partition of the timeline.
    # Empty gaps may be included as zero-value intervals without cost.
    rnd=Random(20261213)
    for n in range(1,9):
        for _ in range(15):
            a,b,s=[[rnd.randrange(1,limit+1) for _ in range(n)] for limit in (9,9,950)]
            optimum=0
            for joins in product((0,1),repeat=n-1):
                cuts=[0]+[i+1 for i,v in enumerate(joins) if v]+[n]
                score=sum(bound(sum(a[i:j]),sum(b[i:j]),sum(s[i:j])) for i,j in zip(cuts,cuts[1:]))
                optimum=max(optimum,score)
            assert certificate(a,b,s)[0]==optimum
    # Generate lawful traces from finite buffers. Unfilled Display lines need
    # 90 grants; queued ISP jobs consume 90 before releasing a slot. Here the
    # sink can only prefetch whole lines, one allowed behavior of the model.
    for _ in range(60):
        a,b,s=[],[],[]
        losses=0
        occupied=rnd.randrange(4)
        ready=rnd.randrange(4)
        for j in range(20):
            arrivals=rnd.randrange(6)
            consume=rnd.randrange(6)
            total=rnd.randrange(950)
            isp_share=rnd.randrange(total+1)
            ready=min(BUFFER,ready+(total-isp_share)//FRAGMENTS)
            delivered=min(ready,consume)
            ready-=delivered
            occupied-=min(occupied,isp_share//FRAGMENTS)
            admitted=min(BUFFER-occupied,arrivals)
            occupied+=admitted
            losses+=arrivals-admitted+consume-delivered
            a.append(arrivals)
            b.append(consume)
            s.append(total)
        assert certificate(a,b,s)[0]<=losses
    print("Capacity arithmetic, 120 exhaustive partition checks and 60 legal queue traces passed.")


def streams(r):
    slots=[int(x) for x in r["slot_counts"].split("|")]
    isp,display=([int(x,16) for x in r[name+"_raster_deltas"]] for name in ("isp","display"))
    f=int(r["fps"])
    assert len(slots)==len(isp)==len(display)==340
    assert min(slots)>0
    rate=Fraction(f*HEIGHT*SEGMENT_US,10**6)
    for stream in (isp,display):
        assert all(abs(value-rate)<=1 for value in stream)
        assert abs(sum(stream)-rate*340)<=1
    return isp,display,slots


def analyze():
    summary,witnesses=[],[]
    for f in RATES:
        raw=rows(f"cap_intervals_{f}.csv")
        assert len(raw)==6 and len({(r["policy"],r["cap"]) for r in raw})==6
        assert {int(r["cap"]) for r in raw}=={96,ceiling(f)}
        arrivals=[]
        for r in raw:
            assert int(r["fps"])==f
            i,d,s=streams(r)
            arrivals.append((i,d))
            forced,cert,single=certificate(i,d,s)
            info=dict(fps=f,policy=r["policy"],cap=int(r["cap"]))
            for w in cert:
                witnesses.append(dict(**info,**w.row()))
            summary.append(dict(**info,slots=sum(s),isp_lines=sum(i),display_lines=sum(d),
                                min_lost_events=forced,witness_count=len(cert),
                                single_lower_bound=0 if single is None else single.forced,
                                single_start_us="" if single is None else SEGMENT_US*single.start,
                                single_end_us="" if single is None else SEGMENT_US*single.stop))
        assert all(v==arrivals[0] for v in arrivals)
    if witnesses:
        write("capacity_witnesses.csv",witnesses)
    write("capacity_bounds.csv",summary)
    return summary


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    self_test()
    for row in analyze():
        if row["min_lost_events"]>0:
            print(row)


if __name__=="__main__":
    main()
