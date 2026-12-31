"""Common-input evidence, cost and counterexamples. Does not start gem5."""
from contrastE import *
from offlineE import keyed
S=keyed(T/'summary.csv')
U=get_inputs(S); assert len(U)==32
A={x['input']:x for x in rows(T/'per_input.csv')}
Z={x['case']:x for x in rows('reviewE/formal-crosscheck-01/zero20_prefix.csv')}
out=[];effects=[];use=[];limits=[]
for b in U:
    key=b['input'];n=key+'-Multi12';a=S[key+'-Zero20'];m=S[n]
    p=S[key+'-P12'];q=A[key]
    assert int(Z[n]['mismatches'])==0 and bool(int(Z[n]['same_executed_widths']))==(int(q['changed'])==0)
    assert Z[n]['first_different_slice']==('' if q['first_diff']==NA else q['first_diff'])
    for role in ('P12','Zero20'):
        r=S[key+'-'+role]
        both=r['pass40']==m['pass40']=='1'
        effects.append(dict(input=key,group=b['group'],ref=role,pass_a=r['pass40'],pass_b=m['pass40'],low_a=r['low_slices'],low_b=m['low_slices'],
          width_different=int(q['changed']) if role=='Zero20' else NA,
          delta_risk_margin=int(r['low_slices'])-int(m['low_slices']),a_tiles=r['tiles'],b_tiles=m['tiles'],
          identical_gate=(A[key]['changed']=='0') if role=='Zero20' else NA,
          delta_tiles_common=int(m['tiles'])-int(r['tiles']) if both else NA,delta_percent=pc(int(m['tiles']),int(r['tiles'])) if both else NA,
          a_maxgap=max(float(r['max_gap0_us']),float(r['max_gap1_us'])),b_maxgap=max(float(m['max_gap0_us']),float(m['max_gap1_us'])),
          **{f'delta_ipc{i}_pp':100*(int(m[f'cpu{i}_inst'])-int(r[f'cpu{i}_inst']))/int(b[f'cpu{i}_inst']) for i in range(4)},
          **{k+'_d':int(m[k])-int(r[k]) if both else NA for k in ('useful','useful2')}))
    if b['group']=='dual':
        out.append(dict(input=key,**{k:q[k] for k in ('matched2','active2','dense','branch12','no_sample','first_diff','changed','different_grant_windows','rescued_windows','new_low_windows')},
           **{prefix+k:v[k] for prefix,v in [('old_',a),('new_',m)] for k in ('npu0_requests','npu1_requests','low0','low2','low_slices','useful','useful2','tiles','max_gap0_us','max_gap1_us','pass40')},
           low_p12=p['low_slices'],tiles_p12=p['tiles']))
    for lvl in [20,40,80]:
        ok='pass'+str(lvl)
        limits.append(dict(input=key,limit=lvl,old_pass=a[ok],new_pass=m[ok],P12_pass=p[ok],margin=lvl-int(m['low_slices']),cpu=m['cpu_pass'],video=m['media_pass']))
for r in ('Zero20','P12','F40','P40','Joint','Boost','Zero12'):
    for core in (0,2):
        key='useful' if core==0 else 'useful2'
        unit='unit' if core==0 else 'unit2'
        g=defaultdict(list)
        for v in U:
            a,b=[S[v['input']+'-'+role] for role in [r,'Multi12']]
            assert a[unit]==b[unit]
            if a['pass40']==b['pass40']=='1':
                g[a[unit]].append((a,b))
        for k,pairs in g.items():
            assert k not in ['','NA']
            x=sum(int(a[key]) for a,b in pairs);y=sum(int(b[key]) for a,b in pairs)
            use.append(dict(ref=r,cpu=core,unit=k,common=len(pairs),a=x,b=y,delta=y-x,percent=pc(y,x),improved=sum(int(b[key])>int(a[key]) for a,b in pairs),worse=sum(int(b[key])<int(a[key]) for a,b in pairs)))
for name,entries in [('effects',effects),('dual_verdict',out),('common_work',use),('limits',limits)]:write(name,entries)
print('PASS consistent reference prefixes, sensitivity, typed work')
