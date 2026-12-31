"""One bounded worker, checks the five programs as they finish. No gem5 entry point."""
from plan import *
from run import official,now
import subprocess,sys,time,csv,gzip,json,hashlib,os
from concurrent.futures import ThreadPoolExecutor
from native_support import table
programs=['CHASE','LIGHT','HEAVY','STREAM','PHASE']
out=BATCH/'review'
def load(p):
    return list(csv.DictReader(p.open()))
def command(*args):
    print(now(),'VERIFY',shlex.join(args),flush=True)
    subprocess.run(args,check=True)
def combine(folders,final):
    counts=[]
    for folder in folders:
        s=load(folder/'status.csv')[0]
        assert [int(k) for k in s.values()]==[16,6400,6,0,0]
        counts.append(dict(path=folder.name,**s))
    final.mkdir(exist_ok=False)
    table(final/'parts.csv',counts)
    for name in ('summary.csv','windows.csv.gz','regression.csv','raw_receipts.csv'):
        io=gzip.open if name.endswith('.gz') else open
        headers=[]
        for folder in folders:
            with io(folder/name,'rt') as f:
                cols=next(csv.reader(f));headers.extend(c for c in cols if c not in headers)
        n=0
        with io(final/name,'wt',newline='') as fw:
            w=csv.DictWriter(fw,fieldnames=headers,lineterminator='\n')
            w.writeheader()
            for folder in folders:
                with io(folder/name,'rt') as f:
                    for z in csv.DictReader(f):
                        w.writerow(z);n+=1
        assert n=={'summary.csv':80,'windows.csv.gz':32000,'regression.csv':30,'raw_receipts.csv':80}[name]
    table(final/'status.csv',[{k:sum(int(s[k]) for s in counts) for k in counts[0] if k!='path'}])
if __name__=='__main__':
    os.nice(12)
    deadline=time.monotonic()+8500
    tag=str(os.getpid());part=[]
    for prog in programs:
        cases=[c for c in mains() if c.input.startswith(prog+'-') and c.role in MORE]
        assert len(cases)==10
        while not all(official(c) for c in cases):
            assert time.monotonic()<deadline
            failed=[c.name for c in cases if not official(c) and any((BATCH/'runs'/c.name).glob('attempt-*/receipt.json'))]
            if failed:raise RuntimeError(('stopped on failed receipts',failed))
            time.sleep(10)
        dst='wave-'+prog+'-'+tag;part.append(out/dst)
        with ThreadPoolExecutor(max_workers=2) as pool:
            primary=pool.submit(command,'python3','-Bu','audit.py','--jobs','2',*[c.name for c in cases])
            other=pool.submit(command,'python3','-Bu','review/audit57b.py','--only','all','--jobs','2','--input',prog+'-H0','--input',prog+'-H1','--output',dst)
            primary.result();other.result()
        print(now(),prog,'RAW VERIFIED')
    combine(part,out/'final')
    print(now(),'COMPLETE 80/80')
