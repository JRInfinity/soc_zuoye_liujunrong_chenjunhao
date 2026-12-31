"""Additional physical DDR service accounting, anchored to passive rank and bank snapshot counters."""
import csv,sys,os,gzip,hashlib,json,concurrent.futures as cf
from pathlib import Path
from collections import defaultdict
from itertools import groupby
from native_support import open_raw
from analysis_plan import *
T=Path('pressureF');T.mkdir(exist_ok=True)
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
def run():
    os.nice(12)
    jobs=[(c.name,official(c)) for c in mains() if official(c)]
    with cf.ProcessPoolExecutor(2) as p:
        for i,res in enumerate(p.map(service,jobs),1):
            if i%20==0:print(i,flush=True)
    print('PASS service snapshots',len(jobs))
def aggregate():
    from compareF import read,write
    import collections
    totals=[];controls=[];proof=[]
    fields='total hit closed conflict wait_select_ps wait_command_ps wait_end_ps readq_sum writeq_sum'.split()
    plans={x['case']:x for x in read('cases.csv')}
    src={x['case']+'-'+x['src']:x for x in read('tables/services.csv')}
    for c in mains():
        counters=defaultdict(collections.Counter)
        with gzip.open(T/(c.name+'.csv.gz'),'rt') as f:
            for r in csv.DictReader(f):
                assert r['case']==c.name
                counters[r['src'],r['rw']].update({k:int(r[k]) for k in fields})
        for (source,rw),q in counters.items():
            n=q['total']
            assert n>0 and n==q['hit']+q['closed']+q['conflict']
            totals.append(dict(case=c.name,source=source,rw=rw,**q,conflict_per_1000=1000*q['conflict']/n,avg_select_ns=q['wait_select_ps']/1000/n,avg_command_ns=q['wait_command_ps']/1000/n))
        for i,s in enumerate(['cpu0.data','cpu1.data','cpu2.data','cpu3.data','npu0','npu1']):
            j='c'+str(i) if i<4 else 'n'+str(i-4)
            n=sum(counters[s,v]['total'] for v in ('R' if i<4 else 'RW'))
            assert n==int(src[c.name+'-'+j]['scheduled'])
        if c.role=='U' and c.hz==90:
            a=c.name.replace('-90-U','-75-U')
            def data(x):
                p=BATCH/'analysis'/x/'attempt-01/segments_100us.csv'
                return [{k:v for k,v in r.items() if k.startswith(('cpu','work','begin','end'))} for r in read(p)]
            x,y=data(a),data(c.name)
            assert len(x)==len(y)==400
            delta=sum(q!=r for q,r in zip(x,y))
            mode=lambda case:json.loads((BATCH/'runs'/case/'attempt-01/mapping.json').read_text())
            assert mode(a)==mode(c.name) and not delta
            controls.append(dict(u75=a,u90=c.name,windows=400,fields=len(x[0]),different=delta,identical_mapping=1))
    assert len(controls)==12
    write(Path('tables/pressure.csv'),totals);write(Path('tables/negative.csv'),controls)
    print('PASS 144 memory-service reductions and 12 pairs of U controls')
if __name__=='__main__':
    run()
    if len(sys.argv)>1:aggregate()
