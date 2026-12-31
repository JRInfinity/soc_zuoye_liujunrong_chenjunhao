"""Reconstruct gate budgets and last-residual timing from the desktop's pilot pulses."""
from checks import *
from statistics import mean,median
from dynamics import due
US=10**6
TIMES=tuple(range(500,10000,1000))
MODES={'none':(0,False),'n0-borrow':(1,True),'n1-borrow':(2,True),
       'n0-no-borrow':(1,False),'n1-no-borrow':(2,False),'both':(3,False)}
REMAINS=('inflight','retained','rd_pending','wr_pending','rd_column_left_ps',
         'wr_column_left_ps','rd_data_left_ps','wr_data_left_ps')

def exposure(t,n,period=24,warm=50000):
    a=warm+t*1000
    return (a+n*1000)//period-a//period,(period-a%period)*1000

def transition(worst):
    require(type(worst)==int and worst>=0)
    return max(2,1+(worst+US-1)//US)

def check_pulse(q):
    t=int(q['t_us'])
    mode=q['mode']
    moments=exposure(t,200)
    mask,borrow=MODES[mode]
    take=lambda k:int(q[k])
    require(int(q['resume_us'])==t+200 and take('enabled_mask')==mask and t in TIMES,mode,t)
    require(q['phase']==('compute' if t<5000 else 'stream'))
    require((take('slots'),take('first_slot_after_pause_ps'))==moments,q['case'],t,'slots',moments)
    n=take('slots');busy=take('grants')
    idle=take('natural_idle');stopped=take('gate_idle')
    require(busy+idle+stopped==n and min(busy,idle,stopped)>=0)
    c=[take('candidate'+str(i)) for i in range(2)]
    b=[take('blocked'+str(i)) for i in range(2)]
    r=[take('borrowed'+str(i)) for i in range(2)]
    granted=[take('npu'+str(i)+'_new') for i in range(2)]
    video=sum(take(d+'_new') for d in ('isp','display'))
    require(all(take('candidate_'+d)==take(d+'_new') for d in ('isp','display')),q['case'],t,'video')
    require(sum(c)+video+idle==n and sum(granted)+video==busy,mode,t)
    require(sum(b)==sum(r)+stopped and (borrow or not any(r)),mode,t)
    vals=[]
    for i in (0,1):
        g=lambda k:q[f'npu{i}_'+k]
        paused=bool(mask&(1<<i))
        require(b[i]==(c[i] if paused else 0) and r[i]<=b[1-i] and c[i]-b[i]+r[i]==granted[i],mode,t,i)
        if paused:require(not granted[i],mode,t,i,'new launch during pause')
        for z in ('start','end'):
            require(int(g('retained_'+z)) in (0,1) and 0<=int(g('inflight_'+z))<=8)
        require(int(g('retained_end'))-int(g('retained_start'))==int(g('rejected'))-int(g('retries')),mode,t,'retry')
        if not paused:
            require(g('censor')==g('drain_ps')=='')
            continue
        cens=int(g('censor'))
        require(cens in (0,1))
        d,rd,wr=map(lambda v:int(g(v)),('device_ps','rd_tail_ps','wr_tail_ps'))
        last=max(d,rd,wr)
        if not cens:
            require(last==int(g('drain_ps')) and 0<=last<=200*US)
            require(int(g('inflight_end'))==int(g('retained_end'))==0)
            require(int(g('queue_lo_ps'))<=last and int(g('queue_hi_ps'))>=int(g('queue_lo_ps')))
        else:require(g('drain_ps')=='')
        vals.append(dict(case=q['case'],mode=mode,t=t,device=i,phase=q['phase'],censored=cens,
            device_ps=d,rd_data_ps=rd,wr_data_ps=wr,queue_lo_ps=g('queue_lo_ps'),queue_hi_ps=g('queue_hi_ps'),
            residual_ps=last if not cens else '',extra_after_device_ps=last-d if not cens else '',
            tail_cause='|'.join(x for x,v in zip(('device','read_bus','write_bus'),(d,rd,wr)) if v==last and v)))
    return vals,dict(case=q['case'],mode=mode,t=t,phase=q['phase'],slots=n,n0=granted[0],n1=granted[1],video=video,
                     original_masked=sum(b),borrowed=sum(r),lost=stopped,natural=idle,
                     tiles0=take('npu0_complete_lifetime'),tiles1=take('npu1_complete_lifetime'))

def unpack(q):
    data={k:[int(x) for x in q[k].split('|')] for k in ('dt_us',)+REMAINS}
    n=int(q['samples'])
    require(all(len(v)==n for v in data.values()))
    axis=data['dt_us']
    require(axis[0]==0 and axis[-1]==200 and all(0<b-a<=(1 if a<20 else 5) for a,b in zip(axis,axis[1:])),q['case'])
    dev=q['device'];t=int(q['t_us'])
    for j,x in enumerate(axis):
        d={k:data[k][j] for k in REMAINS}
        require(min(d.values())>=0 and d['inflight']<=8 and d['retained']<=1)
        for rw in ('rd','wr'):
            require(d[rw+'_column_left_ps']<=d[rw+'_data_left_ps'])
        yield dict(t=t,device=int(dev[-1]),dt_us=x,**d,present=int(any(d.values())))

def dual_evidence(traces,records):
    idx=indexed(records,'mode','t','device')
    by=group(traces,'t','device')
    require(set(by)==set(it.product(TIMES,(0,1))))
    last=[];cens=0
    for (t,d),rows in by.items():
        z=idx['both',t,d]
        cens+=z['censored']
        observed=max((r['dt_us'] for r in rows if r['rd_pending'] or r['wr_pending']),default=0)
        require(observed*US==int(z['queue_lo_ps']),t,d)
        require(rows[-1]['present']==z['censored'],t,d)
        if z['censored']:continue
        end=z['residual_ps']
        last.append(end)
        for r in rows:
            elapsed=r['dt_us']*US
            require(not r['present'] or elapsed<=end,t,d,'late residual')
            for rw in ('rd','wr'):
                tail=r[rw+'_data_left_ps']
                if tail:require(elapsed+tail<=z[rw+'_data_ps'],t,d,rw)
    actual=load('43A/transition.csv')
    require(len(actual)==1)
    ref=actual[0]
    require([int(ref[x]) for x in ('dual_pulses','dual_source_pauses','censored','latest_measured_ps')]==
            [10,20,cens,max(last,default=0)])
    if cens:
        require(not ref['candidate_g_us'])
        return None
    g=transition(max(last))
    require(int(ref['candidate_g_us'])==g)
    return g

def branch_memory(totals,raw):
    by=group(raw,'case')
    refs=indexed(totals,'case')
    require(set(refs)==set(by))
    out=[]
    for k,items in by.items():
        s=refs[k]
        require(int(s['native_match'])==1 and int(s['segments'])*100==int(s['window_us']))
        conflicts=0
        for r in items:
            m=lambda f:int(r[f] or '0')
            h,c,o,n=map(m,('hit','different_open','no_open','scheduled'))
            require(n==h+c+o and min(h,c,o)>=0,r)
            require(m('ingress')+m('pending_start')==n+m('merged_or_forwarded')+m('pending_end'),r)
            require(m('entry_to_selection')<=m('entry_to_column')<=m('entry_to_data_end'))
            require(m('useful_bytes')<=m('burst_bytes')==64*n)
            conflicts+=c
            out.append(dict(case=k,source=r.get('requestor',r['category']),rw='R' if not m('direction') else 'W',
                       served=n,hits=h,closed=o,conflicts=c,conflict_1k=1000*c/n if n else '',
                       hit_1k=1000*h/n if n else '',to_select_ns=m('entry_to_selection')/n/1000 if n else '',
                       to_cmd_ns=m('entry_to_column')/n/1000 if n else '',pending_delta=m('pending_end')-m('pending_start'),
                       combined=m('merged_or_forwarded')))
        require(conflicts==int(s['total_row_conflicts']))
        for d,names in enumerate((('read_scheduled','rdq_forwarded','rd_queue_end'),
                                  ('write_scheduled','wrq_merged','wr_queue_end'))):
            sel=[r for r in items if int(r['direction'])==d]
            require([int(s[u]) for u in names]==[sum(int(r[f] or '0') for r in sel)
                       for f in ('scheduled','merged_or_forwarded','pending_end')])
    return out

def audit_phase(rows):
    indexed(rows,'case')
    for r in rows:
        a,b,s,h=[int(r[k]) for k in ('start','end','first_slot','owner_phase_us')]
        require(a==25_000*US and b>a and s in (0,a+16000),r)
        require(int(r['actual_marks'])==2*((b-a+h*US-1)//(h*US)),r)
        require(0<=int(r['max_mark_error_ps'])<100*US)
        for k in ('original_config_match','absolute_edges_verified','phase_markers_verified'):require(r[k]=='1',r,k)

def audit_runs(counts):
    clocks=load('43A/phase_driver.csv')
    audit_phase(clocks)
    summary=indexed(load('43A/summary_compact.csv'),'case')
    attempts=indexed(load('43A/attempts.csv'),'case')
    require(set(summary)==set(attempts)==set(indexed(clocks,'case')) and len(summary)==15)
    for q in attempts.values():require(q['archive']=='verified' and q['accepted']=='1' and q['exit']=='0')
    req=indexed(load('43A/requestor_unique.csv'),'id')
    require(len(req)==23)
    refs=indexed(load('41/summary.csv'),'case')
    link=indexed(load('43A/regression.csv'),'case')
    for k,z in link.items():
        old=refs[z['reference']]
        require(int(z['original_slices_matched'])*100==int(z['window_us']))
        if int(z['window_us'])==40000:
            require(z['native_keys_compared']=='207')
            for f in ('slots','grants','isp_loss','display_loss','isp_due','display_due','npu0_tiles','npu1_tiles',
                      'cpu0_inst','cpu1_inst','cpu2_inst','cpu3_inst'):
                require(summary[k][f]==old[f],k,f)
    for z in load('43A/prefix_proof.csv'):
        require([int(z[f]) for f in ('snapshots','through_us','all_native_and_probe_equal')]==[6,500,1])
    costs=group(counts,'case')
    for k,z in summary.items():
        u=int(z['window_us'])
        pure=z['kind']=='baseline'
        for check in ('grant_retry_inflight','mem_queue_continuity','tile_boundary','same_cpu_clock'):
            require(z[check]=='1',k,check)
        require(int(z['fine_snapshots'])-1==int(z['intervals_checked']) and int(z['native_memory_segments'])*100==u)
        require(all(int(z[f'cpu{i}_cycles'])==1000*u for i in range(4)))
        for v in ('isp','display'):
            require(int(z[v+'_due'])==(0 if pure else due(75,v,u)),k,v)
            require(int(z[v+'_delivered'])+int(z[v+'_loss'])==int(z[v+'_due']))
        for v in ('npu0','npu1'):
            require(int(z[v+'_requests'])==20*int(z[v+'_tiles'])+int(z[v+'_unfinished_delta']))
        require(sum(int(z[d+'_requests']) for d in ('npu0','npu1','isp','display'))==int(z['grants']))
        require(int(z['grants'])+int(z['gate_idle'])+int(z['natural_idle'])==int(z['slots']))
        if k in costs:
            pulses=costs[k]
            require(len(pulses)==10)
            require(sum(v['lost'] for v in pulses)==int(z['gate_idle']))
            require(sum(v['borrowed'] for v in pulses)==int(z['borrowed0'])+int(z['borrowed1']))
            require(sum(v['original_masked'] for v in pulses)==int(z['blocked0'])+int(z['blocked1']))
    rows=[]
    for q in load('43A/quality_compact.csv'):
        k=q['case']
        s=summary[k]
        b=summary['pulse-cpu-only'] if s['kind']=='pulse' else refs[q['base_case']]
        ratios=[];passes=True
        for i in range(4):
            x,y=(int(z[f'cpu{i}_inst']) for z in (s,b))
            require(y>0 and s[f'cpu{i}_cycles']==b[f'cpu{i}_cycles'])
            eq(x/y,q[f'cpu{i}_ipc_ratio'])
            ratios.append(x/y);passes&=(10*x>=9*y)
        passes&=(int(s['isp_loss'])==int(s['display_loss'])==0)
        require(int(q['joint_pass'])==passes and int(q['short_target'])==int(int(q['low_slices'])*1000<=int(q['window_us'])))
        rows.append(dict(case=k,mode=s['mode'],window_us=int(q['window_us']),rmin=min(ratios),worst=ratios.index(min(ratios)),
                low=int(q['low_slices']),primary=int(passes),target=int(passes and q['short_target']=='1'),
                tiles0=int(s['npu0_tiles']),tiles1=int(s['npu1_tiles']),tiles=int(s['npu0_tiles'])+int(s['npu1_tiles']),
                blocked=int(s['blocked0'])+int(s['blocked1']),borrow=int(s['borrowed0'])+int(s['borrowed1']),
                gated=int(s['gate_idle']),grants=int(s['grants']),gap=max(int(s[f'npu{i}_max_gap_ps']) for i in (0,1))/US))
    emit('43A/脉冲和回归结果.csv',rows)

def generate():
    pulses=load('43A/pulse.csv')
    require(len(pulses)==60 and len(indexed(pulses,'mode','t_us'))==60)
    events=[];counts=[]
    for q in pulses:
        full,summary=check_pulse(q)
        events.extend(full)
        counts.append(summary)
    require(len(events)==60)
    audit_runs(counts)
    traces=[r for q in load('43A/dual_drain_trace.csv') for r in unpack(q)]
    g=dual_evidence(traces,events)
    emit('43A/暂停和残留.csv',events)
    emit('43A/掩码机会守恒.csv',counts)
    emit('43A/双停排空逐时刻.csv',traces)
    mem=branch_memory(load('43A/memory_audit.csv'),load('43A/row_groups.csv'))
    emit('43A/分组行状态与排队.csv',mem)
    print('4.3A verified',len(counts),'pulses,',len(traces),'dual snapshots and',len(mem),'memory totals. Guard',g,'us.')
    return g,events,counts,traces

def tests():
    require([transition(x) for x in (0,1,999999,1000000,1000001,2000000)]==[2,2,2,2,3,3])
    for t in TIMES:
        n,x=exposure(t,200)
        require(n in (8333,8334) and x in (8000,16000,24000))
        require(x+24000*(n-1)<=200*US<x+24000*n)
if __name__=='__main__':tests()
