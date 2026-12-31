"""Crosswalk two pipelines. No simulator, no edits to input folders."""
from common import *
from prepare import raw,lookup,cal_n,cal_w
from xml.etree import ElementTree as ET
V=R/'review'
E=R/'evidence'
def summarize(dest):
    d=records(dest/'compact.csv')
    pairing=records(dest/'pairing.csv')
    idx={r['case']:r for r in pairing if r['role']!='cpu-only'}
    body=records(dest/'metrics.csv')
    constant=records(dest/'constant_risk.csv')
    cp={(x['level'],x['group'],x['task']):x for x in constant}
    by={(x['level'],x['group'],x['task'],x['method']):x for x in body}
    summaries=[];lift=[]
    for (lev,name) in [('total','all'),('hz','75'),('hz','90'),('cohort','75main'),('cohort','75supp')]+[('input',s) for s in sorted(set(r['input'] for r in idx.values()))]:
        a=[v for v in d if lev=='total' or idx[v['case']][lev]==name]
        for task in ['next','onset']:
            y=cp[lev,name,task]
            q=[cp['case',v['case'],task] for v in a]
            z=sum(F(int(b['alarms'])*int(b['low']),int(b['n'])) for b in q if int(b['n']))
            cnt=int(y['alarms'])
            assert sum(int(b['hits']) for b in q)==int(y['hits']) and sum(int(b['alarms']) for b in q)==cnt
            lift.append(dict(scope=name,task=task,runs=len(q),n=y['n'],low=y['low'],alarms=cnt,hits=y['hits'],
                         raw_risk=y['unconditional'],input_weighted_risk=y['risk_constant_at_alarm'],
                         case_weighted_risk=float(z/cnt) if cnt else NA,observed_risk=y['risk_at_alarm'],
                         lift_vs_case_pp=float((int(y['hits'])-z)*100/cnt) if cnt else NA,
                         higher=sum(int(x['hits'])*int(x['n'])>int(x['alarms'])*int(x['low']) for x in q),
                         lower=sum(int(x['hits'])*int(x['n'])<int(x['alarms'])*int(x['low']) for x in q),
                         equal_nonzero=sum(int(x['alarms'])>0 and int(x['hits'])*int(x['n'])==int(x['alarms'])*int(x['low']) for x in q),
                         no_alarm=sum(int(x['alarms'])==0 for x in q)))
        totals={k:sum(int(v[k]) for v in a) for k in d[0] if k!='case'}
        n=by[lev,name,'next','S32'];o=by[lev,name,'onset','S32'];s=by[lev,name,'same','S32']
        for k in ['tp','fp','fn','tn','valid','missing']:assert int(n[k])==totals[k]
        assert totals['onsets']==int(o['low']) and totals['low']==int(s['low']) and totals['hits']==int(o['tp'])
        summaries.append(dict(scope=name,runs=len(a),**totals,same_tp=s['tp'],same_fp=s['fp'],same_fn=s['fn'],same_tn=s['tn'],
                              onset_valid=o['valid'],onset_fp=o['fp'],onset_tn=o['tn'],next_risk=n['risk_all'],precision=n['precision'],recall=n['recall'],fpr=n['fpr']))
    write(dest/'totals.csv',summaries)
    write(dest/'stratified_risk.csv',lift)
    for r in lift[:6]:print('ALARM-RISK',r['scope'],r['task'],r['input_weighted_risk'],r['case_weighted_risk'],r['observed_risk'])
def cross(dest):
    frozen()
    checks=[]
    def mark(name,n,unit):
        checks.append(dict(check=name,n=n,unit=unit,errors=0,status='PASS'))
    allsrc=records(S/'provenance.csv')
    for a in allsrc:
        b=(R/a['copy']).read_bytes()
        assert str(len(b))==a['bytes'] and sha(b)==a['sha256'],a['copy']
    mark('inputs_sha256',len(allsrc),'files')
    ev=j(E/'calibration_audit.json')
    assert ev['native_wait_exact_core_segments']==400 and ev['cache_source_byte_identical'] and ev['hardware_mismatches']==0 and ev['hardware_cases']==54
    assert not records(E/'hardware_differences.csv')
    for i,a in enumerate(records(E/'calibration.csv')):
        assert (int(a['cpu']),int(a['targets']),int(a['wait']))==(i,cal_n[i],cal_w[i])
    mark('calibration',400,'core_windows')
    mark('hardware_fields',54*ev['hardware_fields_per_case'],'field_comparisons')
    a=records(dest/'pairing.csv')
    assert len(a)==54 and sum(r['role']=='cpu-only' for r in a)==12
    assert all(v['mask_diff']==v['aggregate_diff']=='0' and v['segments']=='400' for v in a)
    mark('paired_U',12,'baselines');mark('5.2_full_and_masks',42,'fixed_cases')
    receipt={x['case']:x for x in records(V/'input_audit.csv')}
    assert len(receipt)==54
    for r in a:
        u=receipt[r['case']]
        assert u['stats_verified']=='1' and u['stats_sha256']==r['stats_sha256'] and u['config_sha256']==sha((M/r['run']/'config.ini').read_bytes())
    mark('native_stats_review',len(a),'runs')
    keys=set()
    with gzip.open(V/'independent_ints.csv.gz','rt',encoding='utf-8',newline='') as f:
        for v in csv.DictReader(f):
            case=v['case'];i=int(v['cpu']);n=int(v['slice']);r=raw(case)[n-1]
            assert (case,i,n) not in keys and 0<=i<4 and 1<=n<=400
            keys.add((case,i,n))
            for k in v:
                if k in ('case','cpu'):continue
                x=k if k in ('slice','begin_tick','end_tick') else f'cpu{i}_{k}'
                assert int(v[k])==r[x],(case,i,n,x)
    assert len(keys)==86400;mark('integer_comparison',len(keys),'core_windows')
    ref=records(V/'independent_timeline.csv');p={(r['case'],r['slice']):r for r in ref}
    assert len(ref)==len(p)==16800
    first={(r['case'],r['idx'],r['event']) for r in records(dest/'first_events.csv') if r['delta']=='0'}
    with (dest/'windows.csv').open(encoding='utf-8',newline='') as f:
        for row in csv.DictReader(f):
            c,i=row['case'],row['idx'];x=p.pop((c,i))
            assert int(x['mask'],16)==int(row['mask']) and row['leader']==x['leader']
            assert (x['signal_n'],x['signal_d'])==(row['score_num'],row['score_den'])
            assert int(x['onset_fn'])==((c,i,'FN_onset') in first)
            assert int(x['nonlow_fp'])==((c,i,'FP_stable') in first)
    assert not p; mark('exact_scores_labels_first_errors',len(ref),'mixed_windows')
    assert norm(dest/'compact.csv')==norm(V/'independent.csv')
    mark('independent_primary_and_low',42,'cases')
    mat={(r['group'],r['task'],r['method']):r for r in records(dest/'metrics.csv') if r['level']=='case'}
    hf={(r['group'],r['model'],F(r['H'])):r for r in records(dest/'high_sensitivity.csv') if r['level']=='case' and r['task']=='next'}
    lf={(r['group'],r['model'],F(r['L']),int(r['repeat'])):r for r in records(dest/'low_sensitivity.csv') if r['level']=='case'}
    trans=dict(min8='m8',min32='m32',min128='m128',rolling3='trailing3',ptr='pointer32',stream='stream32',nonempty='nonempty')
    common=defaultdict(Counter); used=0; ss=records(V/'independent_sensitivity.csv')
    for v in ss:
        c,t,model=v['case'],v['task'],v['signal']
        if t in ('next-available','high-sensitivity'):r=hf[c,trans[model],F(v['threshold'])]
        elif t in ('same400','same399','onset','next'):r=mat[c,'same' if t=='same400' else t,'S32']
        elif t=='persistence':r=mat[c,'next','carry_Y']
        elif t in ('next-all-shared','next-pair-shared','next-pair-shared-reference'):
            name=trans[model]
            pool='all_methods' if t=='next-all-shared' else 'min_count' if name in ('m32','m8','m128') else 'main_and_3win' if name=='trailing3' else 'main_and_'+name
            for k in ('tp','fp','fn','tn'):common[pool,name,t][k]+=int(v[k])
            continue
        else:raise ValueError(t)
        assert all(v[k]==r[k] for k in ('tp','fp','fn','tn','missing')) and v['missing_positive']==r['miss_low'],v
        used+=1
    shared={(v['pool'],v['model']):v for v in records(dest/'common_high.csv') if v['level']=='total' and v['task']=='next'}
    for (pool,name,t),vals in common.items():
        q=shared[pool,'m32' if t=='next-pair-shared-reference' else name]
        assert all(int(q[k])==v for k,v in vals.items()),(pool,name,t)
    mark('independent_high_and_carry',used,'case_matrices')
    mark('independent_shared',len(common),'aggregate_matrices')
    ls=records(V/'independent_low_sensitivity.csv')
    for v in ls:
        for n in range(1,4):
            row=lf[v['case'],'m'+v['min_targets'],F(v['threshold']),n]
            for a,b in [('n','rule_opportunities'),('y','subsequent_low'),('onset','subsequent_onset')]:
                assert v[a+str(n)]==row[b],(v,n,b)
    mark('independent_low_grid',len(ls)*3,'case_threshold_streaks')
    figs=R/'figures'
    for v in records(figs/'input_risk_counts.csv'):
        row=next(r for r in records(dest/'input_metrics.csv') if r['group']==v['input'] and r['task']=='next' and r['method']=='S32')
        assert all(row[k]==v[z] for k,z in zip(['total','valid','alarms','low','tp'],['all_predictable','eligible','alarms','next_low','alarm_next_low']))
    for svg in figs.glob('*.svg'):ET.parse(svg)
    assert len(list(figs.glob('*.svg')))==3;mark('figure_data_and_xml',3,'figures')
    write(dest/'quality.csv',checks)
    print('PASS crosscheck',len(checks),'checks',len(ss),'independent matrices incl pair-specific views')
def run(dest=T):
    cross(dest);summarize(dest)
if __name__=='__main__':run()
