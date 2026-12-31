"""Build the standalone time-window comparison from the real gate traces."""
from __future__ import annotations

import json
from cap_audit import report, period, total
from capacity_bound import RATES,ceiling,FRAGMENTS,BUFFER,Timing
from audit import DATA

ROOT=DATA.parent


def build():
    main,traces,cert=report()
    payload={}
    for f in RATES:
        collection={}
        for p in ("rt","slack4","guard1024"):
            pair=[]
            for limit in (96,ceiling(f)):
                r=main[f,p,limit]
                a,d,s=traces[f,p,limit]
                w=next(k for k in cert if (k["fps"],k["policy"],k["cap"])==(f,p,limit))
                focus=[int(w[k])//100 for k in ("single_start_us","single_end_us")] if w["single_lower_bound"] else []
                pair.append(dict(cap=limit,period=[period(x) for x in s],slots=s,ipc=float(r["min_ipc"]),
                                 npu=total(r),isp=int(r["isp_loss"]),display=int(r["display_loss"]),
                                 ok=bool(int(r["passes"])),gap=max(float(r[f"max_gap{i}_us"]) for i in (0,1)),
                                 first=int(r["first_cap_slice"] or 0),strong=w["single_lower_bound"],focus=focus))
            collection[p]=pair
        payload[f]=dict(arrivals=a,deadlines=d,critical=float(Timing(f,1).line_ns/(2*FRAGMENTS)),records=collection)
    template=(ROOT/"capacity.tmpl").read_text(encoding="utf-8")
    assert template.count("__CAPACITY_DATA__")==1
    data=json.dumps(dict(levels=payload,buffer=BUFFER,fragments=FRAGMENTS),ensure_ascii=False,allow_nan=False,separators=(",",":"))
    html=template.replace("__CAPACITY_DATA__",data)
    (ROOT/"反馈限速与丢行.html").write_text(html,encoding="utf-8")
    print("Embedded 30 measured traces and paired media clocks.")


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    build()
