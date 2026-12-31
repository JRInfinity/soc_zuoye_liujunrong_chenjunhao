#!/usr/bin/env python3
"""Supplementary boundary read only; no edits to prior diagnostic evidence."""
import csv,gzip,json,struct
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
RUN=ROOT/'runs/I48-H0-XI48-75-U/attempt-01'
E=30000000000;END=70000000000
out=[]
with gzip.open(RUN/'cpu0_service.bin.gz','rb') as f:
    while buf:=f.read(64*16384):
        for x in struct.iter_unpack('<8Q',buf):
            if abs(x[0]-E)<1000000 or END-x[0]<1000000:
                out.append(dict(region='start' if x[0]<E+1000000 else 'end',scheduled=x[0],entry=x[1],column=x[2],data_end=x[3],pa=x[4],rank=x[5],bank=x[6],row=x[7],crosses_start=int(x[0]<=E<x[3])))
with (HERE/'evidence/boundaries.csv').open('x',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(out[0]),lineterminator='\n');w.writeheader();w.writerows(out)
snap=[]
with gzip.open(RUN/'probe.jsonl.gz','rt') as f:
    for ln in f:
        r=json.loads(ln)
        if r['tick'] in (E,END):
            pos=4+6*2*9
            snap.append(dict(tick=r['tick'],cpu0_memory=r['memory'][pos:pos+9],cpu0=r['cpu'][0]))
(HERE/'evidence/boundary_snapshots.json').write_text(json.dumps(snap,indent=2)+'\n')
print(json.dumps(dict(records=out,snapshots=snap),indent=2))
