"""Additional physical DDR service accounting, anchored to passive rank and bank snapshot counters."""
import csv,sys,os,gzip,hashlib,json,concurrent.futures as cf
from pathlib import Path
from collections import defaultdict
from itertools import groupby
from native_support import open_raw
from analysis_plan import *
T=Path('pressureD');T.mkdir(exist_ok=True)
def service(case):
    name,d=case
    fn=T/(name+'.csv.gz')
    if fn.is_file():return
    schema=json.loads((d/'probe_schema.json').read_text())
    assert schema['bank'][4:11]==['scheduled','hit','no_open','different_open','entry_to_selection','entry_to_column','entry_to_data_end']
    def reduce(p):
        a=defaultdict(lambda:[0]*9)
        for src,rw,ra,b,*vals in p['banks']:
            z=a[schema['requestors'][src],rw]
            for i,x in enumerate(vals[:9]):z[i]+=x
        return a
    tmp=fn.with_suffix('.part')
    with open_raw(d,'probe.jsonl') as f,gzip.open(tmp,'wt',newline='',compresslevel=3) as g:
        w=csv.writer(g,lineterminator='\n')
        w.writerow('case slice src rw total hit closed conflict wait_select_ps wait_command_ps wait_end_ps readq_sum writeq_sum'.split())
        prev=reduce(json.loads(next(f)))
        for j,line in enumerate(f,1):
            s=json.loads(line)
            assert s['tick']==30000000000+j*100000000
            cur=reduce(s)
            for key,v in sorted(cur.items()):
                dv=[z-b for z,b in zip(v,prev[key])]
                assert min(dv)>=0 and dv[0]==sum(dv[1:4]) and dv[4]<=dv[5]<=dv[6]
                if dv[0]:w.writerow([name,j,key[0],'RW'[key[1]],*dv])
            prev=cur
        assert j==400
    tmp.rename(fn)
def run(setname):
    os.nice(12)
    if setname=='old':jobs=[(x['case'],Path(x['path'])) for x in csv.DictReader(open('references.csv'))]
    else:jobs=[(c.name,official(c)) for c in mains() if official(c)]
    with cf.ProcessPoolExecutor(2) as p:
        for i,res in enumerate(p.map(service,jobs),1):
            if i%20==0:print(i,flush=True)
    print('PASS service snapshots',len(jobs))
if __name__=='__main__':run(sys.argv[1])
