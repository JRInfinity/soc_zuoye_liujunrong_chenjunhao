"""Additional checks of 4.3B, independent of the desktop's reports and derived estimates."""
from checks import *
from probes import metric, floatrow, by_pulse, summarize
import re

def verify_windows(rs,ps,g):
    original=indexed(load('43B/observations.csv'),'case','w','cpu')
    T=indexed(load('43B/pulse_estimates.csv'),'case','w')
    same=[];groups=[]
    for rows in group(rs,'case','w').values():
        require(len(rows)==4)
        q=rows[0]
        obs=[original[r['case'],str(r['w']),str(r['cpu'])] for r in rows]
        names=('actual_cross_a','actual_cross_b','actual_cross_u','nominal_same','actual_same','b_pre_phase','b_during_phase','b_post_phase','nominal_cross')
        require(len({tuple(r[k] for k in names) for r in obs})==1,q['case'],q['w'])
        z=obs[0]
        mask=int(z['nominal_cross'])
        require((mask&3)==q['pre_cross']+2*q['post_cross'],q['case'],mask,q['w'])
        require(int(z['nominal_same'])==1-q['nominal_cross'],q['case'],z,q)
        bit=lambda name:sum((1<<i) for i,col in enumerate(('pre','during','post'))
                            if any(len(x)>1 for x in z[name+'_'+col+'_phase'].split('/')))
        require(bit('b')==int(z['actual_cross_b']))
        if int(z['actual_same']):
            require(not any(int(z[k])&3 for k in names[:3]))
            require(z['b_pre_phase']==z['b_during_phase'])
        same.append(dict(case=q['case'],input=q['input'],t=q['t'],w=q['w'],nominal_cross_span=q['nominal_cross'],
                    actual_cross_span=1-int(z['actual_same']),**{k:z[k] for k in names}))
        for r in rows:
            groups.append(dict(**{k:v for k,v in r.items() if k!='nominal_cross'},nominal_cross=1-int(z['actual_same'])))
    require(len(same)==len(T)==72)
    emit('43B/相位标记复核.csv',same)
    emit('43B/按实际切换分层.csv',it.chain(summarize(groups),summarize(list(by_pulse(groups)))))
    print('Phase labels checked; nominal vs actual differences',sum(x['actual_cross_span']!=x['nominal_cross_span'] for x in same))
    return same

def verify_runs(rs,ps,g):
    prefix=indexed(load('43B/prefix.csv'),'case')
    attempts=load('43B/attempts.csv')
    summary=indexed(load('43B/summary.csv'),'case')
    quality=indexed(load('43B/quality.csv'),'case')
    require(len(summary)==28 and set(summary)==set(quality))
    require(set(prefix)=={r['case'] for r in ps} and len(prefix)==24)
    require(set(summary)==set(indexed([z for z in attempts if int(z['selected'])],'case')))
    for k,z in summary.items():
        a=quality[k]
        require(int(a['native_memory_segments'])==100 and int(a['max_mark_error_ps'])<1000000,k,a)
        require(all(int(a[n])==1 for n in ('grant_retry_inflight','mem_queue_continuity','tile_boundary')),k)
        m=[int(x,16) for x in z['low_mask']]
        require(len(m)==100 and sum(x>0 for x in m)==int(z['low_slices']) and sum(x.bit_count() for x in m)==int(z['low_core_slices']))
        require(int(z['grants'])+int(z['natural_idle'])+int(z['gate_idle'])==int(z['slots']),k)
        floor=min(float(z['cpu'+str(i)+'_ratio']) for i in range(4))
        eq(floor,z['min_ipc'])
        if z['kind']=='U':
            require(floor==1 and not any(m) and int(z['grants'])==0)
        else:
            require(int(z['short_target'])==(int(z['low_slices'])<=10))
            require(int(z['joint_pass'])==(floor>=.9 and int(z['isp_loss'])==int(z['display_loss'])==0))
    for name,r in prefix.items():
        require(int(r['prefix_match']) and int(r['prefix_shots'])>=int(r['prefix_hard'])>0,name)
        require(bool(re.fullmatch('[a-f0-9]{64}',r['prefix_sha256'])),name)
        for k in ('isp_loss','display_loss','gate_idle','joint_pass','isp_due','display_due'):
            require(r[k]==summary[name][k],k,r[k])
        require(int(r['gate_idle'])>0)
        for k in ('first_slot_offset_ps','release_slot_offset_ps'):
            require(0<=int(r[k])<24000,(name,k,r[k]))
        require(int(r['deadline_slot_same_tick'])==(int(r['first_slot_offset_ps'])==0))
        for i in (0,1):
            s='npu'+str(i)+'_'
            tail=int(r[s+'drain_ps'])
            if not int(r[s+'censor']):
                require(tail>=max(int(r[s+'wr_tail_ps']),int(r[s+'rd_tail_ps'])),name)
                if tail<g*10**6:require(not int(r[s+'residual_g']))
    print('28 runs,',len(attempts),'launches, prefix snapshots',sum(int(r['prefix_shots']) for r in prefix.values()),
        'devices still busy at guard',sum(int(r['npu'+str(i)+'_residual_g']) for r in prefix.values() for i in range(2)))
    return summary,prefix,quality

def verify_costs(summary,prefix,quality,g):
    data=indexed(load('43B/costs.csv'),'case','window','device')
    med=indexed(load('43B/media_costs.csv'),'case','window')
    periods={'pause':g+100,'recovery':100,'full':10000}
    require(set(med)==set(it.product(prefix,periods)))
    require(set(data)==set(it.product(prefix,periods,('total','npu0','npu1'))))
    outcome=[]
    for name,arm in prefix.items():
        ref=arm['input']+'-A'
        for w,span in periods.items():
            r=med[name,w]
            total=data[name,w,'total']
            cores=[data[name,w,label] for label in ('npu0','npu1')]
            result=dict(case=name,input=arm['input'],t=int(arm['t']),window=w,span_us=span)
            for l,k in (('a',ref),('b',name)):
                s=summary[k]
                read=lambda field:int(r[l+'_'+field])
                n=lambda field:int(total[l+'_'+field])
                for f in ('tiles','req','retry','rd_scheduled','wr_scheduled','inflight0','inflight1','retained0','retained1'):
                    require(n(f)==sum(int(c[l+'_'+f]) for c in cores),name,l,f)
                require(read('slots')>=read('grants')+read('gate_idle'))
                require(read('grants')==read('isp_new')+read('display_new')+n('req'),name,l,w)
                require(read('gate_idle')==(0 if l=='a' or w=='recovery' else int(arm['gate_idle'])))
                if w=='pause' and l=='b':require(n('req')==0)
                for i,c in enumerate(cores):
                    low,high=(int(c[l+'_gap_'+z+'_ps']) for z in ('lo','hi'))
                    require(0<=low<=high<=span*10**6,name,w,low,high)
                    if w=='full':
                        require(low==high==int(s['npu'+str(i)+'_max_gap_ps']))
                        require(c[l+'_tiles']==s['npu'+str(i)+'_tiles'])
                        require(c[l+'_req']==quality[k]['npu'+str(i)+'_requests'])
                if w=='full':
                    for col in ('slots','grants','isp_loss','display_loss','isp_delivered','display_delivered'):
                        require(read(col)==int(s[col]),k,col)
                if l=='a':
                    result.update(a_tiles=n('tiles'),a_req=n('req'))
                else:
                    result.update(b_tiles=n('tiles'),b_req=n('req'))
            for f in ('tiles','req','retry','rd_scheduled','wr_scheduled'):
                result['delta_'+f]=int(total['b_'+f])-int(total['a_'+f])
            for i,c in enumerate(cores):
                result['delta_tiles'+str(i)]=int(c['b_tiles'])-int(c['a_tiles'])
            for f in ('isp_delivered','display_delivered','isp_loss','display_loss','grants','gate_idle'):
                result['delta_'+f]=int(r['b_'+f])-int(r['a_'+f])
            if w=='full':
                result.update(delta_low=int(summary[name]['low_slices'])-int(summary[ref]['low_slices']),
                    b_max_gap_us=max(int(c['b_gap_hi_ps']) for c in cores)/10**6)
            else:result.update(delta_low='',b_max_gap_us='')
            outcome.append(result)
    emit('43B/真实暂停和恢复的代价.csv',outcome)
    print('Checked CPU progress masks, 72 device grants and 216 paired cost rows.')
    return outcome

def counterparts(rs,ps,same):
    actual=indexed(same,'case','w')
    original=indexed(load('43B/pulse_estimates.csv'),'case','w')
    core=indexed(rs,'case','w','cpu')
    bridge=[]
    samples=defaultdict(list)
    for p in ps:
        name,w=p['case'],p['w']
        tag=actual[name,w]
        r=original[name,str(w)]
        ev=core[name,w,p['chosen']]
        truth=core[name,w,p['oracle']]
        require(int(r['E_core'])==p['chosen'] and int(r['D_core'])==p['oracle'])
        for k,x in [('E',p['E']),('D',p['D']),('D_at_E',ev['D']),('E_at_D',truth['E']),
                    ('S_at_E',ev['S']),('L_at_D',truth['L']),('max_abs_error',abs(p['E']-p['D']))]:
            eq(x,r[k],1e-13)
        require(tag['actual_same']==r['same'])
        for ss,ph in it.product((p['input'],'all'),('all','transition' if tag['actual_cross_span'] else 'same')):
            samples[ss,w,ph,'core'].extend(core[name,w,i] for i in range(4))
            samples[ss,w,ph,'max_independent'].append(p)
            samples[ss,w,ph,'estimated_core'].append(ev)
        bridge.append(floatrow(dict(**p,actual_cross=tag['actual_cross_span'],E_same_core_as_D=int(ev['cpu']==truth['cpu']),
                   peak_error_pp=100*(p['E']-p['D']),chosen_error_pp=100*(p['E']-ev['D']),
                   maxD_minus_chosenD_pp=100*(p['D']-ev['D']),sham_selected=ev['S'],remaining_loss_selected=ev['post_residual'])))
    emit('43B/最大估计和被选核的实际收益.csv',bridge)
    measured=indexed(load('43B/confusion.csv'),'input','w','phase','method','threshold_pct')
    require(len(measured)==2*len(samples))
    for (s,w,ph,method),data in samples.items():
        for z in (5,10):
            a=metric(data,z)
            b=measured[s,str(w),ph,method,str(z)]
            for f in ('TP','FP','FN','TN'):require(a[f]==int(b[f.lower()]))
            require(a['n_used']==int(b['valid']) and a['missing']==int(b['missing']))
            eq(a['mae_pp'],100*float(b['mae']),1e-13)
            eq(a['max_abs_pp'],100*float(b['max_abs']),1e-13)
    pooled=[]
    for (width,cross),cases in sorted(group(bridge,'w','actual_cross').items()):
        v=[p for p in ps if p['w']==width and actual[p['case'],width]['actual_cross_span']==cross]
        for z in (5,10):
            pooled.append(dict(w=width,actual_cross=cross,same_core=sum(r['E_same_core_as_D'] for r in cases),
                chosen_mae_pp=sum(abs(x['chosen_error_pp']) for x in cases)/len(cases),**metric(v,z)))
    emit('43B/实测相位与最大值误差.csv',pooled)
    print('Recomputed pulse estimates',len(original),'classification rows',len(measured))

def service(summary):
    rows=[]
    services=indexed(load('43B/memory_counts.csv'),'case','direction')
    require(set(services)==set(it.product(summary,('read','write'))))
    for (name,rw),r in services.items():
        count=lambda k:int(r[k])
        n=count('scheduled')
        require(n==count('pending0')+count('ingress')-count('merged_or_forwarded')-count('pending1'))
        require(n==count('hit')+count('no_open')+count('different_open')>0)
        require(n*64==count('burst_bytes')>=count('useful_bytes')>0)
        c={k:int(v) for k,v in (s.rsplit(':',1) for s in r['source_scheduled'].split('|'))}
        require(sum(c.values())==n and all(x>=0 for x in c.values()))
        if summary[name]['kind']=='U':require(not any(z.startswith(('stream','npu')) for z in c))
        times=[count('entry_to_'+t) for t in ('selection','column','data_end')]
        require(0<=times[0]<=times[1]<=times[2])
        rows.append(dict(case=name,input=r['input'],direction=rw,scheduled=n,
           npu0=c.get('npu0',0),npu1=c.get('npu1',0),isp=c.get('stream0',0),display=c.get('stream1',0),
           shared_writeback=c.get('writebacks',0),different_open=count('different_open'),
           conflicts_per_thousand=1000*count('different_open')/n,mean_to_select_ns=times[0]/n/1000,
           mean_to_command_ns=times[1]/n/1000,mean_to_end_ns=times[2]/n/1000))
    emit('43B/控制器读写账本.csv',rows)
    print('Source, pending, scheduled and service time totals checked',len(rows))

def evaluate(rs,ps,g):
    same=verify_windows(rs,ps,g)
    counterparts(rs,ps,same)
    summary,prefix,quality=verify_runs(rs,ps,g)
    service(summary)
    out=verify_costs(summary,prefix,quality,g)
    return same,out
