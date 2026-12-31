#!/usr/bin/env python3
"""Stream 100 us raw probe counters into independent audited CSVs.

Run from the batch root: python3 data/export.py --case NAME [--attempt attempt-01].
--source is an optional *read-only* attempt path for testing historical input.
"""
import argparse, csv, gzip, hashlib, json, os, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'data' / 'exports'
STEP = 100_000_000  # ps

def check(condition, message):
    if not condition:
        raise ValueError(message)

def find_raw(folder, name):
    for p in (folder/name, folder/(name+'.gz')):
        if p.is_file(): return p
    raise FileNotFoundError(str(folder/name))

def read_text(path):
    return gzip.open(path, 'rt', encoding='utf-8') if path.suffix == '.gz' else path.open(encoding='utf-8')

def key(names, values):
    check(len(names)==len(values), f'vector length: {len(names)} != {len(values)}')
    return dict(zip(names, values))

def unpack(raw, schema):
    mem = raw['memory']; names=schema['requestors']; fields=schema['memory']
    check(len(mem)==4+len(names)*2*len(fields), 'memory vector size')
    sources={}
    for i,n in enumerate(names):
        for d in (0,1):
            offset=4+(2*i+d)*len(fields)
            sources[(n,d)]=key(fields,mem[offset:offset+len(fields)])
    banks={}
    for row in raw['banks']:
        check(len(row)==len(schema['bank']), 'bank vector size')
        r,d,rank,bank=row[:4]; k=(names[r],d,rank,bank)
        check(k not in banks, f'duplicate bank {k}')
        banks[k]=key(schema['bank'][4:],row[4:])
    return dict(tick=raw['tick'], cpu=[key(['inst','cycles']+schema['l1d'],c) for c in raw['cpu']],
                gate=key(schema['gate'],raw['gate']), npu=[key(schema['npu'],n) for n in raw['npu']],
                stream=[key(schema['stream'],s) for s in raw['stream']], source=sources,banks=banks,
                queues=key(schema['memory_header'],mem[:4]))

def delta(a,b,keys,ctx):
    result={k:b[k]-a[k] for k in keys}
    check(all(v>=0 for v in result.values()),f'negative cumulative {ctx}: {result}')
    return result

def dev(d,npu):
    if npu:
        return (d['new'],d['rd_accepted']+d['wr_accepted'],d['rd_returned']+d['wr_returned'],d['rejected'],d['retries'],d['inflight'],d['retained'])
    check(all(d[x]%64==0 for x in ('accepted_bytes','response_bytes','inflight_bytes','retained_bytes')), 'stream not 64B aligned')
    return (d['new'],d['accepted_bytes']//64,d['response_bytes']//64,d['rejected'],d['retries'],d['inflight_bytes']//64,d['retained_bytes']//64)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--case',required=True); ap.add_argument('--attempt'); ap.add_argument('--source',type=Path); ap.add_argument('--test',action='store_true')
    args=ap.parse_args(); check(Path(args.case).name==args.case, 'invalid case')
    if args.source: run=args.source.resolve()
    else:
        attempts=sorted((ROOT/'runs'/args.case).glob('attempt-*'),reverse=True)
        check(bool(attempts), 'no attempts')
        run=(ROOT/'runs'/args.case/args.attempt) if args.attempt else attempts[0]
    schema=json.loads(find_raw(run,'probe_schema.json').read_text(encoding='utf-8'))
    meta=json.loads(find_raw(run,'run.json').read_text(encoding='utf-8'))
    check(schema['unit']=='ps' and schema['interval']=='(begin,end]', 'unexpected units or boundary')
    expected_start=meta['roi_start']; expected_end=meta['roi_end']
    check(expected_end-expected_start==400*STEP,'expected 40 ms ROI')
    src=find_raw(run,'probe.jsonl')
    out=ROOT/'data'/'test' if args.test else OUT
    out.mkdir(parents=True,exist_ok=True)
    output=out/(args.case+'-'+run.name); check(not output.exists(),f'output already exists: {output}')
    tmp=Path(tempfile.mkdtemp(prefix='.export-',dir=out)); handles=[]
    def writer(name,columns):
        h=gzip.open(tmp/(name+'.csv.gz'),'wt',encoding='utf-8',newline=''); handles.append(h)
        w=csv.DictWriter(h,fieldnames=columns,lineterminator='\n',extrasaction='raise'); w.writeheader(); return w
    cpu_fields=['inst','cycles']+schema['l1d']
    cp=writer('cpu',['slice','begin_tick','end_tick','cpu']+cpu_fields)
    gf=[x for x in schema['gate'] if x not in ('tick','mask','borrow','turn','next_slot','period')]
    gate=writer('gate',['slice','begin_tick','end_tick','mask_start','mask_end','period_start','period_end','next_slot_start','next_slot_end']+gf)
    ns=['new','rd_accepted','wr_accepted','rd_returned','wr_returned','rejected','retries','complete_lifetime']
    ss=['raster','admitted','delivered','overflow','underflow','accepted_bytes','response_bytes','discarded','new','rejected','retries']
    dv=writer('device',['slice','begin_tick','end_tick','device','field','start','end','delta','kind'])
    mf=schema['memory']; mem=writer('memory',['slice','begin_tick','end_tick','source','direction','field','start','end','delta','kind'])
    bf=schema['bank'][4:]; bank=writer('bank',['slice','begin_tick','end_tick','source','direction','rank','bank']+bf)
    count=0; previous=None; first=None; last=None
    try:
        with read_text(src) as f:
            for line in f:
                raw=json.loads(line); t=raw['tick']
                if t<expected_start or t>expected_end or (t-expected_start)%STEP: continue
                check('banks' in raw,f'hard bank snapshot missing at {t}')
                cur=unpack(raw,schema)
                check(cur['queues']['tick']==t,'memory tick mismatch')
                if previous is None:
                    check(t==expected_start,'ROI start absent'); first=cur; previous=cur; continue
                check(t-previous['tick']==STEP,f'duplicate or missing boundary {t}')
                count+=1; common=dict(slice=count,begin_tick=previous['tick'],end_tick=t)
                for i,(a,b) in enumerate(zip(previous['cpu'],cur['cpu'],strict=True)):
                    v=delta(a,b,cpu_fields,f'cpu{i}')
                    check(v['target_ticks']==v['native_miss_ticks'],f'L1D ticks mismatch cpu{i}')
                    check(v['cross_targets']<=v['targets'] and v['cross_ticks']<=v['target_ticks'],'cross exceeds targets')
                    cp.writerow(dict(common,cpu=i,**v))
                g=delta(previous['gate'],cur['gate'],gf,'gate')
                check(g['slots']==g['grants']+g['natural_idle']+g['gate_idle'],'slot identity')
                requests=[]
                for kind,left,right,fields in [('npu',previous['npu'],cur['npu'],ns),('stream',previous['stream'],cur['stream'],ss)]:
                    for i,(a,b) in enumerate(zip(left,right,strict=True)):
                        da,db=dev(a,kind=='npu'),dev(b,kind=='npu')
                        z=[y-x for x,y in zip(da,db)]
                        check(min(z[:5])>=0 and z[0]-z[1]==z[6] and z[1]-z[2]==z[5] and z[3]-z[4]==z[6],f'device transport {kind}{i}: {z}')
                        requests.append(z[0])
                        for field in a:
                            value=b[field]-a[field] if field in fields else ''
                            if field in fields: check(value>=0,f'{kind}{i} negative {field}')
                            dv.writerow(dict(common,device=f'{kind}{i}',field=field,start=a[field],end=b[field],delta=value,kind='counter' if field in fields else 'state'))
                check(requests==[g['grant0'],g['grant1'],g['grant_isp'],g['grant_display']] and sum(requests)==g['grants'], 'device grants mismatch')
                gate.writerow(dict(common,mask_start=previous['gate']['mask'],mask_end=cur['gate']['mask'],period_start=previous['gate']['period'],period_end=cur['gate']['period'],next_slot_start=previous['gate']['next_slot'],next_slot_end=cur['gate']['next_slot'],**g))
                check(cur['source'].keys()==previous['source'].keys(),'source set changed')
                aggregates={}
                for sk,b in cur['source'].items():
                    a=previous['source'][sk]; v=delta(a,b,mf[3:],f'source {sk}')
                    check(v['ingress']-v['merged_or_forwarded']-v['scheduled']==b['pending']-a['pending'],f'controller queue conservation {sk}')
                    aggregates[sk]=v
                    for field in mf:
                        mem.writerow(dict(common,source=sk[0],direction=sk[1],field=field,start=a[field],end=b[field],delta=v.get(field,''),kind='counter' if field in v else 'state'))
                for direction,field in ((0,'read_queue'),(1,'write_queue')):
                    check(sum(x['pending'] for (n,d),x in cur['source'].items() if d==direction)==cur['queues'][field],f'queue total {field}')
                check(previous['banks'].keys() <= cur['banks'].keys(),'bank keys disappeared')
                sums={k:0 for k in aggregates}
                for bk,b in cur['banks'].items():
                    a=previous['banks'].get(bk,{x:0 for x in bf}); v=delta(a,b,bf,f'bank {bk}')
                    check(v['scheduled']==v['hit']+v['no_open']+v['different_open'],f'bank row classes {bk}')
                    check(v['entry_to_selection']<=v['entry_to_column']<=v['entry_to_data_end'],f'bank latency ordering {bk}')
                    sums[(bk[0],bk[1])]+=v['scheduled']
                    if any(v.values()): bank.writerow(dict(common,source=bk[0],direction=bk[1],rank=bk[2],bank=bk[3],**v))
                for k,v in aggregates.items(): check(sums[k]==v['scheduled'],f'bank scheduled mismatch {k}')
                previous=cur; last=cur
        check(count==400 and last['tick']==expected_end,f'expected 400 segments, got {count}')
        for h in handles: h.close()
        audit=dict(case=args.case,attempt=run.name,source=str(run),probe=str(src),segments=count,start_tick=expected_start,end_tick=expected_end,
                   interval='(begin,end]',unit='ps',checks=['nonnegative cumulative counters','L1D target/native latency equality','gate and four-source grant accounting','request acceptance/response/retry conservation','controller ingress/merge/schedule/pending','per-source bank schedules and row classifications'],
                   limitation='Native stats.txt independent counter cross-check is not performed by this exporter; preserve and audit separately. Response is not DRAM write bus completion.')
        (tmp/'audit.json').write_text(json.dumps(audit,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
        os.replace(tmp,output); print(json.dumps(audit,ensure_ascii=False))
    except BaseException:
        for h in handles: h.close()
        print(f'Failed partial output preserved: {tmp}')
        raise

if __name__=='__main__': main()
