"""Historical data only; reconstruct realized signals without current batch scores."""
from plan import *
from native_support import open_raw,table,csv_rows,parse_stats
from fractions import Fraction as F
from collections import Counter
from itertools import groupby
import gzip
def a(x):return str(x) if x!=None else 'NA'
def check(c):
    p=historical(c)
    reg={r['case']:r for r in csv_rows(PRIOR/'tables/attempts.csv')}
    table0=reg[c.name]
    import hashlib
    assert hashlib.sha256((p/'command.txt').read_bytes()).hexdigest()==table0['command_sha256']
    with open_raw(p,'stats.txt','rb') as f:
        h=hashlib.sha256()
        while b:=f.read(1<<20):h.update(b)
        assert h.hexdigest()==table0['stats_sha256']
    with open_raw(p,'probe.jsonl') as f:raw=[json.loads(t) for t in f]
    rv=json.loads((p/'probe_schema.json').read_text())['requestors']
    native=parse_stats(p,set())
    cc=[(int(r['targets']),int(r['wait'])) for r in csv_rows(BATCH/'upstream/calibration.csv')]
    names=['cpu%d.data'%i for i in range(4)]+['npu0','npu1']
    def vec(t):
        v=[[0]*16 for _ in names]
        for j,w,r,b,n,*_ in raw[t]['banks']:
            if rv[j] in names and (not w or rv[j].startswith('npu')):v[names.index(rv[j])][8*r+b]+=n
        return v
    def d(t,k):return [[x-y for x,y in zip(hi,lo)] for hi,lo in zip(vec(t),vec(t-k))]
    rows=[]
    for j in range(5,400):
        cnt=d(j,5);v=d(j,1)
        for i in range(4):
            core=raw[j]['cpu'][i];prev=raw[j-1]['cpu'][i]
            t,ticks=core[2]-prev[2],core[3]-prev[3]
            assert ticks==native[j*100000000].get(f'system.cpu{i}.dcache.ReadReq.missLatency::cpu{i}.data',0)-native[(j-1)*100000000].get(f'system.cpu{i}.dcache.ReadReq.missLatency::cpu{i}.data',0)
            inst=core[0]-prev[0]
            read=sum(v[i]);n=sum(cnt[i])
            overlap=max([F(sum(x*y for x,y in zip(cnt[i],q)),n*sum(q)) for q in cnt[4:]] if min(n,sum(cnt[4]),sum(cnt[5]))>=32 else [],default=None)
            old=reference[c.name,j]
            assert (int(old[f'reads{i}']),int(old[f'cpu{i}_inst']),int(old[f'targets{i}']))==(read,inst,t)
            s=F(ticks*cc[i][0],t*cc[i][1]) if t>=32 else None
            assert old[f'S{i}']==a(s)
            high=int(overlap!=None and 20*overlap>17)
            rows.append(dict(case=c.name,k=j,core=i,phase=old['cpu0_state'],high=high,R=a(overlap),inst=inst,reads=read,targets=t,M=a(F(1000*read,inst)) if inst else 'NA',S=a(s)))
    return rows
if __name__=='__main__':
    path=PRIOR/'windows.csv.gz'
    assert hashlib.sha256(path.read_bytes()).hexdigest()=='74081e5780e018590ec2d21f478bb6999994dc0f587840450a7c596c6f134f82'
    with gzip.open(path,'rt') as f:reference={(r['case'],int(r['slice'])):r for r in csv.DictReader(f) if r['role']=='F40'}
    import concurrent.futures as cf
    with cf.ThreadPoolExecutor(3) as pool:per=list(pool.map(check,[c for c in mains() if c.role=='F40']))
    full=[r for rows in per for r in rows]
    table(BATCH/'design/historical.csv',full)
    rows=[]
    for name,g in groupby(full,key=lambda r:r['case']):
        g=list(g)
        for state in sorted({r['phase'] for r in g}):
            h=[q for q in g if q['phase']==state and q['high']]
            dat=dict(case=name,state=state,n=len(h),cores='|'.join(map(str,sorted({r['core'] for r in h}))))
            for k in ['reads','targets','M','S']:
                x=sorted(F(z[k]) for z in h if z[k]!='NA')
                dat[k+'_valid']=len(x)
                for p in [0,10,50,90,100]:
                    dat[k+str(p)]=round(float(x[(len(x)-1)*p//100]),5) if x else 'NA'
            rows.append(dat)
    table(BATCH/'design/profile.csv',rows)
    print(len(full),'core windows checked',len(rows))
