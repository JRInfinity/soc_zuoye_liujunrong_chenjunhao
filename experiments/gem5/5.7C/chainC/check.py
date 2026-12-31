#!/usr/bin/env python3
"""Independent, streaming read-only audit of real CPU0 scheduled DRAM reads.

Only creates a fresh report directory under chainC/. Never starts gem5, imports a
governor, modifies a run, or treats logical indices as physical addresses.
"""
import argparse,bisect,csv,gzip,hashlib,json,struct,sys,traceback
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
HERE=Path(__file__).resolve().parent
BATCH=HERE.parent
REC=struct.Struct('<8Q')
MASK=(1<<64)-1
def sha_file(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        while b:=f.read(1024*1024):h.update(b)
    return h.hexdigest()
def open_raw(p,stem,mode='rb'):
    plain=p/stem;packed=p/(stem+'.gz')
    if packed.exists():return gzip.open(packed,mode),packed
    return plain.open(mode),plain
def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def table(p,data,fields=None):
    data=list(data);fields=fields or (list(data[0]) if data else ['case'])
    with p.open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(data)
def decode(pa):return pa//131072,(pa//65536)%2,(pa//8192)%8,pa%8192
def permutation(seed):
    a=list(range(65536))
    for i in range(65535,0,-1):
        seed=(seed^(seed<<13))&MASK;seed^=seed>>7;seed=(seed^(seed<<17))&MASK
        j=seed%(i+1);a[i],a[j]=a[j],a[i]
    return a
def official(root,name):
    for p in sorted((root/'runs'/name).glob('attempt-*'),reverse=True):
        q=p/'receipt.json'
        if q.exists():
            r=json.loads(q.read_text())
            if r.get('exit')==0 and r.get('archive')=='verified':return p
    return None
def sample_banks(d,epoch,end):
    f,p=open_raw(d,'probe.jsonl','rt');snap={}
    with f:
        for ln in f:
            x=json.loads(ln);t=int(x['tick'])
            if epoch<=t<=end and (t-epoch)%100000000==0:
                vec=[0]*16
                for row in x.get('banks',[]):
                    if row[0]==6 and row[1]==0:vec[row[2]*8+row[3]]+=int(row[4])
                snap[t]=vec
    return snap,p
def phase_schedule(program,epoch):
    defs={'D200':(200,200,0),'D800':(800,800,0),'D375':(375,175,0),'R375':(375,175,1),'PHASE':(500,500,0)}
    if program not in defs:return []
    span,first,initial=defs[program];offset=[0];t=first
    while t<40000:offset.append(t);t+=span
    return [dict(index=i,target_tick=epoch+us*1000000,state=('compute','stream')[(i+initial)%2]) for i,us in enumerate(offset)]
def check(row,d,dst):
    name=row['case'];errors=[]
    def require(condition,msg):
        if not condition:errors.append(msg)
    run=json.loads((d/'run.json').read_text());mapping=json.loads((d/'mapping.json').read_text());schema=json.loads((d/'probe_schema.json').read_text())
    epoch=int(run['roi_start']);end=int(run['roi_end']);require(end-epoch==40000000000,'ROI is not 40ms')
    require(schema['requestors'][6]=='cpu0.data','requestor 6 is not cpu0.data')
    pages=mapping['cpu_pages'];pg={int(pa)>>12:i for i,pa in enumerate(pages)}
    require(len(pages)==len(pg)==1024,'CPU0 pages are not 1024 distinct pages')
    require(mapping.get('cached') is True and mapping.get('cpu_va')==0x60000000,'CPU0 map cacheability/VA differs')
    require(all(int(p)%4096==0 for p in pages),'CPU0 map contains unaligned pages')
    npu_pages=sum(mapping['npu_pages'],[]);require(not(set(pages)&set(npu_pages)),'CPU0 and NPU physical pages alias')
    if mapping.get('cpu2_pages'):require(not(set(pages)&set(mapping['cpu2_pages'])),'CPU0 and CPU2 physical pages alias')
    want_pages=Counter(decode(p)[1:3] for p in pages)
    program=row.get('program','');seed=row.get('seed','e')
    firmware_sha=machinecode_check=machinecode_evidence_sha=''
    manifest=BATCH/'firmwareC'/'manifest.json'
    if manifest.exists():
        manifests={x['name']:x for x in json.loads(manifest.read_text())}
        if program in manifests:
            mr=manifests[program];firmware_sha=sha_file(BATCH/'firmwareC'/program)
            require(firmware_sha==mr['sha256'],'frozen ELF fingerprint mismatch')
            checks=rows(BATCH/'firmwareC'/'functional_checks.csv')
            found=[x for x in checks if x['name']==program]
            require(len(found)==1 and found[0]['passed']=='1','frozen functional machine-code evidence missing/failed')
            machinecode_check=found[0]['test'] if found else ''
            machinecode_evidence_sha=sha_file(BATCH/'firmwareC'/'functional_checks.csv')
    if program in ('CHASE','LIGHT','HEAVY'):seed='e'
    seeds={'e':0x69da093c113d3b59,'i':0x69da093c113d3b61,'j':0x69da093c113d3b97}
    order=permutation(seeds[seed]);rank={a:i for i,a in enumerate(order)}
    chase=program.startswith(('I','J')) or program in ('CHASE','LIGHT','HEAVY')
    windows=[dict(total=0,mapped=0,other=0,entry_carry=0,first_tick='',last_tick='',banks=[0]*16,mapped_banks=[0]*16) for _ in range(400)]
    marker_expect=phase_schedule(program,epoch);marks=[]
    if marker_expect:
        q=d/'cpu0_phase.tsv'
        if not q.exists():errors.append('dynamic marker file is missing')
        else:
            with q.open(newline='') as f:marks=list(csv.DictReader(f,delimiter='\t'))
            require(len(marks)==len(marker_expect),'dynamic marker count mismatch')
            for got,want in zip(marks,marker_expect):
                require(int(got['index'])==want['index'] and int(got['target_tick'])==want['target_tick'] and got['state']==want['state'],'dynamic marker schedule/state mismatch at '+str(want['index']))
                require(int(got['actual_tick'])>=int(got['target_tick']),'dynamic marker precedes target')
    times=[int(x['actual_tick']) for x in marks]
    stages=[dict(index=i,target_tick=int(x['target_tick']),actual_tick=int(x['actual_tick']),state=x['state'],mapped=0,other=0,entry_before_marker=0,first_scheduled='',last_scheduled='') for i,x in enumerate(marks)]
    require(times==sorted(times),'actual markers are not monotonic')
    pre=Counter();allbanks=Counter();mappedbanks=Counter();diff=Counter();unique=set();prefunique=set();prev=None;roi_first=None;mismatch=0;bad=[];samples=[];samples_pre=0;samples_roi=0
    best=streak=0;pre_next=None;best_end_tick=0;best_end_idx='';record_count=byte_count=bad_decode=bad_time=post=0;last_tick=0;observed=hashlib.sha256();raw=hashlib.sha256();first_tick=last_roi=first_mapped=last_mapped='';phase_unmarked=0
    gaps=[];skipped=0;strict_discrepancies=0
    if chase:
        sys.path.insert(0,str(BATCH))
        from fwdC import counts
        boundary=list(counts(d))
    f,src=open_raw(d,'cpu0_service.bin')
    with f:
        while buf:=f.read(REC.size*16384):
            require(len(buf)%REC.size==0,'partial 64-byte service record')
            if len(buf)%REC.size:break
            raw.update(buf);byte_count+=len(buf)
            for tick,entry,cmd,data_end,addr,ra,ba,ro in REC.iter_unpack(buf):
                record_count+=1
                if not(entry<=tick<=cmd<=data_end and tick>=last_tick):bad_time+=1
                last_tick=tick
                if decode(addr)[:3]!=(ro,ra,ba) or addr%64:bad_decode+=1
                page=pg.get(addr>>12);idx=page*64+(addr%4096)//64 if page is not None else None
                if idx is not None and decode(pages[page])[1:3]!=(ra,ba):bad_decode+=1
                if tick<=epoch:
                    pre['all']+=1;pre['mapped' if idx is not None else 'other']+=1
                    if idx is not None:
                        prefunique.add(idx);n=rank[idx];streak=streak+1 if pre_next==n else 1;pre_next=(n+1)%65536
                        if streak>best:best=streak;best_end_tick=tick;best_end_idx=idx
                        if samples_pre<256:samples.append(dict(region='pre',tick=tick,entry=entry,command=cmd,data_end=data_end,pa=addr,index=idx,rank=ra,bank=ba,row=ro));samples_pre+=1
                    continue
                if tick>end:post+=1;continue
                if not first_tick:first_tick=tick
                last_roi=tick;k=(tick-epoch-1)//100000000;w=windows[k];w['total']+=1;w['banks'][ra*8+ba]+=1;allbanks[ra*8+ba]+=1
                if not w['first_tick']:w['first_tick']=tick
                w['last_tick']=tick
                if entry<=epoch+k*100000000:w['entry_carry']+=1
                w['mapped' if idx is not None else 'other']+=1
                if marker_expect:
                    stage=bisect.bisect_left(times,tick)-1
                    if stage<0:phase_unmarked+=1
                    else:
                        st=stages[stage];st['mapped' if idx is not None else 'other']+=1
                        if entry<=st['actual_tick']:st['entry_before_marker']+=1
                        if not st['first_scheduled']:st['first_scheduled']=tick
                        st['last_scheduled']=tick
                if idx is None:continue
                mappedbanks[ra*8+ba]+=1;w['mapped_banks'][ra*8+ba]+=1;unique.add(idx);observed.update(struct.pack('<I',idx))
                if not first_mapped:first_mapped=tick
                last_mapped=tick
                if roi_first is None:roi_first=rank[idx]
                if prev is not None:diff[(idx-prev)%65536]+=1
                # For chase, O3 cannot issue the next dependent address early; compare the actual selected-read order.
                if chase:
                    pos=roi_first+pre['roi_mapped']
                    strict_discrepancies+=int(idx!=order[pos%65536])
                    offset=(rank[idx]-pos-skipped)%65536
                    if offset:
                        gaps.append(dict(case=name,sequence=pre['roi_mapped'],tick=tick,window=k+1,observed=idx,previous=prev,unserved_first=order[(pos+skipped)%65536],jump=offset))
                        skipped+=offset
                    expected_idx=order[(pos+skipped)%65536]
                    if idx!=expected_idx:
                        mismatch+=1
                        if len(bad)<256:bad.append(dict(case=name,sequence=pre['roi_mapped'],tick=tick,observed=idx,expected=expected_idx,pa=addr))
                pre['roi_mapped']+=1;prev=idx
                if samples_roi<256:samples.append(dict(region='roi',tick=tick,entry=entry,command=cmd,data_end=data_end,pa=addr,index=idx,rank=ra,bank=ba,row=ro));samples_roi+=1
    require(bad_decode==0,'physical decode/line alignment errors '+str(bad_decode));require(bad_time==0,'record time/order errors '+str(bad_time));require(post==0,'service records beyond ROI end '+str(post))
    require(pre['roi_mapped']>0,'no mapped data read services in ROI')
    if chase:
        for j,z in enumerate(boundary,1):
            gap_count=sum(e['jump'] for e in gaps if e['window']==j)
            require(z['scheduled']==windows[j-1]['total'],'scheduled vs trace '+str(j))
            require(gap_count==z['forwarded'],'unexplained chain distance or unmatched source forwarding '+str((j,gap_count,z)))
        require(len(unique)==65536 and all(e['jump']<=max(z['forwarded'] for z in boundary) for e in gaps),'coverage or jump size')
        require(mismatch==0 and skipped==sum(z['forwarded'] for z in boundary),'chain path arithmetic or ingress disagreement')
        table(dst/'gaps.csv',gaps,['case','sequence','tick','window','observed','previous','unserved_first','jump'])
        table(dst/'ingress.csv',boundary)
        (dst/'distance.json').write_text(json.dumps(dict(case=name,raw_positional_differences=strict_discrepancies,inferred_skips=skipped,source_forwards=sum(z['forwarded'] for z in boundary)))+'\n')
    snaps,probe_path=sample_banks(d,epoch,end);snapshot_mismatch=0;snapshot_missing=0
    for k,w in enumerate(windows):
        a=snaps.get(epoch+k*100000000);b=snaps.get(epoch+(k+1)*100000000)
        if a is None or b is None:snapshot_missing+=1
        else:snapshot_mismatch+=sum(y-x!=n for x,y,n in zip(a,b,w['banks']))
    require(snapshot_missing==0,'missing 100us bank snapshots '+str(snapshot_missing));require(snapshot_mismatch==0,'raw reads versus passive bank snapshots mismatch '+str(snapshot_mismatch))
    out=[]
    for k,w in enumerate(windows):
        out.append(dict(case=name,idx=k+1,total=w['total'],mapped=w['mapped'],other=w['other'],entry_carry=w['entry_carry'],first_tick=w['first_tick'],last_tick=w['last_tick'],banks='|'.join(map(str,w['banks'])),mapped_banks='|'.join(map(str,w['mapped_banks']))))
    table(dst/'windows.csv',out);table(dst/'samples.csv',samples);table(dst/'mismatches.csv',bad,['case','sequence','tick','observed','expected','pa'])
    table(dst/'bank_distribution.csv',[dict(case=name,rank=i//8,bank=i%8,pages=want_pages[(i//8,i%8)],scheduled=allbanks[i],mapped_scheduled=mappedbanks[i]) for i in range(16)])
    table(dst/'neighbor_differences.csv',[dict(case=name,mod65536_delta=d,count=n) for d,n in sorted(diff.items())])
    if stages:table(dst/'stages.csv',[dict(case=name,**s,end_tick=(times[i+1] if i+1<len(times) else end),duration_ps=(times[i+1] if i+1<len(times) else end)-s['actual_tick']) for i,s in enumerate(stages)])
    evidence=dict(case=name,attempt=d.name,run=d.relative_to(BATCH).as_posix() if d.is_relative_to(BATCH) else str(d),program=program,seed=seed,bank=row.get('bank',''),firmware_sha256=firmware_sha,machinecode_check=machinecode_check,machinecode_evidence_sha256=machinecode_evidence_sha,run_cpu0_binary=run['binaries'][0],epoch=epoch,end=end,records=record_count,raw_bytes=byte_count,raw_sha256=raw.hexdigest(),stored_bytes=src.stat().st_size,stored_sha256=sha_file(src),mapping_sha256=sha_file(d/'mapping.json'),pre_all=pre['all'],pre_mapped=pre['mapped'],pre_other=pre['other'],pre_unique=len(prefunique),pre_longest_exact_chain=best,pre_best_end_tick=best_end_tick,pre_best_end_idx=best_end_idx,roi_reads=sum(w['total'] for w in windows),roi_mapped=pre['roi_mapped'],roi_other=sum(w['other'] for w in windows),roi_unique=len(unique),roi_full_coverage=int(len(unique)==65536),chain_expected_sha256=hashlib.sha256(struct.pack('<65536I',*order)).hexdigest(),observed_roi_indices_sha256=observed.hexdigest(),chain_mismatches=mismatch if chase else '',plus_stride2=diff[2],plus_stride3=diff[3],first_scheduled=first_tick,last_scheduled=last_roi,first_mapped=first_mapped,last_mapped=last_mapped,markers=len(marks),marker_delay_min=min((int(x['actual_tick'])-int(x['target_tick']) for x in marks),default=''),marker_delay_max=max((int(x['actual_tick'])-int(x['target_tick']) for x in marks),default=''),unmarked_roi_reads=phase_unmarked,snapshot_segments=400-snapshot_missing,snapshot_mismatches=snapshot_mismatch,decode_errors=bad_decode,time_errors=bad_time,passed=int(not errors),errors='|'.join(errors))
    (dst/'receipt.json').write_text(json.dumps(dict(summary=evidence,errors=errors,source_schema='scheduled_tick,entry_tick,column_tick,data_end_tick,physical_address,rank,bank,row',unit='ps; scheduled read bursts, not guest loads',counting='ROI (begin,end]; actual marker stages (marker,next_marker]; raw service includes all CPU0.data reads, mapped/other retained',probe_file=str(probe_path)),indent=2)+'\n')
    return evidence
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--input',nargs='+',action='append',default=[]);ap.add_argument('--case',nargs='+',action='append',default=[]);ap.add_argument('--runs-root',type=Path,default=BATCH);ap.add_argument('--label',default='');ap.add_argument('--include-regressions',action='store_true');args=ap.parse_args()
    want_inputs={x for group in args.input for x in group};want_cases={x for group in args.case for x in group}
    allrows=rows(BATCH/'cases.csv')
    if args.include_regressions:
        regs=rows(BATCH/'regress.csv')
        for r in regs:r.setdefault('seed','e')
        allrows+=regs
    selected=[r for r in allrows if (not want_inputs or r['input'] in want_inputs) and (not want_cases or r['case'] in want_cases)]
    if not selected:ap.error('no matching case/input')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f');out=HERE/'reports'/((args.label+'-' if args.label else '')+stamp);out.mkdir(parents=True,exist_ok=False)
    summary=[];pending=[];fail=[]
    for row in selected:
        d=official(args.runs_root,row['case'])
        if d is None:pending.append(dict(case=row['case'],input=row['input'],reason='no successful verified archive yet'));continue
        dst=out/row['case'];dst.mkdir()
        try:
            got=check(row,d,dst);summary.append(got);print(row['case'],'PASS' if got['passed'] else 'FAIL',flush=True)
        except Exception as e:
            text=traceback.format_exc();(dst/'exception.txt').write_text(text);fail.append(dict(case=row['case'],error=repr(e)));print(row['case'],'EXCEPTION',repr(e),flush=True)
    table(out/'summary.csv',summary);table(out/'pending.csv',pending,['case','input','reason']);table(out/'exceptions.csv',fail,['case','error'])
    errors=len(fail)+sum(not r['passed'] for r in summary)
    receipt=dict(started_audit_utc=stamp,checked=len(summary),pending=len(pending),errors=errors,directory=str(out),script_sha256=sha_file(Path(__file__)),scope='read-only existing gem5 scheduled-read records; no simulations or controller changes')
    (out/'audit.json').write_text(json.dumps(receipt,indent=2)+'\n');print(json.dumps(receipt));return int(bool(errors))
if __name__=='__main__':raise SystemExit(main())
