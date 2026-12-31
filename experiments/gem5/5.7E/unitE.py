from activity_control_e import choose,score
from activity_driver_e import mask_at,cut_times
from fractions import Fraction as Q
from itertools import product
R=[["1","0"],["1","0"],["0","1"],["1","1"]]
q=(0,0,1);x=(0,0,0);a=(1,0,1);b=(0,1,3);d=(256,1536,1)
def t(items,width,rs=R,p=Q(1),old=0):
    r=choose("multi12",p,rs,items+[q]*(4-len(items)),old)
    assert r['width']==width,r
    return r
assert t([q,q,q,a],4)['active_mask']==8
assert t([a,b],12)['active_mask']==3
assert t([a,q,b],12)['active_mask']==5
assert t([a,b,d],20)['active_mask']==3
t([q,b],4);t([q,q],0);t([x,q],4);t([q,(1024,1,0)],4)
t([q,(1024,1,1)],20);t([a,(256,1535,1)],12)
t([q,(255,1536,1)],4);t([d],0,[['17/20','0']]*4,Q(17,20))
t([a,b],4,[['0','1'],[],[],[]]);t([a,b],12,[[]]*4,None,12)
for r,n in [(31,False),(32,True)]:
    for j in [0,4,5]:
        v=[[32]+[0]*15 for _ in range(6)];v[j][0]=r
        p,s,f=score(v,[[0,0]]*4,[(1,1)]*4)
        assert bool(f['R'][0])==n
        if j>=4:assert (p is not None)==n
try:t([(None,2,1)],4)
except AssertionError as e:assert 'incomplete' in str(e)
else:raise AssertionError
for w1,w2 in product([0,4,12,20],repeat=2):
    for j in range(10):
        t0=j*20;w=w1 if j<5 else w2
        assert [mask_at(w,t0+u) for u in range(20)]==[1<<(j%2)]*w+[0]*(20-w)
assert cut_times(0,100)==list(range(4,101,4))
print('PASS distinct cores, same/different targets, zero vs absent, no commits, dense priority, exact edges, insufficient sample, mask changes and parity')
