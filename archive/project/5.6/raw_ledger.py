"""Decode/verify every registered old and new byte. Run from Linux's batch directory."""
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import gzip,json,hashlib,csv,os,sys
from archive_io import now,digest
from analysis_plan import *
from native_support import table,csv_rows
def hashone(p,reg):
    path=p.relative_to(BATCH).as_posix()
    if reg:
        assert p.stat().st_size==reg['archive_bytes']
        z=reg['codec']=='gzip'
        if z:
            packed=digest(p)[1];size,h=digest(p,gzip.open)
        else:
            size,h=digest(p);packed=h
        assert (size,h)==(reg['raw_bytes'],reg['raw_sha256']),path
        return dict(path=path,bytes=p.stat().st_size,sha256=packed,original_bytes=size,original_sha256=h,codec=reg['codec'],receipt=1)
    size,h=digest(p)
    return dict(path=path,bytes=size,sha256=h,original_bytes=size,original_sha256=h,codec='identity',receipt=0)
def audit_run(arg):
    p,group=arg
    name=p.parent.name
    if group=='probe':receipt=json.loads((p/'status.json').read_text());sel=receipt['accepted']
    else:
        receipt=json.loads((p/'receipt.json').read_text());sel=int(run.official(name)==p)
        assert receipt['archive']=='verified'
    m={d['file']:d for d in receipt.get('raw',[])}
    data=[hashone(f,m.get(f.name)) for f in sorted(p.iterdir()) if f.is_file()]
    mm={Path(r['path']).name:r for r in data}
    assert not set(m)-set(mm)
    assert (p/'command.txt').read_text().rstrip()==shlex.join(receipt['argv'])
    if sel:
        assert receipt['exit']==0
        for k in ['command.txt','config.ini','simulation.log','launch.json']:assert k in mm
        if group!='probe':
            assert (p/'system_used.py').read_bytes()==(BATCH/'system_direction.py').read_bytes()
            assert all(u in mm or u+'.gz' in mm for u in ['run.json','stats.txt','probe.jsonl','cpu0_service.bin','switches.tsv','bank_decisions.jsonl','edges.jsonl'])
            if group in ['C','D']:
                assert receipt['argv']==arguments(next(c for c in mains() if c.name==name),Path(receipt['cwd']))
    stats=mm.get('stats.txt.gz',mm.get('stats.txt',{}))
    return dict(case=name,group=group,attempt=p.name,kind=receipt['kind'],selected=sel,exit=receipt['exit'],started=receipt['started'],ended=receipt['ended'],path=str(p.relative_to(BATCH)),stats_bytes=stats.get('original_bytes',''),stats_sha256=stats.get('original_sha256',''),command_sha256=mm['command.txt']['sha256'],n=len(data),bytes=sum(q['bytes'] for q in data)),data
def subledger(group):
    if group=='probe':
        pairs=[(p,'probe') for p in sorted((BATCH/'probe_runs').glob('*/attempt-*'))]
    else:
        pairs=[(p,group) for c in mains()+probes() if c.group==group for p in sorted((BATCH/'runs'/c.name).glob('attempt-*'))]
    with ProcessPoolExecutor(max_workers=3) as pool:
        runs=[];files=[]
        for row,rs in pool.map(audit_run,pairs):
            runs.append(row);files.extend(rs)
            print(row['case'],row['attempt'],row['n'],row['bytes'],flush=True)
    assert sum(r['selected'] for r in runs)==dict(A=24,B=8,C=100,D=112,X=2,probe=6)[group]
    directory=BATCH/'ledgers';directory.mkdir(exist_ok=True)
    for name,t in [('launches',runs),('raw_files',files)]:
        target=directory/f'{group}_{name}.csv'
        if not target.exists():table(target,t)
        else:assert csv_rows(target)==[{k:str(v) for k,v in x.items()} for x in t]
    print(now(),group,len(files),'checked')
def combine():
    for n in ['raw_files','launches']:
        rows=[r for g in ['A','X','B','probe','C','D'] for r in csv_rows(BATCH/f'ledgers/{g}_{n}.csv')]
        assert len({r['path'] for r in rows})==len(rows)
        table(BATCH/(n+'.csv'),rows)
def verify(rec):
    p=BATCH/rec['path'];assert digest(p)==(int(rec['bytes']),rec['sha256']),p
    if rec['codec']=='gzip':assert digest(p,gzip.open)==(int(rec['original_bytes']),rec['original_sha256']),p
if __name__=='__main__':
    for g in sys.argv[1:]:
        if g=='merge':combine()
        elif g=='verify':
            files=csv_rows(BATCH/'raw_files.csv')
            with ProcessPoolExecutor(4) as p:list(p.map(verify,files,chunksize=10))
            print('all original files PASS',len(files))
        else:subledger(g)
