"""Originals index; no launches. SHA on both decoded content and archived bytes."""
from offlineF import *
from compareF import write
import concurrent.futures as cf,shlex
def readjson(p):return json.loads(Path(p).read_text(encoding='utf8'))
def batch():
    a=list(read('regress.csv'))+list(read('cases.csv'))
    jobs={q['case']:q['argv'] for fn in ['regress.jsonl','planned.jsonl'] for q in map(json.loads,open(fn))}
    x=readjson('shadow.json')
    jobs[x['case']]=x['argv']
    a.append(dict(case=x['case'],kind='diagnostic'))
    assert set(jobs)=={z['case'] for z in a} and len(a)==153
    return jobs
def pathcheck(p):
    raw=[]
    rc=readjson(p/'receipt.json')
    argv=rc['argv'];name=rc['case']
    cmd=p/'command.txt'
    assert shlex.split(cmd.read_text())==argv and p.parent.name==name and p.name==rc['attempt']
    inst=readjson(p/'launch.json')
    assert all(rc[k]==v for k,v in inst.items()) and readjson(p/'pid.json')['pid']==rc['gem5_pid']
    status=readjson(p/'status.json')
    assert status['exit']==rc['exit'] and status['ended']==rc['ended']
    plan=jobs[name][:]
    plan[1]=plan[1].replace('attempt-01',p.name)
    assert plan==argv and sha(p/'system_used.py')==sha(argv[2])
    def add(dest,kind,check=None):
        name=dest.name
        archive=sha(dest)
        if name.endswith('.gz'):
            length=0;h=hashlib.sha256()
            with gzip.open(dest,'rb') as f:
                for block in iter(lambda:f.read(4194304),b''):
                    length+=len(block);h.update(block)
            orig=h.hexdigest()
        else:orig=archive;length=dest.stat().st_size
        if check:
            assert orig==check['raw_sha256'] and check['raw_bytes']==length and check['archive_bytes']==dest.stat().st_size,dest
        raw.append(dict(case=rc['case'],attempt=p.name,path=dest.as_posix(),kind=kind,bytes=dest.stat().st_size,sha256=archive,raw_bytes=length,raw_sha256=orig))
        return orig,length
    for e in rc['raw']:
        h,n=add(p/e['file'],'gem5',e)
        if e['raw_file']=='stats.txt':stats=h,n
    for d in p.iterdir():
        if d.is_file() and d.name not in {q['file'] for q in rc['raw']}:add(d,'launch')
    assert rc['archive']=='verified'
    return raw,dict(case=name,input=rc['input'],mode=rc['mode'],kind=rc['kind'],attempt=p.name,pid=rc['gem5_pid'],exit=rc['exit'],accepted=int(rc['exit']==0),
          started=rc['started'],ended=rc['ended'],path=p.as_posix(),stats_bytes=stats[1],stats_sha256=stats[0],command_sha256=sha(cmd),
          config_sha256=sha(p/'config.ini'),code=sha(p/'system_used.py'),receipt=sha(p/'receipt.json'),files=len(raw),raw_bytes=sum(z['raw_bytes'] for z in raw),bytes=sum(z['bytes'] for z in raw))
if __name__=='__main__':
    os.chdir(ROOT);os.nice(10);jobs=batch()
    d=Path('inventory')
    if len(sys.argv)>1 and sys.argv[1]=='check':
        data=list(read(d/'raw_files.csv'))
        assert data and len(set(x['path'] for x in data))==len(data)
        for x in data:
            p=Path(x['path'])
            assert p.stat().st_size==int(x['bytes']) and sha(p)==x['sha256'],p
            if p.name.endswith('.gz'):
                n=0;h=hashlib.sha256()
                with gzip.open(p,'rb') as f:
                    for b in iter(lambda:f.read(4194304),b''):n+=len(b);h.update(b)
                assert n==int(x['raw_bytes']) and h.hexdigest()==x['raw_sha256']
        print('Index verification PASS',len(data));sys.exit()
    paths=sorted(Path('runs').glob('*/attempt-*'))
    assert {p.parent.name for p in paths}==set(jobs)
    detail=[];runs=[]
    with cf.ThreadPoolExecutor(3) as pool:
        for a,b in pool.map(pathcheck,paths):
            runs.append(b);detail.extend(a)
            if len(runs)%12==0:print('checked',len(runs),flush=True)
    assert len([r for r in runs if r['accepted']])==len(jobs)
    write(d/'raw_files.csv',detail);write(d/'attempts.csv',runs)
    print('Originals PASS',len(runs),len(detail),sum(x['raw_bytes'] for x in detail),sum(x['bytes'] for x in detail),flush=True)
