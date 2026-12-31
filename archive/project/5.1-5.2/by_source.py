"""Source attribution and placement evidence only. Shared writebacks remain unassigned."""
import csv,gzip,json,hashlib,sys
from pathlib import Path
from collections import Counter,defaultdict
from native_support import table,csv_rows,open_raw
from plan import *
from run import official
from address_layout import decode
from audit import output
from itertools import chain

def check(c):
    run=official(c)
    dest=output(c)
    mapdata=json.loads((run/'mapping.json').read_text())
    schema=json.loads((run/'probe_schema.json').read_text())
    names=schema['requestors']
    pgs=mapdata['npu_pages']
    assert len(set(chain.from_iterable(pgs)))==34
    cmap=mapdata['cpu_pages']
    if cmap:
        assert not set(cmap).intersection(chain.from_iterable(pgs)) and len(set(cmap))==1024
        assert mapdata['cached']
    def banks(pages):return {8*decode(p)[1]+decode(p)[2] for p in pages}
    observed=defaultdict(Counter)
    summary=defaultdict(Counter)
    with open_raw(run,'probe.jsonl') as f:
        head=json.loads(next(f))
        for last in f:pass
        tail=json.loads(last)
    for sign,s in ((-1,head),(1,tail)):
        for j,d,r,b,n,hit,closed,conflict,sel,col,end,rdq,wrq,useful in s['banks']:
            k=(names[j],d)
            observed[k][8*r+b]+=sign*n
            for key,val in zip(('scheduled','hit','closed','conflict','select_wait_ps','column_wait_ps','entry_data_end_ps','useful_bytes'),(n,hit,closed,conflict,sel,col,end,useful)):
                summary[k][key]+=sign*val
    rows=[]
    for (name,d),v in sorted(summary.items()):
        if not v['scheduled']:continue
        assert v['hit']+v['closed']+v['conflict']==v['scheduled']==sum(observed[name,d].values())
        layout=banks(pgs[int(name[-1])]) if name in ('npu0','npu1') else banks(cmap) if name=='cpu0.data' and cmap else set()
        outside=sum(n for b,n in observed[name,d].items() if b not in layout) if layout else ''
        if name in ('npu0','npu1'):assert outside==0
        rows.append(dict(case=c.name,source=name,requestor=names.index(name),rw='RW'[d],**dict(v),
           physical_banks='|'.join(map(str,sorted(layout))),actual='|'.join(str(observed[name,d][i]) for i in range(16)),outside=outside))
    if c.mode!='cpu-only':
        for i in range(2):
            n=pgs[i]
            for r in csv_rows(dest/'requests.csv'):
                if r['source']!='system.npu'+str(i):continue
                offset=0 if r['kind']=='weight' else (int(r['slot'])+1)*256 if r['kind']=='input' else (int(r['tile'])%64+1)*1024
                offset+=64*int(r['line'])
                assert n[offset//4096]+offset%4096==int(r['addr']),(c.name,i,r)
    return rows

if __name__=='__main__':
    cases=[c for c in all_cases() if c.kind!='smoke' and official(c)]
    full=not '--partial' in sys.argv
    if full:assert len(cases)==len(all_cases())-len(probes())
    rows=[]
    for c in cases:
        if not full and not (output(c)/'audit.json').exists():continue
        rows.extend(check(c))
    table(BATCH/('service.csv' if full else 'partial-service.csv'),rows)
    print('PASS: sources and trace physical addresses',len(rows))
