"""Build a self-contained comparison from verified, matched closed-loop points."""
from __future__ import annotations
import csv
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
NAMES = {
    "rr": "可借额度轮询 RR",
    "rt": "静态实时优先 RT",
    "slack": "普通余量 4 μs",
    "slack-npu-rr": "4 μs + NPU 组内轮询",
    "service6": "固定余量 6 μs",
    "guard512": "联合截止检查 512 ns",
    "guard1024": "联合截止检查 1,024 ns",
}
STAGES = {
    "screen": {"name":"2 ms 初筛","note":"2 ms 只适合发现明显失约。绿色格仅表示在这 2 ms 内达标，需与长窗对照。"},
    "long": {"name":"长窗复核","note":"复核仅覆盖选出的坐标。30 Hz 为 33.4 ms，其他频率为 17 ms。各策略只有同一坐标、同一窗口的结果可以直接配对。"},
    "multi": {"name":"34 ms 跨帧","note":"跨帧复核只覆盖 60、75、90、105 Hz 的双 16 周期配置。34 ms 含起始的 17 ms，两个时长的结果有重叠，不能当作独立重复实验。"},
}


def prepare(records):
    payload=[]
    unique=set()
    windows={}
    for raw in records:
        s,p=raw["scope"],raw["policy"]
        f,c,us=[int(raw[k]) for k in ("fps","cycles","window_us")]
        key=(s,p,f,c)
        assert key not in unique and p in NAMES and s in STAGES, key
        assert f in (30,60,75,90,105,120) and c in (800,256,64,16), key
        assert us > 0 and windows.setdefault((s,f,c),us)==us, (key,us)
        assert s!="screen" or us==2000
        assert s!="long" or us==(33400 if f==30 else 17000)
        assert s!="multi" or us*f >= 2_000_000
        unique.add(key)
        low,sub=map(float,(raw["min_ipc"],raw["worst_slice_ipc"]))
        n0,n1,isp,display=(int(raw[k]) for k in ("npu0_tiles","npu1_tiles","isp_lost_lines","display_lost_lines"))
        assert all(math.isfinite(q) and q>=0 for q in [low,sub,n0,n1,isp,display]),key
        assert raw["origin"] and n0+n1 > 0
        payload.append(dict(scope=s,p=p,hz=f,cy=c,us=us,min=low,sub=sub,n0=n0,n1=n1,isp=isp,disp=display))
    return payload


def build(source=DATA / "boundary.csv", dest=ROOT / "二维性能边界.html", default="guard1024"):
    with source.open(encoding="utf-8-sig", newline="") as f:
        records=list(csv.DictReader(f))
    payload=prepare(records)
    from per_unit import NAMES as UNIT_FILES, checked_index, key
    if any((source.parent / name).exists() for name in UNIT_FILES):
        details=checked_index(records,source.parent)
        for item,record in zip(payload,records):
            item.update(details[key(record)])
    if any(p["scope"]=="multi" for p in payload):
        from holdout import POLICIES, check_multi
        check_multi()
        with (source.parent / "multi_detail.csv").open(encoding="utf-8-sig",newline="") as f:
            detailed={(int(r["fps"]),POLICIES[r["policy"]]):r for r in csv.DictReader(f)}
        for item in payload:
            if item["scope"]!="multi":
                continue
            r=detailed[(item["hz"],item["p"])]
            item["halves"]=[dict(isp=int(r[h+"_isp_loss"]),disp=int(r[h+"_display_loss"]),
                                npu=int(r[h+"_npu0"])+int(r[h+"_npu1"]),slots=int(r[h+"_slots"]))
                             for h in ("pre17","post17")]
            item["first"]={k:float(r[k+"_first_loss_us"])/1e3 for k in ("isp","display") if r[k+"_first_loss_us"]}
    assert payload
    assert any(r["scope"]=="long" and r["hz"]==75 and r["cy"]==16 and r["p"]==default for r in payload)
    template=(ROOT / "boundary.tmpl").read_text(encoding="utf-8")
    assert template.count("__BOUNDARY_DATA__")==1
    obj=dict(rows=payload,names=NAMES,scopes=STAGES,defaultScope="multi" if any(r["scope"]=="multi" for r in payload) else "long",defaultPolicy=default)
    js=json.dumps(obj,ensure_ascii=False,separators=(",",":"),allow_nan=False).replace("<",r"\u003c")
    dest.write_text(template.replace("__BOUNDARY_DATA__",js), encoding="utf-8")
    print(f"{len(payload)} unique measurements, {len(js)} characters of data")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    build()
