#!/usr/bin/env python3
"""SOC57D: independent read-only evidence audit. Only output below checkD.

Does not import project modules, invoke gem5, inspect external paths, or modify
historic files. Uses <=2 concurrent streaming readers; gzip is checked twice:
stored bytes and decoded original bytes. Python 3.10+, -B recommended.
"""
from __future__ import annotations
import argparse, concurrent.futures as cf, configparser, csv, datetime as dt
import gzip, hashlib, io, json, os, shlex, sys, time, zipfile
from collections import Counter
from pathlib import Path

HERE=Path(__file__).resolve().parent
D=HERE.parent
P=D.parent
C=P/'5.7C'
B=P/'5.7B'
ALLOWED=(B.resolve(),C.resolve(),D.resolve())
ROLES={'U','F40','P40','P12','Boost','Joint'}
NEW_REFERENCE={'Zero12':'Joint','Zero20':'Joint','P16':'P12','P20':'P12'}
NEW_MODES={'Zero12':'zero12','Zero20':'zero20','P16':'p1640','P20':'p2040'}
BUF=1<<20

def safe(p):
    p=Path(p).resolve()
    if not any(p.is_relative_to(r) for r in ALLOWED):
        raise ValueError('OUTSIDE AUTHORIZED ROOTS: '+str(p))
    return p

def readjson(p):
    return json.loads(safe(p).read_text(encoding='utf-8-sig'))

def rows(p):
    with safe(p).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))

def sha(p,decoded=False):
    p=safe(p);h=hashlib.sha256();n=0
    op=gzip.open if decoded and p.suffix=='.gz' else open
    with op(p,'rb') as f:
        while b:=f.read(BUF):n+=len(b);h.update(b)
    return n,h.hexdigest()

def streamsha(f):
    h=hashlib.sha256();n=0
    while b:=f.read(BUF):n+=len(b);h.update(b)
    return n,h.hexdigest()

def canon(o):
    return hashlib.sha256(json.dumps(o,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def rel(p):
    return safe(p).relative_to(P).as_posix()

def writecsv(p,rs,fields=None):
    if not safe(p).is_relative_to(HERE):raise ValueError('output must stay in checkD')
    if fields is None:fields=list(dict.fromkeys(k for r in rs for k in r))
    with p.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rs)

def options(argv):
    """Last-value semantics, unlike first-hit string search."""
    out={};i=3
    while i<len(argv):
        a=argv[i]
        if a.startswith('--'):
            if '=' in a:k,v=a.split('=',1)
            elif i+1<len(argv) and not argv[i+1].startswith('--'):
                k,v=a,argv[i+1];i+=1
            else:k,v=a,True
            out[k]=v
        i+=1
    return out

def config(p):
    z=configparser.ConfigParser(interpolation=None,strict=True)
    z.optionxform=str
    with safe(p).open(encoding='utf8') as f:z.read_file(f)
    return {s:dict(z[s]) for s in z.sections()}

def hardware(c):
    """Full model config fingerprint, removing only per-run process paths."""
    out={}
    for s,v in c.items():
        out[s]={k:(Path(x).name if k in {'cmd','input_file','executable'} and x else x)
                for k,x in v.items() if k not in {'cwd','output_file','verify_ring_file'}}
    return out

def basic_checks(conf,run,opt):
    bad=[]
    def eq(tag,v,w):
        if v!=w:bad.append(f'{tag}:{v!r}!={w!r}')
    eq('cpu_count',run.get('cpu_count'),4);eq('npu_count',run.get('npu_count'),2)
    eq('channels',run.get('memory_channels'),1)
    eq('clock_ps',conf['system.clk_domain']['clock'],'1000')
    eq('cache_line',conf['system']['cache_line_size'],'64')
    for i in range(4):eq(f'cpu{i}_type',conf[f'system.cpu{i}']['type'],'BaseO3CPU')
    for i in range(2):
        s=conf[f'system.npu{i}']
        for k,w in [('compute_cycles','256'),('output_ring_tiles','64'),('max_in_flight','8'),('reserved_pages','17')]:eq(f'npu{i}.{k}',s[k],w)
    for k,w in [('real_time','true'),('dynamic','false'),('borrow','false')]:
        eq('dma.'+k,conf['system.dma_budget'][k],w)
    for k,w in [('addr_mapping','RoRaBaCoCh'),('ranks_per_channel','2'),('banks_per_rank','8')]:
        eq('dram.'+k,conf['system.mem_ctrl.dram'][k],w)
    eq('roi_start',run.get('roi_start'),30000000000)
    eq('roi_end',run.get('roi_end'),70000000000)
    eq('launch_tick',run.get('dma_launch_tick'),29950000000)
    eq('roi_slices',run.get('roi_slices'),400)
    eq('snapshot_us',run.get('snapshot_us'),100)
    eq('dma_policy',run.get('dma_policy'),'rt')
    eq('dynamic_phase_us',run.get('dynamic_phase_us'),500)
    eq('first_cpu3_us',run.get('blind_first_cpu3_us'),300)
    for key,section,item in [('--compute-cycles','system.npu0','compute_cycles'),('--compute-cycles-second','system.npu1','compute_cycles'),('--output-ring-tiles','system.npu0','output_ring_tiles'),('--reserved-pages','system.npu0','reserved_pages'),('--max-in-flight','system.npu0','max_in_flight'),('--budget-period','system.dma_budget','period_cycles'),('--stream-fps','system.stream0','fps')]:
        if key in opt:eq('effective '+key,str(opt[key]),conf[section][item])
    return bad

def mapping_checks(m):
    bad=[];np=[int(x) for a in m.get('npu_pages',[]) for x in a]
    cp=[int(x) for x in m.get('cpu_pages',[])]
    if len(np)!=34 or len(set(np))!=34:bad.append('NPU page count/alias')
    if len(cp)!=1024 or len(set(cp))!=1024:bad.append('CPU0 page count/alias')
    if set(np)&set(cp):bad.append('CPU0-NPU alias')
    if any(x%4096 for x in np+cp):bad.append('unaligned page')
    if m.get('cached') is not True:bad.append('CPU0 not cached')
    # Additional CPU2 mappings are checked for exact identity to reference below.
    return bad

def manifest_anchors(batch,out):
    found=[];errors=[]
    for fn in ['validation.sha256','regression.sha256','firmware.sha256','mechanism.sha256','protocol.sha256']:
        p=batch/fn
        if not p.exists():continue
        for line in p.read_text().splitlines():
            if not line.strip():continue
            h,q=line.split(None,1);q=q.strip().lstrip('*');target=batch/q
            try:n,actual=sha(target);ok=actual==h
            except Exception as e:n=0;actual='';ok=False;errors.append(str(e))
            found.append(dict(batch=batch.name,manifest=fn,path=q,bytes=n,expected=h,sha256=actual,match=int(ok)))
    # C ELF table is a separate physical anchor, not just declarations.
    if (batch/'firmwareC/files.csv').exists():
        for z in rows(batch/'firmwareC/files.csv'):
            try:n,h=sha(batch/'firmwareC'/z['path']);ok=n==int(z['bytes']) and h==z['sha256']
            except Exception as e:n=0;h='';ok=False;errors.append(str(e))
            found.append(dict(batch=batch.name,manifest='firmwareC/files.csv',path='firmwareC/'+z['path'],bytes=n,expected=z['sha256'],sha256=h,match=int(ok)))
    writecsv(out/(batch.name+'_anchors.csv'),found)
    return found,errors

def archive_checks(batch,out):
    packets=[];checks=[]
    for d in sorted((batch/'delivery').glob('test-*')):
        if not (d/'package.csv').exists():continue
        for pr in rows(d/'package.csv'):
            zp=d/pr['file'];n,h=sha(zp)
            known='108dce2e156743ff65cfdf5c396f294d8060e2bd4b7b41e98ba515b5c5a37713' if batch==C else pr['sha256']
            manifest=rows(d/'content.csv');ms={x['path']:x for x in manifest}
            errors=[];total=0
            with zipfile.ZipFile(safe(zp)) as zf:
                infos=[x for x in zf.infolist() if not x.is_dir()]
                for info in infos:
                    with zf.open(info) as f:nb,hb=streamsha(f)
                    total+=nb
                    if info.filename=='content.csv':
                        ne,he=sha(d/'content.csv');ok=(nb,hb)==(ne,he)
                    else:
                        e=ms.get(info.filename);ok=e is not None and nb==int(e['bytes']) and hb==e['sha256']
                    checks.append(dict(batch=batch.name,path=info.filename,bytes=nb,sha256=hb,match=int(ok)))
                    if not ok:errors.append(info.filename)
            packets.append(dict(batch=batch.name,path=rel(zp),bytes=n,sha256=h,known_sha256=known,sha_match=int(h==known==pr['sha256']),entries=len(infos),expected_entries=pr['entries'],manifest_rows=len(ms),decoded_bytes=total,content_errors=len(errors)))
    writecsv(out/(batch.name+'_archive_entries.csv'),checks)
    return packets

def history(out,workers=2):
    global_checks=[];receipts=[];pairs=[];hws=[];configs=[];all_errors=[];package=[];anchors=[]
    for batch in [C,B]:
        ss=rows(batch/'tables/summary.csv')
        selected=[r for r in ss if r.get('kind')=='main' and r['role'] in ROLES and (batch==C or r['program']=='HEAVY')]
        assert len(selected)==(192 if batch==C else 12),(batch,len(selected))
        ats={(r['case'],r['attempt']):r for r in rows(batch/'tables/attempts.csv')}
        rf=rows(batch/'tables/raw_files.csv')
        targets={(r['case'],Path(r['run']).name):r for r in selected}
        chosen=[r for r in rf if (r['case'],r['attempt']) in targets]
        bykey={}
        for r in chosen:bykey.setdefault((r['case'],r['attempt']),[]).append(r)
        print(f'{batch.name}: {len(selected)} roles, {len(chosen)} registered physical files',flush=True)
        def checkfile(r):
            p=batch/r['path'];error=[]
            try:
                n,h=sha(p)
                if (n,h)!=(int(r['size']),r['sha256']):error.append('stored bytes/hash differ raw_files')
                nr,hr=sha(p,decoded=r['codec']=='gzip')
                if (nr,hr)!=(int(r['raw_bytes']),r['raw_sha256']):error.append('decoded bytes/hash differ raw_files')
            except Exception as e:n=nr=0;h=hr='';error.append(type(e).__name__+': '+str(e))
            return dict(batch=batch.name,case=r['case'],attempt=r['attempt'],path=r['path'],bytes=n,sha256=h,raw_bytes=nr,raw_sha256=hr,codec=r['codec'],match=int(not error),error='; '.join(error))
        with cf.ThreadPoolExecutor(max_workers=min(2,workers)) as pool:
            for ix,r in enumerate(pool.map(checkfile,chosen),1):
                global_checks.append(r)
                if not r['match']:all_errors.append(r)
                if ix%200==0:print(f'  {ix}/{len(chosen)} raw files checked',flush=True)
        for s in selected:
            run=batch/s['run'];at=run.name;key=(s['case'],at);rec=readjson(run/'receipt.json');ar=ats.get(key,{})
            errors=[];reg=bykey.get(key,[]);rr={r['file']:r for r in rec.get('raw',[])}
            for r in reg:
                x=rr.get(Path(r['path']).name)
                if x and (x['raw_bytes'],x['raw_sha256'],x['codec'])!=(int(r['raw_bytes']),r['raw_sha256'],r['codec']):errors.append('receipt raw disagrees '+r['raw_file'])
            st=next((r for r in reg if r['raw_file']=='stats.txt'),None)
            nc,hc=sha(run/'command.txt');cmd=shlex.split((run/'command.txt').read_text())
            if rec.get('argv')!=cmd:errors.append('command != receipt argv')
            if str(rec.get('exit'))!='0' or rec.get('archive')!='verified':errors.append('exit/archive')
            if ar.get('selected')!='1':errors.append('not selected in attempts')
            if st is None or (ar.get('stats_bytes'),ar.get('stats_sha256'))!=(st['raw_bytes'],st['raw_sha256']):errors.append('attempt stats hash/bytes')
            if ar.get('command_sha256')!=hc:errors.append('attempt command hash')
            conf=config(run/'config.ini');runj=readjson(run/'run.json');opt=options(cmd)
            errors+=basic_checks(conf,runj,opt)
            m=readjson(run/'mapping.json');errors+=mapping_checks(m)
            base=batch/s['base_run'];base_s=next((r for r in selected if r['case']==s['base_case']),None)
            if not base.exists() or base_s is None or base_s['run']!=s['base_run']:errors.append('U pairing missing')
            if base_s:
                for f in ['program','bank','hz','layout','phase_us']:
                    if s.get(f)!=base_s.get(f):errors.append('U pairing mismatch '+f)
            if str(s['segments'])!='400':errors.append('not 400 segments')
            pairs.append(dict(batch=batch.name,case=s['case'],role=s['role'],input=s['input'],run=s['run'],receipt=str((run/'receipt.json').relative_to(batch)),base_case=s['base_case'],base_run=s['base_run'],base_receipt=str((base/'receipt.json').relative_to(batch)),mapping_sha256=sha(run/'mapping.json')[1],cpu0_map_sha256=m.get('cpu_map_sha256',''),roi_start=runj.get('roi_start'),roi_end=runj.get('roi_end'),stats_bytes=st['raw_bytes'] if st else '',stats_sha256=st['raw_sha256'] if st else '',command_sha256=hc,match=int(not errors),errors='; '.join(errors)))
            hws.append(dict(batch=batch.name,case=s['case'],hardware_sha256=canon(hardware(conf)),full_config_sha256=sha(run/'config.ini')[1],system_used_sha256=sha(run/'system_used.py')[1],cpu0_binary=Path(opt.get('--cpu0-binary','')).name,binary=Path(opt.get('--binary','')).name,online_mode=runj.get('online_mode'),roi_start=runj.get('roi_start'),roi_end=runj.get('roi_end'),fps=conf['system.stream0']['fps'],checks_pass=int(not errors)))
            receipts.append(dict(batch=batch.name,case=s['case'],attempt=at,exit=rec.get('exit'),archive=rec.get('archive'),registered_files=len(reg),receipt_files=len(rr),physical_files=len(list(run.iterdir())),command_sha256=hc,match=int(not errors),errors='; '.join(errors)))
            if errors:all_errors.append(dict(batch=batch.name,case=s['case'],error='; '.join(errors)))
        a,e=manifest_anchors(batch,out);anchors+=a
        all_errors += [{'batch':batch.name,'error':x} for x in e]
        for x in a:
            if not x['match']:all_errors.append(x)
        package+=archive_checks(batch,out)
    writecsv(out/'raw_rehashed.csv',global_checks)
    writecsv(out/'historical_pairings.csv',pairs)
    writecsv(out/'historical_receipts.csv',receipts)
    writecsv(out/'historical_hardware.csv',hws)
    writecsv(out/'historical_packages.csv',package)
    writecsv(out/'errors.csv',all_errors) if all_errors else writecsv(out/'errors.csv',[],['batch','case','path','error'])
    summary=dict(mode='history',roles=len(receipts),C_roles=sum(x['batch']==C.name for x in receipts),B_HEAVY_roles=sum(x['batch']==B.name for x in receipts),raw_files=len(global_checks),stored_bytes=sum(x['bytes'] for x in global_checks),decoded_bytes=sum(x['raw_bytes'] for x in global_checks),raw_errors=sum(not x['match'] for x in global_checks),receipt_errors=sum(not x['match'] for x in receipts),anchor_errors=sum(not x['match'] for x in anchors),package_errors=sum(x['content_errors']+(not x['sha_match']) for x in package),error_records=len(all_errors),scope='Read only B/C/D; external absolute paths are not dereferenced; no simulations')
    return summary

def source_normalized(path):
    p=safe(path)
    return p.read_text(encoding='utf8').replace(str(B),'<BATCH>').replace(str(C),'<BATCH>').replace(str(D),'<BATCH>')

def new_runs(out,pattern=None):
    results=[];diffs=[];pending=[]
    historical={}
    for batch in [C,B]:
        for r in rows(batch/'tables/summary.csv'):
            if r.get('kind')=='main':historical[(r['input'],r['role'])]=(batch,r)
    for case_dir in sorted((D/'runs').glob('*')):
        if pattern and pattern not in case_dir.name:continue
        for run in sorted(case_dir.glob('attempt-*')):
            if not (run/'receipt.json').exists():pending.append(dict(case=case_dir.name,attempt=run.name,status='receipt not complete'));continue
            rec=readjson(run/'receipt.json');case=rec['case'];role=case.rsplit('-',1)[-1];inp=rec.get('input',case.rsplit('-',1)[0]);rr=NEW_REFERENCE.get(role,role)
            old=historical.get((inp,rr));errors=[]
            if not old:
                results.append(dict(case=case,attempt=run.name,reference='',match=0,errors='no historical input/role mapping'));continue
            ob,s=old;oref=ob/s['run'];oc=config(oref/'config.ini');nc=config(run/'config.ini');oj=readjson(oref/'run.json');nj=readjson(run/'run.json')
            opt=options(rec['argv']);ropt=options(readjson(oref/'receipt.json')['argv'])
            errors+=basic_checks(nc,nj,opt)
            nm=readjson(run/'mapping.json');om=readjson(oref/'mapping.json');errors+=mapping_checks(nm)
            if nm!=om:errors.append('mapping differs historical same input')
            ch=hardware(nc);oh=hardware(oc)
            for sec in sorted(set(ch)|set(oh)):
                for k in sorted(set(ch.get(sec,{}))|set(oh.get(sec,{}))):
                    a=ch.get(sec,{}).get(k);b=oh.get(sec,{}).get(k)
                    if a!=b:
                        diffs.append(dict(case=case,attempt=run.name,kind='config',field=sec+'.'+k,reference=b,actual=a,allowed=0));errors.append('config difference '+sec+'.'+k)
            allowed={'--direction-mode'} if role in NEW_REFERENCE else set()
            for k in sorted(set(opt)|set(ropt)):
                a=opt.get(k);b=ropt.get(k)
                if isinstance(a,str) and isinstance(b,str) and a.startswith('/') and b.startswith('/'):
                    # Workload paths may change from C/B to the identical D copy.
                    ap=Path(a);bp=Path(b)
                    local_a=any(ap.is_relative_to(x) for x in ALLOWED);local_b=any(bp.is_relative_to(x) for x in ALLOWED)
                    if local_a and local_b:
                        a=sha(ap)[1];b=sha(bp)[1]
                if a!=b:
                    ok=k in allowed
                    diffs.append(dict(case=case,attempt=run.name,kind='argv last effective',field=k,reference=b,actual=a,allowed=int(ok)))
                    if not ok:errors.append('effective argv difference '+k)
            expected=NEW_MODES.get(role,ropt.get('--direction-mode'))
            if opt.get('--direction-mode')!=expected:errors.append('mode does not match role')
            for k in ['roi_start','roi_end','dynamic_epoch_ns','snapshot_us','dma_launch_tick','clock_period_ticks','ticks_per_second','dynamic_phase_us','blind_first_cpu3_us','npu_start_ticks','workbegin_ticks','first_dma_bases','mapping_layout','stream_start']:
                if nj.get(k)!=oj.get(k):errors.append('initial/timing difference '+k)
            command=(run/'command.txt').read_text()
            if shlex.split(command)!=rec['argv']:errors.append('command != receipt argv')
            p=Path(rec['argv'][2])
            system_ok=False
            if p.is_relative_to(D) and p.exists():system_ok=sha(p)[1]==sha(run/'system_used.py')[1]
            if not system_ok:errors.append('system_used differs actual in-scope configuration')
            if rec.get('exit')!=0:errors.append('exit nonzero')
            if rec.get('archive')!='verified':errors.append('archive not verified')
            results.append(dict(case=case,attempt=run.name,reference_batch=ob.name,reference=s['run'],reference_case=s['case'],role=role,mode=opt.get('--direction-mode'),source_system=p.name,system_used_matches=int(system_ok),hardware_equal=int(ch==oh),mapping_equal=int(nm==om),effective_argv_checked=1,roi_start=nj.get('roi_start'),roi_end=nj.get('roi_end'),cpu0_binary=Path(opt.get('--cpu0-binary','')).name,command_sha256=sha(run/'command.txt')[1],match=int(not errors),errors='; '.join(errors)))
    writecsv(out/'new_runs.csv',results)
    writecsv(out/'new_differences.csv',diffs,['case','attempt','kind','field','reference','actual','allowed'])
    writecsv(out/'pending.csv',pending,['case','attempt','status'])
    return dict(mode='new',completed_receipts=len(results),pending=len(pending),passed=sum(r['match'] for r in results),failed=sum(not r['match'] for r in results),scope='immutable config/mapping/effective argv/timing; independent scientific scoring is a separate audit')

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--history',action='store_true');ap.add_argument('--new',action='store_true');ap.add_argument('--case');ap.add_argument('--threads',type=int,default=2);ap.add_argument('--out')
    a=ap.parse_args();stamp=dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    out=HERE/(a.out or ('history-' if a.history else 'new-')+stamp)
    safe(out)
    if not out.is_relative_to(HERE):raise ValueError('output scope')
    out.mkdir(exist_ok=False)
    (out/'invocation.json').write_text(json.dumps(dict(argv=sys.argv,started=dt.datetime.now().astimezone().isoformat(),script_sha256=sha(__file__)[1],pid=os.getpid()),indent=2)+'\n')
    t=time.monotonic()
    try:
        summary=history(out,min(2,max(1,a.threads))) if a.history else new_runs(out,a.case)
        summary.update(elapsed_s=time.monotonic()-t,ended=dt.datetime.now().astimezone().isoformat())
        (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(summary,ensure_ascii=False),flush=True)
    except Exception:
        import traceback
        (out/'fatal.txt').write_text(traceback.format_exc())
        raise

if __name__=='__main__':main()
