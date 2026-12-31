"""Synchronize the standalone event view with the four matched DRAM traces."""
from __future__ import annotations

import json
import re

from audit import DATA, bycase, eq
from diagnostics import dram_path


def build():
    dram_path()
    contexts = bycase("dram_context.csv")
    paths = bycase("dram_path.csv")
    payload = {}
    for key,r in paths.items():
        c = contexts[key]
        ns = lambda x: float(r[x+"_ns"])
        q = ns("queue")
        eq(ns("accept_to_enqueue"),0)
        if c["rank_refresh_start"]:
            a,b = int(c["rank_refresh_start"]),int(c["rank_refresh_done"])
            assert int(r["enqueue_tick"]) <= a < b <= int(r["select_tick"])
            pre = (a-int(r["enqueue_tick"]))/1000
            active = (b-a)/1000
            post = (int(r["select_tick"])-b)/1000
        else:
            pre,active,post = q,0,0
            if c.get("next_rank_refresh_due_after_callback"):
                assert int(c["next_rank_refresh_due_after_callback"]) > int(r["callback_tick"])
        eq(pre+active+post,q)
        obj = dict(q=q,pre=pre,active=active,post=post,col=ns("select_to_reserved_column"),
                   ready=ns("column_to_ready"),bus=ns("ready_to_pop")+ns("pop_to_xbar"),
                   device=ns("xbar_to_callback"), total=ns("accept_to_callback"))
        eq(sum(obj[k] for k in ("q","col","ready","bus","device")),obj["total"])
        assert 0 < obj["total"] <= 500
        pair = payload.setdefault(r["line"],[None,None])
        pair[int(key.endswith("pulse40"))] = obj
    assert all(all(p) for p in payload.values())
    rp = DATA.parent / "单行欠载回放.html"
    src = rp.read_text(encoding="utf-8")
    obj = json.dumps(payload,allow_nan=False,separators=(",",":"))
    script = '<script id="paths" type="application/json">'
    page,n = re.subn(re.escape(script)+r"[^<]*</script>",script+obj+"</script>",src)
    assert n == 1
    if page != src:
        rp.write_text(page,encoding="utf-8")
    print("Matched DRAM segments embedded:",len(paths))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    build()
