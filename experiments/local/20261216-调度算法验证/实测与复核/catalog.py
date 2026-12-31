"""Index real launches and receipts separately from measured cases or reused controls."""
from checks import *
from datetime import datetime,timezone,timedelta
import re

BJT=timezone(timedelta(hours=8))
RECEIPTS={'41':('failed_receipts','calibration_receipt','main_receipts','probe_receipts'),
          '42D':('main_receipts','regression_receipt'),'42V':('startup_ledger',),'43A':('attempts',),
          '42M':('attempts',),'43B':('attempts',),'43C':('attempts',),'43D':('attempts',),
          '44A':('attempts',),'44B':('attempts',),'44C':('attempts',)}
def first(r,*fields,default=''):
    for k in fields:
        if k in r and r[k]!='':return r[k]
    return default
def stamp(x):
    z=datetime.fromisoformat(x.replace('Z','+00:00'))
    require(z.tzinfo is not None,x,'missing timezone')
    return z.astimezone(BJT)
def expand(stage,fn,r,folder):
    k=r['case'];attempt=r['attempt']
    role=first(r,'kind','role')
    if not role:
        if 'calibration' in k:role='calibration'
        elif 'regression' in k:role='regression'
        elif 'probe-' in k:role='clock-probe'
        elif r['mode']=='cpu-only':role='baseline'
        else:role='mixed'
    used=int(first(r,'accepted','selected'))
    start=stamp(r['started']);end=stamp(r['ended'])
    require(used in (0,1) and end>=start)
    code=first(r,'exit_code','exit')
    if used:require(int(code)==0)
    h=first(r,'stats.txt_sha256','stats_txt_sha256','stats_sha256')
    cmd=first(r,'command.txt_sha256','command_txt_sha256','command_sha256')
    n=int(first(r,'stats.txt_bytes','stats_bytes',default=0))
    if used:
        require(n>0 and re.fullmatch('[a-fA-F0-9]{64}',h),stage,k,'missing stats')
        require(re.fullmatch('[a-fA-F0-9]{64}',cmd),stage,k,'missing command')
    return dict(batch=stage,case=k,attempt=attempt,role=role,used=used,exit_code=code,
        start_bjt=start.isoformat(),end_bjt=end.isoformat(),elapsed_s=(end-start).total_seconds(),
        stats_bytes=n,stats_sha256=h,command_sha256=cmd,pc_folder=folder,run=first(r,'run','path',default=f'runs/{k}/{attempt}'),
        receipt=fn)

def rollup(stage,runs,metadata):
    selected=[r for r in runs if r['used']]
    indexed(selected,'case')
    start=min(stamp(r['start_bjt']) for r in runs)
    end=max(stamp(r['end_bjt']) for r in runs)
    stats=sum(r['stats_bytes'] for r in selected)
    return dict(batch=stage,launches=len(runs),accepted=len(selected),excluded=len(runs)-len(selected),
            start_bjt=start.isoformat(),end_bjt=end.isoformat(),wall_s=(end-start).total_seconds(),
            selected_job_h=sum(r['elapsed_s'] for r in selected)/3600,raw_stats_bytes=stats,
            raw_stats_GiB=stats/2**30,pc_folder=metadata['folder'],brief='过程/'+metadata['brief']+'.txt')

def receipt_digest(stage,items):
    # Headerless UTF-8 with explicit tabs, LF and a final newline on each
    # selected record. Never depend on wall time or source CSV column order.
    chosen=[r for r in items if r['used']]
    ordered=sorted(chosen,key=lambda r:(r['case'],r['attempt']))
    message=[]
    for r in ordered:
        fields=[stage,r['case'],r['attempt'],str(r['stats_bytes']),r['stats_sha256'].lower(),r['command_sha256'].lower()]
        require(all(not any(c in x for c in '\t\r\n') for x in fields))
        message.append('\t'.join(fields)+'\n')
    return dict(stage=stage,launches=len(items),selected=len(chosen),selected_bytes=sum(x['stats_bytes'] for x in chosen),
                selected_sha256=sha(''.join(message).encode('utf8')))

def catalog():
    from locator import normalize
    meta=indexed(load(HERE/'inputs/batches.csv'),'stage')
    folders={s:m['folder'] for s,m in meta.items()}
    require(set(folders)==set(RECEIPTS))
    launches=[];batches=[];digests=[]
    for stage,sources in RECEIPTS.items():
        items=[]
        for source in sources:
            name=f'{stage}/{source}.csv'
            for r in load(name):
                items.append(expand(stage,name,r,meta[stage]['folder']))
        batches.append(rollup(stage,items,meta[stage]))
        digests.append(receipt_digest(stage,items))
        launches.extend(items)
    indexed(launches,'batch','case','attempt')
    for z in launches:
        z['pc_relative']=normalize(z['batch'],z['run'],folders)
        require(z['pc_relative'].startswith(z['pc_folder']+'/') and z['pc_relative'].endswith('/'+z['attempt']))
    indexed(launches,'pc_relative')
    emit('未选入的启动记录.csv', [z for z in launches if not z['used']])
    emit('启动记录索引.csv',sorted(launches,key=lambda z:(z['start_bjt'],z['batch'],z['case'],z['attempt'])))
    emit('批次索引.csv',batches)
    emit('批次启动凭证摘要.csv',digests)
    if (IN/'seal/launch_proof.csv').exists():
        independent=indexed(load('seal/launch_proof.csv'),'stage')
        require(set(independent)==set(RECEIPTS))
        for d in digests:
            for field,expected in d.items():
                observed=independent[d['stage']][field]
                require(str(expected)==observed,d['stage'],field,observed,expected)
        print('Matched per-batch signatures for original command and stat files',len(digests))
    print('Launch receipts',len(launches),'selected',sum(r['used'] for r in launches),'across',len(batches),'batches')
    return launches,batches
if __name__=='__main__':catalog()
