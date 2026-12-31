"""Exact CPU gains, paired non-additivity and out-of-window direction checks."""
from collections import Counter,defaultdict
from fractions import Fraction

from analyze import phase_at
from audit_cases import START
from native_support import US, verify_interval, residual
from schedule import ARM,G,HOLD,WINDOWS

def endpoint(series,offset):
    return series[1][START+offset*US]

def insts(series,begin,end):
    a,b=(endpoint(series,x) for x in (begin,end))
    result=[y["inst"]-x["inst"] for x,y in zip(a["cpu"],b["cpu"],strict=True)]
    assert min(result)>=0
    return result

def ratio(value,base):
    return Fraction(value,base) if base else None

def encode(value):
    return "" if value is None else float(value)

def direction(value):
    if value is None:
        return "na"
    if value>Fraction(1,100):
        return "0"
    if value<-Fraction(1,100):
        return "1"
    return "ambiguous"

def above(b,a,u):
    return ratio(b-a,u)

def paired_window(load,t,begin,end,data):
    counts={arm:insts(s,begin,end) for arm,s in data.items()}
    size=end-begin
    for arm,s in data.items():
        lo,hi=(endpoint(s,p) for p in (begin,end))
        assert all(y["cycles"]-x["cycles"]==size*1000 for x,y in zip(lo["cpu"],hi["cpu"],strict=True)),(load,t,arm,lo["tick"])
    return [dict(input=load,t=t,w=size,cpu=i,**{arm:counts[arm][i] for arm in ("u","a","b0","b1","r0","r1","b01")})
            for i in range(4)]

def paired_contrasts(points,data,begin,end):
    for r in points:
        a,u=r["a"],r["u"]
        for label,key in (("no_borrow","b"),("borrow","r")):
            g0,g1,g01=(above(r[arm],a,u) for arm in (key+"0",key+"1","b01"))
            x=ratio(r[key+"0"]-r[key+"1"],u)
            interaction=ratio(r["b01"]-r[key+"0"]-r[key+"1"]+a,u)
            if u:
                assert x==g0-g1 and interaction==g01-g0-g1
            states={arm:phase_at(data[arm][2],(begin,end),"actual_tick") for arm in ("u","a",key+"0",key+"1","b01")}
            yield dict(input=r["input"],t=r["t"],w=r["w"],cpu=r["cpu"],policy=label,
                g0=encode(g0),g1=encode(g1),g01=encode(g01),x=encode(x),interaction=encode(interaction),
                x_num=r[key+"0"]-r[key+"1"],interaction_num=r["b01"]-r[key+"0"]-r[key+"1"]+a,
                denominator=u,direction=direction(x),same_state=int(len(set(states.values()))==1 and
                    all(len(item)==1 for s in states.values() for item in s.split("/"))),
                **{f"phase_{arm}":v for arm,v in states.items()})

def dose(load,t,arm,series):
    a,b=(endpoint(series,x) for x in (t+G,t+HOLD))
    d=verify_interval(a,b)
    n0,n1=(d[f"grant{i}"] for i in (0,1))
    blocked=sum(d[f"blocked{i}"] for i in (0,1))
    replaced=sum(d[f"borrowed{i}"] for i in (0,1))
    assert blocked==replaced+d["gate_idle"]
    mask,borrow=ARM[arm]
    assert not ((mask&1 and n0) or (mask&2 and n1))
    return dict(input=load,t=t,arm=arm,slots=d["slots"],video=d["grant_isp"]+d["grant_display"],n0=n0,n1=n1,
        blocked=blocked,replaced=replaced,forced_idle=d["gate_idle"],natural_idle=d["natural_idle"],
        tiles0=b["npu"][0]["complete_lifetime"]-a["npu"][0]["complete_lifetime"],
        tiles1=b["npu"][1]["complete_lifetime"]-a["npu"][1]["complete_lifetime"],
        residual=int(any(mask&(1<<i) and any(residual(a,i)) for i in (0,1))),
        replaced0=d["borrowed0"],replaced1=d["borrowed1"],blocked0=d["blocked0"],blocked1=d["blocked1"],
        isp=d["grant_isp"],display=d["grant_display"])

def predict(all_heads,remainder,onsets):
    for load,times in onsets.items():
        for pos,t in enumerate(times):
            for w in (20,50):
                for cpu in range(4):
                    for policy,arm in (("no_borrow","b"),("borrow","r")):
                        first=all_heads[load,t,w][cpu]
                        pred=ratio(first[arm+"0"]-first[arm+"1"],first["u"])
                        for comparison,future,overlap in (
                            ("disjoint_remainder",t,0),
                            ("next_onset",times[pos+1] if pos+1<len(times) else None,
                             max(0,t+G+w-(times[pos+1]+G)) if pos+1<len(times) else 0)):
                            if future is None:
                                continue
                            second=remainder[load,t,w][cpu] if comparison=="disjoint_remainder" else all_heads[load,future,100][cpu]
                            observed=ratio(second[arm+"0"]-second[arm+"1"],second["u"])
                            pred_dir,actual_dir=direction(pred),direction(observed)
                            yield dict(input=load,t=t,next_t=future,w=w,cpu=cpu,policy=policy,
                                comparison=comparison,overlap_us=overlap,
                                effective100_overlap_us=max(0,t+100-future) if comparison=="next_onset" else 0,
                                pre_x=encode(pred),observed_x=encode(observed),pred=pred_dir,actual=actual_dir,
                                correct="" if "na" in (pred_dir,actual_dir) else int(pred_dir==actual_dir))
