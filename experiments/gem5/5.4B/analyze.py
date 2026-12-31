"""Join same-time hold, intervention, and U observations. No control action is taken here."""
from evidence import *
from collections import defaultdict
from archive_io import now
def collect(partial):
    source=rows('selection.csv')
    index={c.name:c for c in mains()}
    cal=[(int(r['targets']),int(r['wait'])) for r in rows('upstream/calibration.csv')]
    whitelist={(r['input'],int(r['k'])):r for r in rows('white.csv')}
    summary=[];masks=[];effectrows=[];prefix=[];localrows=[];trace=[];audits=[];paired=[];overview=[]
    elig={}
    for c in mains():
        if not official(c) or not (output(c)/'audit.json').exists():
            assert partial;continue
        u=index[c.base_case];a,b=score(c,u)
        assert a['gate_idle']==a['mask0_us']==a['mask1_us']==0
        summary.append(dict(**a,k=c.k,delta=c.delta));masks.append(b)
        elig[c.name]=b['low_mask']
    for inp in PERIOD:
        h=index[inp+'-hold'];u=index[h.base_case]
        H=read(h);U=read(u);hm=elig[h.name]
        hp,he,hb=raw(h)
        schema=load(official(h)/'probe_schema.json')
        assert len(hb)==400
        hslots=validate_window(h,H,he,hp)
        assert hslots>=1600
        for c in pulses():
            if c.input!=inp or c.name not in elig:continue
            p,e,bins=raw(c);k=c.k
            assert len(bins)==5
            test=read(c);mask=elig[c.name]
            assert load(official(c)/'probe_schema.json')==schema
            n=validate_window(c,test,e,p)
            r=receipt(c,h,p,hp,e,he,test,H,cal,whitelist[(inp,k)])
            prefix.append(dict(**r,opening_samples=n))
            for j in range(k-2,k+6):
                si=signal(test[j-1],cal)
                v,old=test[j-1],H[j-1]
                tr=dict(case=c.name,idx=j,rel=j-k,T=c.period,period=p[j]['gate'][5],score=si['score'],leader=si['leader'],
                     mask=mask[j-1],hold_mask=hm[j-1],slots=v['dma_budget.slots'],hold_slots=old['dma_budget.slots'],
                     npu_grants=sum(v[f'device{i}_new'] for i in range(2)),hold_npu_grants=sum(old[f'device{i}_new'] for i in range(2)),
                     tiles=sum(v[f'npu{i}.completedTiles'] for i in range(2)),hold_tiles=sum(old[f'npu{i}.completedTiles'] for i in range(2)))
                trace.append(tr)
            for span,lo,hi in [('1',k,k+1),('3',k,k+3),('5',k,k+5),('2-5',k+1,k+5)]:
                old=local('hold',c.name,span,lo,hi,H,U,hm,hp,hb,schema)
                new=local('pulse',c.name,span,lo,hi,test,U,mask,p,bins,schema)
                localrows.extend([old,new])
                effectrows.append(effect(c,span,old,new))
            imm,three,five,res=effectrows[-4:]
            for metric in ('d_low','added','removed','d_tiles','d_npu_grants','d_slots','d_t0','d_t1'):
                assert imm[metric]+res[metric]==five[metric]
            a=summary[list(elig).index(c.name)];o=summary[list(elig).index(h.name)]
            audits.append(dict(case=c.name,hold=h.name,k=k,tick_ps=r['decision_ps'],prefix_diffs=0,action_slices=1,
                preserved_appointments=2,aligned_grant=int(r['diff_grant_ps']==r['diff_slot_ps']),suffix_unchanged_T=400-k-1,
                d_slots_40ms=a['slots']-o['slots'],d_low_40ms=a['low_slices']-o['low_slices'],d_tiles_40ms=a['tiles']-o['tiles'],
                d_low_tail=a['low_slices']-o['low_slices']-five['d_low'],d_tiles_tail=a['tiles']-o['tiles']-five['d_tiles'],
                passes_hold=o['pass40'],passes_pulse=a['pass40']))
    eff={(r['case'],r['span']):r for r in effectrows}
    for pair in source:
        for span in ('1','3','5','2-5'):
            if (pair['control'],span) not in eff:assert partial;continue
            sig=eff[pair['signal'],span];neut=eff[pair['control'],span]
            row=dict(**pair,span=span)
            for key in ('low','tiles','slots','npu_grants','t0','t1','n0_new','n1_new','worst_pp','cpu0_pp','cpu1_pp','cpu2_pp','cpu3_pp','low_cores','isp_loss','display_loss'):
                x,y=sig['d_'+key],neut['d_'+key]
                row['signal_'+key]=x;row['neutral_'+key]=y;row['diff_'+key]=x-y
            row['low_outcome']='better' if row['diff_low']<0 else 'worse' if row['diff_low']>0 else 'tie'
            paired.append(row)
    main=[r for r in paired if r['span']=='5']
    for keys in (['input','action','quality'],['action','quality'],['action']):
        groups=defaultdict(list)
        for r in main:groups[tuple(r[k] for k in keys)].append(r)
        for group,items in groups.items():
            key=dict(input='all',action='all',quality='all');key.update(zip(keys,group))
            a=dict(**key,pairs=len(items),better=sum(r['diff_low']<0 for r in items),tie=sum(r['diff_low']==0 for r in items),
                   worse=sum(r['diff_low']>0 for r in items))
            for field in ('low','tiles','npu_grants','worst_pp'):
                for arm in ('signal','neutral','diff'):
                    j=arm+'_'+field
                    a[j]=sum(t[j] for t in items)
                    if field=='worst_pp':a[j]/=len(items)
            overview.append(a)
    if not partial:
        assert (len(summary),len(prefix),len(effectrows),len(localrows),len(paired),len(main),len(trace))==(56,48,192,384,96,24,384)
    where=BATCH/'progress-tables' if partial else BATCH
    where.mkdir(exist_ok=True)
    for name,group in [('summary',summary),('low_masks',masks),('actions',prefix),('effects',effectrows),('windows',localrows),
                        ('timeline',trace),('followup',audits),('pairs',main),('pairs_all',paired),('contrast',overview)]:
        if group:table(where/(name+'.csv'),group)
    print(now(),'roles',len(summary),'interventions',len(prefix),'pairs',len(main),flush=True)
    for r in overview:
        if r['input']=='all':print(r)
if __name__=='__main__':collect('--partial' in sys.argv)
