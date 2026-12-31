#!/usr/bin/env python3
"""Supplement exact native L2 and source forwarding evidence, existing run only."""
import csv,gzip,json,hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1];RUN=ROOT/'runs/I48-H0-XI48-75-U/attempt-01';OUT=HERE/'evidence'
native={}
with gzip.open(RUN/'stats.txt.gz','rt') as f:
    for line in f:
        if 'cpu0.data' in line and '.l2' in line:
            z=line.split()
            if len(z)>1:native[z[0]]=z[1]
with (OUT/'l2_endpoints.csv').open('x',newline='') as f:
    w=csv.writer(f,lineterminator='\n');w.writerow(['stat','value']);w.writerows(sorted(native.items()))
snap=[]
with gzip.open(RUN/'probe.jsonl.gz','rt') as f:
    for line in f:
        r=json.loads(line)
        if r['tick'] in (30000000000,70000000000):snap.append(r)
schema=json.loads((RUN/'probe_schema.json').read_text());names=schema['requestors'];fields=schema['memory'];a,b=snap;out=[]
for src,name in enumerate(names):
    for direction in range(2):
        off=4+(src*2+direction)*len(fields);old=a['memory'][off:off+len(fields)];new=b['memory'][off:off+len(fields)]
        d=dict(zip(fields,[y-x for x,y in zip(old,new)]))
        if d['merged_or_forwarded']:
            out.append(dict(source=name,direction='R' if direction==0 else 'W',ingress=d['ingress'],forwarded_or_merged=d['merged_or_forwarded'],scheduled=d['scheduled'],pending_delta=d['pending']))
with (OUT/'source_forwarding.csv').open('x',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(out[0]),lineterminator='\n');w.writeheader();w.writerows(out)
src=(Path('build-work').resolve() / "5.5/gem5/src/mem/cache/cache.cc")
text=src.read_text();lines=text.splitlines();digest=hashlib.sha256(src.read_bytes()).hexdigest()
with (OUT/'cache_source_excerpt.txt').open('x') as f:
    f.write('source='+str(src)+'\nsha256='+digest+'\n')
    for i in range(828,860):f.write(f'{i}: {lines[i-1]}\n')
print(json.dumps(dict(l2=native,source_forwarding=out),indent=2))
