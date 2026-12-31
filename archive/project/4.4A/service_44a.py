"""Actual DRAM reservations and bank transitions over an event-before window."""
from collections import defaultdict
import re

from native_support import BANK_FIELDS, MEM_FIELDS, diff

ARM_ORDER=("a","b0","b1","r0","r1","b01")

def source_label(name, direction=None):
    if re.fullmatch(r"cpu[0-3]\.data",name):
        return "c"+name[3]
    return {"npu0":"n0","npu1":"n1","stream0":"isp","stream1":"display",
            "writebacks":"wb"}.get(name,"other")

def window(a,b,schema):
    assert a["hard"] and b["hard"]
    source_rows=[]
    bank_rows=[]
    evictions=[]
    groups=defaultdict(lambda:defaultdict(int))
    credit=defaultdict(int)
    for key in sorted(b["bank"]):
        requestor,direction,rank,bank=key
        raw=diff(a["bank"].get(key,{}),b["bank"][key],BANK_FIELDS)
        assert all(v>=0 for v in raw.values())
        if not raw["scheduled"]:
            assert not any(raw.values())
            continue
        assert raw["scheduled"]==raw["hit"]+raw["no_open"]+raw["different_open"]
        assert raw["entry_to_selection"]<=raw["entry_to_column"]<=raw["entry_to_data_end"]
        credit[requestor,direction]+=raw["scheduled"]
        group=groups[source_label(requestor,direction),"W" if direction else "R"]
        for k,v in raw.items():
            group[k]+=v
        bank_rows.append(dict(requestor=requestor,src=source_label(requestor,direction),
            rw="W" if direction else "R",rank=rank,bank=bank,**raw))
    for key,end in sorted(b["source"].items()):
        name,d=key
        begin=a["source"][key]
        delta=diff(begin,end,MEM_FIELDS[3:])
        assert all(v>=0 for v in delta.values()),key
        assert delta["scheduled"]==credit[key],(key,delta,credit[key])
        assert delta["ingress"]-delta["merged_or_forwarded"]-delta["scheduled"]==end["pending"]-begin["pending"]
        if any(delta.values()) or begin["pending"] or end["pending"] or begin["data_end_max"]>a["tick"] or end["data_end_max"]>b["tick"]:
            source_rows.append(dict(requestor=name,src=source_label(name,d),rw="W" if d else "R",**delta,
                queue0=begin["pending"],queue1=end["pending"],
                column_left0_ps=max(0,begin["column_max"]-a["tick"]),
                column_left1_ps=max(0,end["column_max"]-b["tick"]),
                data_left0_ps=max(0,begin["data_end_max"]-a["tick"]),
                data_left1_ps=max(0,end["data_end_max"]-b["tick"])))
    names=schema["requestors"]
    for key in sorted(b["evict"]):
        opener,issuer,rank,bank=key
        count=b["evict"][key]-a["evict"].get(key,0)
        assert count>=0
        if count:
            name=lambda x:names[x] if 0<=x<len(names) else "unknown"
            evictions.append(dict(opener_id=opener,issuer_id=issuer,opener=name(opener),
                                  issuer=name(issuer),rank=rank,bank=bank,count=count))
    assert sum(r["count"] for r in evictions)==sum(r["different_open"] for r in bank_rows)
    rows=[dict(src=src,rw=rw,total=v["scheduled"],hit=v["hit"],closed=v["no_open"],
            conflict=v["different_open"],wait_select_ps=v["entry_to_selection"],wait_cmd_ps=v["entry_to_column"],
            conflict_per_1000=1000*v["different_open"]/v["scheduled"])
          for (src,rw),v in sorted(groups.items())]
    return rows,bank_rows,source_rows,evictions

def map_a(input_name,a,b,schema,native_rows):
    _,banks,_,_=window(a,b,schema)
    bins=defaultdict(lambda:[0]*4)
    proof=defaultdict(int)
    for row in native_rows:
        proof[row["requestor"],("W" if int(row["direction"]) else "R"),int(row["rank"]),int(row["bank"])]+=int(row["scheduled"])
    assert { (r["requestor"],r["rw"],r["rank"],r["bank"]):r["scheduled"] for r in banks }==dict(proof)
    for row in banks:
        src=row["src"]
        if src=="other" or src.startswith("c") and row["rw"]!="R":
            continue
        key=src,row["rank"],row["bank"]
        for i,col in enumerate(("scheduled","hit","no_open","different_open")):
            bins[key][i]+=row[col]
    return [dict(input=input_name,src=src,rank=rank,bank=bank,total=v[0],hit=v[1],closed=v[2],conflict=v[3])
            for (src,rank,bank),v in sorted(bins.items())]

def requestors(input_name,schema):
    return [dict(input=input_name,requestor_id=i,requestor=name,src=source_label(name),
                 mapping="cpu_data" if re.fullmatch(r"cpu[0-3]\.data",name) else
                 "shared_writeback" if name=="writebacks" else "named_device" if source_label(name)!="other" else "unassigned_other")
            for i,name in enumerate(schema["requestors"])]
