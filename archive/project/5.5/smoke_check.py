from audit import *
from native_support import csv_rows
x,y,h0,h1=probes()
assert (BATCH/'ring.pass').is_file()
for c in probes():
    a=load(output(c)/'audit.json')
    assert a['intervals_checked']==60
    print(c.name,a['gate_windows'],a['pulses'],a['gate_idle'])
    if c.kind!='reference30':
        assert load(output(c)/'service_receipt.json')['matched_windows']==60
first=official(x);second=official(y)
files=[]
for filename in ['probe.jsonl','edges.jsonl','bank_decisions.jsonl','openings.jsonl','first_block.jsonl',
                 'switch_control.jsonl','chain.tsv','switches.tsv','mapping.json','probe_schema.json']:
    with open_raw(first,filename,'rb') as a,open_raw(second,filename,'rb') as b:
        data=a.read();assert data==b.read(),filename
        files.append(dict(file=filename,sha256=hashlib.sha256(data).hexdigest(),bytes=len(data),match=1))
left=parse_stats(first,set());right=parse_stats(second,set())
assert left==right and len(left)==60
for f in ['segments_100us.csv','credits.csv','execution.csv']:
    a,b=[csv_rows(output(c)/f) for c in [x,y]]
    for r in a+b:r.pop('case',None)
    assert a==b,f
table(BATCH/'regression_files.csv',files)
row=dict(case=x.name,reference=y.name,files=len(files),snaps=61,native=60,fields=sum(map(len,left.values())),differences=0,checked=now())
table(BATCH/'smoke_check.csv',[row])
print(row)
(BATCH/'smoke.pass').write_text(now()+'\n')
