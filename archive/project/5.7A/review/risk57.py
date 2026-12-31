#!/usr/bin/env python3
"""SOC57A second implementation of F40 strata using independently audited counters."""
import argparse, csv, gzip, json, hashlib, bisect
from collections import defaultdict,Counter
from fractions import Fraction as F
from pathlib import Path
import sys
HERE=Path(__file__).resolve().parent
NA="NA"
KEYS=("scope","group","stratum","target","support","signal")
SIGNALS=("M0","Mmax","S0","S")
BANDS=("85_90","90_95","95_100")

def need(flag,*info):
    if not flag:raise ValueError(info)

def value(text):
    return None if text in ("","NA") else F(text)

def div(x,y):
    return x/y if y else NA

def pairs(file):
    cases=defaultdict(list)
    with gzip.open(file,"rt",newline="",encoding="utf-8") as fp:
        for row in csv.DictReader(fp):
            c=row["case"]
            if c.endswith("-F40"):cases[c].append(row)
    need(len(cases)==10,"F40 inputs")
    for c,records in cases.items():
        need([int(r["slice"]) for r in records]==list(range(1,401)),c,"contiguous F40")
        for j in range(5,400):
            a,b=records[j-1:j+1]
            need(int(a["gate"])==0,c,"F40 active gate")
            mask,nxt=int(a["mask"]),int(b["mask"])
            ms=[value(a[f"M{i}"]) for i in range(4)]
            ss=[value(a[f"S{i}"]) for i in range(4)]
            s=max((v for v in ss if v is not None),default=None)
            need(s==value(a["S"]),c,"S maximum")
            p=value(a["P"])
            band=None
            if p is not None and p>F(17,20):
                band=BANDS[int(p>F(9,10))+int(p>F(19,20))]
            obs=dict(case=c,j=j,program=c.split("-")[0],mask=mask,next_mask=nxt,P=p,band=band,
                     M0=ms[0],Mmax=max((v for v in ms if v is not None),default=None),S0=ss[0],S=s,
                     phases=[a[f"cpu{i}_state"] for i in (0,1,3)])
            obs["common"]=all(obs[k] is not None for k in SIGNALS)
            yield obs

def rank(sample,label,signal):
    # For each positive, count strictly smaller negatives and ties. Never compare
    # different case IDs. Within-band support is a second independent count.
    neg=defaultdict(list)
    for r in sample:
        if not r["next_mask"]&label:
            for b in ("*",r["band"]):neg[r["case"],b].append(r[signal])
    for seq in neg.values():seq.sort()
    result=[0,0,0,0]
    for r in sample:
        if r["next_mask"]&label:
            for k,b in enumerate(("*",r["band"])):
                a=neg[r["case"],b]
                x=r[signal]
                result[k*2]+=len(a)
                result[k*2+1]+=bisect.bisect_left(a,x)+bisect.bisect_right(a,x)
    return result

def buckets(data):
    aggregate=defaultdict(list)
    for r in data:
        case=r["case"]
        j=r["j"]
        p0,p1,p3=r["phases"]
        strata={"case":"all","cpu0_phase":p0,"other_phase":p1+"|"+p3,"joint_phase":"|".join((p0,p1,p3)),
                "half":("last" if j>200 else "first"),"stride5":str(j%5)}
        for scope,s in strata.items():aggregate[scope,case,s].append(r)
        aggregate["program",r["program"],"all"].append(r)
        for band in BANDS:
            pool=aggregate["p_band",case,band]
            if r["band"]==band:pool.append(r)
    return aggregate

def statistics(data):
    for (scope,group,stratum),rows in buckets(data).items():
        for target,label,onset in (("any",15,0),("cpu0",1,0),("new",15,1),("new0",1,1)):
            pop=[x for x in rows if not onset or not (x["mask"]&label)]
            event=lambda x:bool(x["next_mask"]&label)
            high=[x for x in pop if x["band"] is not None]
            missing=sum(x["P"] is None for x in pop)
            nh=len(high)
            positives=sum(map(event,high))
            for name in SIGNALS:
                for support in ("common","own"):
                    subset=[x for x in high if x["common"] or (support=="own" and x[name] is not None)]
                    n=len(subset);h=sum(map(event,subset))
                    pairs2,num2,band_n,band_num2=rank(subset,label,name)
                    pn,ps,pbn,pbs=rank(subset,label,"P")
                    need((pairs2,band_n)==(pn,pbn),scope,group,"pair denominator")
                    vals=dict(scope=scope,group=group,stratum=stratum,target=target,support=support,signal=name,
                              all_n=len(pop),all_events=sum(map(event,pop)),p_missing=missing,
                              p_not_high=len(pop)-missing-nh,high_n=nh,high_events=positives,high_risk=div(positives,nh),
                              valid=n,valid_events=h,valid_risk=div(h,n),coverage=div(n,nh),
                              missing=nh-n,missing_events=positives-h,pos_neg_pairs=pairs2,rank_score_x2=num2,
                              p_rank_score_x2=ps,auc=div(num2,pairs2*2),auc_p=div(ps,pairs2*2),band_pairs=band_n,
                              band_rank_score_x2=band_num2,band_p_score_x2=pbs,band_auc=div(band_num2,band_n*2),
                              band_auc_p=div(pbs,band_n*2))
                    if name in ("S","S0"):
                        alert=[x for x in subset if x[name]*25>28]
                        tp=sum(map(event,alert));fp=len(alert)-tp
                        vals.update(alerts=len(alert),tp=tp,fp=fp,fn=h-tp,tn=n-h-fp,alert_risk=div(tp,len(alert)),
                                    recall=div(tp,h),fpr=div(fp,n-h))
                    else:
                        vals.update({k:NA for k in ("alerts","tp","fp","fn","tn","alert_risk","recall","fpr")})
                    yield vals

def write(file,rows):
    with file.open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

def diff(rows,other):
    def key(r):return tuple(r[k] for k in KEYS)
    m={key(r):r for r in rows}
    need(len(m)==len(rows),"duplicates")
    count=0
    errors=[]
    with other.open("r",newline="",encoding="utf-8-sig") as src:
        for r in csv.DictReader(src):
            ref=m.pop(key(r),None)
            need(ref is not None,"missing stratum in independent recomputation",key(r))
            need(set(ref)==set(r),"differing fields",set(ref)^set(r))
            for col,val in ref.items():
                count+=1
                if str(val)!=r[col]:
                    errors.append(dict(zip(KEYS,key(r)),column=col,independent=str(val),main=r[col]))
    need(not m,"missing main strata",len(m))
    return count,errors

def selftest():
    rows=[]
    # Tied positive and negative in one band, unequal scores across bands, one singleton layout.
    for c,y,v,p in (("x",1,3,90),("x",0,3,90),("x",0,1,98),("y",1,4,99)):
        rows.append(dict(case=c,next_mask=y,P=F(p,100),M0=F(v),band="85_90" if p==90 else "95_100"))
    need(rank(rows,1,"M0")==[2,3,1,1],"AUC mask tie test")
    need(rank(rows,1,"P")==[2,1,1,1],"baseline exact equality and band test")
    need(rank(rows,2,"M0")==[0,0,0,0],"empty support")
    print("rank selftest passed")

def main():
    cmd=argparse.ArgumentParser()
    cmd.add_argument("--selftest",action="store_true")
    cmd.add_argument("--compare",type=Path)
    opts=cmd.parse_args()
    if opts.selftest:return selftest()
    source=HERE/"windows.csv.gz"
    out=HERE/"risk_strata.csv"
    rows=list(statistics(pairs(source)))
    write(out,rows)
    digest=lambda f:hashlib.sha256(f.read_bytes()).hexdigest()
    result=dict(inputs=10,pairs=3950,rows=len(rows),audit_sha256=digest(out),input_sha256=digest(source))
    if opts.compare:
        tested,errors=diff(rows,opts.compare)
        result.update(compared_sha256=digest(opts.compare),cells=tested,differences=len(errors))
        if errors:write(HERE/"risk_errors.csv",errors)
    write(HERE/"risk_check.csv",[result])
    print(json.dumps(result))
    need(not result.get("differences"),"see review/risk_errors.csv")

if __name__=="__main__":main()
