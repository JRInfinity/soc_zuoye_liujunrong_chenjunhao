from analysis_plan import *
from dispatchE import sha,writer
from pathlib import Path
from collections import Counter
import gzip,csv,json,shutil,os
def copy(a,b):
    if b.exists(): assert sha(a)==sha(b)
    else:shutil.copyfile(a,b);assert sha(a)==sha(b)
R=Path('baseline')
proof=R/'proof';proof.mkdir(exist_ok=True)
pressure=Path('pressureD');pressure.mkdir(exist_ok=True)
def selected(i,o,names):
    opener=gzip.open if i.suffix=='.gz' else open
    counts=Counter()
    with opener(i,'rt',newline='') as f,opener(o,'wt',newline='') as g:
        r=csv.reader(f);w=csv.writer(g,lineterminator='\n')
        first=next(r);w.writerow(first);idx=first.index('case')
        for row in r:
            if row[idx] in names:w.writerow(row);counts[row[idx]]+=1
        assert counts==Counter({n:400 if i.suffix=='.gz' else 1 for n in names}),counts
os.nice(14)
s=DROOT/'tables/primary.csv'
rows=list(csv.DictReader(s.open()))
assert len(rows)==256
d={r['case'] for r in rows if r['origin']=='D'}
assert len(d)==64
copy(s,R/'reference_summary.csv')
copy(DROOT/'baseline/C.csv.gz',R/'C.csv.gz')
selected(DROOT/'tables/windows.csv.gz',R/'D.csv.gz',d)
selected(DROOT/'tables/low_masks.csv',R/'reference_masks.csv',{r['case'] for r in rows})
for i,r in enumerate(rows):
    n=r['case'];b=proof/n;b.mkdir(exist_ok=True)
    p=(DROOT if n in d else CROOT)
    a=p/'runs'/n/'attempt-01'
    copy(p/'analysis'/n/'attempt-01/audit.json',b/'audit.json')
    copy(DROOT/'pressureD'/(n+'.csv.gz'),pressure/(n+'.csv.gz'))
    for fn in 'command.txt config.ini mapping.json probe_schema.json receipt.json run.json cpu0_phase.tsv release_witness.jsonl'.split():
        if (a/fn).is_file():copy(a/fn,b/fn)
        elif fn not in ('cpu0_phase.tsv','release_witness.jsonl'):raise ValueError(fn)
    if not (i+1)%32:print('copied',i+1)
with (R/'proof.sha256').open('x') as f:
    for p in sorted(R.rglob('*')):
        if p.is_file() and p.name!='proof.sha256':print(sha(p),p,sep='  ',file=f)
print('PASS 256: 192 C + 64 D')
