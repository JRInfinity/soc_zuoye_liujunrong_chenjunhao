"""SOC55 offline readout. Nothing from this file is imported by a simulation."""
from base_scores import *
from native_support import open_raw
from archive_io import now
import itertools,statistics

def streak(rows):
    return max((len(list(g)) for v,g in groupby(rows,lambda r:r['low']) if v),default=0)
def timeabs(v):
    return round((int(v)-EPOCH)/US,6) if v!='' else ''
def scope(c):return 'B' if c.group=='R' else c.group
def transform(c,cache):
    global EPOCH
    EPOCH=c.epoch_ms*1000*US
    case=c.name;u=c.role=='U'
    a=output(c);p=official(c);base=next(x for x in all_cases() if x.input==c.input and x.role=='U')
    out,low=score(c,base)
    out.update(scenario=c.layout,role=c.role,group=scope(c),block_us=c.block if c.mode in ONLINE else 0)
    info=load(a/'audit.json')
    out.update({k:info[k] for k in ['gate_windows','changes','windows_blocked','highs','pulses','rejected','exposure','recoveries']})
    src=csv_rows(a/'service.csv')
    eff=csv_rows(a/'execution.csv')
    metrics=csv_rows(a/'paired_100us.csv')
    orig=read(c)
    if c.input not in cache:cache[c.input]=read(base)
    comp=cache[c.input]
    marks=csv_rows(a/'chain_checks.csv')
    mm=[int(m['t0_ps']) for m in marks]
    bounds=[EPOCH,*mm,EPOCH+40000*US]
    q=SCENES.get(c.layout)
    states=[q[0],q[1],q[0]] if q else [c.layout]
    assert len(mm)==len(states)-1
    out.update(version=c.version,epoch_ms=c.epoch_ms,seed=c.seed,first1_us=c.first1_us,first3_us=c.first3_us,
               cpu0_ipc=out['cpu0_inst']/out['cpu0_cycles'],cpu0_u_ipc=out['base_cpu0_inst']/out['base_cpu0_cycles'],
               targets_per_ki=1000*info['cpu0_targets']/out['cpu0_inst'],source='old55' if c.group=='R' else 'new')
    rel={}
    with open_raw(p,'first_release.jsonl') as f:
        for row in f:
            start,b,e=json.loads(row);target=(e[0]-EPOCH-1)//(20*US)%2
            assert b[1]==0 and e[1]==0 and b[4]==e[0] and e[6]==b[6]+1 and e[7]==b[7]+1
            assert e[10+target]==b[10+target]+1 and e[18+target]==b[18+target]+1
            assert (e[0]-EPOCH-1)%(20*US)<4*US and e[0]>EPOCH+start*US
            assert start not in rel
            rel[start]=(e[0],target)
    arr=[];ch=[];trans=[];regs=[]
    g0=0;cycles=0
    for j,(r,f,b) in enumerate(zip(metrics,eff,src,strict=True),1):
        assert int(r['slice'])==int(f['slice'])==int(b['j'])==j
        gate=int(f['gate']);at=int(f['decision_tick'])
        assert at==EPOCH+(j-1)*100*US
        end=at+100*US;z=sum(end>t for t in mm)
        act=states[z]
        mark=int(any(at<t<=end for t in mm))
        pval=float(F(f['P'])) if f['P'] else ''
        high_p=int(F(f['P'])>F(17,20)) if f['P'] else ''
        want=int(act!='B') if q else None
        if gate!=g0:
            hit,who=(f['first_block_tick'],f['first_block_npu']) if gate else rel.get(100*(j-1),('',''))
            # An entire ON window can carry only video in each of its masked slots.
            # Keep searching on this real trajectory until the gate turns off.
            if gate and hit=='':
                for pending in eff[j:]:
                    if int(pending['gate'])==0:break
                    if pending['first_block_tick']:
                        hit,who=pending['first_block_tick'],pending['first_block_npu']
                        break
            ch.append(dict(case=case,j=j,decision_ps=at,decision_us=(j-1)*100,gate=gate,P=f['P'],
                effect_ps=int(hit) if hit!='' else '',effect_us=timeabs(hit),npu=who))
        g0=gate
        arr.append(dict(case=case,scenario=c.layout,role=c.role,j=j,begin_us=(j-1)*100,end_us=j*100,phase=z+1,state=act,
                  has_marker=mark,mixed=int(any(at<t<end for t in mm)),c0_b0=int(b['b0']),c0_b1=int(b['b1']),c0_total=int(b['total']),
                  P=pval,P_exact=f['P'],P_high=high_p,S_exact=f['S'],S_high=int(f['high']),gate=gate,period=int(f['period']),
                  slow=int(f['pulse']),blocked=int(f['blocked']),invalid=int(j>=6 and not f['P']),
                  misaligned=int(gate!=want) if not u and q else '',slots=int(f['slots']),grants=int(f['grants']),
                  npu0_grants=int(f['npu0']),npu1_grants=int(f['npu1']),video=int(f['isp'])+int(f['display']),
                  **{f'ipc{i}':r[f'cpu{i}_ratio'] for i in range(4)},low=int(r['low']),mask=r['mask'],
                  tiles0=int(r['npu0']),tiles1=int(r['npu1']),first_block_ps=f['first_block_tick']))
        row=arr[-1]
        row.update(slice=j, pulse=int(f['pulse']), P=f['P'], P_float=pval, S=f['S'], npu0=int(r['npu0']), npu1=int(r['npu1']),
              isp_loss=int(r['isp_loss']), display_loss=int(r['display_loss']),npu0_requests=int(f['npu0']),npu1_requests=int(f['npu1']),
              **{prefix+f'cpu{i}_{field}':mat[j-1][f'cpu{i}_{field}'] for i in range(4) for field in ('inst','cycles') for prefix,mat in [('',orig),('base_',comp)]})
        row.update(**{k:orig[j-1][k] for k in orig[j-1] if k.endswith(('_targets','_ticks'))})
    hot=[v for v in arr if v['state'] in ('H0','H1')]
    out.update(hot_low=sum(v['low'] for v in hot),hot_n=len(hot),hot_gated=sum(v['gate'] for v in hot),hot_longest=max([streak(g) for phase,g in groupby(hot,key=lambda w:w['phase'])],default=0),
        hot_gate_us=sum(max(0,min(bounds[v['phase']],EPOCH+v['end_us']*US)-max(bounds[v['phase']-1],EPOCH+v['begin_us']*US)) for v in hot if v['gate'])/US,
        c0_data=sum(o['c0_total'] for o in arr),c0_b0=sum(o['c0_b0'] for o in arr),c0_b1=sum(o['c0_b1'] for o in arr))
    if q:
        out['hot_gate_us']=sum(max(0,min(bounds[i+1],EPOCH+v['end_us']*US)-max(bounds[i],EPOCH+v['begin_us']*US)) for v in arr if v['gate'] for i,st in enumerate(states) if st!='B')/US
    assert len(arr)==400 and len(ch)==out['changes']
    out.update(opens=sum(r['gate'] for r in ch),closes=sum(1-r['gate'] for r in ch),P_high=sum(r['P_high'] or 0 for r in arr),
       missing=sum(r['invalid'] for r in arr),wrong_windows=sum(int(r['misaligned'] or 0) for r in arr) if not u and q else '',
       gate_time_us=out['gate_windows']*100,mask_us=out['mask0_us']+out['mask1_us'])
    assert out['gate_time_us']==5*out['mask_us'] and out['longest_low_slices']==streak(arr)
    for i,state in enumerate(states):
        sub=[x for x in arr if x['phase']==i+1]
        assert sub
        active=(state!='B')
        for seg,values in [('all',sub),('head10',sub[:10]),('stable',sub[10:]),('pure',[x for x in sub if not x['mixed']])]:
            ids=[x['j']-1 for x in values]
            vals=[]
            for cpu in range(4):
                def agg(mat,k):return sum(mat[ix][f'cpu{cpu}_'+k] for ix in ids)
                vals.append(float(F(agg(orig,'inst')*agg(comp,'cycles'),agg(orig,'cycles')*agg(comp,'inst'))))
            regs.append(dict(case=case,group=scope(c),scenario=c.layout,role=c.role,phase=i+1,state=state,area=seg,
               first_j=ids[0]+1,last_j=ids[-1]+1,n=len(values),marker_mix=sum(x['mixed'] for x in values),low=sum(x['low'] for x in values),
               longest=streak(values),minimum=min(vals),**{'ratio'+str(i):v for i,v in enumerate(vals)},
               **{k:sum(x[k] for x in values) for k in ['tiles0','tiles1','c0_b0','c0_b1','slots','grants','blocked','gate','slow']}))
        if i==0:continue
        left,right=bounds[i:i+2];m=marks[i-1];t1=t2=t3='';who=''
        changes=[r for r in ch if left<=r['decision_ps']<right]
        already=arr[(left-EPOCH-1)//(100*US)]['gate']
        if state==states[i-1]:status='same'
        elif u:status='U'
        elif already==active:status='already'
        elif c.role in ('F40','F42','RR40','Once40'):status='locked'
        else:
            flip=next((r for r in changes if r['gate']==active),None)
            if flip:
                t1=flip['decision_ps']
                limit=min([r['decision_ps'] for r in changes if r['decision_ps']>t1]+[right])
                if flip['effect_ps']!='' and t1<flip['effect_ps']<limit:
                    t2=flip['effect_ps'];who=flip['npu'];status='effect'
                else:status='no_effect'
            else:status='missed'
        firstlow=next((o for o,x in enumerate(sub) if x['low']),None)
        recovery='U' if u else 'no_low'
        if firstlow!=None:
            recovery='unrecovered'
            for index in range(firstlow+3,len(sub)):
                if not any(x['low'] for x in sub[index-2:index+1]):
                    t3=EPOCH+sub[index]['end_us']*US;recovery='recovered';break
        trans.append(dict(case=case,scenario=c.layout,role=c.role,event=i,from_state=states[i-1],to_state=state,
             target_us=timeabs(m['target_ps']),t0_us=timeabs(left),t1_us=timeabs(t1),t2_us=timeabs(t2),t3_us=timeabs(t3),
             first_service_us=timeabs(m['first_select']),gate_status=status,recovery=recovery,entry_gate=already,
             first_low_j=sub[firstlow]['j'] if firstlow!=None else '',first_npu=who,changes=len(changes),wrong_changes=sum(x['gate']!=active for x in changes),
             delay_us=(left-int(m['target_ps']))/US,detect_us=(t1-left)/US if t1 else '',effect_us=(t2-t1)/US if t2 else '',
             recovery_us=(t3-left)/US if t3 else '',marker_window=(left-EPOCH-1)//(100*US)+1,first10_low=sum(x['low'] for x in sub[:10]),
             stable_low=sum(x['low'] for x in sub[10:]),phase_low=sum(x['low'] for x in sub),phase_longest=streak(sub),
             **{k:m[k] for k in ['t0_ps','first_select','first_entry','first_command','first_ready','first_pa','first_idx','bank','row','previous_select','last_old_ready','queued_before','service_tail','last_old_after','old_selected_after']}))
    for tx in trans:
        tx.update(early_recovery=int(tx['t3_us']<tx['t2_us']) if tx['t3_us']!='' and tx['t2_us']!='' else '',
                  total_effect_us=round(tx['t2_us']-tx['t0_us'],6) if tx['t2_us']!='' else '')
    sc=load(a/'service_receipt.json')
    r=load(p/'run.json')
    prep=dict(case=case,init_marks_ps='|'.join(map(str,r['workbegin_ticks'])),ready_ps=r['workbegin'],lead_to_warmup_us=(r['dma_launch_tick']-r['workbegin'])/US,
              pre_chain0=sc['init'].get('0',0),pre_chain1=sc['init'].get('1',0),pre_other=sc['init'].get('-1',0),records=sc['raw_records'],chain_sha=load(p/'mapping.json')['cpu_map_sha256'])
    assert prep['lead_to_warmup_us']>0
    return out,low,arr,ch,trans,regs,prep
