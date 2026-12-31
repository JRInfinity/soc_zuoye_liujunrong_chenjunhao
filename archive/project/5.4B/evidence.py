"""Independent, read-only pairing of measured probes. Tables are rebuilt in analysis/ or the batch root."""
from base_scores import *
from native_support import open_raw,device_state,unpack
from signals import signal, rows
import hashlib,functools
from archive_io import now
def records(run,name):
    with open_raw(run,name+'.jsonl') as f:return [json.loads(x) for x in f]
def checked(c):
    p=official(c);q=output(c)
    assert p and (q/'audit.json').is_file()
    return p
@functools.lru_cache(maxsize=2)
def raw(c):
    p=checked(c)
    return records(p,'probe'),dict(records(p,'openings')),dict(records(p,'bins'))
def validate_window(c,s,ev,points):
    n=0
    for i,r in enumerate(s,1):
        g=points[i-1]['gate'];end=points[i]['gate'];m=ev[i]
        p=c.period+(c.delta if i==c.k+1 else 0)
        assert g[1:3]==[0,0] and points[i-1]['after']==[0,0] and p==points[i-1]['after_period']
        assert end[5]==p
        if c.mode=='cpu-only':
            assert not m and not g[4] and not r['dma_budget.slots']
            continue
        assert len(m)>=4
        prior=[g[6],g[7],*g[18:22]]
        for j,x in enumerate(m):
            assert x[:3]==[g[4]+j*p*1000,g[4]+(j+1)*p*1000,p]
            delta=[a-b for a,b in zip(x[3:],prior)]
            assert delta[0]==1 and delta[1]==sum(delta[2:])<=1 and min(delta)>=0
            prior=x[3:];n+=1
        assert r['dma_budget.slots']==1+(end[0]-m[0][0])//(p*1000)
    return n
def credit(x):return x[1]-20*x[14]
def gap(vals,j):
    # widths are in half microseconds; endpoints included, no last-completion reset
    assert all(x[j]<=y[j] for x,y in zip(vals,vals[1:]))
    nz=[i for i in range(1,len(vals)) if vals[i][j]>vals[i-1][j]]
    end=len(vals)-1
    if not nz:return end/2,end/2
    mid=max([b-a for a,b in zip(nz,nz[1:])]+[0])
    return max(nz[0]-1,end-nz[-1],mid-1)/2,max(nz[0],end+1-nz[-1],mid+1)/2
def local(name,case,span,lo,hi,seq,base,mask,pt,binv,schema):
    r=seq[lo:hi];b=base[lo:hi];ids=mask[lo:hi]
    def sumk(key):return sum(z[key] for z in r)
    a0=pt[lo];a1=pt[hi];d0=device_state(unpack(a0,schema));d1=device_state(unpack(a1,schema))
    t0=[x[2] for x in a0['npu']]
    v=[t0]
    for t in range(lo+1,hi+1):
        f=binv[t]
        assert len(f)==200 and f[-1]==[x[2] for x in pt[t]['npu']]
        v+=f
    out=dict(case=case,arm=name,span=span,begin_idx=lo+1,end_idx=hi,
             low=sum(z!='0' for z in ids),low_cores=sum(int(z,16).bit_count() for z in ids),mask=ids,
             slots=sumk('dma_budget.slots'),grants=sumk('dma_budget.grants'),natural=sumk('natural_idle'))
    ratios=[]
    for i in range(4):
        k=f'cpu{i}_inst';cy=f'cpu{i}_cycles'
        inst=sumk(k);ui=sum(z[k] for z in b)
        assert sumk(cy)==sum(z[cy] for z in b)==100000*(hi-lo)
        ratios.append(F(inst,ui))
        out.update({k:inst,'base_'+k:ui,cy:sumk(cy),f'cpu{i}_ratio':float(ratios[-1])})
    out.update(worst=float(min(ratios)),core=ratios.index(min(ratios)))
    for i,src in enumerate(['n0','n1','isp','display']):
        for j,key in enumerate(('new','accept','response','reject','retry','inflight','retained')):
            dv=d1[i][j]-d0[i][j];out[src+'_'+key]=dv
            if j>=5:
                out[src+'_'+key+'_start']=d0[i][j];out[src+'_'+key+'_end']=d1[i][j]
        assert out[src+'_new']==out[src+'_accept']+out[src+'_retained']==out[src+'_response']+out[src+'_inflight']+out[src+'_retained']
        if i<2:
            a=credit(a0['request_state'][i]);z=credit(a1['request_state'][i])
            n=sumk(f'npu{i}.completedTiles')
            assert v[-1][i]-v[0][i]==n and out[src+'_new']==20*n+z-a
            lb,ub=gap(v,i)
            out.update({f't{i}':n,src+'_credit_start':a,src+'_credit_end':z,src+'_credit_delta':z-a,
                        src+'_gap_lower_us':lb,src+'_gap_upper_us':ub})
    for i,key in enumerate(['isp','display']):
        out[key+'_due']=sumk(f'stream{i}.rasterLines');out[key+'_delivered']=sumk(f'stream{i}.deliveredLines')
        out[key+'_loss']=sumk('stream0.overflowLines' if not i else 'stream1.underflowLines')
    out['tiles']=out['t0']+out['t1'];out['npu_grants']=out['n0_new']+out['n1_new']
    assert out['slots']==out['grants']+out['natural']==out['npu_grants']+out['isp_new']+out['display_new']+out['natural']
    return out
def receipt(c,h,p,ph,e,eh,ss,hh,cal,wh):
    k=c.k;v=p[k]['gate'];start=v[0]
    assert start==EPOCH+k*100*US
    assert p[:k]==ph[:k] and ss[:k]==hh[:k]
    assert all(p[k][z]==ph[k][z] for z in p[k] if z!='after_period')
    assert all(e[t]==eh[t] for t in range(1,k+1))
    assert (official(c)/'mapping.json').read_bytes()==(official(h)/'mapping.json').read_bytes()
    def before(name):return [r for r in rows(official(name)/'switches.tsv','\t') if int(r['actual_tick'])<=start]
    assert before(c)==before(h)
    s=signal(ss[k-1],cal);prev=signal(ss[k-2],cal)
    assert all(str(z)==wh[q] for q,z in s.items())
    if c.mode.startswith('neutral'): assert s['level']=='M'
    elif c.mode.startswith('low'):assert (prev['level'],s['level'])==('L','L')
    else:assert s['level']=='H'
    # Each stream starts with the unmodified scheduled event. Compare actual grant events by timestamp and source.
    def grants(pts,ev):
        prev=pts[k]['gate'][18:22];a=[]
        for x in ev[k+1]:
            for j in range(4):
                if x[5+j]>prev[j]:a.append((x[0],j))
            prev=x[5:]
        return a
    aa,bb=grants(p,e),grants(ph,eh)
    first=next(j for j,(u,w) in enumerate(zip(aa,bb)) if u!=w)
    assert v[4]==e[k+1][0][0]==eh[k+1][0][0] and e[k+1][0][3:]==eh[k+1][0][3:]
    assert e[k+1][1][0]-eh[k+1][1][0]==1000*c.delta
    restore=p[k+1]['gate'];res=e[k+2]
    assert res[0][0]==restore[4] and res[1][0]-res[0][0]==1000*c.period
    assert p[k+1]['after_period']==c.period and p[k+1]['gate'][5]==c.period+c.delta
    return dict(case=c.name,hold=h.name,k=k,prefix_snapshots=k+1,differences=0,markers=len(before(c)),T=c.period,step=c.delta,
            decision_ps=start,prev_level=prev['level'],**s,queued_ps=v[4],first_slot_ps=e[k+1][0][0],diff_slot_ps=e[k+1][1][0],
            hold_slot_ps=eh[k+1][1][0],diff_grant_ps=aa[first][0],src=aa[first][1],hold_grant_ps=bb[first][0],hold_src=bb[first][1],grant_ordinal=first+1,
            restore_ps=restore[0],restore_queued_ps=restore[4],post_restore_ps=res[0][0],post_next_ps=res[1][0],hold_post_ps=eh[k+2][0][0],
            residual_phase_ps=res[0][0]-eh[k+2][0][0],end_phase_ps=p[-1]['gate'][4]-ph[-1]['gate'][4])
def effect(c,span,hold,test):
    add=sum(x=='0' and y!='0' for x,y in zip(hold['mask'],test['mask']))
    gone=sum(x!='0' and y=='0' for x,y in zip(hold['mask'],test['mask']))
    d=dict(case=c.name,input=c.input,k=c.k,step=c.delta,span=span,hold_low=hold['low'],actual_low=test['low'],added=add,removed=gone)
    for key in ['low','low_cores','slots','grants','natural','npu_grants','n0_new','n1_new','isp_new','display_new','t0','t1','tiles',
                'n0_credit_delta','n1_credit_delta','n0_inflight','n1_inflight','isp_loss','display_loss']:
        d['d_'+key]=test[key]-hold[key]
    ds=[]
    for i in range(4):
        key=f'cpu{i}_inst'
        inst=test[key]-hold[key]
        d['d_'+key]=inst
        ds.append(F(100*inst,test['base_'+key]));d[f'd_cpu{i}_pp']=float(ds[-1])
    d['d_worst_pp']=float(100*(F(test[f"cpu{test['core']}_inst"],test[f"base_cpu{test['core']}_inst"])-F(hold[f"cpu{hold['core']}_inst"],hold[f"base_cpu{hold['core']}_inst"])))
    dg=d['d_npu_grants']
    for label in ('low','tiles','worst_pp'):
        d[label+'_per_signed100']=100*d['d_'+label]/dg if dg else 'NA'
        d[label+'_per_abs100']=100*d['d_'+label]/abs(dg) if dg else 'NA'
    assert 20*d['d_tiles']+d['d_n0_credit_delta']+d['d_n1_credit_delta']==dg and d['d_low']==add-gone
    return d
