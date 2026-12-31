"""SOC53B: extract actual scheduled bursts, never synthesize a feedback trace from page counts."""
from collections import Counter,defaultdict
from pathlib import Path
import csv,gzip,json,sys,hashlib,os
from fractions import Fraction as F
from concurrent.futures import ProcessPoolExecutor
from native_support import table,open_raw,csv_rows
from plan import *
from run import official
from audit import output,load
from schedule import counts
from itertools import groupby
from bisect import bisect_left,bisect_right
from archive_io import now
NA='NA'
NAMES=['cpu%d.data'%i for i in range(4)]+['npu0','npu1']
FIELDS=['scheduled','hit','no_open','different_open','entry_to_selection','entry_to_column','entry_to_data_end','read_q_depth_sum','write_q_depth_sum','useful_bytes']
def pipe(v):return '|'.join(map(str,v))
def ivec(v):return tuple(map(int,v.split('|')))
def dec(x):return NA if x is None else float(x)
def band(x,official=True):
    if x is None:return NA
    if x<F(9,100):return 'L'
    if x<F(1,4) or (not official and x==F(1,4)):return 'M'
    return 'H'
def indicators(x):
    # Integer totals across all scheduled commands of a slice (or the full ROI).
    # x: [4 data-read vectors, 2 NPU read+write vectors].
    assert len(x)==6 and all(len(v)==16 and min(v)>=0 for v in x)
    n=list(map(sum,x));eligible=min(n[4:])>=32
    res={k:pipe(v) for k,v in zip(('c0','c1','c2','c3','n0','n1'),x)}
    result={};votes=[];good=[];a0=None
    for i in range(4):
        aa=di=None;rs=[None]*2;vote=NA
        if eligible and n[i]>=32:
            rs=[F(sum(z*y for z,y in zip(x[i],x[j])),n[i]*n[j]) for j in (4,5)]
            aa=(rs[0]+rs[1])/2;di=rs[0]-rs[1]
            vote='0' if di>F(1,4) else '1' if di< -F(1,4) else 'a'
            votes.append(vote);good.append((aa,-i))
        if i==0:a0=aa
        result.update({f'R{i}0':dec(rs[0]),f'R{i}1':dec(rs[1]),f'A{i}':dec(aa),f'D{i}':dec(di),f'vote{i}':vote,
          f'A{i}_exact':NA if aa is None else str(aa),f'D{i}_exact':NA if di is None else str(di)})
    win,lead=max(good) if good else (None,None)
    choice=NA if not good else '0' if '0' in votes and '1' not in votes else '1' if '1' in votes and '0' not in votes else 'a'
    result.update(A=dec(win),A_exact=NA if win is None else str(win),leader=NA if lead is None else -lead,choice=choice,
        qualified=len(good),valid_mask=sum(1<<-i for x,i in good),vote0_count=votes.count('0'),vote1_count=votes.count('1'))
    for label,val in [('A',win),('A0',a0)]:
        result.update({label+'_band':band(val),label+'_frozen':band(val,False),label+'_eq09':int(val==F(9,100)),label+'_eq25':int(val==F(1,4))})
    for i,key in enumerate(('c0','c1','c2','c3','n0','n1')):result[key+'_services']=n[i]
    return {**result,**res}
def decode_rows(r,requestors):
    return {(requestors[t[0]],t[1],8*t[2]+t[3]):t[4:] for t in r['banks']}
def transpose(r):
    return {name:ivec(r[name]) for name in ('c0','c1','c2','c3','n0','n1')}
def marker_state(marks,begin,end):
    i=bisect_right(marks,begin)
    return 'mixed' if i<bisect_left(marks,end) else 'stream' if i%2 else 'compute'
def gather(c,root=None):
    dst=output(c); dr=official(c)
    req=load(dr/'probe_schema.json')['requestors']
    dev=load(dst/'audit.json')
    seg=csv_rows(dst/'segments_100us.csv')
    with (dr/'switches.tsv').open(newline='') as f:marks=list(csv.DictReader(f,delimiter='\t'))
    phase={i:[int(k['actual_tick']) for k in marks if int(k['cpu'])==i and int(k['phase_index'])>0] for i in [1,3]}
    native={}
    with gzip.open(dst/'dram_sources_100us.csv.gz','rt') as f:
        for s in csv.DictReader(f):
            native[(int(s['slice']),s['requestor'],int(s['direction']))]=int(s['scheduled'])
    fields=['slice','requestor','rw',*FIELDS]
    data=[];totals=[[0]*16 for _ in range(6)];overall=defaultdict(Counter)
    folder=root or dst
    out=folder/'bank_service.csv.gz'
    tmp=out.with_suffix('.tmp')
    with open_raw(dr,'probe.jsonl') as f,gzip.open(tmp,'wt',encoding='utf-8',newline='',compresslevel=3) as fp:
        w=csv.DictWriter(fp,fields,lineterminator='\n');w.writeheader()
        first=json.loads(next(f));prev=decode_rows(first,req)
        for j,(line,base) in enumerate(zip(f,seg,strict=True),1):
            r=json.loads(line);cur=decode_rows(r,req)
            assert r['tick']==EPOCH+100*US*j and prev.keys()<=cur.keys()
            by=defaultdict(lambda:[[0]*16 for _ in FIELDS])
            for (s,d,b),vals in cur.items():
                p=prev.get((s,d,b),[0]*len(FIELDS))
                if vals==p:continue
                v=[m-n for m,n in zip(vals,p,strict=True)]
                assert min(v)>=0 and v[0]==sum(v[1:4]) and v[0]>0
                for k,m in enumerate(v):
                    by[s,d][k][b]=m
                    overall[s,d][FIELDS[k]]+=m
            prev=cur
            vectors=[[0]*16 for _ in range(6)]
            for (s,d),arr in sorted(by.items()):
                assert sum(arr[0])==native.pop((j,s,d))
                w.writerow(dict(slice=j,requestor=s,rw='RW'[d],**{k:pipe(v) for k,v in zip(FIELDS,arr)}))
                if s in NAMES and (d==0 or s in NAMES[4:]):
                    i=NAMES.index(s)
                    for b,n in enumerate(arr[0]):
                        vectors[i][b]+=n;totals[i][b]+=n
            for i in [4,5]:assert sum(vectors[i])==vectors[i][i-4]
            data.append(dict(case=c.name,slice=j,**{f'cpu{i}_phase':marker_state(phase[i],int(base['begin_tick']),int(base['end_tick'])) for i in [1,3]},**indicators(vectors)))
    assert not any(native.values()) and len(data)==c.window_us//100
    tmp.replace(out)
    table(folder/'overlap_100us.csv',data)
    full=indicators(totals)
    table(folder/'overlap_full.csv',[dict(case=c.name,**full)])
    assert (c.mode=='cpu-only')==(full['choice']==NA)
    return data,full,overall
def aggregate(c):
    data,full,_=gather(c)
    print(now(),'bank verified',c.name,full['A0'],full['A'],full['D0'],flush=True)
def available(c):
    return official(c) is not None and (output(c)/'audit.json').is_file()
def ready(c):
    return available(c) and (output(c)/'overlap_full.csv').exists()
if __name__=='__main__':
    cmd=sys.argv[1:]
    cs=[c for c in all_cases() if available(c) and (not ready(c) or '--force' in cmd)]
    with ProcessPoolExecutor(max_workers=3) as pool:list(pool.map(aggregate,cs))
    print(now(),'bank done',len(cs))
