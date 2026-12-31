"""Include the physical launches outside the 61 main cases, including rejected attempts."""
from ledger import *
from concurrent.futures import ThreadPoolExecutor
def collect():
    rows=csv_rows(BATCH/'attempts.csv');files=csv_rows(BATCH/'raw_files.csv')
    for wd in sorted((BATCH/'runs').glob('*-reference/attempt-*'))+sorted((BATCH/'validation').glob('selector*/attempt-*')):
        atomic=wd.parent.parent.name=='validation'
        a=load(wd/('status.json' if atomic else 'receipt.json'))
        case=a['case'];kind='RV64_export' if atomic else 'initialization25'
        lookup={x['file']:x for x in a.get('raw',[])}
        n=sha0=''
        for f in sorted(wd.rglob('*')):
            if not f.is_file():continue
            x=lookup.get(f.name)
            z,h=digest(f)
            r=dict(case=case,attempt=wd.name,path=str(f.relative_to(BATCH)),bytes=z,sha256=h,raw_file=x['raw_file'] if x else f.name,
              raw_bytes=x['raw_bytes'] if x else z,raw_sha256=x['raw_sha256'] if x else h,codec=x['codec'] if x else 'identity')
            files.append(r)
            if r['raw_file']=='stats.txt':n=r['raw_bytes'];sha0=r['raw_sha256']
        rows.append(dict(case=case,kind=kind,attempt=wd.name,selected=int(atomic and a['exit']==0),exit=a['exit'],started=a['started'],ended=a['ended'],
           path=str(wd.relative_to(BATCH)),stats_bytes=n,stats_sha256=sha0,command_sha256=sha(wd/'command.txt'),
           config_sha256=sha(wd/'config.ini') if (wd/'config.ini').exists() else ''))
    rows.sort(key=lambda r:r['started'])
    assert set(x['path'] for x in rows)==set(str(s.parent.relative_to(BATCH)) for folder in ('runs','validation') for s in (BATCH/folder).glob('*/attempt-*/launch.json'))
    assert len(rows)==len(set(x['path'] for x in rows))
    for r in rows:
        code=int(r['exit']);r['purpose']='primary' if r['kind']=='main' else 'diagnostic'
        r['reason']='success' if code==0 else ('VA_TOKEN' if code==-6 and r['kind']!='main' else 'NOT_READY_25MS' if r['kind']=='initialization25' else 'see_log')
        f=BATCH/r['path']
        a=load(f/'launch.json')
        r.update(binary=a['argv'][0],profile='30ms' if r['kind']!='initialization25' else '25ms')
        assert r['ended'] and (f/'command.txt').is_file()
    table(BATCH/'launches.csv',rows);table(BATCH/'all_raw.csv',files)
    print(now(),'total',len(rows),'main',sum(x['purpose']=='primary' for x in rows),'failures',sum(int(x['exit'])!=0 for x in rows),'files',len(files))
def provenance(r):
    path=BATCH/r['path']
    assert path.is_relative_to(BATCH)
    assert digest(path)==(int(r['bytes']),r['sha256']),path
    if r['codec']=='gzip':
        assert digest(path,gzip.open)==(int(r['raw_bytes']),r['raw_sha256']),path
    else:assert (r['bytes'],r['sha256'])==(r['raw_bytes'],r['raw_sha256'])
    return int(r['raw_bytes'])
def recheck():
    checks=csv_rows(BATCH/'all_raw.csv')
    with ThreadPoolExecutor(max_workers=5) as pool:
        total=sum(pool.map(provenance,checks))
    print(now(),'verified',len(checks),'entries',total,'bytes decoded')
    if '--verify-only' in sys.argv:return
    table(BATCH/'raw_check.csv',[dict(t=now(),entries=len(checks),compressed=sum(int(x['bytes']) for x in checks),
        raw=total,gzip=sum(x['codec']=='gzip' for x in checks),errors=0,index_sha256=sha(BATCH/'all_raw.csv'))])
if __name__=='__main__':
    if '--verify-only' not in sys.argv:
        freeze()
        collect()
    recheck()
