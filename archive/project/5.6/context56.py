"""Post-measurement descriptive contrasts and static development history. Never runs a simulation."""
from pathlib import Path
from collections import Counter
import csv,hashlib,sys,io
from fractions import Fraction
R=Path(__file__).resolve().parent
def read(p):
    with (R/p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def store(name,items,check=False):
    a=io.StringIO()
    f=csv.DictWriter(a,list(items[0]),lineterminator='\n')
    f.writeheader();f.writerows(items)
    p=R/name
    b=a.getvalue().encode()
    if p.exists() or check:assert p.read_bytes()==b,p
    else:p.write_bytes(b)
def old():
    p=R.parent/'5.4C'/'decisions.csv'
    fp=hashlib.sha256(p.read_bytes()).hexdigest()
    rec=[dict(source=str(p.relative_to(R.parent)),sha256=fp,**{k:r[k] for k in ['case','slice','decision_tick','gate','period','P','p_valid','changed','npu0','npu1']}) for r in read(p) if r['case'].endswith('-p40')]
    assert len(rec)==2000
    store('static_history.csv',rec)
def history(check=False):
    rs=read('static_history.csv')
    out=[]
    for case in sorted({r['case'] for r in rs}):
        f=[r for r in rs if r['case']==case]
        assert [int(r['slice']) for r in f]==list(range(1,401))
        assert all(int(r['period'])==40 and int(r['decision_tick'])==25000000000+i*100000000 for i,r in enumerate(f))
        gates=''.join(r['gate'] for r in f)
        assert gates[:5]=='00000'
        assert all(int(r['p_valid'])>0 and int(r['gate'])==(Fraction(r['P'])>Fraction(17,20)) for r in f[5:])
        out.append(dict(case=case,first_decision=f[5]['P'],gate6=gates[5],open_windows=gates.count('1'),different_from_held=sum(g!=gates[5] for g in gates[5:]),gate_sha=hashlib.sha256(gates.encode()).hexdigest()))
    assert len(out)==5
    store('static_reference.csv',out,check)
    print('PASS historic actual gate vs first decision',len(out),sum(x['different_from_held'] for x in out))
def paired(g,check=False):
    arr=read(f'stages/{g}/summary.csv')
    lookup={r['case']:r for r in arr}
    assert len(lookup)==len(arr)
    examples=read(f'stages/{g}/pairs.csv')
    out=[]
    for left,right in sorted({(p['left'],p['right']) for p in examples}):
        group=[(lookup[p['input']+'-'+left],lookup[p['input']+'-'+right]) for p in examples if p['left']==left and p['right']==right]
        for key in ['all','seed','hz','layout','first1_us']:
            for x in sorted({'all' if key=='all' else l[key] for l,r in group}):
                sub=[(l,r) for l,r in group if key=='all' or l[key]==x]
                assert all(l['base_case']==r['base_case'] and (key=='all' or l[key]==r[key]) for l,r in sub)
                a=sum(int(l['pass40']) for l,r in sub);b=sum(int(r['pass40']) for l,r in sub)
                ok=[(l,r) for l,r in sub if l['pass40']==r['pass40']=='1']
                result=dict(group=g,left=left,right=right,axis=key,value=x,n=len(sub),pass_l=a,pass_r=b,common=len(ok),new_pass=a-len(ok),new_fail=b-len(ok))
                for k in ('low_slices','longest_low_slices','hot_low'):
                    ds=[int(l[k])-int(r[k]) for l,r in sub]
                    for side,sign in [('fewer',-1),('equal',0),('more',1)]:
                        result[k+'_'+side]=sum(((n>0)-(n<0))==sign for n in ds)
                    result[k+'_delta']=sum(ds)
                for field in ['tiles','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests']:
                    result[field+'_l']=sum(int(l[field]) for l,r in ok)
                    result[field+'_r']=sum(int(r[field]) for l,r in ok)
                result['gain_pct']= 'NA' if not ok else round(100*(result['tiles_l']/result['tiles_r']-1),8)
                result['more_tiles']=sum(int(l['tiles'])>int(r['tiles']) for l,r in ok)
                result['same_tiles']=sum(int(l['tiles'])==int(r['tiles']) for l,r in ok)
                if key=='all':
                    z=next(y for y in read(f'stages/{g}/common.csv') if y['left']==left and y['right']==right)
                    assert int(z['left_common'])==result['tiles_l'] and int(z['right_common'])==result['tiles_r'] and int(z['common'])==len(ok)
                out.append(result)
    store(f'stages/{g}/paired_detail.csv',out,check)
    print('PASS paired strata',g,len(out))
if __name__=='__main__':
    if 'history' in sys.argv:old()
    check='check' in sys.argv
    history(check)
    for g in 'CD':
        if g in sys.argv or check:paired(g,check)
