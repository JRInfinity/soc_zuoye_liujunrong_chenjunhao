"""Check new runs directly from disk, write-only to a fresh independent inventory."""
import sys,time,hashlib,os,gzip,csv,json,subprocess
from pathlib import Path
from archive_io import digest
from analysis_plan import *
from dispatchE import writer
def one(c,out):
    p=official(c); row=json.loads((p/'receipt.json').read_text())
    assert row['exit']==0 and row['archive']=='verified' and row['case']==c.name
    assert row['argv']==arguments(c,Path(row['cwd']))
    raw={t['file']:t for t in row['raw']}
    assert {q['raw_file'] for q in raw.values()}>={'stats.txt','run.json','config.ini','simulation.log','probe.jsonl','cpu0_service.bin','edges.jsonl','switches.tsv','bank_decisions.jsonl','mapping.json'}
    detail=[]
    got={q['raw_file']:q for q in raw.values()}
    for x in sorted(p.iterdir()):
        assert x.is_file() and not x.is_symlink()
        size,h=digest(x)
        present=x.name in raw
        if present:
            t=raw[x.name];assert size==t['archive_bytes']
            rs,rh=(digest(x,gzip.open) if t['codec']=='gzip' else (size,h))
            assert (rs,rh)==(t['raw_bytes'],t['raw_sha256']),(x,'raw')
        else:rs,rh=size,h
        detail.append(dict(case=c.name,attempt=p.name,path=x.relative_to(BATCH).as_posix(),stored=size,sha256=h,raw_bytes=rs,raw_sha256=rh,receipt=int(present)))
    assert len(raw)==sum(x['receipt'] for x in detail)
    receipt=dict(case=c.name,kind=c.kind,input=c.input,role=c.role,attempt=p.name,path=str(p.relative_to(BATCH)),pid=row['gem5_pid'],
      started=row['started'],ended=row['ended'],exit=row['exit'],files=len(detail),registered=len(raw),
      stats_bytes=got['stats.txt']['raw_bytes'],stats_sha256=got['stats.txt']['raw_sha256'],command_sha256=digest(p/'command.txt')[1])
    return receipt,detail
def main():
    os.nice(13)
    out=Path(sys.argv[1]);out.mkdir(exist_ok=False)
    todo=all_cases()
    assert len(todo)==40
    end=time.monotonic()+10800
    accepted=[];files=[]
    while todo:
        assert time.monotonic()<end
        q=[c for c in todo if official(c)]
        if not q:
            if json.loads(Path('order.jsonl').read_text().splitlines()[-1])['event']=='complete':raise RuntimeError('missing attempts')
            time.sleep(27);continue
        for c in q:
            item,part=one(c,out)
            accepted.append(item);files+=part
            print(len(accepted),c.name,len(part),flush=True)
            todo.remove(c)
        (out/'progress.txt').write_text(str(len(accepted))+'\n')
    writer(out/'attempts.csv',sorted(accepted,key=lambda x:(x['started'],x['pid'])))
    writer(out/'raw_files.csv',sorted(files,key=lambda x:x['path']))
    print('PASS',len(accepted),len(files),sum(x['raw_bytes'] for x in files))
if __name__=='__main__':main()
