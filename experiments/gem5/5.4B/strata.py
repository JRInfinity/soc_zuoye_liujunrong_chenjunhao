"""Predeclared strata. Keep every pair and timing differential, including zero and opposite signs."""
from verify import *
from native_support import table
from statistics import mean
def sign(x):return (x>0)-(x<0)
def make():
    vals=read('pairs_all.csv')
    unit={(v['case'],v['span']):v for v in read('effects.csv')}
    out=[]
    for scope in ('all','e75O','e75OS500','e75SDn','e75HDn'):
        for act in ('fast','slow'):
            for qual in ('strict','explore'):
                for span in ('1','3','5','2-5'):
                    ids=[v for v in vals if (scope=='all' or v['input']==scope) and v['action']==act and v['span']==span and ((v['quality']=='0')==(qual=='strict'))]
                    if not ids:continue
                    r=dict(input=scope,action=act,quality=qual,span=span,pairs=len(ids))
                    for label,tag in [('signal','signal'),('neutral','control')]:
                        b=[unit[(p[tag],span)] for p in ids]
                        for fld in ['added','removed','d_low','d_low_cores','d_slots','d_npu_grants','d_tiles','d_t0','d_t1','d_isp_loss','d_display_loss']:
                            r[label+'_'+fld]=sum(int(x[fld]) for x in b)
                        for fld in ['d_worst_pp','d_cpu0_pp','d_cpu1_pp','d_cpu2_pp','d_cpu3_pp']:
                            r[label+'_mean_'+fld]=mean(float(x[fld]) for x in b)
                    for fld in ['low','tiles','npu_grants','worst_pp','cpu0_pp','cpu1_pp','cpu2_pp','cpu3_pp']:
                        a=[float(v['diff_'+fld]) for v in ids]
                        for t,num in [('neg',-1),('tie',0),('pos',1)]:r[fld+'_'+t]=sum(sign(x)==num for x in a)
                        r[fld+'_mean']=mean(a);r[fld+'_sum']=sum(a)
                    out.append(r)
    table(R/'strata.csv',out)
    rows=[]
    for a in read('selection.csv'):
        for leg,k in [('signal','k'),('control','m')]:
            name=a[leg];t=int(a[k])
            for b in read('selection.csv'):
                if b['input']!=a['input']:continue
                for other,m in [('signal','k'),('control','m')]:
                    if name>=b[other]:continue
                    other_t=int(b[m])
                    rows.append(dict(input=a['input'],case1=name,case2=b[other],k1=t,k2=other_t,distance=abs(t-other_t),
                                     overlap5=max(0,5-abs(t-other_t))))
    assert len(rows)==264
    table(R/'separation.csv',rows)
    print('Number of pairs of 5-window contrasts with any overlap:',sum(z['overlap5']>0 for z in rows),'min separation',min(z['distance'] for z in rows))
    print('Precise strata stored',len(out))
if __name__=='__main__':make()
