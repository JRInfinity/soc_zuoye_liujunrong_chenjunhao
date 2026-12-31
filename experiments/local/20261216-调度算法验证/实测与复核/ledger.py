"""Physical checks on per-device DMA credits, response balance, workload timing and run provenance."""
import re
from datetime import datetime
from checks import *
from dynamics import *

def run_ledger(name,required_count,failed=False):
    rows=load(name)
    indexed(rows,'run')
    require(len(rows)==required_count,name)
    for r in rows:
        require(bool(int(r['exit_code']))==failed and int(r['accepted'])==int(not failed),r['run'])
        require(datetime.fromisoformat(r['started'])<=datetime.fromisoformat(r['ended']),r['run'])
        if failed:continue
        for field in ('stats.txt','simulation.log','config.ini','run.json','command.txt'):
            require(int(r[field+'_bytes'])>0 and re.fullmatch('[a-f0-9]{64}',r[field+'_sha256']),r['run'],field)
    return rows

def balance(r,c):
    name=r['case']
    require(name==c['case'])
    for k in ('slots','grants'):require(r[k]==c[k],name,k)
    require(int(c['slots'])-int(c['grants'])==int(c['idle'])>=0,name)
    if r['mode']=='cpu-only':return []
    for j in range(4):eq(c[f'cpu{j}_ratio'],r[f'cpu{j}_ratio'])
    total=0;credit=0
    records=[]
    for d in ('npu0','npu1','isp','display'):
        get=lambda f:int(c[d+'_'+f])
        pending=get('retain_end')-get('retain_start')
        live=get('inflight_end')-get('inflight_start')
        attempts=get('requests')+get('retries')
        require(min(get(f) for f in ('requests','retries','rejected','returned','accepted','retain_start','retain_end',
                                       'inflight_start','inflight_end'))>=0,name,d)
        require(attempts==get('accepted')+get('rejected') and
                get('requests')-get('accepted')==pending and get('accepted')-get('returned')==live,name,d,'endpoints')
        require(max(get('retain_start'),get('retain_end'))<=1 and max(get('inflight_start'),get('inflight_end'))<=8,name,d)
        total+=get('requests')
        rec=dict(case=name,device=d,issued=get('requests'),retries=get('retries'),accepted=get('accepted'),
                 responses=get('returned'),retained_delta=pending,inflight_delta=live,tiles='',unfinished='')
        if d.startswith('npu'):
            n=get('tiles')
            extra=get('unfinished_credit_delta')
            require(n==int(r[d+'_tiles']),name,d)
            require(20*n+extra==get('requests') and extra==get('input_credit_delta')+get('output_credit_delta'),name,d,'block')
            require(get('output_credit_delta')==get('output_credits_end')-get('output_credits_start'),name,d,'partial output')
            require((get('input_credit_delta')-get('input_partial_delta'))%4==0,name,d,'partial input')
            credit+=extra
            rec.update(tiles=n,unfinished=extra)
        records.append(rec)
    require(credit==int(c['npu_credit_delta']) and total==int(r['grants']),name)
    return records

def audit41():
    runs=run_ledger('41/main_receipts.csv',24)
    ancillary=run_ledger('41/calibration_receipt.csv',1)+run_ledger('41/probe_receipts.csv',3)
    failed=run_ledger('41/failed_receipts.csv',4,True)
    require({r['case'] for r in failed}=={r['case'] for r in ancillary})
    require({r['attempt'] for r in failed}=={'attempt-01'} and {r['attempt'] for r in ancillary}=={'attempt-02'})
    indexed(runs+ancillary+failed,'run')
    summary=indexed(load('41/summary.csv'),'case')
    c=indexed(load('41/conservation.csv'),'case')
    switches=indexed(load('41/switch_groups.csv'),'case')
    require(set(c)==set(summary)==set(switches)==set(indexed(runs,'case')))
    records=[]
    for q in runs:
        k=q['case']
        r=summary[k]
        s=switches[k]
        require(q['run']==r['run']==s['run'] and r['mode']==q['mode']==s['mode'] and q['slices']=='400',k)
        records.extend(balance(r,c[k]))
        w=int(r['phase_us'])*10**6
        require(int(s['transitions'])*w==40_000_000_000 and int(s['first_target'])==int(r['roi_start_ps']) and
                int(s['last_target'])+w==int(r['roi_end_ps']),k,'timing targets')
        for f in ('max_switch_error_ps','max_switch_skew_ps','max_switch_delta_vs_baseline_ps'):
            require(s[f]==r[f],k,f)
        for pos in ('first','last'):
            t=int(s[pos+'_target'])
            a,b=(int(s[pos+'_cpu'+str(i)]) for i in (1,3))
            require(0<=min(a,b)-t<=max(a,b)-t<=int(s['max_switch_error_ps']) and
                    abs(a-b)<=int(s['max_switch_skew_ps']),k,'marker')
    emit('41/请求守恒复算.csv',records)
    old=load('41/regression_audit.csv')
    require(len(old)==1 and [int(old[0][k]) for k in
        ('slices','keys','matches','npu0_tiles','npu1_tiles','isp_loss','display_loss','slots','grants')]==
        [340,207,1,4914,4824,0,0,690409,690382])
    calibration=load('41/calibration.csv')
    phases=group(load('41/calibration_phase.csv'),'cpu')
    out=[]
    for z in calibration:
        cpu=z['cpu']
        require(len(phases[cpu])==2)
        for k in ('misses','wait_ticks'):
            require(sum(int(r[k]) for r in phases[cpu])==int(z[k]),cpu,k)
        average=int(z['wait_ticks'])/int(z['misses'])
        eq(z['mean_wait_ps'],average)
        for r in phases[cpu]:
            n=int(r['misses'])
            v=int(r['wait_ticks'])/n if n else None
            require(int(r['slices'])==50 and int(r['cycles'])==5_000_000)
            out.append(dict(cpu=cpu,state=r['state'],misses=n,missing=int(r['zero_miss_slices']),wait_ps=int(r['wait_ticks']),
                            phase_ns=v/1000 if v is not None else '',reference_ns=average/1000,
                            ratio=v/average if v is not None else ''))
    emit('41/混合校准分状态偏差.csv',out)
    print('4.1 receipts',len(runs+ancillary+failed),'device balances',len(records),'phase and calibration checks passed.')
def audit42d(T):
    attempts=indexed(load('42D/main_receipts.csv')+load('42D/regression_receipt.csv'),'case')
    argv=indexed(load('42D/argv_audit.csv'),'case')
    summary=indexed(load('42D/summary.csv'),'case')
    quality=indexed(load('42D/quality_audit.csv'),'case')
    severe=indexed(load('42D/severe_summary.csv'),'case')
    require(len(attempts)==29 and set(attempts)==set(argv))
    require(set(summary)==set(quality)==set(attempts)-{'regression-p500-c2'})
    require(len(severe)==24 and set(severe)=={k for k,v in summary.items() if v['mode']!='cpu-only'})
    for r in load('42D/baseline_audit.csv'):
        require([int(r[k]) for k in ('slices_checked','cpu_keys','different_values','markers_identical','paired_to_new_base')]==[400,16,0,1,1],r)
    for k,v in attempts.items():
        require(v['exit_code']=='0' and v['accepted']=='1' and int(v['stats_bytes'])>0,k)
        require(datetime.fromisoformat(v['started'])<=datetime.fromisoformat(v['ended']),k)
        for name in v:
            if name.endswith('_sha256'):require(re.fullmatch('[a-f0-9]{64}',v[name]),k,name)
        a=argv[k]
        mode=a['mode']
        s=int(a['sample_us'])
        require(a['mode']==v['mode'] and a['phase_us']==v['phase_us'] and a['sample_us']==v['sample_us'],k)
        require([int(a[q]) for q in ('initial','pmax','roi_ticks','warmup_ticks','last_effective_argv_matches')]==
            [24,68,40_000_000_000,50_000_000,1],k)
        require(int(a['snapshots'])==(800 if s==50 else 400),k)
        require(int(a['decision_count'])==(0 if mode=='cpu-only' else 40000//s),k)
        if mode.startswith('c3'):
            require(float(a['severe_threshold'])==(1.3 if mode=='c3ref' else T),k)
            require(int(a['step'])==(4 if mode=='c3p4' else 8) and int(a['min_misses'])==(32 if mode=='c3guard' else 0),k)
        if k not in summary:continue
        z=quality[k]
        require(z['low_slices']==summary[k]['low_slices'] and int(z['roi_100us'])==400,k)
        require(all(z[f]=='1' for f in ('exact_ipc','stats_sum_ok','deadlines_ok','transport_ok','layout_ok','thresholds_ok')),k)
        if k in severe:
            require(int(z['decisions'])==40000//s and z['quality_pass']==summary[k]['quality_pass'],k)
    lines=[q for f in ('决策复算','变周期动作') for q in load(OUT/('42D/'+f+'.csv'))]
    groups=group(lines,'case')
    require(set(groups)==set(severe) and len(lines)==10800)
    report=[]
    for k,events in groups.items():
        a=severe[k]
        e=events[:-1]
        fs=[r for r in e if r['kind']=='fast']
        cross=sum(r['level']=='S' for r in e)
        require(len(e)==int(a['actionable']) and len(fs)==int(a['severe_eligible']),k)
        require(sum(int(r['fast_effect']) for r in e)==int(a['severe_changed_vs_c2']),k,'extra move')
        require(sum(int(r['wait_skipped']) for r in e)==int(a['severe_advanced_while_c2_waits']),k,'skip')
        require(sum(int(r['sample_guard_blocked']) for r in e)==int(a['guard_rejected']),k)
        require(sum(int(r['fast_free']) for r in e)==int(a['severe_applied']),k,'applied')
        require(int(events[-1]['p'])==int(a['last_period']) and int(events[-1]['requested'])==int(a['last_next']),k)
        report.append(dict(case=k,observed=len(events),usable=len(e),above_level=cross,fast=len(fs),
                       actual=len([r for r in fs if int(r['executed'])>0]),
                       changed_vs_local_c2=sum(int(r['fast_effect']) for r in e),skipped=sum(int(r['wait_skipped']) for r in e),
                       turns=flips([int(r['p']) for r in events])['reverse'],absent=int(a['zero_core_samples']),
                       no_miss_positive_wait=int(a['zero_count_positive_wait'])))
    rec=[]
    for c in load('42D/conservation.csv'):rec.extend(balance(summary[c['case']],c))
    require(len(rec)==96)
    emit('42D/请求守恒复算.csv',rec)
    emit('42D/快速分支生效复算.csv',report)
    print('4.2D verified 29 successful receipts, 96 source balances and 10800 feedback decisions.')

def audit_clock42v():
    baselines=indexed(load('42V/calibration.csv'),'seed','cpu')
    parts=group(load('42V/calibration_phase.csv'),'seed','cpu')
    require(set(parts)==set(baselines) and len(parts)==8)
    for key,rs in parts.items():
        require(set(indexed(rs,'nominal_state'))=={'compute','stream'})
        for field in ('misses','wait_ps'):
            require(sum(int(r[field]) for r in rs)==int(baselines[key][field]),key,field,'mismatch')
        for r in rs:
            require(int(r['samples'])==50)
            n,v=int(r['misses']),int(r['wait_ps'])
            if n:require(v/n==float(r['mean_wait_ps']))
            else:require(not v and not r['mean_wait_ps'])
    ref=indexed(load('41/summary.csv'),'case')['p500-c2']
    tests=indexed(load('42V/regression_audit.csv'),'against')
    require(set(tests)=={'4.1','4.2D'})
    for q in tests.values():
        require([int(q[k]) for k in ('segments','integer_keys','actions_match','markers_match','endpoints_match','config_match')]==[400,212,1,1,1,1])
        for key,field in (('slots','slots'),('npu0','npu0_tiles'),('npu1','npu1_tiles'),('isp_loss','isp_loss'),('display_loss','display_loss')):
            require(q[key]==ref[field],key)
    probes=load('42V/preflight_clocks.csv')
    require(len(probes)==8)
    for z in probes:
        n=int(z['nominal_compute_ps'])+int(z['nominal_stream_ps'])
        require(n==int(z['actual_compute_ps'])+int(z['actual_stream_ps'])+int(z['entry_wait_ps']))
        require(int(z['first_compute_ps'])==25_000_000_000+int(z['entry_wait_ps']))
        expected=5000 if z['layout']=='calibration' else 300 if z['layout']=='A' and z['cpu']=='3' else 50
        e=int(z['first_stream_ps'])-25_000_000_000-expected*1_000_000
        require(0<=e<=int(z['max_error_ps'])<100_000_000,z['case'],z['cpu'],e)
    for z in load('42V/baseline_negative_control.csv'):
        require(z['dma_zero']=='1' and re.fullmatch('[0-9a-f]{64}',z['switches_sha256']))
    print('4.2V calibration partitions, switch clocks and 400 regression samples confirmed.')

def audit42v(results):
    audit_clock42v()
    runs=load('42V/startup_ledger.csv')
    indexed(runs,'case','attempt')
    accepted=indexed((r for r in runs if r['accepted']=='1'),'case')
    require(len(accepted)==87,'incorrect planned population',len(accepted))
    for k,r in accepted.items():
        require(r['exit_code']=='0' and datetime.fromisoformat(r['started'])<=datetime.fromisoformat(r['ended']),k)
        require(re.fullmatch('[a-f0-9]{64}',r['command_sha256']),k,'command')
        if r['kind']!='seed-probe':
            require(re.fullmatch('[a-f0-9]{64}',r['stats_sha256']) and int(r['stats_bytes'])>0,k,'stats')
    source=indexed(load('42V/summary.csv'),'case')
    for k,v in source.items():
        require(k in accepted and v['run'].endswith('/'+accepted[k]['attempt']),k)
        require(v['calibration']=='cal-'+v['seed'],k,'calibration')
        b=source[v['base_case']]
        require((b['seed'],b['layout'],b['hz'])==(v['seed'],v['layout'],v['hz']),k,'input mismatch')
        require(int(v['phase_us'])==500,k)
    calibration=indexed(load('42V/calibration.csv'),'seed','cpu')
    require(len(calibration)==8)
    for (s,c),a in calibration.items():
        require(a['stats_sha256']==accepted['cal-'+s]['stats_sha256'],s,c)
        require(int(a['misses'])>0 and int(a['wait_ps'])/int(a['misses'])==float(a['mean_wait_ps']),s,c)
    ctrls=indexed(load('42V/baseline_negative_control.csv'),'seed','layout')
    require(len(ctrls)==4)
    for (s,layout),r in ctrls.items():
        require([int(r[z]) for z in ('snapshots','cpu_fields','compared_values','different')]==[400,16,6400,0],s,layout)
        for h in ('75','90'):
            b=source[r['reference'+h]]
            require([b[q] for q in ('mode','seed','layout','hz')]==['cpu-only',s,layout,h])
    ct=indexed(load('42V/condition_quality.csv'),'seed','layout','hz')
    clocks=indexed(load('42V/condition_clocks.csv'),'seed','layout','hz')
    outcomes=indexed(results,'case')
    require(len(ct)==len(clocks)==8)
    for condition,items in group(source.values(),'seed','layout','hz').items():
        v=ct[condition]
        clock=clocks[condition]
        modes=[outcomes[r['case']] for r in items if r['mode']!='cpu-only']
        require(len(items)==int(v['conditions'])==int(v['audits'])==10 and len(modes)==int(v['mixed'])==9)
        for flag,count,method in [('primary','joint_pass','joint_modes'),('target','both','both_modes')]:
            names={r['mode'] for r in modes if r[flag]}
            require(len(names)==int(v[count]) and names==set(filter(None,v[method].split('|'))),condition,count)
        require([int(clock[q]) for q in ('cases','marks_per_cpu','target_roi_ps','cpu1_first_target_us','cpu3_first_target_us')]==
             [10,81,25_000_000_000,50,50 if condition[1]=='S' else 300],condition)
        require(int(clock['max_error_ps'])==max(int(r['max_switch_error_ps']) for r in items))
        require(int(clock['max_base_delta_ps'])==max(int(r['max_switch_delta_vs_baseline_ps']) for r in items))
    series=group(results,'mode')
    for q in load('42V/policy_quality.csv'):
        r=series[q['mode']]
        require([int(q[f]) for f in ('coordinates','joint','low_goal','both','max_low_slices','npu_tiles_all_eight','slots_all_eight')]==
                [len(r),sum(z['primary'] for z in r),sum(z['low']<=40 for z in r),sum(z['target'] for z in r),
                    max(z['low'] for z in r),sum(z['tiles'] for z in r),sum(z['slots'] for z in r)])
        eq(q['min_cpu_ratio'],min(v['rmin'] for v in r))
    coord=indexed(results,'condition','mode')
    for g in load('42V/paired_quality.csv'):
        members=[(coord[c,g['mode']],coord[c,g['reference_mode']]) for c in sorted(set(r['condition'] for r in results))]
        n=sum(v['primary'] and not u['primary'] for v,u in members)
        m=sum(u['primary'] and not v['primary'] for v,u in members)
        both=[(v,u) for v,u in members if v['primary'] and u['primary']]
        require([int(g[z]) for z in ('coords','both_pass','candidate_only','reference_only','neither_pass','same_slots',
                  'paired_delta_blocks','paired_delta_low_slices')]==[len(members),len(both),n,m,len(members)-len(both)-n-m,
                 sum(v['slots']==u['slots'] for v,u in members),sum(v['tiles']-u['tiles'] for v,u in both),
                 sum(v['low']-u['low'] for v,u in both)],g)
        require(set(g['pair_population'].split('|'))=={v['condition'].replace('-','') for v,u in both})
    print('4.2V verified 87 accepted receipts, 4 pairs of 6400 fields, 8 combinations and paired totals.')

if __name__=='__main__':audit41()
