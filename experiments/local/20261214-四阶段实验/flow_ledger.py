"""Cross-experiment conservation of new DMA selections at the issue gate.

Every term comes from a measured counter or a boundary audit. This is not
DRAM service accounting. Differences are right minus left throughout.
"""
from collections import defaultdict
from itertools import product
from auditlib import read,write,keyed,DATA,check_transport,tiles,gap,passed
from catalog import all_items,batches
from stage1_check import R,G,S,PHASES
from stage3_check import C1,C2
from holdout_design import deadlines

SRC={'1':'s1','2':'s2','3':'s3','4A':'s4a','4S':'s4s','4B':'s4b','1B':'warm','4C':'gran','3B':'s3b','1C':'rr','4E':'switch'}
DEVICES=('isp','display','npu0','npu1')


def build_ledger(draft=False):
    bycase={}
    meta={}
    records=[]
    catalog={(r['stage'],r['case']):r for r in all_items(draft)}
    for batch in batches():
        st=batch['stage']
        name=SRC[st]+'_conservation.csv'
        if draft and not (DATA/name).exists():continue
        raw=keyed(name)
        data={r['case']:r for r in read(batch['source']) if r.get('window','full68')=='full68'}
        assert raw.keys()==data.keys(),(st,raw.keys()^data.keys())
        bycase[st]=data
        for case,row in data.items():
            record=catalog[st,case]
            n=record['ms']*10
            hz=record['fps']
            ph=row['phase']
            isp,display=(deadlines(hz,ph,d,n*100) for d in ('isp','display'))
            proof=raw[case]
            a=check_transport(row,proof,isp,display,n=n)
            req={f'{d}_requests':int(proof[f'{d}_requests']) for d in DEVICES}
            assert min(req.values())>=0 and sum(req.values())==int(row['grants'])
            change=[int(next(proof[k] for k in (f'npu{i}_unfinished_credit_delta',f'npu{i}_credit_delta') if k in proof)) for i in range(2)]
            if st=='2':
                old=keyed('s2_conservation_excerpt.csv')[case]
                assert int(old['npu_credit_delta'])==sum(change)
            total=record['total']
            block=20*total
            others=a['idle']+a['video_requests']+sum(change)
            assert block+others==record['slots'] and total==tiles(row)
            result=dict(stage=st,case=case,historical=int(record['origin']=='历史复用'),fps=hz,
                        cycles=record['cycles'],phase=ph,seed=record['seed'],policy=row['policy'],
                        ms=record['ms'],eligible=int(passed(row)),slots=record['slots'],idle=a['idle'],
                        grants=record['grants'],**req,isp_deadlines=isp,display_deadlines=display,
                        isp_loss=record['isp_loss'],display_loss=record['display_loss'],
                        npu0_delta=change[0],npu1_delta=change[1],pending_delta=sum(change),
                        completed_packets=block,npu0_tiles=record['n0'],npu1_tiles=record['n1'],
                        tiles=total,media=a['video_requests'],max_gap_us=record['gap'],min_ipc=record['ipc'],
                        low_slices=record['low_slices'],effective_ns=record['ms']*1_000_000/record['slots'],
                        unused_pct=100*a['idle']/record['slots'],issued_dma_bytes=record['grants']*64)
            assert (st,case) not in meta
            meta[st,case]=result
            records.append(result)
    if not draft:assert len(catalog)==len(records)==247
    write('control_flow.csv',records)
    return bycase,meta


def effects(draft=False):
    cases,meta=build_ledger(draft)
    contrasts=[]
    def pair(group,a,b,constant=False):
        x,y=meta[a],meta[b]
        a,b=x['case'],y['case']
        for key in ('fps','cycles','phase','seed','ms','isp_deadlines','display_deadlines'):
            assert x[key]==y[key],(key,a,b)
        if constant:assert x['slots']==y['slots']
        terms=('slots','idle','isp_requests','display_requests','media','npu0_delta','npu1_delta','pending_delta',
               'tiles','npu0_tiles','npu1_tiles','max_gap_us','low_slices')
        delta={f'd_{k}':round(y[k]-x[k],9) for k in terms}
        moved=delta['d_slots']
        other=sum(delta['d_'+k] for k in ('idle','media','pending_delta'))
        actual=delta['d_tiles']
        assert moved-other==20*actual
        assert delta['d_npu0_tiles']+delta['d_npu1_tiles']==actual
        ok=x['eligible']*y['eligible']
        row=dict(contrast=group,left_stage=x['stage'],left=a,right_stage=y['stage'],right=b,
                 eligible_both=ok,constant_by_design=int(constant),fps=x['fps'],cycles=x['cycles'],
                 phase=x['phase'],seed=x['seed'],ms=x['ms'],**delta,
                 d_min_ipc_pp=round((y['min_ipc']-x['min_ipc'])*100,8),d_slots_div20=moved/20,
                 correction_tiles=-other/20,corrected_tile_delta=(moved-other)//20,
                 delta_sign_agrees_if_unequal=int(actual*moved>0) if moved and actual else '')
        contrasts.append(row)

    def index(stage,keys):
        d={tuple(r[k] for k in keys):(stage,r['case']) for r in cases[stage].values()}
        assert len(d)==len(cases[stage])
        return d

    t=index('1',('phase','track','policy'))
    for ph in PHASES:
        pair('1_diagonal',t[ph,R,R],t[ph,G,G])
        for tr in (R,G):
            pair('1_same_trace',t[ph,tr,R],t[ph,tr,G],True)
            pair('1_add_guard',t[ph,tr,S],t[ph,tr,G],True)
    if '2' in cases:
        d=index('2',('phase','policy','layout'))
        for ph,pol in product(PHASES,(R,G)):
            pair('2_layout',d[ph,pol,'original'],d[ph,pol,'swapped'])
    if '4S' in cases:
        for ref in read('s4s_pairs.csv'):
            left,=((s,ref['left']) for s in ('3','4A','4S') if (s,ref['left']) in meta)
            right,=((s,ref['right']) for s in ('3','4A','4S') if (s,ref['right']) in meta)
            pair('3_to_C2_from_'+ref['left_mode'],left,right)
    if '4B' in cases:
        for r in read('s4b_pairs.csv'):
            if r['window']=='full68':pair('4B_'+r['kind'],('4B',r['left']),('4B',r['right']))
    if '1B' in cases:
        d=index('1B',('phase','track','policy','warmup'))
        for ph in PHASES:
            pair('1B_live',d[ph,'live',R,'common'],d[ph,'live',G,'common'])
            for tr in (R,G):
                pair('1B_same_trace',d[ph,tr,R,'common'],d[ph,tr,G,'common'],True)
                pair('1B_add_guard',d[ph,tr,S,'common'],d[ph,tr,G,'common'],True)
                pair('1B_G_warmup_replay',t[ph,tr,G],d[ph,tr,G,'common'],True)
            pair('1B_G_warmup_live',d[ph,'live',G,'native'],d[ph,'live',G,'common'])
    if '4C' in cases:
        for r in read('gran_block_vs_row.csv'):
            pair('4C_block_to_row_'+r['mode'],('4C',r['left']),('4C',r['right']),r['mode']=='replay')
        for r in read('gran_C2_vs_C1.csv'):
            pair('4C_C2_minus_C1',('4C',r['left']),('4C',r['right']))
        for r in read('gran_G_vs_RT.csv'):
            pair('4C_G_minus_RT',('4C',r['left']),('4C',r['right']))
    if '3B' in cases:
        for r in read('s3b_pairs.csv'):pair('3B_'+r['control'],('3B',r['left']),('3B',r['right']),True)
    if '1C' in cases:
        for r in read('rr_pairs.csv'):pair('1C_NPU_rotation',('1B',r['left']),('1C',r['right']),True)
    if '4E' in cases:
        for r in read('switch_pairs.csv'):
            pair('4E_'+r['vary']+'_other_'+r['held'],('4E',r['left']),('4E',r['right']))
    groups=defaultdict(list)
    for r in contrasts:groups[r['contrast']].append(r)
    assert len({(t['contrast'],t['left'],t['right']) for t in contrasts})==len(contrasts)
    output=[]
    for group,all_pairs in groups.items():
        valid=[r for r in all_pairs if r['eligible_both']]
        get=lambda k:[r[k] for r in valid]
        spread=lambda k:max(map(abs,get(k)),default='')
        row=dict(contrast=group,pairs=len(all_pairs),passing_both=len(valid),equal_slots=sum(v==0 for v in get('d_slots')),
                 more_tiles=sum(v>0 for v in get('d_tiles')),equal_tiles=sum(v==0 for v in get('d_tiles')),
                 fewer_tiles=sum(v<0 for v in get('d_tiles')),largest_absolute_tile_change=spread('d_tiles'),
                 max_slot_effect_in_tiles=spread('d_slots_div20'),max_absolute_correction_tiles=spread('correction_tiles'),
                 max_abs_idle_delta=spread('d_idle'),max_abs_media_delta=spread('d_media'),
                 max_abs_pending_delta=spread('d_pending_delta'),max_abs_gap_delta_us=spread('d_max_gap_us'),
                 max_abs_ipc_delta_pp=spread('d_min_ipc_pp'),max_abs_low_slices_delta=spread('d_low_slices'))
        output.append(row)
    if not draft:assert len(contrasts)==10+4+60+8+16+56+29+4+16
    write('control_pair_audit.csv',contrasts)
    write('control_effect_ranges.csv',output)
    print('Issued DMA balance:',len(meta),'cases and',len(contrasts),'controlled contrasts.')
    return contrasts


if __name__=='__main__':
    import sys
    if not __debug__:raise RuntimeError('Use without -O')
    effects('--draft' in sys.argv)
