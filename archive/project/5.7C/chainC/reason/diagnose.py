#!/usr/bin/env python3
"""Read-only narrow diagnostic: actual scheduled-read gaps versus MemCtrl forwarding."""
import csv,gzip,hashlib,json,struct
from collections import Counter
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
CASE='I48-H0-XI48-75-U'
RUN=ROOT/'runs'/CASE/'attempt-01'
OUT=HERE/'evidence'
def write(p,rows,fields=None):
    rows=list(rows);fields=fields or list(rows[0])
    with p.open('x',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        while b:=f.read(1048576):h.update(b)
    return h.hexdigest()
def perm():
    x=list(range(65536));s=0x69da093c113d3b61
    for j in range(65535,0,-1):
        s^=s<<13&((1<<64)-1);s^=s>>7;s^=s<<17&((1<<64)-1);k=s%(j+1);x[j],x[k]=x[k],x[j]
    return x
def main():
    OUT.mkdir(exist_ok=False)
    run=json.loads((RUN/'run.json').read_text());epoch,end=run['roi_start'],run['roi_end'];mapping=json.loads((RUN/'mapping.json').read_text());pages=mapping['cpu_pages'];reverse={p>>12:i for i,p in enumerate(pages)}
    x=perm();rank={a:i for i,a in enumerate(x)};prev=None;gaps=[];steps=Counter();counts=Counter();records=[]
    with gzip.open(RUN/'cpu0_service.bin.gz','rb') as f:
        while buf:=f.read(64*16384):
            for tick,entry,cmd,done,pa,ra,ba,ro in struct.iter_unpack('<8Q',buf):
                if not epoch<tick<=end:continue
                if pa>>12 not in reverse:counts['other']+=1;continue
                ix=reverse[pa>>12]*64+(pa%4096)//64;position=rank[ix];counts['mapped']+=1
                rec=(tick,entry,cmd,done,pa,ix,position)
                if prev:
                    step=(position-prev[-1])%65536;steps[step]+=1
                    if step!=1:
                        omitted=[x[(prev[-1]+j)%65536] for j in range(1,step)] if step<32 else []
                        gaps.append(dict(case=CASE,previous_tick=prev[0],next_tick=tick,previous_idx=prev[-2],next_idx=ix,step=step,omitted='|'.join(map(str,omitted)),previous_pa=prev[4],next_pa=pa,previous_position=prev[-1],next_position=position,slice=(tick-epoch-1)//100000000+1,next_entry=entry,next_command=cmd,next_data_end=done))
                prev=rec
                if counts['mapped']<=3:records.append(dict(tick=tick,entry=entry,pa=pa,index=ix))
    snaps=[];schema=json.loads((RUN/'probe_schema.json').read_text());assert schema['requestors'][6]=='cpu0.data'
    fields=schema['memory'];assert fields==['pending','column_max','data_end_max','ingress','merged_or_forwarded','rejected','scheduled','useful_bytes','burst_bytes']
    with gzip.open(RUN/'probe.jsonl.gz','rt') as f:
        for line in f:
            r=json.loads(line);a=4+(6*2)*len(fields);s=r['memory'][a:a+len(fields)];snaps.append(dict(tick=r['tick'],**dict(zip(fields,s))))
    assert len(snaps)==401
    thin=[]
    with (ROOT/'analysis'/CASE/'attempt-01'/'segments_100us.csv').open() as f:thin=list(csv.DictReader(f))
    per=[]
    for i,(a,b) in enumerate(zip(snaps,snaps[1:]),1):
        d={k:b[k]-a[k] for k in fields if k not in ('column_max','data_end_max')};row=thin[i-1]
        skips=sum(g['step']-1 for g in gaps if g['slice']==i)
        per.append(dict(case=CASE,slice=i,begin=a['tick'],end=b['tick'],loads=int(row['work_loads']),targets=int(row['cpu0_targets']),l1_misses=int(row['cpu0_native_misses']),ingress=d['ingress'],forwarded=d['merged_or_forwarded'],scheduled=d['scheduled'],pending_start=a['pending'],pending_end=b['pending'],pending_delta=d['pending'],identity=d['ingress']-d['merged_or_forwarded']-d['scheduled']-d['pending'],sequence_skips=skips,read_rejected=d['rejected']))
    assert all(r['identity']==0 for r in per)
    native={}
    with gzip.open(RUN/'stats.txt.gz','rt') as f:
        for line in f:
            if any(q in line for q in ('ReadReq.misses::cpu0.data','numLoadInsts','servicedByWrQ','bytesReadWrQ','requestorReadAccesses::cpu0.data','readBursts','numRdRetry')):
                z=line.split()
                if len(z)>=2 and not z[0].startswith('#'):native[z[0]]=z[1]
    write(OUT/'gaps.csv',gaps);write(OUT/'windows.csv',per);write(OUT/'native_endpoints.csv',[dict(stat=k,value=v) for k,v in sorted(native.items())]);write(OUT/'first_records.csv',records)
    totals={k:sum(r[k] for r in per) for k in ('loads','targets','l1_misses','ingress','forwarded','scheduled','pending_delta','identity','sequence_skips','read_rejected')}
    totals.update(case=CASE,mapped=counts['mapped'],other=counts['other'],internal_gaps=len(gaps),step_frequencies=dict(steps),pending_start=snaps[0]['pending'],pending_end=snaps[-1]['pending'],raw_first_tick=records[0]['tick'],raw_last_tick=prev[0])
    (OUT/'totals.json').write_text(json.dumps(totals,indent=2)+'\n')
    src=(Path('build-work').resolve() / "5.5/gem5/src/mem/mem_ctrl.cc")
    if src.exists():
        lines=src.read_text().splitlines();text='source='+str(src)+'\nsha256='+sha(src)+'\n'
        for a,b in ((210,257),(825,855),(875,895),(1313,1326)):
            text+='\n'+''.join(f'{i}: {lines[i-1]}\n' for i in range(a,b+1))
        (OUT/'source_excerpt.txt').write_text(text)
    write(OUT/'provenance.csv',[dict(file=str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p),bytes=p.stat().st_size,sha256=sha(p)) for p in [RUN/'cpu0_service.bin.gz',RUN/'probe.jsonl.gz',RUN/'stats.txt.gz',RUN/'mapping.json',RUN/'probe_schema.json',ROOT/'analysis'/CASE/'attempt-01'/'segments_100us.csv']])
    print(json.dumps(totals,indent=2));print('nonzero forwarding windows',[r for r in per if r['forwarded']])
if __name__=='__main__':main()
