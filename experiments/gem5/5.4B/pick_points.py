"""Deterministic offline selection. Input consists exclusively of white.csv, one row per observed k."""
from pathlib import Path
from collections import Counter
from fractions import Fraction
import hashlib,csv,sys
WHITE='input T k valid num den score leader level streak qual head state1 changed1 age1 state3 changed3 age3'.split()
def key(x,y,used,L,H,C):
    a,b=x['k'],y['k']
    same=sum(x['state'+i]==y['state'+i] for i in '13')
    switched=all(x['changed'+i]==y['changed'+i] for i in '13')
    grade=0 if same==2 and switched else 3-same
    close=abs(a-b)<5 or any(min(abs(a-z),abs(b-z))<5 for z in used)
    age=sum(abs(int(x['age'+i])-int(y['age'+i])) for i in '13')
    return max(L-a,a-H,0),grade,int(close),1-int(x['head']),abs(a-C),age//10000000,abs(a-b),a,b
def signature(r):return ''.join(r['state'+i][0]+r['changed'+i] for i in '13')
def select(white):
    for name in dict.fromkeys(z['input'] for z in white):
        a=[dict(z,k=int(z['k'])) for z in white if z['input']==name]
        assert [z['k'] for z in a]==list(range(1,401))
        a={z['k']:z for z in a if 5<=z['k']<=395}
        used=set()
        for band,(l,h,c) in enumerate([(5,134,70),(135,264,200),(265,395,330)],1):
            for qual,way in [('low','fast'),('high','slow')]:
                pool=[z for i,z in a.items() if i not in used]
                ranks=[key(x,y,used,l,h,c) for x in pool if x['qual']==qual for y in pool if y['qual']=='neutral']
                assert ranks,(name,qual,band)
                best=min(ranks);dist,q,near,nothead,dc,age,dt,k,m=best
                x,y=a[k],a[m]
                used.update((k,m))
                yield dict(pair=f'{name}-{way}{band}',input=name,T=x['T'],action=way,band=band,signal=f'{name}-{qual}{band}',
                           control=f'{name}-neutral-{way}{band}',k=k,m=m,quality=q,head=x['head'],close=near,age_bucket=age,
                           phase_k=signature(x),phase_m=signature(y),s_k=x['score'],s_m=y['score'],leader_k=x['leader'],leader_m=y['leader'],
                           outside=dist,eligible_pairs=len(ranks),strict_available=sum(t[0]==0 and t[1]==0 for t in ranks),
                           reason=['exact','switch_mismatch','one_state_only','no_common_state'][q])
        assert len(used)==12
if __name__=='__main__':
    with open('white.csv',newline='') as f:
        data=csv.DictReader(f)
        assert data.fieldnames==WHITE
        selected=list(select(list(data)))
    assert len(selected)==24
    with open('selection.csv','x',newline='') as f:
        wr=csv.DictWriter(f,selected[0].keys(),lineterminator='\n')
        wr.writeheader();wr.writerows(selected)
    print('Pairing quality',Counter(r['quality'] for r in selected))
    print('selection.csv',hashlib.sha256(Path('selection.csv').read_bytes()).hexdigest())
