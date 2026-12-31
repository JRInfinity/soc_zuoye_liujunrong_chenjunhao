"""Isolate counter timing, calibration and closed-loop control in the supplemental experiment."""
from checks import *
from dynamics import signal,track
from phase41 import process,design41,get_masks
from compare import compare

def ratio(v,n,reference):
    return None if n==0 else v/n/reference

def level(value,T):return signal(value,T)
def candidate(items,k):
    ok=[z for z in items if z[k] is not None]
    if not ok:return dict(cpu=-1,**{k:None})
    return max(ok,key=lambda x:(x[k],-x['cpu']))

def calibrations():
    old={int(q['cpu'][-1]):q for q in load('41/calibration.csv')}
    new={int(q['cpu'][-1]):q for q in load('42M/calibration.csv')}
    require(set(old)==set(new)==set(range(4)))
    values=[];a=[];b=[]
    for i in range(4):
        x,y=old[i],new[i]
        m,n,w=(int(y[k]) for k in ('miss','targets','wait'))
        require(m==int(x['misses']) and w==int(x['wait_ticks']) and min(m,n,w)>0,i,x,y)
        require(w/m==float(x['mean_wait_ps']))
        a.append(w/m);b.append(w/n)
        values.append(dict(cpu=i,miss=m,targets=n,wait_ps=w,old=w/m,new=w/n,mean_change_pct=100*(m/n-1)))
    emit('42M/校准分母对比.csv',values)
    return a,b

def match(T):
    raw=load('42M/counters.csv')
    require(len(raw)==4800,'wrong case count')
    a,b=calibrations()
    ctl={int(x['phase_us']):track(x) for x in load('41/governor_tracks.csv') if x['mode']=='c2'}
    points=[];slices=[];stats=[];parts=[]
    for r in raw:
        ph,idx,c,i,n,j,v,y=(int(r[k]) for k in ('phase_us','idx','cpu','miss','targets','cross','wait','cross_wait'))
        require(0<=j<=n and 0<=y<=v and i>=0 and (n or not v) and (j or not y)
                and (n!=j or y==v),r,'invalid latency partition')
        values=dict(original=ratio(v,i,a[c]),same_cal=ratio(v,n,a[c]),matched=ratio(v,n,b[c]),
                    current_only=ratio(v-y,n-j,b[c]))
        points.append(dict(phase=ph,idx=idx,cpu=c,miss=i,targets=n,cross=j,wait=v,cross_wait=y,
                           **values,weight=y/v if v else None,low_sample=int(i<32),cross_major=int(2*y>v),
                           count_diff=n-i,**{'level_'+k:level(x,T) for k,x in values.items()}))
    require(set(indexed(points,'phase','idx','cpu'))==set(it.product((5000,500,100),range(1,401),range(4))))
    for ph in (5000,500,100):
        p,obs,lead=ctl[ph]
        subset=[q for q in points if q['phase']==ph]
        for idx,ww in sorted(group(subset,'idx').items()):
            rec=dict(phase=ph,idx=idx,usable=int(idx<400),p=p[idx-1])
            for key in ('original','same_cal','matched','current_only'):
                u=candidate(ww,key)
                rec[key]=u[key]
                rec[key+'_cpu']=u['cpu']
                rec[key+'_level']=level(u[key],T)
                if key=='original' and u['cpu']!=-1:
                    for attr in ('miss','targets','cross','wait','cross_wait','weight','cross_major'):
                        rec[attr]=u[attr]
                elif key=='original':
                    for attr in ('miss','targets','cross','wait','cross_wait','weight','cross_major'):rec[attr]=None
            require(rec['original']==obs[idx-1] and lead[idx-1]==('-' if rec['original_cpu']==-1 else str(rec['original_cpu'])),
                    'native feedback not reproduced',ph,idx,rec['original'],obs[idx-1],lead[idx-1])
            slices.append(rec)
        ss=[q for q in slices if q['phase']==ph and q['usable']]
        for k in ('same_cal','matched','current_only'):
            severe=[r for r in ss if r['original_level']=='S']
            rows=lambda typ:sum(r[k+'_level']==typ for r in ss)
            stats.append(dict(phase=ph,variant=k,n=len(ss),severity0=len(severe),
                severity1=rows('S'),newly_severe=sum(r[k+'_level']=='S' and r['original_level']!='S' for r in ss),
                still_severe=sum(r[k+'_level']=='S' for r in severe),
                severe_with_earlier_wait=sum(bool(r['cross_wait']) for r in severe),
                severe_mostly_earlier=sum(r['cross_major'] for r in severe),severe_mismatch=sum(r['miss']!=r['targets'] for r in severe),
                class_flip=sum(r['original_level']!=r[k+'_level'] for r in ss),
                over112_flip=sum((r['original_level'] in 'US')!=(r[k+'_level'] in 'US') for r in ss),
                lead_flip=sum(r['original_cpu']!=r[k+'_cpu'] for r in ss),missing=rows('M')))
        for c,qq in sorted(group(subset,'cpu').items()):
            agg={f:sum(r[f] for r in qq) for f in ('miss','targets','cross','wait','cross_wait')}
            parts.append(dict(phase=ph,cpu=c,**agg,mismatch=sum(r['count_diff']!=0 for r in qq),
                earlier=sum(r['cross']>0 for r in qq),zero_miss_positive_wait=sum(r['miss']==0 and r['wait']>0 for r in qq),
                zero_target_positive_miss=sum(r['targets']==0 and r['miss']>0 for r in qq),
                large_ratio=sum(r['level_original']=='S' for r in qq),large_after=sum(r['level_matched']=='S' for r in qq)))
    emit('42M/逐核计数配对.csv',sorted(points,key=lambda z:(-z['phase'],z['idx'],z['cpu'])))
    emit('42M/反馈最大核变化.csv',slices)
    emit('42M/主导信号翻转.csv',stats)
    emit('42M/分核端点差异.csv',parts)
    ref=[q for q in slices if q['phase']==100]
    for z,r in zip(load('42D/counterexample.csv'),ref,strict=True):
        require([int(z[f]) for f in ('idx','k','m','w')]==[r[f] for f in ('idx','original_cpu','miss','wait')],r)
    require((ref[150]['miss'],ref[150]['wait'])==(2,1684000) and sum(v['severity0'] for v in stats if v['variant']=='matched')==43)
    print('4.2M matched',len(points),'core segments and',len(slices),'native feedback maxima')
    return stats,slices,parts

def evaluate(T,original):
    from drain import audit_phase
    audit_phase(load('42M/phase_driver.csv'))
    stats,slices,parts=match(T)
    for r in load('42M/calibration.csv'):
        require(r['wait']==r['native_wait'] and r['native_wait_exact']=='1')
    ref=indexed(load('41/summary.csv'),'case')
    for r in load('42M/regression.csv'):
        old=ref[r['reference']]
        require([int(r[k]) for k in ('matched_segments','compared_native_keys','feedback_equal')]==[400,207,1])
        for f in ('slots','grants','npu0_tiles','npu1_tiles','isp_loss','display_loss'):
            require(old[f]==r[f])
    flips=indexed(load('42M/signal_flips.csv'),'phase_us','scope')
    for r in stats:
        if r['variant']=='current_only':continue
        g=flips[str(r['phase']),'actionable']
        a='old_cal' if r['variant']=='same_cal' else 'new_cal'
        for k,z in [('n','segments'),('severity0','old_severe'),('still_severe','remain_severe_'+a),
                    ('severe_mostly_earlier','old_severe_cross_wait_majority'),('lead_flip','dominant_flip_'+a),
                    ('class_flip','level_flip_'+a)]:
            require(int(g[z])==r[k],r,k,g[z])
    other=indexed(load('42M/mismatch_by_core.csv'),'phase_us','cpu')
    for r in parts:
        q=other[str(r['phase']),str(r['cpu'])]
        for k,z in [('miss','miss'),('targets','targets'),('wait','wait'),('cross','strict_cross'),
                ('cross_wait','strict_cross_wait'),('mismatch','mismatch_slices'),('zero_miss_positive_wait','miss_zero_wait_positive'),
                ('zero_target_positive_miss','target_zero_miss_positive')]:
            require(int(q[z])==r[k],q,k)
    outside=indexed(load('43A/l1d_slice151.csv'),'cpu')
    for item in [x for x in load('42M/counters.csv') if x['phase_us']=='100' and x['idx']=='151']:
        r=outside[item['cpu']]
        for k,z in [('targets','targets'),('miss','native_misses'),('wait','target_ticks'),
                    ('wait','native_miss_ticks'),('cross','cross_targets'),('cross_wait','cross_ticks')]:
            require(item[k]==r[z])
    modes=('c2','c3p8','c3ref')
    raw=load('42M/summary.csv')
    require(set(indexed(raw,'phase_us','mode'))==set(it.product(('100','500','5000'),modes)))
    baselines=indexed(load('41/summary.csv'),'case')
    results=process('42M',raw,get_masks(load('42M/low_masks.csv')),indexed(load('42M/feedback_tracks.csv'),'case'),
                    T,design41,baselines)
    table=original+[dict(q,mode='matched_'+q['mode']) for q in results]
    trace=indexed(load('42M/feedback_tracks.csv'),'case')
    actions=indexed(load('42M/actions.csv'),'case')
    for r in load(OUT/'42M/动作汇总.csv'):
        k=r['case']
        require(r['fast_moves']==actions[k]['fast_applied'] and actions[k]['final_applied']=='0')
    for ph,items in group(raw,'phase_us').items():
        block=indexed(items,'mode')
        for f in ('period_code','levels','cores'):
            require(trace[block['c2']['case']][f]==trace[block['c3p8']['case']][f])
        for f in ('cpu0_inst','cpu1_inst','cpu2_inst','cpu3_inst','npu0_tiles','npu1_tiles','low_slices','slots','grants'):
            require(block['c2'][f]==block['c3p8'][f],ph,f)
    emit('42M/计数闭环与既有对照.csv',table)
    compare('42M',table)
    return results,stats,slices,parts

def tests():
    require(ratio(0,0,1) is None and ratio(7,0,2) is None and ratio(0,3,2)==0)
    require(level(None,2)=='M' and level(1.12,2)=='H' and level(2,2)=='U')
    require(candidate([dict(cpu=2,q=None),dict(cpu=1,q=1),dict(cpu=0,q=1)],'q')['cpu']==0)
    require(candidate([dict(cpu=3,q=None)],'q')['cpu']==-1)
if __name__=='__main__':tests()
