"""Check the portable analysis directory and optionally build a verified ZIP."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from audit import DATA, rows
from build_boundary import prepare

ROOT=DATA.parent
MANIFEST="SHA256SUMS.txt"
EXTS={".md",".py",".cc",".hh",".html",".tmpl",".csv",".log",".patch",".txt",".svg"}


def digest(content):
    return hashlib.sha256(content).hexdigest()


def inventory():
    items = {}
    for p in ROOT.rglob("*"):
        if not p.is_file() or p.suffix not in EXTS or p.name==MANIFEST:
            continue
        name=p.relative_to(ROOT).as_posix()
        if any(part.startswith((".","__")) for part in p.relative_to(ROOT).parts):
            continue
        assert not p.is_symlink() and p.resolve().is_relative_to(ROOT.resolve())
        assert len(p.relative_to(ROOT).parts)==1 or p.relative_to(ROOT).parts[0] in ("data","implementation")
        items[name]=p.read_bytes()
    return dict(sorted(items.items()))


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links=[]
        self.ids=set()

    def handle_starttag(self, tag, attrs):
        attr=dict(attrs)
        if "id" in attr:
            assert attr["id"] not in self.ids, attr["id"]
            self.ids.add(attr["id"])
        for key in ("href","src"):
            if key in attr:
                self.links.append(attr[key])


def check_links(files):
    count=0
    for name,blob in files.items():
        if not name.endswith((".md",".html")):
            continue
        doc=blob.decode("utf-8-sig")
        if name.endswith(".md"):
            urls=re.findall(r"\]\(([^)]+)\)",doc)
        else:
            parsed=LinkParser()
            parsed.feed(doc)
            urls=parsed.links
            assert all(not u.startswith(("http:","https:","//","file:")) for u in urls)
        for url in urls:
            if url.startswith(("#","https://","http://")):
                continue
            target=unquote(url.split("#")[0].strip("<>"))
            link=(Path(name).parent / target).as_posix()
            assert link in files, (name,link)
            count+=1
    return count


def check_chart(files):
    chart=files["二维性能边界.html"].decode("utf-8")
    raw=re.search(r'<script id="source" type="application/json">([^<]+)</script>',chart)
    source=json.loads(raw.group(1))
    actual=source["rows"]
    expected=prepare(rows("boundary.csv"))
    assert len(actual)==len(expected)
    for a,b in zip(actual,expected):
        assert all(a[k]==v for k,v in b.items())
        if "ipc" in a:
            assert len(a["ipc"])==4 and len(a["gaps"])==2
            assert abs(min(a["ipc"])-a["min"]) <= 5.1e-8
    if any(p["scope"]=="multi" for p in actual):
        assert all("ipc" in p for p in actual)
    return len(expected)


def check_timing_views(files):
    from cap_audit import key, period, total
    from capacity_bound import RATES, FRAGMENTS, BUFFER, ceiling, streams

    def blob(name, element_id):
        page=files[name].decode("utf-8")
        matches=re.findall(r'<script\b[^>]*\bid="'+element_id+r'"[^>]*>([^<]+)</script>',page)
        assert len(matches)==1
        return json.loads(matches[0])

    curves=blob("反馈限速与丢行.html", "data")
    assert curves["buffer"]==BUFFER and curves["fragments"]==FRAGMENTS
    assert {int(f) for f in curves["levels"]}==set(RATES)
    raw={key(r):r for r in rows("cap_results.csv")}
    bounds={key(r):r for r in rows("capacity_bounds.csv")}
    count=0
    for f in RATES:
        level=curves["levels"][str(f)]
        traces={key(r):streams(r) for r in rows(f"cap_intervals_{f}.csv")}
        assert set(level["records"])=={"rt","slack4","guard1024"}
        for p,pair in level["records"].items():
            assert [c["cap"] for c in pair]==[96,ceiling(f)]
            for c in pair:
                k=f,p,c["cap"]
                a,d,s=traces[k]
                r,w=raw[k],bounds[k]
                assert len(s)==340 and level["arrivals"]==a and level["deadlines"]==d
                assert c["slots"]==s and c["period"]==[period(n) for n in s]
                assert c["strong"]==int(w["single_lower_bound"])
                assert c["focus"]==([int(w[field])//100 for field in ("single_start_us","single_end_us")] if c["strong"] else [])
                assert c["npu"]==total(r) and c["ipc"]==float(r["min_ipc"]) and c["ok"]==bool(int(r["passes"]))
                assert (c["isp"],c["display"])==(int(r["isp_loss"]),int(r["display_loss"]))
                assert c["gap"]==max(float(r[f"max_gap{i}_us"]) for i in (0,1))
                assert c["first"]==int(r["first_cap_slice"] or 0)
                count+=1
    paths=blob("单行欠载回放.html","paths")
    dram=rows("dram_path.csv")
    assert len(dram)==4 and set(paths)=={r["line"] for r in dram}
    for r in dram:
        c=paths[r["line"]][int(r["case"].endswith("pulse40"))]
        assert c["total"]==float(r["accept_to_callback_ns"])
        assert c["q"]==float(r["queue_ns"])==c["pre"]+c["active"]+c["post"]
        assert c["total"]==sum(c[k] for k in ("q","col","ready","bus","device"))
    assert count==30
    return count,len(dram)


def archive(files):
    folder="SoC-实时访存调度"
    target=ROOT.parent/(ROOT.name+".zip")
    if target.exists() and not target.is_file():
        raise RuntimeError(f"Invalid archive target {target}")
    with tempfile.NamedTemporaryFile(dir=target.parent,suffix=".zip",delete=False) as tmp:
        staged=Path(tmp.name)
    with zipfile.ZipFile(staged,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for name,buf in files.items():
            z.writestr(folder+"/"+name,buf)
    with zipfile.ZipFile(staged,"r") as z:
        assert z.testzip() is None
        assert len(z.namelist())==len(set(z.namelist()))==len(files)
        for name,buf in files.items():
            assert z.read(folder+"/"+name)==buf
    staged.replace(target)
    print("ZIP contents and CRC verified:",target.name,target.stat().st_size,"bytes",digest(target.read_bytes()))


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser=argparse.ArgumentParser()
    parser.add_argument("--zip",action="store_true",help="Write checksums and package next to this directory")
    args=parser.parse_args()
    files=inventory()
    print(len(files),"source and data files,",check_links(files),"local links,",check_chart(files),"embedded results.")
    curves,paths=check_timing_views(files)
    print(curves,"gate trajectories,",paths,"matched DRAM paths.")
    contents="".join(f"{digest(blob)}  {name}\n" for name,blob in files.items()).encode("utf-8")
    manifest=ROOT/MANIFEST
    if args.zip:
        manifest.write_bytes(contents)
        files[MANIFEST]=contents
        archive(files)
    elif manifest.exists():
        assert manifest.read_bytes()==contents,"Directory differs from SHA256SUMS.txt"
        print("All packaged file hashes matched.")


if __name__=="__main__":
    main()
