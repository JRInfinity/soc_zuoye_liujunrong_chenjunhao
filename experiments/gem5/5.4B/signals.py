"""Isolated feature construction. Only hold L1D targets, actual marks and calibration enter the selector."""
from fractions import Fraction as F
from pathlib import Path
import csv
def rows(p,delim=','):
    with Path(p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f,delimiter=delim))
def signal(r,cal):
    best=None;leader='NA';valid=0
    for i,(n,w) in enumerate(cal):
        m=int(r[f'cpu{i}_targets']); v=int(r[f'cpu{i}_target_ticks'])
        if m<32:continue
        q=F(v*n,m*w)
        valid|=1<<i
        if best is None or q>best:best=q;leader=i
    level='X' if best is None else 'L' if best<F(21,20) else 'H' if best>F(28,25) else 'M'
    return dict(valid=valid,num=best.numerator if best is not None else 'NA',den=best.denominator if best is not None else 'NA',
                score=float(best) if best is not None else 'NA',leader=leader,level=level)
def features(inp,T,segs,marks,cal):
    run=0;prev=None
    for r in segs:
        s=signal(r,cal)
        run=run+1 if s['level']=='L' else 0
        qual='low' if run>=2 else 'high' if s['level']=='H' else 'neutral' if s['level']=='M' else '-'
        info=dict(input=inp,T=T,k=int(r['slice']),**s,streak=run,qual=qual,head=int(qual!=prev))
        prev=qual
        for i in [1,3]:
            l,h=int(r['begin_tick']),int(r['end_tick'])
            active=[m for m in marks if int(m['cpu'])==i and int(m['actual_tick'])<=h]
            last=active[-1]
            info[f'state{i}']=last['state']
            info[f'changed{i}']=int(any(int(m['phase_index'])>0 and int(m['actual_tick'])>l for m in active))
            info[f'age{i}']=h-int(last['actual_tick'])
        yield info
if __name__=='__main__':
    from plan import bases,CAL,SA,BATCH
    from run import official
    from audit import output
    from native_support import table
    import shutil
    inp=CAL/'runs/m-calibration/attempt-01/probe_l1d_coarse.csv'
    assert inp.read_bytes()==(SA/'sources/4.2M'/inp.relative_to(CAL)).read_bytes()
    assert (CAL/'calibration.csv').read_bytes()==(SA/'sources/4.2M/calibration.csv').read_bytes()
    evidence=BATCH/'upstream'
    evidence.mkdir(exist_ok=True)
    shutil.copyfile(inp,evidence/'calibration_raw.csv')
    shutil.copyfile(CAL/'calibration.csv',evidence/'calibration.csv')
    cal=[]
    for i,d in enumerate(rows(CAL/'calibration.csv')):
        a=[r for r in rows(inp) if int(r['cpu'])==i]
        assert len(a)==100 and int(d['cpu'])==i and sum(int(r['native_miss_ticks']) for r in a)==int(d['wait'])
        n,w=[sum(int(r[key]) for r in a) for key in ['targets','target_ticks']]
        assert n==int(d['targets']) and w==int(d['wait'])
        cal.append((n,w))
    assert len(cal)==4
    allf=[]
    for c in bases():
        if c.mode!='hold':continue
        allf.extend(features(c.input,c.period,rows(output(c)/'segments_100us.csv'),rows(official(c)/'switches.tsv','\t'),cal))
    assert len(allf)==1600
    table(BATCH/'white.csv',allf)
    print('Whitelisted',len(allf),'windows',cal)
