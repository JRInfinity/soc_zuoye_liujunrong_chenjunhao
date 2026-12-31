"""Inventory all attempts, checking decoded versus saved and pre-compression hashes."""
from plan import *
from run import official
from archive_io import digest
from native_support import table
import gzip,sys,hardware56
from concurrent.futures import ThreadPoolExecutor
def read(p):return json.loads(p.read_text())
def check(arg):
    c,d=arg
    metadata=read(d/'receipt.json')
    good=official(c)==d
    raw={item['file']:item for item in metadata['raw']}
    pid=read(d/'pid.json')
    assert pid['pid']==metadata['gem5_pid'] and metadata['case']==c.name
    assert shlex.split((d/'command.txt').read_text())==metadata['argv']==arguments(c,Path(metadata['cwd']))
    assert digest(Path(metadata['argv'][2]))==digest(d/'system_used.py')
    files=[];stats=None
    for p in sorted(d.iterdir()):
        if not p.is_file():continue
        b,h=digest(p);check0=int(p.name in raw)
        codec='identity';name=p.name;bb,hh=b,h
        if check0:
            item=raw[p.name];codec=item['codec'];name=item['raw_file']
            if codec=='gzip':bb,hh=digest(p,gzip.open)
            assert (b,bb,hh)==(item['archive_bytes'],item['raw_bytes'],item['raw_sha256']),p
        if name=='stats.txt':stats=(bb,hh)
        files.append(dict(case=c.name,attempt=d.name,selected=int(good),path=p.relative_to(BATCH).as_posix(),size=b,sha256=h,
                    raw_file=name,raw_bytes=bb,raw_sha256=hh,codec=codec,compared_receipt=check0))
    assert len(raw)==sum(z['compared_receipt'] for z in files)
    if good:
        assert metadata['exit']==0 and stats
        hardware56.check(c.record(),d)
        assert {'simulation.log','config.ini','run.json','probe.jsonl','cpu0_service.bin','bank_decisions.jsonl','stats.txt','switches.tsv'}<={v['raw_file'] for v in files}
    att=dict(case=c.name,kind=c.kind,attempt=d.name,selected=int(good),exit=metadata['exit'],pid=pid['pid'],started=metadata['started'],ended=metadata['ended'],
            path=metadata['path'],stats_bytes=stats[0] if stats else '',stats_sha256=stats[1] if stats else '',command_sha256=digest(d/'command.txt')[1],
            raw_checked=len(raw),files=len(files))
    return att,files
if __name__=='__main__':
    with ThreadPoolExecutor(max_workers=4) as pool:
        records=list(pool.map(check,[(c,d) for c in regressions()+mains() for d in sorted((BATCH/'runs'/c.name).glob('attempt-*')) if (d/'receipt.json').exists()]))
    attempts=[a for a,y in records]
    files=[r for x,y in records for r in y]
    assert len({(z['case'],z['attempt']) for z in attempts})==len(attempts)
    assert sum(a['selected'] for a in attempts)==199 or '--partial' in sys.argv
    dst=BATCH/('prelim' if '--partial' in sys.argv else 'tables')
    dst.mkdir(exist_ok=True)
    table(dst/'attempts.csv',attempts);table(dst/'raw_files.csv',files)
    print('PASS attempts',len(attempts),'indexed',len(files),'checked original decoded',sum(v['compared_receipt'] for v in files),'stats bytes',sum(a['stats_bytes'] or 0 for a in attempts))
