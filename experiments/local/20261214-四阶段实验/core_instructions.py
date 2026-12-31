"""Reconstruct whole-run integer counters and the legacy masks independently.

The per-core counters from the PC remain the primary observations. An IPC
ratio and an exact fixed clock count over a matched baseline select a unique
integer here. Reject a rounded input that does not reproduce the stored ratio.
"""
from collections import Counter,defaultdict
from decimal import Decimal
from auditlib import keyed,read,write
from catalog import all_items
from precision import prior_mask,changes96,statistics


def nearest(text,n):
    x=Decimal(str(text))*n
    v=round(x)
    assert v>0 and abs(v-x)<Decimal('0.000001'),(v,x)
    return v


def baselines():
    short=keyed('s2_baselines.csv',('layout','cpu'))
    long=keyed('s4b_ipc_parts.csv',('case','window'))
    out={}
    for layout,name in [('original','baseline-f75-c0-cpu-only-w34000'),('swapped','swapped-baseline-34ms')]:
        out[name]=tuple(nearest(short[layout,str(i)]['ipc_34ms'],34_000_000) for i in range(4))
    for r in read('s4a_baselines.csv'):
        label=r['baseline'].replace(chr(92),'/').split('/')[-2]
        assert label not in out
        out[label]=tuple(nearest(r[f'cpu{i}_ipc_34ms'],34_000_000) for i in range(4))
    ref=long['cpu-only','full68']
    out['stage4b-cpu-only-68ms']=tuple(int(ref[f'cpu{i}_inst']) for i in range(4))
    assert len(out)==11
    for i in range(4):
        assert int(ref[f'cpu{i}_cycles'])==68_000_000
        assert int(long['cpu-only','first34'][f'cpu{i}_inst'])==out['baseline-f75-c0-cpu-only-w34000'][i]
    return out


def reference(row):
    if row['stage']=='4B':return 'stage4b-cpu-only-68ms'
    if row['cpu']=='0、2':return 'swapped-baseline-34ms'
    hz=row['fps']
    seed=row['seed']
    if seed:return f'base-f{hz}-s{seed}-w34000'
    if hz==120:return 'f120-cpu-only'
    assert hz in (75,105)
    return f'baseline-f{hz}-c0-cpu-only-w34000'


def audit():
    sources=baselines()
    runs={(r['stage'],r['case']):r for r in all_items()}
    precise=keyed('dram_thresholds.csv',('stage','case'))
    short=keyed('dram_masks.csv',('stage','case'))
    long=keyed('s4b_ipc_parts.csv',('case','window'))
    evidence=keyed('dram_ipc_totals.csv',('case','cpu'))
    corrections=changes96()
    full=[]
    saved=[]
    proof=[]
    check=defaultdict(Counter)
    for key,r in precise.items():
        q=runs[key]
        label=reference(q)
        if key in short:assert label==short[key]['baseline_case']
        check[key[0]][label]+=1
        n=q['ms']*1_000_000
        assert n==int(r['segments'])*100_000
        early=prior_mask([int(c,16) for c in r['low_mask']],corrections.get(key,{}))
        a,b,_=statistics(early)
        saved.append(dict(stage=key[0],case=key[1],baseline_case=label,old_float_mask=''.join(f'{v:x}' for v in early),
                          old_low_slices=a,old_low_core_slices=b,historic_float_matches=1))
        accepted,valid=True,True
        for i,baseline in enumerate(sources[label]):
            rate=q[f'cpu{i}_ratio']
            actual=nearest(rate,baseline)
            ipc=(actual/n)/(baseline/n)
            assert abs(ipc-rate)<1e-14
            edge=10*actual*n-9*baseline*n
            accepted&=edge>=0
            valid&=ipc>=.9
            matching=[]
            if key[0]=='4B':
                obs=long[key[1],'full68']
                assert int(obs[f'cpu{i}_inst'])==actual and int(obs[f'cpu{i}_cycles'])==n
                matching.append('4B-full68')
            if key[0]=='3' and key[1].startswith('confirm'):
                obs=long[key[1],'first34']
                assert int(obs[f'cpu{i}_inst'])==actual and int(obs[f'cpu{i}_cycles'])==n
                matching.append('4B-first34')
            if key[0]=='2' and key[1].startswith('original-'):
                obs=evidence[key[1],str(i)]
                assert int(obs['total_instructions'])==actual and int(obs['total_cycles'])==n
                matching.append('2D-increments')
            full.append(dict(stage=key[0],case=key[1],cpu=i,inst=actual,cycles=n,base_inst=baseline,base_cycles=n,
                             old_ratio=ipc,exact_sign=edge,isp_loss=q['isp_loss'],display_loss=q['display_loss'],
                             pass_before=int(r['pass_before']),pass_after=int(r['pass_after'])))
            proof.append(dict(stage=key[0],case=key[1],cpu=i,baseline_case=label,inst=actual,cycles=n,
                              base_inst=baseline,published_ratio=rate,ratio_recovered=ipc,absolute_ratio_error=abs(ipc-rate),
                              direct_local_integer_check='|'.join(matching),at_least_90=int(edge>=0)))
        video=q['isp_loss']==q['display_loss']==0
        assert (accepted and video)==bool(int(r['pass_after']))
        assert (valid and video)==bool(int(r['pass_before']))
    for r in read('dram_threshold_audit_PC.csv'):
        assert check[r['stage']]=={k:int(v) for k,v in (t.rsplit(':',1) for t in r['baseline_cases'].split('|'))}
    assert len(saved)==247 and len(full)==len(proof)==988
    assert sum(bool(q['direct_local_integer_check']) for q in proof)==80
    write('control_recovered_cores.csv',full)
    write('control_recovered_old_masks.csv',saved)
    write('control_instruction_evidence.csv',proof)
    print('Recovered',len(full),'whole-run CPU counts with 11 baselines. 80 local integer cross-checks.')
    return full,saved


if __name__=='__main__':
    if not __debug__:raise RuntimeError('No -O')
    audit()
