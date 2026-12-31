"""Independent integer checks shared by the desktop gem5 experiments. Standard library only."""
from pathlib import Path
from collections import Counter,defaultdict
import hashlib,csv,io,math
import itertools as it

HERE=Path(__file__).resolve().parent
IN=HERE/'data'
OUT=HERE/'复算'

def require(ok,*detail):
    if not ok:raise ValueError(detail)

def eq(a,b,tol=1e-9):
    require(math.isclose(float(a),float(b),abs_tol=tol,rel_tol=tol),'Comparison failed',a,b,tol)

def load(name):
    path=Path(name)
    if not path.is_absolute():path=IN/path
    with path.open(encoding='utf-8-sig',newline='') as stream:
        table=csv.DictReader(stream,strict=True)
        h=table.fieldnames
        require(h and all(h) and len(h)==len(set(h)),path,h)
        rows=list(table)
        require(rows and all(None not in row and None not in row.values() for row in rows),path)
        return rows

def indexed(rows,*fields):
    d={}
    for row in rows:
        k=tuple(row[f] for f in fields)
        if len(k)==1:k=k[0]
        require(k not in d,'duplicate',k)
        d[k]=row
    return d

def group(rows,*fields):
    d=defaultdict(list)
    for row in rows:
        k=tuple(row[f] for f in fields)
        d[k if len(k)>1 else k[0]].append(row)
    return dict(d)

def emit(name,rows):
    rows=list(rows)
    require(rows,name)
    p=OUT/name
    p.parent.mkdir(exist_ok=True,parents=True)
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\r\n')
        w.writeheader()
        for row in rows:
            require(row.keys()==rows[0].keys(),name,row.keys())
            w.writerow(row)

def sha(data):return hashlib.sha256(data).hexdigest()

def canonical(name):
    p=Path(name)
    if not p.is_absolute():p=IN/p
    with p.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.reader(f,strict=True))
    require(rows and all(len(r)==len(rows[0]) for r in rows),p)
    output=io.StringIO(newline='')
    csv.writer(output,lineterminator='\n').writerows(rows)
    return len(rows)-1,len(rows[0]),sha(output.getvalue().encode())

def decision(p,ratio,streak,cap,confirm=2,severe=None,step=0):
    """p in 1 GHz cycles. Missing readings exclude the core. None means all were missing."""
    require(8<=p<=cap and confirm in (1,2),p,cap,confirm)
    if ratio is None:return p,0,'none'
    require(math.isfinite(ratio) and ratio>=0,ratio)
    streak=streak+1 if ratio>1.12 else 0
    if severe is not None and ratio>severe:
        require(step in (4,8) and severe>=1.12,step,severe)
        return min(cap,p+step),streak,'fast'
    if streak>=confirm:return min(cap,p+4),streak,'up'
    if ratio<1.05:return max(8,p-4),0,'down'
    return p,streak,'pending' if streak else 'stay'

def slots(periods,step_ns=100_000,warm_ns=50_000,initial=None,first=None):
    """The previously scheduled opportunity survives a period change. Segment is (start,end]."""
    p0=periods[0] if initial is None else initial
    x=warm_ns+p0-warm_ns%p0 if first is None else warm_ns+first
    out=[]
    for j,p in enumerate(periods,1):
        last=warm_ns+j*step_ns
        n=max(0,(last-x)//p+1)
        x+=n*p
        out.append(n)
    return out

def mask_stats(mask):
    require(len(mask)>0 and all(0<=x<=15 for x in mask),'bad mask')
    def streak(vs):return max((sum(1 for _ in g) for tag,g in it.groupby(vs) if tag),default=0)
    by_core=[[(x>>i)&1 for x in mask] for i in range(4)]
    return dict(n=len(mask),low=sum(map(bool,mask)),corelow=sum(v.bit_count() for v in mask),
                longest=streak(map(bool,mask)),one_core=max(streak(g) for g in by_core),
                **{f'low{i}':sum(g) for i,g in enumerate(by_core)})

def check_ipc(inst,base,cycles=1,base_cycles=1):
    require(len(inst)==len(base)==4 and min(inst)>=0 and min(base)>0 and cycles>0 and base_cycles>0,'invalid CPU counters')
    ratios=[a*base_cycles/(b*cycles) for a,b in zip(inst,base)]
    mask=sum(1<<i for i,(a,b) in enumerate(zip(inst,base)) if 10*a*base_cycles<9*b*cycles)
    return ratios,mask

def flips(periods):
    moves=[(b>a)-(a>b) for a,b in zip(periods,periods[1:])]
    active=[i for i in moves if i]
    def count(seq):return sum(a*b<0 for a,b in zip(seq,seq[1:]))
    return dict(up=moves.count(1),down=moves.count(-1),reverse=count(active),rapid=count(moves),
                abs_change=sum(abs(b-a) for a,b in zip(periods,periods[1:])))

def rule_tests():
    for x,a,b,c,d in [(24,1.12,1,24,0),(24,1.05,1,24,0),(24,1.13,0,24,1),
                       (24,1.13,1,28,2),(24,None,1,24,0),(8,.99,1,8,0),(68,1.16,2,68,3)]:
        require(decision(x,a,b,68)[:2]==(c,d),'boundary',x,a,b)
    require(decision(24,1.3,0,68,2,1.3,8)[:2]==(24,1),'fast equality')
    require(decision(24,1.31,0,68,2,1.3,8)[:2]==(32,1),'fast')
    require(decision(64,1.31,0,68,2,1.3,8)[:2]==(68,1),'fast clamp')
    require(mask_stats([1,2,0,3])['one_core']==1 and mask_stats([1,2,0,3])['longest']==2,'wrong streak')
    require(check_ipc([1647,1593,899,901],[1830,1770,1000,1000])[1]==4,'equality')
    require(flips([24,28,28,24,28])==dict(up=2,down=1,reverse=2,rapid=1,abs_change=12),'flips')
    require(slots([24]*4)==[4167,4166,4167,4167],'slots')
    print('Decision, max cap, equality, missing data, slot and reversal boundary tests passed.')

if __name__=='__main__':rule_tests()
