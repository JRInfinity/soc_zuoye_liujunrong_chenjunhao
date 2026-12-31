import activity_control_d as a
from fractions import Fraction as F
from activity_driver_d import mask_at,cut_times
from itertools import product
def test(mode,items,coef=F(1),old=0):
    v=items+[(0,0,0)]*(4-len(items))
    r=[[str(coef),'0'] for i in items]+[[] for i in v[len(items):]]
    return a.choose(mode,coef,r,v,old)['width']
for name,dense in [('zero12',12),('zero20',20)]:
    z=(0,0,2);h=(1024,0,1)
    assert test(name,[z])==0 and test(name,[z,z])==0
    assert test(name,[z,h])==test(name,[h,z])==dense
    for v in [(0,0,0),(1,0,2),(0,1,2),(1,2000,1),(499,499,30000),(256,1535,12),(1024,0,0)]:
        assert test(name,[z,v])==4
    assert test(name,[(256,1536,10)])==dense and test(name,[h],F(17,20))==0
    assert a.choose(name,None,[[]]*4,[z]*4,dense)['width']==dense
    try:test(name,[(None,0,1)])
    except AssertionError:pass
    else:raise AssertionError
for w in [0,4,12,16,20]:
    for j in range(10):
        times=[t for t in range(20*j,20*j+20) if mask_at(w,t)]
        assert len(times)==w and all(mask_at(w,t)==1<<(j%2) for t in times)
assert [mask_at(20,t) for t in [19,20,39,40,99,100]]==[1,2,2,1,1,2]
assert cut_times(0,100)==list(range(4,101,4))
assert test('p1640',[(0,0,2)])==16 and test('p2040',[(0,0,2)])==20
print('PASS zero, nonzero, instruction-zero, malformed sample, threshold equality, dense, competing cores, missing sources, global 20us boundary and width20')
