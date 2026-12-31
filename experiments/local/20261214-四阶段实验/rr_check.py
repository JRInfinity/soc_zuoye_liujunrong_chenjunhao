"""Stage 1C. Audit NPU round-robin reassignment with identical feedback tapes."""
from itertools import product
from auditlib import keyed,check_run,check_transport,tiles,gap,passed,write,eq,ROOT

from model_source import apply_edits,NEW
from stage1_check import PHASES,R,G
from stage4a_check import pair

RR='guard1024_rr'


def skew(r):
    return round(100*abs(int(r['npu0_tiles'])-int(r['npu1_tiles']))/tiles(r),8)


def audit():
    change=(ROOT/'inputs'/'rr_only.diff').read_text(encoding='utf-8').splitlines(keepends=True)
    gates=(NEW/'system_phase4c.py').read_text(encoding='utf-8')
    newer=apply_edits(gates,change[2:])
    assert newer==gates.replace('    m5.instantiate()','    system.dma_budget.npu_round_robin = True\n    m5.instantiate()')
    runs=keyed('rr_results.csv',('phase','track'))
    old=keyed('warm_results.csv')
    initial=keyed('warm_initial.csv')
    proof=keyed('rr_conservation.csv')
    tapes=keyed('warm_tapes.csv',('phase','track'))
    evidence=keyed('rr_match.csv')
    attempts=keyed('rr_attempts.csv')
    comparisons=keyed('rr_comparison_PC.csv')
    assert attempts.keys()==evidence.keys()==comparisons.keys()
    assert set(runs)==set(product(PHASES,(R,G))) and len(evidence)==len(proof)==4
    pairs=[]
    balance=[]
    for (ph,tr),y in runs.items():
        label=y['case']
        name=y['source_case']
        x=old[name]
        q=evidence[label]
        attempt=attempts[label]
        assert attempt['status']=='exit_code=0' and attempt['accepted']=='1' and q['exit_code']=='0'
        for k in ('started','ended'):assert q[k]==attempt[k]
        check_run(y)
        assert x['policy']==G and y['policy']==RR
        assert x['phase']==ph and x['track']==tr and x['warmup']==y['warmup']=='common'
        assert q['source_case']==x['case'] and q['periods_sha256']==tapes[ph,tr]['sha256']
        for k in ('warmup_hash','roi_start','previous_slot','first_slot_tick'):assert q[k]==initial[name][k]
        assert int(q['first_slot_tick'])-int(q['roi_start'])==16000
        for key,field in [('turn','turn'),('npu_turn','npu_turn'),('slots','pre_slots'),('grants','pre_grants'),('ages','ages')]:
            assert q['warmup_'+key]==initial[name][field]
        for k in ('same_config_except_rr','same_config_json_except_rr','same_initial_state','same_slots_each_slice','same_first_opportunity'):
            assert q[k]=='1'
        assert q['periods_matched']=='340' and q['source_rr_reassignments']=='0'
        assert q['source_guard_overrides']==x['guard_overrides']
        assert q['rr_reassignments']==y['rr_reassignments']
        assert q['guard_overrides']==y['guard_overrides']
        assert x['slots']==y['slots']==tapes[ph,tr]['expected_slots'] and x['pre_slots']==y['pre_slots']
        a=proof[label]
        assert 0<=int(q['rr_reassignments'])<=sum(int(a['npu'+str(i)+'_requests']) for i in range(2))
        assert 0<=int(y['guard_overrides'])<=int(y['guard_triggers'])<=int(y['grants'])
        balance.append(check_transport(y,a,2754,2754))
        orig,changed=skew(x),skew(y)
        e=comparisons[label]
        eq(orig,100*float(e['source_imbalance']))
        eq(changed,100*float(e['new_imbalance']))
        assert int(e['delta_total'])==tiles(y)-tiles(x)
        for k in ('npu0_tiles','npu1_tiles','max_gap0_us','max_gap1_us','cpu0_ratio','cpu1_ratio','cpu2_ratio','cpu3_ratio',
                  'min_ipc','worst_slice_ipc','low_slices','low_core_slices','isp_loss','display_loss'):
            eq(e['source_'+k],x[k])
            eq(e['new_'+k],y[k])
            eq(e['delta_'+k],float(y[k])-float(x[k]))
        pairs.append(dict(phase=ph,track=tr,**pair(x,y),npu0_delta=int(y['npu0_tiles'])-int(x['npu0_tiles']),
                     npu1_delta=int(y['npu1_tiles'])-int(x['npu1_tiles']),old_skew_pct=orig,rr_skew_pct=changed,
                     skew_delta_pp=round(changed-orig,8),rr_reassignments=q['rr_reassignments'],
                     delta_guard_overrides=int(y['guard_overrides'])-int(x['guard_overrides']),
                     different_slots=int(x['slots']!=y['slots'])))
    write('rr_pairs.csv',pairs)
    write('rr_accounting.csv',balance)
    print('NPU rotation. Passed:',sum(passed(r) for r in runs.values()),'of',len(runs))
    return pairs


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Do not run with -O')
    audit()
