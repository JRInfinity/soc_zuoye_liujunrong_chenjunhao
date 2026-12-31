#!/usr/bin/env python3
"""SOC57E read-only provenance audit. No simulator launches or project imports.

History: 192 main C roles + 64 D Zero roles, excluding HEAVY. New: every
completed E receipt, compared with its physical C/D reference. Only auditE is
writable. Existing output directories are never reused. Python 3.10+, -B.
"""
from __future__ import annotations
import argparse, concurrent.futures as cf, configparser, csv, datetime as dt
import gzip, hashlib, json, os, shlex, sys, time, traceback, zipfile
from pathlib import Path

HERE=Path(__file__).resolve().parent
E=HERE.parent; P=E.parent
C=P/'5.7C'
D=P/'5.7D'
EXPECTED_D_ZIP='c709a9878bb780f9b2e3549eb977367b195f9230238ab3c48cd9f6f7ea64efa9'
ROLES={'U','F40','P40','P12','Boost','Joint'}
BUF=1<<20
SHA_CACHE={}

def safe(p):
    p=Path(p).resolve()
    if p.is_relative_to(P): return p
    # Only explicitly task-created Linux research trees; no user settings.
    if p.is_relative_to(Path('build-work').resolve()) and p.parts[3].startswith('research-'): return p
    raise ValueError('outside authorized project/research read scope: '+str(p))

def js(p): return json.loads(safe(p).read_text(encoding='utf-8-sig'))
def rows(p):
    with safe(p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def sha(p,decoded=False):
    p=safe(p); h=hashlib.sha256();n=0
    op=gzip.open if decoded and p.suffix=='.gz' else open
    with op(p,'rb') as f:
        while b:=f.read(BUF):n+=len(b);h.update(b)
    return n,h.hexdigest()
def smallsha(p):
    p=safe(p)
    if p not in SHA_CACHE: SHA_CACHE[p]=sha(p)
    return SHA_CACHE[p]
def streamsha(f):
    h=hashlib.sha256();n=0
    while b:=f.read(BUF):n+=len(b);h.update(b)
    return n,h.hexdigest()
def digest(o):return hashlib.sha256(json.dumps(o,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def write(p,rs,fields=None):
    p=safe(p)
    if not p.is_relative_to(HERE):raise ValueError('all writes must remain under auditE')
    fields=fields or list(dict.fromkeys(k for r in rs for k in r))
    with p.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rs)
def options(argv):
    out={};i=3
    while i<len(argv):
        a=argv[i]
        if a.startswith('--'):
            if '=' in a:k,v=a.split('=',1)
            elif i+1<len(argv) and not argv[i+1].startswith('--'):k,v=a,argv[i+1];i+=1
            else:k,v=a,True
            out[k]=v
        i+=1
    return out
def config(p):
    c=configparser.ConfigParser(interpolation=None,strict=True);c.optionxform=str
    with safe(p).open(encoding='utf8') as f:c.read_file(f)
    return {s:dict(c[s]) for s in c.sections()}
def payload(v):
    if not isinstance(v,str) or not v.startswith('/'):return v
    p=Path(v)
    if p.is_file():return 'sha256:'+smallsha(p)[1]
    return v
def norm_config(c):
    z={}
    for s,kv in c.items():
        z[s]={}
        for k,v in kv.items():
            if k in {'cwd','output_file','verify_ring_file'}:continue
            if k=='cmd':v=' '.join(payload(x) for x in shlex.split(v))
            elif k in {'input_file','executable'} and v:v=payload(v)
            z[s][k]=v
    return z
def basic(c,j,opt):
    bad=[]
    def eq(k,a,b):
        if a!=b:bad.append(f'{k}: {a!r} != {b!r}')
    for k,v in [('cpu_count',4),('npu_count',2),('memory_channels',1),('roi_start',30000000000),('roi_end',70000000000),('dma_launch_tick',29950000000),('roi_slices',400),('snapshot_us',100),('dynamic_phase_us',500),('blind_first_cpu3_us',300),('dma_policy','rt')]:eq(k,j.get(k),v)
    eq('clock',c['system.clk_domain']['clock'],'1000');eq('cache_line',c['system']['cache_line_size'],'64')
    for i in range(4):eq(f'cpu{i}.type',c[f'system.cpu{i}']['type'],'BaseO3CPU')
    for i in range(2):
        for k,v in [('compute_cycles','256'),('output_ring_tiles','64'),('max_in_flight','8'),('reserved_pages','17')]:eq(f'npu{i}.{k}',c[f'system.npu{i}'][k],v)
    for k,v in [('real_time','true'),('dynamic','false'),('borrow','false')]:eq('dma.'+k,c['system.dma_budget'][k],v)
    for k,v in [('addr_mapping','RoRaBaCoCh'),('ranks_per_channel','2'),('banks_per_rank','8')]:eq('dram.'+k,c['system.mem_ctrl.dram'][k],v)
    for key,sec,field in [('--budget-period','system.dma_budget','period_cycles'),('--compute-cycles','system.npu0','compute_cycles'),('--compute-cycles-second','system.npu1','compute_cycles'),('--output-ring-tiles','system.npu0','output_ring_tiles'),('--reserved-pages','system.npu0','reserved_pages'),('--max-in-flight','system.npu0','max_in_flight'),('--stream-fps','system.stream0','fps')]:
        if key in opt:eq('last effective '+key,str(opt[key]),c[sec][field])
    return bad
def mapcheck(m):
    bad=[];n=[int(x) for a in m.get('npu_pages',[]) for x in a];a=[int(x) for x in m.get('cpu_pages',[])];b=[int(x) for x in m.get('cpu2_pages',[])]
    for tag,v,sz in [('npu',n,34),('cpu0',a,1024)]:
        if len(v)!=sz or len(set(v))!=sz:bad.append(tag+' count/alias')
    if b and (len(b)!=1024 or len(set(b))!=1024):bad.append('cpu2 count/alias')
    if any(x%4096 for x in n+a+b):bad.append('unaligned pages')
    if set(n)&set(a) or set(n)&set(b) or set(a)&set(b):bad.append('cross-owner alias')
    if m.get('cached') is not True:bad.append('cpu0 not cached')
    if b and m.get('cpu2_cached') is not True:bad.append('cpu2 not cached')
    return bad
def historical_summaries():
    cs=[x for x in rows(C/'tables/summary.csv') if x.get('kind')=='main' and x['role'] in ROLES]
    ds=[x for x in rows(D/'tables/summary.csv') if x.get('kind')=='main' and x['role'] in {'Zero12','Zero20'}]
    assert len(cs)==192,len(cs);assert len(ds)==64,len(ds)
    return cs,ds
def anchor_check(batch,out):
    rs=[]
    for fn in ['validation.sha256','regression.sha256','firmware.sha256','mechanism.sha256','protocol.sha256','external.sha256']:
        p=batch/fn
        if not p.exists():continue
        for line in p.read_text().splitlines():
            if not line.strip():continue
            expected,q=line.split(None,1);q=q.strip().lstrip('*');target=Path(q) if q.startswith('/') else batch/q
            try:n,h=smallsha(target);error='' if h==expected else 'manifest hash mismatch'
            except Exception as e:n=0;h='';error=repr(e)
            rs.append(dict(batch=batch.name,manifest=fn,path=q,bytes=n,sha256=h,expected=expected,match=int(not error),error=error))
    f=batch/'firmwareC/files.csv'
    if f.exists():
        for z in rows(f):
            p=batch/'firmwareC'/z['path'];n,h=smallsha(p);ok=n==int(z['bytes']) and h==z['sha256']
            rs.append(dict(batch=batch.name,manifest='firmwareC/files.csv',path=str(p.relative_to(batch)),bytes=n,sha256=h,expected=z['sha256'],match=int(ok),error='' if ok else 'firmware bytes/hash mismatch'))
    write(out/(batch.name+'_anchors.csv'),rs)
    return rs
def package_check(out):
    all_entries=[];packages=[]
    for d in sorted((D/'delivery').glob('test-*')):
        if not (d/'package.csv').exists():continue
        for z in rows(d/'package.csv'):
            p=d/z['file'];n,h=sha(p);ms={x['path']:x for x in rows(d/'content.csv')};seen=[];errors=[]
            with zipfile.ZipFile(safe(p)) as f:
                for inf in f.infolist():
                    if inf.is_dir():continue
                    with f.open(inf) as q:nb,hb=streamsha(q)
                    if inf.filename=='content.csv':ok=(nb,hb)==sha(d/'content.csv')
                    else:
                        e=ms.get(inf.filename);ok=e is not None and nb==int(e['bytes']) and hb==e['sha256']
                    seen.append(inf.filename);all_entries.append(dict(path=inf.filename,bytes=nb,sha256=hb,match=int(ok)))
                    if not ok:errors.append(inf.filename)
            missing=sorted(set(ms)-set(seen))
            ok=h==EXPECTED_D_ZIP==z['sha256'] and len(seen)==int(z['entries']) and not errors and not missing
            packages.append(dict(path=str(p.relative_to(P)),bytes=n,sha256=h,expected_sha256=EXPECTED_D_ZIP,entries=len(seen),manifest_rows=len(ms),entry_errors=len(errors),missing=len(missing),match=int(ok)))
    write(out/'D_package_entries.csv',all_entries);write(out/'historical_packages.csv',packages)
    return packages
def check_physical(z):
    p=z['physical'];bad=[]
    try:
        n,h=sha(p);nr,hr=sha(p,decoded=True) if str(p).endswith('.gz') else (n,h)
        if (n,h)!=(int(z['expected_bytes']),z['expected_sha256']):bad.append('stored bytes/hash')
        if (nr,hr)!=(int(z['expected_raw_bytes']),z['expected_raw_sha256']):bad.append('decoded bytes/hash')
    except Exception as e:n=nr=0;h=hr='';bad.append(repr(e))
    return {k:v for k,v in z.items() if k!='physical'}|dict(bytes=n,sha256=h,raw_bytes=nr,raw_sha256=hr,match=int(not bad),error='; '.join(bad))
def role_record(batch,s,expected=None):
    r=(batch/s['run']).resolve();rec=js(r/'receipt.json');j=js(r/'run.json');c=config(r/'config.ini');m=js(r/'mapping.json');op=options(rec['argv']);bad=[]
    cmd=shlex.split((r/'command.txt').read_text())
    if cmd!=rec['argv']:bad.append('command != receipt argv')
    if rec.get('exit')!=0 or rec.get('archive')!='verified':bad.append('exit/archive')
    bad+=basic(c,j,op)+mapcheck(m)
    u=(batch/s['base_run']).resolve();uj=js(u/'run.json');um=js(u/'mapping.json')
    if m!=um:bad.append('U mapping mismatch')
    if j['workbegin_ticks']!=uj['workbegin_ticks']:bad.append('U workbegin mismatch')
    if [smallsha(x)[1] for x in j['binaries']] != [smallsha(x)[1] for x in uj['binaries']]:bad.append('U physical ELF mismatch')
    if (j['roi_start'],j['roi_end'])!=(uj['roi_start'],uj['roi_end']):bad.append('U ROI mismatch')
    if expected is not None:
        if expected.get('command_sha256')!=smallsha(r/'command.txt')[1]:bad.append('attempt command hash')
        st=next((x for x in rec['raw'] if x['raw_file']=='stats.txt'),None)
        if st is None or (str(st['raw_bytes']),st['raw_sha256'])!=(expected.get('stats_bytes'),expected.get('stats_sha256')):bad.append('attempt stats bytes/hash')
        if batch==C and expected.get('selected')!='1':bad.append('C attempt not selected')
    return dict(batch=batch.name,case=s['case'],input=s['input'],role=s['role'],attempt=r.name,run=str(r.relative_to(P)),base_case=s['base_case'],base_run=str(u.relative_to(P)),hardware_sha256=digest(norm_config(c)),config_sha256=smallsha(r/'config.ini')[1],mapping_sha256=smallsha(r/'mapping.json')[1],command_sha256=smallsha(r/'command.txt')[1],system_used_sha256=smallsha(r/'system_used.py')[1],binary_sha256='|'.join(smallsha(x)[1] for x in j['binaries']),roi_start=j['roi_start'],roi_end=j['roi_end'],match=int(not bad),errors='; '.join(bad))
def history(out,threads):
    cs,ds=historical_summaries();tasks=[];records=[];anchors=[];allerrors=[]
    for batch,ss,rawpath,atpath in [(C,cs,'tables/raw_files.csv','tables/attempts.csv'),(D,ds,'inventory/raw_files.csv','inventory/attempts.csv')]:
        ats={(r['case'],r['attempt']):r for r in rows(batch/atpath)}
        chosen={(s['case'],Path(s['run']).name):s for s in ss}
        raw=rows(batch/rawpath)
        selected=[z for z in raw if (z['case'],z['attempt']) in chosen]
        for z in selected:
            tasks.append(dict(batch=batch.name,case=z['case'],attempt=z['attempt'],path=z['path'],physical=batch/z['path'],expected_bytes=z.get('size',z.get('stored')),expected_sha256=z['sha256'],expected_raw_bytes=z['raw_bytes'],expected_raw_sha256=z['raw_sha256'],codec=z.get('codec','gzip' if z['path'].endswith('.gz') else 'identity')))
        for s in ss:
            try:records.append(role_record(batch,s,ats.get((s['case'],Path(s['run']).name),{})))
            except Exception as e:records.append(dict(batch=batch.name,case=s['case'],match=0,errors=repr(e)))
        anchors+=anchor_check(batch,out)
        print(f'{batch.name}: selected roles={len(ss)} registered physical files={len(selected)}',flush=True)
    write(out/'historical_roles.csv',records)
    rehashed=[]
    with cf.ThreadPoolExecutor(max_workers=min(3,max(1,threads))) as pool:
        for i,z in enumerate(pool.map(check_physical,tasks),1):
            rehashed.append(z)
            if i%200==0:print(f'raw {i}/{len(tasks)} errors={sum(not x["match"] for x in rehashed)}',flush=True)
    write(out/'raw_rehashed.csv',rehashed)
    # All directly written command/launch/system/receipt files are additionally
    # anchored here even where an older receipt.raw omitted them.
    direct=[]
    for batch,ss in [(C,cs),(D,ds)]:
        for s in ss:
            r=batch/s['run']
            for fn in ['command.txt','launch.json','system_used.py','receipt.json']:
                p=r/fn;n,h=smallsha(p);direct.append(dict(batch=batch.name,case=s['case'],attempt=r.name,path=str(p.relative_to(batch)),bytes=n,sha256=h,receipt_member=int(any(x['file']==fn for x in js(r/'receipt.json')['raw']))))
    write(out/'direct_anchors.csv',direct)
    # D's physical configuration/mapping/programs must match same-input C,
    # except the Python controller choice (not a hardware parameter).
    crefs={(s['input'],s['role']):s for s in cs};pairs=[]
    for s in ds:
        cr=crefs[(s['input'],'Joint')];dr=D/s['run'];rr=C/cr['run'];dj=js(dr/'run.json');cj=js(rr/'run.json')
        checks={'same_hardware':norm_config(config(dr/'config.ini'))==norm_config(config(rr/'config.ini')),'same_mapping':js(dr/'mapping.json')==js(rr/'mapping.json'),'same_binary_bytes':[smallsha(x)[1] for x in dj['binaries']]==[smallsha(x)[1] for x in cj['binaries']],'same_U_run':(D/s['base_run']).resolve()==(C/cr['base_run']).resolve(),'same_timing':all(dj.get(k)==cj.get(k) for k in ['roi_start','roi_end','dma_launch_tick','workbegin_ticks','npu_start_ticks','dynamic_phase_us','blind_first_cpu3_us','stream_start'])}
        pairs.append(dict(case=s['case'],reference_case=cr['case'],**{k:int(v) for k,v in checks.items()},match=int(all(checks.values()))))
    write(out/'C_D_identity.csv',pairs)
    packages=package_check(out)
    for kind,rr in [('raw',rehashed),('role',records),('anchor',anchors),('pair',pairs),('package',packages)]:
        for r in rr:
            if not r['match']:allerrors.append(dict(kind=kind,**r))
    write(out/'errors.csv',allerrors,['kind','batch','case','path','error','errors','match'] if not allerrors else None)
    return dict(mode='history',C_roles=len(cs),D_roles=len(ds),raw_files=len(rehashed),stored_bytes=sum(x['bytes'] for x in rehashed),decoded_bytes=sum(x['raw_bytes'] for x in rehashed),raw_errors=sum(not x['match'] for x in rehashed),role_errors=sum(not x['match'] for x in records),anchor_errors=sum(not x['match'] for x in anchors),pair_errors=sum(not x['match'] for x in pairs),package_errors=sum(not x['match'] for x in packages),errors=len(allerrors))
def new_runs(out,pattern=None,rehash=True):
    cs,ds=historical_summaries();refs={(s['input'],s['role']):(C,s) for s in cs};refs.update({(s['input'],s['role']):(D,s) for s in ds})
    result=[];diffs=[];pending=[];raw=[]
    for rd in sorted((E/'runs').glob('*/attempt-*')):
        if pattern and pattern not in rd.parent.name:continue
        if not (rd/'receipt.json').exists():pending.append(dict(case=rd.parent.name,attempt=rd.name,status='no completed receipt'));continue
        rec=js(rd/'receipt.json');case=rec['case'];inp=rec.get('input',case.rsplit('-',1)[0]);role=case.rsplit('-',1)[-1];refrole='Zero20' if role=='Multi12' else role
        if (inp,refrole) not in refs:result.append(dict(case=case,attempt=rd.name,match=0,errors='unrecognized reference role'));continue
        batch,s=refs[(inp,refrole)];rr=batch/s['run'];rc=js(rr/'receipt.json');rj=js(rr/'run.json');nj=js(rd/'run.json');rconf=norm_config(config(rr/'config.ini'));nconf=norm_config(config(rd/'config.ini'));bad=basic(config(rd/'config.ini'),nj,options(rec['argv']))
        nm=js(rd/'mapping.json');bad+=mapcheck(nm)
        checks={'hardware_equal':nconf==rconf,'mapping_equal':nm==js(rr/'mapping.json'),'binary_equal':[smallsha(x)[1] for x in nj['binaries']]==[smallsha(x)[1] for x in rj['binaries']]}
        for k,v in checks.items():
            if not v:bad.append(k)
        no=options(rec['argv']);ro=options(rc['argv'])
        for k in sorted(set(no)|set(ro)):
            n=payload(no.get(k));r=payload(ro.get(k));allowed=role=='Multi12' and k=='--direction-mode'
            if n!=r:
                diffs.append(dict(case=case,attempt=rd.name,kind='effective argv',field=k,reference=r,actual=n,allowed=int(allowed)))
                if not allowed:bad.append('argv '+k)
        for sec in sorted(set(nconf)|set(rconf)):
            for k in sorted(set(nconf.get(sec,{}))|set(rconf.get(sec,{}))):
                n=nconf.get(sec,{}).get(k);r=rconf.get(sec,{}).get(k)
                if n!=r:diffs.append(dict(case=case,attempt=rd.name,kind='hardware config',field=sec+'.'+k,reference=r,actual=n,allowed=0))
        for k in ['roi_start','roi_end','dynamic_epoch_ns','snapshot_us','dma_launch_tick','clock_period_ticks','ticks_per_second','dynamic_phase_us','blind_first_cpu3_us','npu_start_ticks','workbegin_ticks','first_dma_bases','mapping_layout','stream_start']:
            if nj.get(k)!=rj.get(k):bad.append('timing/initial '+k)
        if role=='Multi12' and no.get('--direction-mode')!='multi12':bad.append('wrong Multi12 effective mode')
        if shlex.split((rd/'command.txt').read_text())!=rec['argv']:bad.append('command != receipt argv')
        if rec.get('exit')!=0 or rec.get('archive')!='verified':bad.append('exit/archive')
        system=Path(rec['argv'][2]);sysok=system.is_file() and smallsha(system)==smallsha(rd/'system_used.py')
        if not sysok:bad.append('system_used does not match actual script')
        if rehash:
            for q in rec.get('raw',[]):
                p=rd/q['file'];n,h=sha(p,decoded=q['codec']=='gzip');ok=(n,h)==(q['raw_bytes'],q['raw_sha256'])
                raw.append(dict(case=case,attempt=rd.name,file=q['file'],raw_bytes=n,raw_sha256=h,match=int(ok)))
                if not ok:bad.append('raw '+q['file'])
        result.append(dict(case=case,attempt=rd.name,reference_case=s['case'],reference_batch=batch.name,reference_run=s['run'],role=role,mode=no.get('--direction-mode'),**{k:int(v) for k,v in checks.items()},system_used_matches=int(sysok),effective_argv_checked=1,roi_start=nj.get('roi_start'),roi_end=nj.get('roi_end'),command_sha256=smallsha(rd/'command.txt')[1],match=int(not bad),errors='; '.join(bad)))
    write(out/'new_runs.csv',result);write(out/'new_differences.csv',diffs,['case','attempt','kind','field','reference','actual','allowed']);write(out/'pending.csv',pending,['case','attempt','status']);write(out/'new_raw.csv',raw,['case','attempt','file','raw_bytes','raw_sha256','match'])
    return dict(mode='new',completed=len(result),pending=len(pending),passed=sum(x['match'] for x in result),failed=sum(not x['match'] for x in result),raw_files=len(raw),raw_errors=sum(not x['match'] for x in raw))
def main():
    ap=argparse.ArgumentParser();g=ap.add_mutually_exclusive_group(required=True);g.add_argument('--history',action='store_true');g.add_argument('--new',action='store_true');ap.add_argument('--case');ap.add_argument('--threads',type=int,default=3);ap.add_argument('--no-rehash',action='store_true');ap.add_argument('--out',required=True);a=ap.parse_args()
    out=safe(HERE/a.out)
    if not out.is_relative_to(HERE):raise ValueError('output scope')
    out.mkdir(exist_ok=False)
    start=dt.datetime.now().astimezone().isoformat();t=time.monotonic()
    (out/'invocation.json').write_text(json.dumps(dict(argv=sys.argv,started=start,pid=os.getpid(),script_sha256=smallsha(__file__)[1]),indent=2)+'\n')
    try:
        ans=history(out,a.threads) if a.history else new_runs(out,a.case,not a.no_rehash)
        ans.update(started=start,ended=dt.datetime.now().astimezone().isoformat(),elapsed_s=time.monotonic()-t,scope='read-only original provenance; writes only new auditE output; no simulator launches')
        (out/'summary.json').write_text(json.dumps(ans,indent=2)+'\n');print(json.dumps(ans),flush=True)
        return int(any(ans.get(k,0) for k in ['errors','failed','raw_errors']))
    except Exception:
        (out/'fatal.txt').write_text(traceback.format_exc());raise
if __name__=='__main__':sys.exit(main())
