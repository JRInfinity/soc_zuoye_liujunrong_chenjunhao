"""Counter and event checks for the 4C isolated simulator. Use only exported facts."""
from auditlib import keyed,read,write,DATA,sha,ROOT
from stage1_check import PHASES,R,G,S
from npu_reference import PROFILES,TESTS,inputs,encode
from itertools import product
from collections import defaultdict


def count_transactions(draft=False):
    transfers=read('s4c_transfer.csv')
    for local,pc,raw in zip(('all_rows','requests','matrices','diff_parts'),
                             ('all_rows','functional_requests','matrices','diff_parts'),transfers,strict=True):
        assert raw['file'].replace('\\','/').endswith('/'+pc+'.csv')
        name='s4c_'+local+'.csv'
        blob=(DATA/name).read_bytes()
        assert b'\r' not in blob and int(raw['rows'])==len(read(name))
        assert sha(blob.replace(b'\n',b'\r\n'))==raw['sha256']
    matrices=keyed('s4c_matrices.csv',('dataset',))
    assert set(matrices)==set(TESTS)
    for ds,q in matrices.items():
        x0,x1,w=inputs(ds)
        all_bytes=b''.join(encode(d,'b') for d in (w,x0,x1))
        assert len(all_bytes)==int(q['bytes'])==768
        assert q['sha256']==sha(all_bytes) and q['path'].endswith('/matrices/'+ds+'.bin')
        assert q['layout']=='W,X0,X1; row-major signed INT8'
    # Additional data sets are printed separately during the common-state batch.
    expanded=not draft or (DATA/'s4c_all_rows.csv').exists()
    events=keyed('s4c_all_rows.csv' if expanded else 's4c_rows.csv',('case','tile','row'))
    subset=keyed('s4c_rows.csv',('case','tile','row'))
    assert len(events)==(384 if expanded else 128) and len(subset)==128
    assert all(events[k]==v for k,v in subset.items())
    tiles=keyed('s4c_functional.csv',('case','tile'))
    transactions=keyed('s4c_requests.csv')
    assert {x[0] for x in tiles}==transactions.keys()
    scenarios={k[0] for k in events}
    assert len(scenarios)==(12 if expanded else 4)
    result=[]
    for name,v in transactions.items():
        assert [int(v[col]) for col in ('readRequests','writeRequests','readResponses','writeResponses',
                                      'completedTiles','newRequests','selectedWrites')]==[12,32,12,32,2,44,32]
        assert int(v['rejected'])==int(v['retries'])>=0
        if name.startswith('func-new-'):
            assert int(v['peak_inflight'])==8 and int(v['peak_occupied_output_slots'])==2
            assert int(v['retained_all'])==int(v['outstanding_all'])==0
            assert int(v['rejected_all'])==int(v['rejected']) and int(v['retries_all'])==int(v['retries'])
        else:
            tested=transactions[name.replace('func-old-','func-new-')]
            for field in v:
                if field!='case' and v[field]:assert tested[field]==v[field]
        if name not in scenarios:continue
        responses=[]
        waits=[0,0,0]
        early=accepted_early=replied_early=leads=0
        for tile in ('0','1'):
            ref=tiles[name,tile]
            c=int(ref['cycles'])
            mode=ref['granularity']
            start=int(ref['compute_start'])
            end=int(ref['compute_done'])
            e,a=0,0
            sends=[]
            arrival=[]
            assert end==start+1000*c
            for row in range(16):
                item=events[name,tile,str(row)]
                assert int(item['compute_start'])==start and item['granularity']==mode and int(item['cycles'])==c
                marks=[int(item[k]) for k in ('ready','selected','accepted','response')]
                ready,grant,accept,ack=marks
                t=c if mode=='block' else 16*(row+1) if c==256 else 32+row
                assert ready==start+t*1000 and ready<=grant<=accept<ack
                for i in range(3):waits[i]+=marks[i+1]-marks[i]
                e+=grant<end
                a+=accept<end
                replied_early+=ack<end
                leads+=max(0,end-grant)
                sends.append(grant)
                arrival.append(ack)
                responses.append((grant,accept,ack))
            assert sends==sorted(set(sends)) and sends[0]==int(ref['first_selected'])
            assert max(arrival)==int(ref['last_response'])
            assert e==int(ref['early_writes']) and a==int(ref['early_accepts'])
            early+=e
            accepted_early+=a
        assert len(responses)==32
        seq=sorted(responses)
        assert len({a for a,_,_ in seq})==32 and all(u[1]<=v[0] for u,v in zip(seq,seq[1:]))
        changes=sorted([(a,1) for _,a,_ in seq]+[(q,-1) for _,_,q in seq])
        active=peak=0
        for _,d in changes:
            active+=d
            assert 0<=active<=8
            peak=max(active,peak)
        assert active==0
        for col,x in zip(('writeReadyToGrantTicks','writeGrantToAcceptTicks','writeAcceptToResponseTicks'),waits,strict=True):
            assert int(v[col])==x,(name,col,x,v[col])
        assert 0<=replied_early<=accepted_early<=early<=30
        result.append(dict(case=name,write_requests=32,before_done_selected=early,before_done_accepted=accepted_early,
                           before_done_responded=replied_early,selected_lead_ps=leads,write_inflight_peak_observed=peak,
                           ready_to_grant_ps=waits[0],grant_to_accept_ps=waits[1],accept_to_ack_ps=waits[2],
                           all_rejected=int(v['rejected']),all_retries=int(v['retries'])))
    write('s4c_transaction_check.csv',result)
    return result


def verify_smokes():
    off=keyed('s4c_disabled.csv',('old',))
    warm=keyed('s4c_warm.csv',('phase','policy','unified'))
    reg=keyed('s4c_legacy.csv',('cycles',))
    reuse=keyed('s4c_reuse.csv',('cycles','granularity'))
    policies=(R,G,S)
    assert set(reg)==set(map(str,PROFILES)) and all(int(r['byte_exact'])==int(r['same_core_counters'])==1 for r in reg.values())
    assert set(reuse)==set(product(map(str,PROFILES),('block','row')))
    assert len(off)==6 and set(warm)==set(product(PHASES,policies,('0','1')))
    for (c,mode),v in reuse.items():
        assert int(v['roi_ps'])==100_000_000 and int(v['peak_occupied'])==2
        n=int(v['tiles'])
        assert n>=8 and int(v['pass_audit'])==1
        uses=[int(v[f'slot{i}_reuses']) for i in range(2)]
        assert min(uses)>=3 and abs(uses[1]-uses[0])<=1 and abs(sum(uses)-n)<=2
        for action,credit in (('ready','ready'),('selected','selected'),('responded','responded')):
            assert int(v[action+'_rows'])==16*n+int(v['y_'+credit+'_credit_delta'])
        assert int(v['npu_unfinished_delta'])==int(v['x_credit_delta'])+int(v['y_selected_credit_delta'])
        assert 1<=int(v['peak_inflight'])<=8 and all(0<=int(v[f'in_flight_{p}'])<=8 for p in ('start','end'))
        assert int(v['rejected'])-int(v['retries'])==int(v['retained_end'])-int(v['retained_start'])
        early,t=int(v['early_writes']),int(v['early_lead_ps'])
        assert 0<=early<=int(v['selected_rows']) and 0<=t<=early*1000*(240 if c=='256' else 15)
        if mode=='block':assert early==t==0
        assert (early>0)==(t>0) and int(v['ready_to_select_ps'])>=0
    state=('tick','previous','next','turn','npu_turn','period','slots','grants','hash','ages')
    known=keyed('s2_timeline.csv',('phase','policy','slice'))
    for ph,p in product(PHASES,policies):
        pair=off[f'warm-old-{ph}-{p}-off']
        assert pair['new']==f'warm-new-{ph}-{p}-off'
        assert int(pair['stat_values'])==24505 and int(pair['stat_blocks'])>=5
        assert int(pair['feedback'])==5 and int(pair['exact_simulation'])==1
        common=warm[ph,R,'0']
        for on in ('0','1'):
            v=warm[ph,p,on]
            assert v['case']==f"warm-new-{ph}-{p}-"+('on' if int(on) else 'off')
            assert int(v['pass_audit'])==1
            assert int(v['next'])-int(v['tick'])==int(v['next_offset_ps'])==16_000
            assert int(v['next'])-int(v['previous'])==24_000 and int(v['period'])==24
            assert int(v['first_grant_tick'])>=int(v['next'])
            # The issue event at the device start belongs to the 50-us warm-up.
            assert int(v['slots'])==1+50000//24 and 0<int(v['grants'])<=int(v['slots'])
            assert int(v['target_rt'])==(p==R) and int(v['target_dynamic'])==(p!=R)
            assert (int(v['target_guard'])>0)==(p==G)
            if on=='1' or p==R:
                assert int(v['same_rt_initial_state'])==int(v['required_match'])==1
                assert all(v[k]==common[k] for k in state)
                assert v['ages']=='0|0|0|0' and int(v['grants'])==2079
                assert v['first_grant_code']==v['first_slot_source']=='2' and v['first_grant_tick']==v['next']
            else:
                assert v['same_rt_initial_state']==v['required_match']=='0'
                assert v['hash']!=common['hash']
            if p==R:
                assert all(v[k]==common[k] for k in ('slots_roi','npu0_tiles','npu1_tiles','isp_loss','display_loss'))
                assert v['rt_continuation_exact']=='1'
            if p==R or (p==G and on=='0'):
                for short,driver in [('slots_roi','slots'),('npu0_tiles','tiles0'),('npu1_tiles','tiles1')]:
                    assert int(v[short])==sum(int(known[ph,p,str(j)][driver]) for j in range(1,6))
    print('4C legacy GEMMs, 4 double-buffer tests, 6 disabled comparisons and 12 warm-up smokes passed')


def audit(draft=False):
    verify_smokes()
    result=count_transactions(draft)
    print('4C checks using measured request/response times:',len(result)*32,'writes')
    return result


if __name__=='__main__':
    import sys
    if not __debug__:raise RuntimeError('Run without -O')
    audit('--draft' in sys.argv)
