"""Only physical bank bits vary. Preserve row, rank and column of every VA."""
B1=[(i,i) for i in (64,128,256,384,512)]
B2=[(i,1024-i) for i in (1024,768,512,256,0)]
def key(a,b):return f'B{a:03d}_{b:03d}'
LAYOUTS=tuple(dict.fromkeys(key(*x) for x in B1+B2))
def counts(layout):
    assert layout in LAYOUTS
    a,b=map(int,layout[1:].split('_'))
    c,d=divmod(1024-a-b,6)
    return [a,b]+[c+int(i<d) for i in range(6)]
def bank_list(layout):
    from collections import Counter
    n=counts(layout)
    # Smooth weighted round-robin for bank pairs, split at most three pairs for odd quotas.
    odd=[j for j in range(8) if n[j]%2]
    quota=[x//2 for x in n]+[len(odd)//2]
    actual=[0]*9; seq=[]
    for i in range(512):
        winner=max((b for b in range(9) if actual[b]<quota[b]),key=lambda b:((i+1)*quota[b]-512*actual[b],-b))
        j=actual[winner];actual[winner]+=1
        seq+=([winner]*2 if winner!=8 else odd[2*j:2*j+2])
    assert [seq.count(i) for i in range(8)]==n and len(seq)==1024
    return seq
