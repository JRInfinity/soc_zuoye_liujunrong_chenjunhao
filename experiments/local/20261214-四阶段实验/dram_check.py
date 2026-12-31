"""Join controller statistics to CPU, DMA, video, and NPU observations. All time scales are simulated."""
from auditlib import keyed,write,read,eq,tiles,gap,passed
from stage1_check import PHASES,R,G
from stage3_check import C1,C2,FIX
from itertools import product
from collections import defaultdict
from statistics import mean


def ratio(a,b):
    return a/b if isinstance(b,(int,float)) and b>0 and isinstance(a,(int,float)) else ""


def metrics(r,ms):
    num=lambda k:int(r[k]) if k in r and r[k] not in ('','NA','N/A') else None
    a,b=num('read_bytes'),num('write_bytes')
    assert a is not None and b is not None and min(a,b)>=0
    read,wr=num('rd_bursts'),num('wr_bursts')
    hits,w_hits=num('rd_hits'),num('wr_hits')
    # DRAM interface counts an entire 64-byte burst when scheduling the access.
    # The controller's host-side increments and DMA grants need not coincide with that event.
    assert a==64*read and b==64*wr and read==num('rd_den')
    q,latency=num('rd_queue_ticks'),num('rd_latency_ticks')
    if q is not None and latency is not None:
        assert 0<=q<=latency
        # The archived DDR3 configuration uses readyTime = cmd_at + tRL + tBURST.
        assert latency-q==18_750*read
    for k in ('rd_retry','wr_retry','rd_forwarded','wr_merged'):
        if num(k) is not None:assert num(k)>=0
    if read is not None and hits is not None:assert read>=hits>=0
    if wr is not None and w_hits is not None:assert wr>=w_hits>=0
    avg=lambda k:ratio(num(k),num('rd_den'))/1000 if ratio(num(k),num('rd_den'))!="" else ""
    return dict(read_GBps=a/(ms*10**6),write_GBps=b/(ms*10**6),sum_GBps=(a+b)/(ms*10**6),
                read_hit=ratio(hits,read),write_hit=ratio(w_hits,wr),queue_ns=avg('rd_queue_ticks'),
                read_ns=avg('rd_latency_ticks'),read_retry=num('rd_retry'),write_retry=num('wr_retry'))


def observations():
    d={}
    by_experiment={}
    for stage,name in (('1','s1'),('2','s2'),('3','s3'),('4A','s4a'),('4S','s4s')):
        allrows=read(name+'_results.csv')
        cases=[r for r in allrows if stage!='1' or r['case'].startswith(('A-','B-'))]
        for r in cases:
            k=(stage,r['case'])
            assert k not in d
            d[k]=r
            if stage=='2':tag=(stage,r['phase'],r['layout'],r['policy'])
            elif stage=='1':tag=(stage,r['phase'],r['track'],r['policy'])
            else:tag=('mode',int(r.get('fps',75)),r['phase'],int(r.get('seed_index',0)),r['mode'],r['policy'])
            assert tag not in by_experiment
            by_experiment[tag]=k
    assert len(d)==len(by_experiment)==96
    return d,by_experiment


def audit():
    keys=('stage','case')
    controller=keyed('dram_results.csv',keys)
    d,idx=observations()
    from precision import exact_table
    precise=exact_table()
    assert {k for k in controller if k[0]!='base'}==set(d)
    assert len(controller)==106
    aligned=[]
    joined={}
    for k,cnt in controller.items():
        a=metrics(cnt,34)
        m=d.get(k,{})
        rec=dict(stage=k[0],case=k[1],**a,slots=m.get('slots',''),grants=m.get('grants',''),
                 worst_ipc=m.get('min_ipc',''),low_slices=precise.get(k,m).get('low_slices',''),
                 npu_tiles=tiles(m) if m else '',max_gap_us=gap(m) if m else '',passes=m.get('passes',''))
        aligned.append(rec)
        joined[k]=rec
    for ph,p in product(PHASES,(R,G)):
        a,b=idx['2',ph,'original',p],idx['mode',75,ph,0,C1,p]
        original_replay=idx['1',ph,p,p]
        for field in ('read_bytes','write_bytes','rd_bursts','wr_bursts','rd_hits','wr_hits','rd_queue_ticks',
                      'rd_den','rd_latency_ticks','rd_retry','wr_retry'):
            assert controller[a].get(field)==controller[b].get(field),(a,b,field)
            assert controller[a].get(field)==controller[original_replay].get(field),(a,original_replay,field)
    summary=[]
    def pair(kind,a,b):
        x,y=joined[a],joined[b]
        fields=('read_GBps','write_GBps','sum_GBps','queue_ns','read_ns','read_hit','write_hit','read_retry','write_retry','slots','npu_tiles','worst_ipc','low_slices')
        row=dict(kind=kind,left_stage=a[0],left=a[1],right_stage=b[0],right=b[1],
                 both_pass=int(passed(d[a]) and passed(d[b])))
        for col in fields:
            row['delta_'+col]=float(y[col])-float(x[col]) if all(e[col] not in (None,'') for e in (x,y)) else ''
        summary.append(row)
    for ph in PHASES:
        for tr in (R,G):
            pair('same_tape_G_minus_RT',idx['1',ph,tr,R],idx['1',ph,tr,G])
        for policy in (R,G):
            pair('swap_minus_original',idx['2',ph,'original',policy],idx['2',ph,'swapped',policy])
    for k in idx:
        if k[0]!='mode' or k[4]!=C2:continue
        for m in (C1,FIX,'fixed36'):
            a=k[:4]+(m,k[5])
            pair('C2_minus_'+m,idx[a],idx[k])
    assert len(summary)==68
    # Match an independently exported set of ranges, including the unfiltered fixed-rate contrast.
    names=keyed('dram_group_PC.csv',('group',))
    check_ranges=defaultdict(list)
    for rec in summary:
        k=rec['kind']
        if k=='C2_minus_fixed24':continue
        label={'C2_minus_confirm1':'C2_minus_C1','C2_minus_fixed36':'fixed36_minus_C2',
               'swap_minus_original':'swapped_minus_original','same_tape_G_minus_RT':'same_track_G_minus_RT'}[k]
        left,right=(rec['left_stage'],rec['left']),(rec['right_stage'],rec['right'])
        if k=='C2_minus_fixed36':
            left,right=right,left
            h=d[right]
            fixed24=idx['mode',int(h.get('fps',75)),h['phase'],int(h.get('seed_index',0)),FIX,h['policy']]
            check_ranges['fixed36_minus_fixed24'].append((fixed24,right))
        check_ranges[label].append((left,right))
    assert set(check_ranges)==set(names)
    for label,keys_to_compare in check_ranges.items():
        ref=names[label]
        assert int(ref['n'])==len(keys_to_compare)
        for code,field,scale in (('dr','read_GBps',1000),('dw','write_GBps',1000),('dq','queue_ns',1),('retry','write_retry',1)):
            changes=[(joined[v][field]-joined[u][field])*scale for u,v in keys_to_compare]
            eq(min(changes),ref[code+'_min'])
            eq(max(changes),ref[code+'_max'])
    write('dram_by_case.csv',aligned)
    write('dram_contrasts.csv',summary)
    raw=keyed('dram_tracks.csv')
    timing=keyed('s2_timeline.csv',('phase','policy','slice'))
    signals=keyed('s2_steps.csv',('case','slice'))
    fields=('read_bytes','write_bytes','rd_queue_ticks','rd_den')
    slices=[]
    context=[]
    assert len(raw)==4
    for ph,p in product(PHASES,(R,G)):
        k=idx['2',ph,'original',p]
        s=raw[k[1]]
        totals=controller[k]
        vectors={t:list(map(int,s[t].split('|'))) for t in fields}
        for t,z in vectors.items():assert len(z)==340 and min(z)>=0 and sum(z)==int(totals[t])
        for j in range(340):
            a={t:z[j] for t,z in vectors.items()}
            assert a['read_bytes']==64*a['rd_den'] and a['write_bytes']%64==0
            cpu=timing[ph,p,str(j+1)]
            control=signals[k[1],str(j+1)]
            assert cpu["period"]==control["period"] and cpu["slots"]==control["slots"] and cpu['flag']==control['flag']
            rec=dict(case=k[1],phase=ph,policy=p,slice=j+1,end_us=100*(j+1),period=int(cpu['period']),
                     slots=int(cpu['slots']),flag=cpu['flag'],max_core=cpu['max_core'],
                     peak_wait_ratio=max(int(cpu[f'wait{i}']) for i in range(4))/1e6,
                     applied_delta=control['applied_delta'],isp=int(cpu['isp_new']),display=int(cpu['display_new']),
                     npu0=int(cpu['tiles0']),npu1=int(cpu['tiles1']),**a,
                     sum_GBps=(a['read_bytes']+a['write_bytes'])/100_000,queue_ns=a['rd_queue_ticks']/a['rd_den']/1000 if a['rd_den'] else '')
            slices.append(rec)
            if (j<6 or 166<=j<=179 or 229<=j<=241):context.append(rec)
    assert len(slices)==1360
    write('dram_steps.csv',slices)
    write('dram_context.csv',context)
    print('Controller joins:',len(d),'full windows and',len(slices),'aligned 100-us intervals')
    return aligned,slices


if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    audit()
