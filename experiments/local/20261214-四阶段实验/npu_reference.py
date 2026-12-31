"""CPU-side, bit-exact GEMM tests and two explicit PE timing hypotheses.
Input files are named logical 16x16 matrices, not an assumed gem5 memory layout.
"""
from collections import Counter,defaultdict
from itertools import product
from struct import pack
from auditlib import write,read,sha,ROOT

D=16
TESTS=('identity','asymmetric','extrema')
PROFILES=(256,47)
RC=range(D)


def matrix(func):
    m=[[func(i,j) for j in RC] for i in RC]
    assert all(-128<=v<=127 for row in m for v in row)
    return m


def inputs(name):
    if name=='identity':
        return (matrix(lambda i,j:16*i+j-128),matrix(lambda i,j:127-16*i-j),matrix(lambda i,j:int(i==j)))
    if name=='asymmetric':
        return (matrix(lambda i,j:(19*i+11*j+3*i*j+5)%256-128),
                matrix(lambda i,j:(7*i+23*j+5*i*j+83)%256-128),
                matrix(lambda i,j:(31*i+17*j+13*i*j+101)%256-128))
    if name=='extrema':
        return (matrix(lambda i,j:-128 if i%2==0 else 127),
                matrix(lambda i,j:-128 if j%2==0 else 127),matrix(lambda i,j:-128 if j%2==0 else 127))
    raise ValueError(name)


def encode(m,kind):
    return b''.join(pack('<'+str(D)+kind,*row) for row in m)


def dot(x,w):
    return [[sum(x[i][k]*w[k][j] for k in RC) for j in RC] for i in RC]


def simulate(x,w,cycles):
    # Only active PE MACs are modeled. Additional wire/clock/power costs are not simulated.
    events=defaultdict(list)
    pe=set()
    for i,j,k in product(RC,repeat=3):
        if cycles==256:
            unit=(0,j)
            t=16*i+k+1
        elif cycles==47:
            unit=(i,j)
            t=i+j+k+1
        else:
            raise ValueError(cycles)
        assert (unit,t) not in pe
        pe.add((unit,t))
        events[t].append((i,j,k))
    assert len(pe)==4096 and len({p[0] for p in pe})==(16 if cycles==256 else 256)
    acc=[[0]*D for _ in RC]
    done=[[0]*D for _ in RC]
    ready=[]
    out=[]
    for t in range(1,cycles+1):
        # Each issued term sees its activation and weight after the assumed delivery delay.
        for i,j,k in events[t]:
            assert k==done[i][j]
            acc[i][j]+=x[i][k]*w[k][j]
            done[i][j]+=1
        if cycles==256:
            act,wt=1,16
            reg=0
        else:
            act=wt=sum(1 for a in RC for b in RC if a+b+1==t)
            reg=1
        commit=[]
        for i in RC:
            # A 1-cycle row register follows the last PE in the systolic case.
            if min(done[i])==D and i not in [r for r,_ in ready]:
                ready.append((i,t+reg))
            if (i,t) in ready:commit.append(i)
        assert len(commit)<=1 and 0<=act<=16 and 0<=wt<=16
        out.append(dict(cycles=cycles,t=t,macs=len(events[t]),activation_bytes=act,weight_bytes=wt,
                        visible_row=commit[0] if commit else "",local_row_output_bytes=64*len(commit)))
    assert all(v==16 for row in done for v in row)
    assert ready==[(i,16*(i+1) if cycles==256 else 32+i) for i in RC]
    assert sum(r["macs"] for r in out)==4096 and sum(r["local_row_output_bytes"] for r in out)==1024
    assert sum(r["activation_bytes"] for r in out)==256 and sum(r['weight_bytes'] for r in out)==(4096 if cycles==256 else 256)
    return acc,out


def generate():
    records=[]
    timing={}
    samples=[]
    for name in TESTS:
        x0,x1,w=inputs(name)
        for tile,x in enumerate([x0,x1]):
            y=dot(x,w)
            if name=='identity':assert x==y
            if name=='extrema' and tile==0:
                assert min(map(min,y))==-260096 and max(map(max,y))==262144
            for cycles in PROFILES:
                data,steps=simulate(x,w,cycles)
                assert steps==timing.setdefault(cycles,steps)
                assert data==y
            raw=encode(y,'i')
            assert len(raw)==1024
            records.append(dict(dataset=name,tile=tile,input_sha256=sha(encode(x,'b')),weight_sha256=sha(encode(w,'b')),
                                output_sha256=sha(raw),minimum=min(map(min,y)),maximum=max(map(max,y)),elements=D*D))
            for i,row in enumerate(y):
                samples.append(dict(dataset=name,tile=tile,row=i,**{f"c{j}":row[j] for j in RC}))
    write('s4c_ref_outputs.csv',records)
    write('s4c_ref_elements.csv',samples)
    write('s4c_ref_compute.csv',[r for c in PROFILES for r in timing[c]])
    return records


if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    for case in generate():print(case['dataset'],case['tile'],case['output_sha256'])
