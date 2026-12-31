"""Read-only per-source ingress vs forwarded vs actually scheduled reads."""
from pathlib import Path
import gzip,json,sys,csv
def counts(d):
    schema=json.loads((d/'probe_schema.json').read_text())
    fields=schema['memory'];i=schema['requestors'].index('cpu0.data')
    off=len(schema['memory_header'])+i*2*len(fields)
    data=[]
    with gzip.open(d/'probe.jsonl.gz','rt') as f:
        for row in map(json.loads,f):
            assert row['tick']==30000000000+100000000*len(data)
            m=dict(zip(fields,row['memory'][off:off+len(fields)]))
            data.append(m)
    assert len(data)==401
    for j,(a,b) in enumerate(zip(data,data[1:]),1):
        def delta(k):return b[k]-a[k]
        assert delta('ingress')==delta('scheduled')+delta('merged_or_forwarded')+delta('pending')
        yield dict(k=j,received=delta('ingress'),scheduled=delta('scheduled'),forwarded=delta('merged_or_forwarded'),pre=a['pending'],end=b['pending'])
if __name__=='__main__':
    for name in sys.argv[1:]:
        d=Path('runs',name,'attempt-01')
        if not (d/'probe.jsonl.gz').exists():continue
        v=list(counts(d))
        print(name,[z for z in v if z['forwarded']],sum(z['received'] for z in v),sum(z['scheduled'] for z in v))
