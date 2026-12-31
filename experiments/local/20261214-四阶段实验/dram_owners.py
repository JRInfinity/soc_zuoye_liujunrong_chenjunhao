"""Match memory-controller entry, scheduling and source tags in 106 windows.
    
A request may be admitted before this window but scheduled within it.
Payload x 1/64 is a count of full burst equivalents in this particular model.
We cannot assign a shared writeback to a specific CPU, nor recover per-bank
per-requestor intersections from separate marginal counters.
"""
from collections import Counter
from itertools import product
from statistics import mean
from auditlib import read,keyed,eq,write
from pc_integrity import checked_hash
from dram_check import observations
from stage1_check import R,G,PHASES
from stage3_check import C1
from tradeoffs import PROFILE,MODES

KEY=('stage','case')
RD=('cpu0_rd','cpu1_rd','cpu2_rd','cpu3_rd','npu0_rd','npu1_rd','display_rd')
WR=('wb_wr','npu0_wr','npu1_wr','isp_wr')
TAGS={'cpu'+str(i):'cpu'+str(i)+'.data' for i in range(4)}
TAGS.update(wb='writebacks',npu0='npu0',npu1='npu1',display='stream1',isp='stream0')
SIDES={'rd':(RD,32,'rd_forwarded','read_bytes'),'wr':(WR,64,'wr_merged','write_bytes')}
OWNER={'npu0':('npu0_rd','npu0_wr'),'npu1':('npu1_rd','npu1_wr'),'display':('display_rd',),'isp':('isp_wr',)}


def counters(k,r,tag):
    fields=('bytes','accepted','lat_ticks')
    v=[r[f'{tag}_{col}'] for col in fields]
    base_inactive=k[0]=='base' and not tag.startswith(('cpu','wb'))
    if base_inactive:
        # A missing label on a CPU-only system is not an observed latency of zero.
        assert all(s in ('','NA','N/A','0') for s in v)
        return 0,0,0
    h,a,t=map(int,v)
    assert min(h,a,t)>0 and h%64==0
    return h,a,t


def audit():
    raw=keyed('dram_results.csv',KEY)
    src=keyed('dram_sources.csv',KEY)
    ingress=keyed('dram_ingress.csv',KEY)
    feedback=keyed('dram_low_by_core.csv',KEY)
    flow=keyed('control_flow.csv',KEY)
    obs,lookup=observations()
    assert list(raw)==list(src)==list(ingress) and len(raw)==106
    assert set(feedback)==set(obs)==set(k for k in raw if k[0]!='base')
    assert set(feedback)<=set(flow)
    assert sum(int(r['stats_bytes']) for r in ingress.values())==25_090_903_514
    assert set(t for t in src[next(iter(src))] if t.endswith('_bytes'))=={t+'_bytes' for t in RD+WR}
    charges=[]
    queues=[]
    cpus=[]
    entry_gap=[]
    tx={}
    for k,r in raw.items():
        v,s=ingress[k],src[k]
        labels=dict(stage=k[0],case=k[1])
        base=k[0]=='base'
        if not base:
            ref=('base',v['baseline_case'])
            assert ref in raw and ref[1]==s['baseline_case']==feedback[k]['baseline']
        assert int(v['stats_bytes'])>0
        checked_hash(v['stats_sha256'])
        for direction,(owners,cap,sub,payload) in SIDES.items():
            number=int(r[direction+'_bursts'])
            accepted=int(v[direction+'_accepted_bursts'])
            assert int(r[payload])==64*number
            assert int(v[direction+'_accepted_bytes'])==64*accepted
            assert int(r[sub])==0 and int(r['rd_retry'])==0
            if base:assert int(r['wr_retry'])==0
            else:assert int(r['wr_retry'])>0
            total=Counter()
            for t in owners:
                h,a,lat=counters(k,s,t)
                scheduled=h//64
                tag=TAGS[t.rsplit('_',1)[0]]
                tx[k,t]=(h,a,lat)
                total.update(bytes=h,accepted=a,scheduled=scheduled,lat_ticks=lat)
                if not scheduled:continue
                charges.append(dict(**labels,source=tag,direction=direction,payload_bytes=h,
                    MBps=h/34000,controller_admitted=a,scheduled_equiv=scheduled,admitted_minus_scheduled=a-scheduled,
                    total_ticks=lat,ready_per_scheduled_ns=lat/scheduled/1000,legacy_mean_ns=lat/a/1000))
            assert total['bytes']==int(r[payload]) and total['scheduled']==number
            assert total['accepted']==accepted
            if direction=='rd':assert total['lat_ticks']==int(r['rd_latency_ticks'])
            value=lambda field:int(v[direction+'_'+field])
            n=value('enqueue_samples')
            depth=value('enqueue_depth_sum')
            assert n==accepted-int(r[sub]) and 0<=depth<=n*cap
            net=value('pending_delta')
            assert net==accepted-int(r[sub])-number
            l,u=value('start_min'),value('start_max')
            a,b=value('end_min'),value('end_max')
            assert 0<=l<=u<=cap and 0<=a<=b<=cap and l+net==a and u+net==b
            queues.append(dict(**labels,direction=direction,capacity=cap,controller_admitted=accepted,
                               scheduled=number,pending_delta=net,start_min=l,start_max=u,end_min=a,end_max=b,
                               enqueue_samples=n,enqueue_depth_sum=depth,enqueue_event_mean=depth/n,rejections=int(r[direction+'_retry'])))
        if base:continue
        for name,parts in OWNER.items():
            chosen=int(flow[k][name+'_requests'])
            accepted=sum(tx[k,t][1] for t in parts)
            scheduled=sum(tx[k,t][0]//64 for t in parts)
            entry_gap.append(dict(**labels,device=name,dma_new=chosen,controller_admitted=accepted,
                                  scheduled=scheduled,chosen_minus_admitted=chosen-accepted,
                                  admitted_minus_scheduled=accepted-scheduled,chosen_minus_scheduled=chosen-scheduled))
        q=feedback[k]
        for i in range(4):
            f='cpu'+str(i)
            role='streaming' if (i in (0,2))==(q['group']=='swapped') else 'pointer_chase'
            latency=lambda key:float(ingress[key][f+'_wait_ns'])
            rw=latency(k)
            only=latency(ref)
            assert min(rw,only)>0
            h,_,delay=tx[k,f+'_rd']
            z,_,delay0=counters(ref,src[ref],f+'_rd')
            cpus.append(dict(**labels,baseline=ref[1],group=q['group'],mode=q['mode'],cpu=i,program=role,
                        cpu_only_MBps=z/34000,mixed_MBps=h/34000,read_delta_MBps=(h-z)/34000,
                        cpu_only_ready_ns=delay0*64/z/1000,mixed_ready_ns=delay*64/h/1000,
                        cpu_only_L1D_ns=only,mixed_L1D_ns=rw,L1D_delta_ns=rw-only,wait_multiplier=rw/only,
                        ipc_ratio=obs[k][f+'_ratio'],low_slices=q[f+'_low']))
    assert len(charges)==11*96+5*10 and len(queues)==212 and len(cpus)==384 and len(entry_gap)==384
    for ph,p in product(PHASES,(R,G)):
        a=lookup['2',ph,'original',p]
        b=lookup['mode',75,ph,0,C1,p]
        c=lookup['1',ph,p,p]
        for field in (src,ingress):
            cols=set(field[a])-{'stage','case','stats_sha256','stats_bytes','baseline_case'}
            assert all(field[a][f]==field[b][f]==field[c][f] for f in cols),(a,b,c)
    pairs=[]
    for p in read('dram_contrasts.csv'):
        l,h=(p['left_stage'],p['left']),(p['right_stage'],p['right'])
        delta={t:tx[h,t][0]-tx[l,t][0] for t in RD+WR}
        totals=dict(read=sum(delta[t] for t in RD),write=sum(delta[t] for t in WR))
        for name in totals:
            eq(totals[name]/34_000_000,p['delta_'+name+'_GBps'])
        summary=dict(kind=p['kind'],left=l[1],right=h[1],group=feedback[h]['group'],both_pass=p['both_pass'])
        changes=dict(read_total=totals['read'],write_total=totals['write'],cpu_read=sum(delta[t] for t in RD[:4]),
                     display_read=delta['display_rd'],npu_read=delta['npu0_rd']+delta['npu1_rd'],
                     wb_write=delta['wb_wr'],isp_write=delta['isp_wr'],npu_write=delta['npu0_wr']+delta['npu1_wr'])
        assert totals['read']==changes['cpu_read']+changes['npu_read']+changes['display_read']
        assert totals['write']==changes['wb_write']+changes['npu_write']+changes['isp_write']
        pairs.append(dict(**summary,**{t+'_delta_MBps':value/34000 for t,value in changes.items()},
                          **{t+'_delta_bytes':value for t,value in delta.items()},
                          **{'cpu'+str(i)+'_L1D_delta_ns':float(ingress[h][f'cpu{i}_wait_ns'])-float(ingress[l][f'cpu{i}_wait_ns']) for i in range(4)}))
    assert len(pairs)==68
    by_program=[]
    for group,m in product(PROFILE,MODES):
        for program in ('streaming','pointer_chase'):
            rows=[q for q in cpus if q['group']==group and q['mode']==m and q['program']==program]
            assert len(rows)==2*PROFILE[group]
            fields=('cpu_only_MBps','mixed_MBps','read_delta_MBps','cpu_only_ready_ns','mixed_ready_ns',
                    'cpu_only_L1D_ns','mixed_L1D_ns','L1D_delta_ns','wait_multiplier','ipc_ratio')
            by_program.append(dict(group=group,mode=m,program=program,core_runs=len(rows),
                  **{f+'_mean':mean(float(q[f]) for q in rows) for f in fields},low_slices_sum=sum(int(q['low_slices']) for q in rows)))
    write('dram_owner_ledger.csv',charges)
    write('dram_queue_bounds.csv',queues)
    write('dram_admission_gaps.csv',entry_gap)
    write('dram_cpu_sources.csv',cpus)
    write('dram_program_means.csv',by_program)
    write('dram_owner_deltas.csv',pairs)
    print('Controller origins and queue bounds:',len(charges),'active source/direction rows,',len(queues),
          'queues,',len(cpus),'CPU comparisons,',len(pairs),'paired bandwidth decompositions.')
    return charges,queues,cpus,pairs


if __name__=='__main__':
    if not __debug__:raise RuntimeError('No -O')
    audit()
