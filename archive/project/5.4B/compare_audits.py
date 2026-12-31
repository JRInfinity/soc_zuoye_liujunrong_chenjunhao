"""Compare independent reconstruction against the batch outputs, without rounding the thresholds."""
from verify import *
from native_support import table
def index(f,*k):
    z=read(f)
    out={tuple(r[u] for u in k):r for r in z}
    assert len(z)==len(out)
    return out
def check():
    evidence=[]
    summ=keys('summary.csv');ref=keys('review/full_stats.csv')
    masks=keys('low_masks.csv')
    assert set(summ)==set(ref) and len(summ)==56
    def match(a,b,key,alias=None):
        nonlocal count
        y=b[alias or key]
        if a[key]!=y:numeric(a[key],y)
        count+=1
    for name,a in summ.items():
        count=0;b=ref[name]
        for key in ['input','base_case','low_slices','low_core_slices','slots','grants','min_ipc','min_core','isp_loss','display_loss','isp_due','display_due','isp_delivered','display_delivered','npu0_tiles','npu1_tiles']:
            match(a,b,key)
        for i in range(4):
            for what in ('inst','cycles','ratio'):match(a,b,f'cpu{i}_{what}')
            for what in ('inst','cycles'):match(a,b,f'base_cpu{i}_{what}')
        match(a,b,'tiles','total_tiles')
        match(masks[name],b,'low_mask')
        if a['mode']!='cpu-only':
            for key in ['cpu_pass','media_pass','pass_unlimited','pass20','pass40','pass80']:match(a,b,key)
            for j in range(2):
                match(a,b,f'npu{j}_requests',f'npu{j}_new')
                match(a,b,f'npu{j}_unfinished_delta',f'npu{j}_unfinished_credit_delta')
                numeric(float(a[f'max_gap{j}_us'])*1000000,b[f'npu{j}_max_gap_ps'])
                count+=1
        evidence.append(dict(type='full',case=name,span='400',tests=count,differences=0))
    wins=index('windows.csv','case','arm','span')
    for mode,key,tag,path,expected in [('effects','case','d_', 'effects.csv',192),('pairs','pair','diff_', 'pairs_all.csv',96)]:
        a=index(path,key,'span');b=index('review/'+path,key,'span')
        assert set(a)==set(b) and len(a)==expected
        for idx,r in a.items():
            v=b[idx];count=0
            for k in ['low','tiles','t0','t1','slots','npu_grants','isp_loss','display_loss','worst_pp','cpu0_pp','cpu1_pp','cpu2_pp','cpu3_pp']:
                match(r,v,tag+k)
            if key=='case':
                match(r,v,'added','new_low');match(r,v,'removed','cleared_low')
                match(r,v,'hold_low');match(r,v,'actual_low','pulse_low')
                for which in ['pulse','hold']:
                    z=wins[(idx[0],which,idx[1])]
                    match(z,v,'mask',which+'_mask')
                    for j in [0,1]:
                        for metric,short in [('lower','lo'),('upper','hi')]:
                            numeric(float(z[f'n{j}_gap_{metric}_us'])*1000000,v[f'{which}_gap{j}_{short}_ps'])
                            count+=1
            evidence.append(dict(type=mode,case=idx[0],span=idx[1],tests=count,differences=0))
    table(R/'crosscheck.csv',evidence)
    print('PASS',len(evidence),'rows',sum(z['tests'] for z in evidence),'comparisons')
if __name__=='__main__':check()
