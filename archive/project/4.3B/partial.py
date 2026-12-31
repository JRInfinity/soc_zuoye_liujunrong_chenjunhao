"""Print available prefix and integer effect checks without treating partials as the response."""
import json
from analyze import START, G, WINDOWS, contrast, grade, phase_flags, series, slice_counts, validate_prefix
from native_support import csv_rows
from runner_support import official
from schedule import plan

cases=[c for c in plan() if official(c) and (official(c)/"audit.json").exists()]
all_series={c.name:series(c) for c in cases}
native={k:json.loads((official(c)/"audit.json").read_text()) for c in cases for k in (c.name,)}
segments={c.name:csv_rows(official(c)/"segments_100us.csv") for c in cases}
for c in cases:
    if c.kind!="B":
        continue
    a,b,u=[all_series[x] for x in (f"{c.input}-A",c.name,f"{c.input}-U")]
    result=grade(c,native,segments[c.name],segments[f"{c.input}-U"])
    p=validate_prefix(c,a,b,result)
    v={label+str(j):slice_counts(s[1],x,y,1) for label,s in zip("abu",(a,b,u))
       for j,(x,y) in enumerate(((c.onset_us-100,c.onset_us),(c.onset_us+G,c.onset_us+G+100)))}
    e,d,s,l=contrast(v)
    print(c.name,"prefix",p["prefix_shots"],"E/D",float(e),float(d),"pass",result["joint_pass"],
          "g residual",[(p[f"npu{i}_residual_g"],p[f"npu{i}_drain_ps"]) for i in range(2)])
