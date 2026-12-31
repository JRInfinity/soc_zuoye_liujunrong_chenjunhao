"""Examine every failed performance gate without promoting it to a speedup.

The paired record is for accounting only. Explicit keys avoid mixing the two
live G controls with different warmups, or equating a replay to a live run.
"""
from auditlib import read,write,keyed,eq
from catalog import all_items

# (failed stage, failed case, control stage, control case, changed factor)
CONTRASTS=(
 ('1','C-original-rt-to-slack4','1','B-original-rt-to-guard1024','native_RT_tape'),
 ('1','C-original-guard1024-to-slack4','1','A-original-guard1024-to-guard1024','native_G_tape'),
 ('1','D-original-live-slack4','1B','original-live-to-guard1024-native','native_live'),
 ('1B','original-rt-to-slack4-common','1B','original-rt-to-guard1024-common','common_RT_tape'),
 ('1B','original-guard1024-to-slack4-common','1B','original-guard1024-to-guard1024-common','common_G_tape'),
 ('1B','original-live-to-slack4-common','1B','original-live-to-guard1024-common','common_live'),
 ('3B','confirm2-original-guard1024-shuffle','3B','confirm2-original-guard1024-self','reordered')
)


def explain():
    all_rows={(r['stage'],r['case']):r for r in all_items()}
    bad={key for key,d in all_rows.items() if d['ok']!='通过'}
    assert all(all_rows[key]['origin']=='新仿真' for key in bad)
    assert bad=={(s,q) for s,q,_,_,_ in CONTRASTS}
    flow=keyed('control_flow.csv',('stage','case'))
    out=[]
    for s,name,t,ref,design in CONTRASTS:
        failed,alt=all_rows[s,name],all_rows[t,ref]
        a,b=flow[s,name],flow[t,ref]
        assert alt['ok']=='通过' and alt['pol']=='G'
        assert (a['eligible'],b['eligible'])==('0','1')
        assert (a['policy']=='slack4')==(s!='3B')
        for key in ('phase','fps','cycles','seed','ms','isp_deadlines','display_deadlines'):
            assert a[key]==b[key],key
        assert failed['ipc']>=.9 and failed['display_loss']>0
        assert failed['isp_loss']>0 or s=='3B'
        assert failed['isp_loss']==int(a['isp_loss']) and failed['display_loss']==int(a['display_loss'])
        if design.endswith('_tape'):
            assert failed['ctl']==alt['ctl'] and failed['warm']==alt['warm']
        if design.endswith('_live'):
            assert failed['ctl']==alt['ctl']=='单段确认'
        if not design.endswith('_live'):assert a['slots']==b['slots']
        delta=lambda k:int(a[k])-int(b[k])
        excess=delta('npu0_tiles')+delta('npu1_tiles')
        assert excess==failed['total']-alt['total']
        total=delta('slots')-delta('idle')-delta('isp_requests')-delta('display_requests')-delta('pending_delta')
        assert total==20*excess
        assert delta('media')==delta('isp_requests')+delta('display_requests')
        assert delta('grants')==delta('slots')-delta('idle')
        assert delta('grants')-delta('media')==delta('npu0_requests')+delta('npu1_requests')
        out.append(dict(stage=s,case=name,control_stage=t,control_case=ref,design=design,
                        fixed_tape=int(design.endswith('_tape')),same_count=int(a['slots']==b['slots']),
                        failed_slots=a['slots'],control_slots=b['slots'],failed_min_ipc=a['min_ipc'],
                        isp_loss=a['isp_loss'],display_loss=a['display_loss'],
                        failed_tiles=a['tiles'],control_tiles=b['tiles'],delta_tiles=excess,
                        delta_slots=delta('slots'),delta_idle=delta('idle'),delta_isp=delta('isp_requests'),
                        delta_display=delta('display_requests'),delta_media=delta('media'),
                        delta_pending=delta('pending_delta'),extra_tile_packets=total,
                        delta_npu0_requests=delta('npu0_requests'),delta_npu1_requests=delta('npu1_requests'),
                        comparable_gain=0))
    assert len(out)==7 and sum(r['same_count'] for r in out)==5
    assert sum(r['fixed_tape'] for r in out)==4
    assert [int(d['display_loss']) for d in out if d['stage']=='3B']==[len(read('s3b_missed_deadlines.csv'))]
    write('control_rejected_cases.csv',out)
    print('All failed media gates:',len(out),'diagnostic comparisons. No invalid speedups.')
    return out


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use without -O')
    explain()
