"""Ancillary diagnostics for C4. A probe start is not an independent workload or a causal outcome."""
from checks import *
from c4 import C4, DEV,HELD,REPLAY,PERIODIC
from phase41 import get_masks
from fractions import Fraction

COST={'p500':'q500','p1000':'q1000','p2000':'q2000','demand':'rd','hybrid':'rh'}

def partition(events,g,mask):
    occupied=[0]*400
    slower=[0]*400
    hold=0
    def clip(col,a,b):
        for j in range(a//100,(b+99)//100):
            require(0<=j<400)
            col[j]+=min(b,100*(j+1))-max(a,100*j)
    for e in events:
        start=e['t'];end=e['end']
        release=start+e['masked_us']
        require(hold<=start<=release<=end<=40000)
        require(e['masked_us']==(g+e['w'] if e['w'] else 0))
        require(e['slow_us']==((end-release) if e['p']==32 else 0))
        hold=end
        clip(occupied,start,release)
        if e['p']==32:clip(slower,release,end)
    require(sum(occupied)==sum(e['masked_us'] for e in events))
    require(sum(slower)==sum(e['slow_us'] for e in events))
    result=[]
    for j,(v,w,b) in enumerate(zip(occupied,slower,mask,strict=True)):
        require(0<=v+w<=100)
        category='both' if v and w else 'masked' if v else 'at32' if w else 'at24'
        result.append(dict(segment=j+1,exposure_us=v,at32_us=w,at24_us=100-v-w,low_mask=b,low=int(b>0),timing=category))
    return result

def stats(events):
    n=len(events)
    return dict(n=n,at32=sum(e['p']==32 and e['slow_us']>0 for e in events),
                eligible=sum(bool(e['valid']) for e in events),threshold=sum(bool(e['high']) for e in events),
                target_count=sum(e['valid'].bit_count() for e in events),tail=sum(e['residual'] for e in events),
                width20=sum(e['w']==20 for e in events),width50=sum(e['w']==50 for e in events),width100=sum(e['w']==100 for e in events))

def analyze(runs,profiles,events,g):
    mask=get_masks(load('43C/low_masks.csv'))
    runtime=indexed(runs,'case')
    by_case=group(events,'case')
    profile=indexed(profiles,'input','mode')
    metrics=[];timing=[];blocks=[];ledger=[]
    allprobes=[]
    for z in profiles:
        k=z['case']
        prelim=dict(case=k,stage='dev' if z['input'] in DEV else 'held',condition=z['input'],mode=z['mode'])
        m=prelim['mode']
        seq=by_case.get(k,[])
        u=runtime[k]
        require(len(seq)==z['starts'] and len(mask[k])==400)
        grid=partition(seq,g,mask[k])
        require(sum(x['exposure_us'] for x in grid)==z['masked_us'] and sum(x['at32_us'] for x in grid)==z['slow_us'])
        require(sum(x['low'] for x in grid)==u['low'])
        require(sum(x['at24_us'] for x in grid)==z['normal_us'])
        for tag,subset in group(grid,'timing').items():
            blocks.append(dict(**prelim,tag=tag,n=len(subset),low=sum(x['low'] for x in subset),
                   masked_us=sum(x['exposure_us'] for x in subset),at32_us=sum(x['at32_us'] for x in subset)))
        probes=[e for e in seq if e['w']>0]
        if m=='alert':require(not probes and not z['residual'])
        else:require(len(probes)==len(seq))
        summary=stats(probes)
        metrics.append(dict(**prelim,starts=len(seq),probes=len(probes),after32=sum(e['pre_p']==32 for e in probes),
                        no_valid=sum(e['valid']==0 for e in probes) if m not in REPLAY else '',
                        tails=summary['tail'],tail_rate=summary['tail']/len(probes) if probes else '',
                        tail_on32=sum(e['residual'] and e['slow_us']>0 for e in probes),
                        clear_on32=sum(not e['residual'] and e['slow_us']>0 for e in probes),
                        after32_on32=sum(e['pre_p']==32 and e['slow_us']>0 for e in probes)))
        for e in probes:
            allprobes.append(dict(**e,stage=prelim['stage'],condition=prelim['condition']))
    for keys,sub in group(allprobes,'stage','mode','pre_p','residual').items():
        timing.append(dict(zip(('stage','mode','pre_p','tail_at_g'),keys),**stats(sub)))
    for inp in DEV+HELD:
        for active,replay in COST.items():
            a,b=(profile[inp,k] for k in (active,replay))
            x,y=(by_case.get(z['case'],[]) for z in (a,b))
            require([(e['t'],e['w']) for e in x]==[(e['t'],e['w']) for e in y])
            require(a['masked_us']==b['masked_us'] and a['mask_slots']>=a['blocked'] and b['mask_slots']>=b['blocked'])
            require(not b['slow_us'] and b['on32']==0)
            ledger.append(dict(condition=inp,mode=active,ref=replay,starts=len(x),paired_exposure_us=a['masked_us'],
               n0=a['n0'],n1=a['n1'],ref_n0=b['n0'],ref_n1=b['n1'],
               delta_grants_npu=a['n0']+a['n1']-b['n0']-b['n1'],delta_mask_slots=a['mask_slots']-b['mask_slots'],
               delta_blocked=a['blocked']-b['blocked'],residual=a['residual'],ref_residual=b['residual'],
               tail_disagrees=sum(e['residual']!=q['residual'] for e,q in zip(x,y))))
    require(len(ledger)==50 and len(metrics)==110)
    emit('43C/有无残留及动作.csv',metrics)
    emit('43C/探测前档位和剩余活动.csv',timing)
    emit('43C/暂停与低段同窗关联.csv',blocks)
    emit('43C/等时掩码实际发出差.csv',ledger)
    print('Validated 50 schedule pairs and 44000 100-us mask slices. Diagnostic: tails at guard',
          sum(e['residual'] for e in allprobes),'of',len(allprobes),'measured probes.')
    return metrics,timing,blocks,ledger

def dependencies():
    import width
    from c4 import FIXED,ADAPT
    original=indexed(load('41/calibration.csv'),'cpu')
    first,=load('41/calibration_receipt.csv')
    attempts=indexed([r for r in load('43C/attempts.csv') if r.get('accepted',r.get('selected'))=='1'],'case')
    cal=indexed(load('43C/calibration.csv'),'seed','cpu')
    require(set(cal)==set(it.product(('original','c','d'),original)))
    for (s,c),z in cal.items():
        require(int(z['wait_ps'])/int(z['misses'])==float(z['mean_wait_ps']))
        if s=='original':
            require(first['stats.txt_sha256']==z['stats_sha256'] and z['misses']==original[c]['misses']
                    and z['wait_ps']==original[c]['wait_ticks'])
        else:require(attempts[z['case']]['stats_sha256']==z['stats_sha256'])
    ctrls=indexed(load('43C/baseline_negative_control.csv'),'seed','layout')
    require(set(ctrls)==set(it.product('cd','SA')))
    for (s,kind),r in ctrls.items():
        require(int(r['snapshots'])==400 and int(r['cpu_fields'])*400==int(r['compared_values']) and
                int(r['different'])==0 and int(r['dma_zero'])==1)
    all_refs={};old_masks={}
    for stage in ('41','42D'):
        all_refs.update(indexed(load(stage+'/summary.csv'),'case'))
        old_masks.update(get_masks(load(stage+'/low_masks.csv')))
    src=indexed(load('43C/summary.csv'),'input','mode')
    masks=get_masks(load('43C/low_masks.csv'))
    reuse=[]
    for dev,dwell in [('D1',100),('D5',5000)]:
        for m in ('cpu-only',)+FIXED+ADAPT:
            reference='p'+str(dwell)+'-'+('s100-' if m=='c3p8' else '')+m
            origin=all_refs[reference];meas=src[dev,m]
            oldlow=old_masks.get(reference,[0]*400 if m=='cpu-only' else None)
            newlow=masks.get(meas['case'],[0]*400 if m=='cpu-only' else None)
            changed=width.identity(origin,meas,oldlow,newlow)
            require(not changed,meas['case'],reference,changed)
            reuse.append(dict(input=dev,mode=m,case=meas['case'],source='42D' if m=='c3p8' else '41',
                        source_case=reference,source_path=origin['run'],different=len(changed)))
    require(len(reuse)==16)
    emit('43C/开发组历史基准一致性.csv',reuse)
    pairs=load('43C/hybrid_comparison.csv')
    require(set(indexed(pairs,'input'))==set(DEV+HELD))
    for z in pairs:
        require(int(z['equal_live_decisions'])==1 and int(z['equal_live_native_segments'])==400 and
                int(z['equal_cost_native_segments'])==400)
    print('Checked 16 historical controls, all calibrations, negative and timing comparisons.')
    return reuse

def crosscheck():
    """Tie PC-native audits and every cost delta to independently calculated values."""
    src=indexed(load('43C/summary.csv'),'case')
    obs=indexed(load(OUT/'43C/逐例指标.csv'),'case')
    roles=indexed(obs.values(),'condition','mode')
    rank=indexed(load('43C/condition_audit.csv'),'case')
    clocks=indexed(load('43C/condition_clocks.csv'),'case')
    old=indexed(load('43C/aliases.csv'),'case')
    new=indexed([r for r in load('43C/attempts.csv') if r['accepted']=='1'],'case')
    ctrls=indexed(load(OUT/'43C/探测开销与占比.csv'),'case')
    prev={name:indexed(load(name+'/main_receipts.csv'),'case') for name in ('41','42D')}
    require(len(src)==190 and src.keys()==rank.keys()==clocks.keys())
    require(set(old).isdisjoint(new) and len(set(new)&set(src))==174 and set(old)==set(src)-set(new))
    for k,r in src.items():
        d=r['input'];m=r['mode']
        a=rank[k];b=clocks[k]
        require(a['mode']==m and a['input']==b['input']==d and a['base_case']==r['base_case'])
        require(all(a[f]==r[f] for f in ('segments','slots','grants')))
        require(all(a[f]=='1' for f in ('paired_config_and_regions','cpu_exact','deadline_match','transport','dram_native')))
        require(a['slot_max_difference']=='0' and b['paired_config_and_regions']=='1')
        require(b['max_error_ps']==r['max_switch_error_ps'] and all(
            b[x]==r[x] for x in ('max_switch_skew_ps','max_switch_delta_vs_baseline_ps')))
        count,start1,start3={'D5':(8,5000,5000),'D1':(400,100,100)}.get(d,(81,50,300 if d[1]=='A' else 50))
        require(int(b['cpu1_marks'])==int(b['cpu3_marks'])==count)
        for c,t in ((1,start1),(3,start3)):
            lag=int(b[f'first{c}_ps'])-int(r['roi_start_ps'])-t*1000000
            require(0<=lag<=int(b['max_error_ps'])<1000000,k,lag)
        require(0<=int(b['max_residual_skew_ps'])<1000000)
        require(abs(int(b['max_switch_skew_ps'])-(start3-start1)*1000000)<=int(b['max_residual_skew_ps']))
        if k in old:
            q=old[k]
            ref=prev['42D' if m=='c3p8' else '41'][q['source_case']]
            require(a['origin']=='reuse' and q['input']==d and q['mode']==m and q['source']==r['run']
                    and q['baseline']==r['base_run'] and q['source'].endswith('/'+ref['run']))
            require(q['run_json_sha256']==ref.get('run.json_sha256',ref.get('run_json_sha256')))
        else:require(a['origin']=='new' and new[k]['path']==r['run'],k,new[k]['path'],r['run'])
        if m!='cpu-only':
            require(a['joint_pass']==obs[k]['primary'] and int(a['short_goal'])==int(int(obs[k]['low'])<=40))
        if k in ctrls:
            o=ctrls[k]
            require(o['mask_slots']==a['masked_slots'] and int(a['slow_slots'])*32==int(o['slow_us'])*1000)
        else:require(a['masked_slots'] in ('','0') and a['slow_slots'] in ('','0'))
    split=indexed(load(OUT/'43C/探测与动作贡献拆分.csv'),'input','mode')
    pc=indexed(load('43C/effect_decomposition.csv'),'input','online')
    require(split.keys()==pc.keys() and len(split)==50)
    for (i,m),z in split.items():
        p=pc[i,m]
        require(p['reference']=='fixed24' and p['cost']==z['alone']==COST[m])
        for j,(tag,name,base) in enumerate((('probe','fixed24','baseline'),('control',COST[m],'cost'),('total',m,'online'))):
            mode='action' if tag=='control' else tag
            require(p[base+'_pass']==z['primary'+str(j)])
            require(p['fixed24_tiles' if not j else 'only_tiles' if j==1 else 'online_tiles']==roles[i,name]['tiles'])
            for f in ('tiles','low'):require(p[tag+'_delta_'+f]==z[f+'_'+mode])
    print('Reconciled 190 role clocks and resource audits, 16 source hashes, 50 x 6 signed differences.')

def tests():
    one=dict(t=100,masked_us=110,w=100,p=32,slow_us=890,end=1100)
    two=dict(t=1100,masked_us=60,w=50,p=24,slow_us=0,end=2100)
    three=dict(t=39900,masked_us=0,w=0,p=32,slow_us=100,end=40000)
    rs=partition([one,two,three],10,[0]*399+[2])
    require(rs[0]['timing']=='at24' and rs[1]['exposure_us']==100 and rs[2]['at32_us']==90)
    require(rs[2]['timing']=='both' and rs[11]['at24_us']==40 and rs[11]['exposure_us']==60)
    require(rs[-1]['low']==1 and rs[-1]['at32_us']==100)
    require(sum(r['exposure_us'] for r in rs)==170 and sum(r['at32_us'] for r in rs)==990)
    print('Active-probe clipping, simultaneous phases, terminal 100-us segment and paired disclosure tested.')
if __name__=='__main__':tests()
