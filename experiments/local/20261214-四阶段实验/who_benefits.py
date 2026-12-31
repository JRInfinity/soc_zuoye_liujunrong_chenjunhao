"""Compare service to each master, including opposite changes hidden by the total."""

from auditlib import write,read,keyed,eq
from catalog import all_items


def compare_devices(draft=False):
    master={(r["stage"],r["case"]):r for r in all_items(draft)}
    req=keyed("control_flow.csv",("stage","case"))
    cases=[]
    totals=[]
    for p in read("control_pair_audit.csv"):
        st,ed=((p[z+"_stage"],p[z]) for z in ("left","right"))
        l,r=master[st],master[ed]
        a,b=req[st],req[ed]
        def diff(key):return r[key]-l[key]
        def change(key):return int(b[key])-int(a[key])
        den=int(p['eligible_both'])
        d0,d1=(diff("n"+str(i)) for i in range(2))
        assert d0==int(p['d_npu0_tiles']) and d1==int(p['d_npu1_tiles'])
        assert d0+d1==int(p['d_tiles'])==diff("total")
        assert den==int(l['ok']==r['ok']=='通过')
        stats={k:p[k] for k in ('contrast','left_stage','left','right_stage','right','phase','fps','cycles','seed','ms','eligible_both','constant_by_design')}
        for i in range(2):
            n='n'+str(i)
            d='npu'+str(i)
            dx=change(d+'_requests')
            pend=change(d+'_delta')
            assert dx==20*diff(n)+pend
            stats.update({d+'_requests_delta':dx,d+'_pending_delta':pend,d+'_tiles_delta':diff(n),
                          d+'_gap_delta_us':round(diff('gap'+str(i)),9),
                          d+'_left_tiles':l[n],d+'_right_tiles':r[n]})
        def share(t):return t["n0"]/t["total"]
        assert min(l["total"],r["total"])>0
        stats.update(tile_delta=d0+d1,opposing_devices=int(d0*d1<0),
                     offsetting_tiles=(abs(d0)+abs(d1)-abs(d0+d1))//2,
                     npu0_share_left_pct=round(100*share(l),6),npu0_share_right_pct=round(100*share(r),6),
                     npu0_share_delta_pp=round(100*(share(r)-share(l)),6),
                     gap_delta_us=round(diff('gap'),9),low_delta=diff('low_slices'),
                     min_ipc_delta_pp=round(100*diff('ipc'),8),
                     isp_loss_delta=diff('isp_loss'),display_loss_delta=diff('display_loss'))
        for i in range(4):
            stats['cpu'+str(i)+'_delta_pp']=round(100*diff('cpu'+str(i)+'_ratio'),8)
        eq(stats['min_ipc_delta_pp'],p['d_min_ipc_pp'])
        eq(stats['gap_delta_us'],p['d_max_gap_us'])
        assert stats['low_delta']==int(p['d_low_slices'])
        cases.append(stats)
    for label in sorted({r['contrast'] for r in cases}):
        sub=[r for r in cases if r['contrast']==label]
        ok=[r for r in sub if r['eligible_both']=='1']
        nneg=lambda r:sum(r['cpu'+str(i)+'_delta_pp']<0 for i in range(4))
        totals.append(dict(contrast=label,pairs=len(sub),pass_both=len(ok),
             both_npus_gain=sum(min(r['npu0_tiles_delta'],r['npu1_tiles_delta'])>0 for r in ok),
             each_npu_gap_shorter=sum(max(r['npu0_gap_delta_us'],r['npu1_gap_delta_us'])<0 for r in ok),
             npu0_gains_npu1_loses=sum(r['npu0_tiles_delta']>0>r['npu1_tiles_delta'] for r in ok),
             npu1_gains_npu0_loses=sum(r['npu1_tiles_delta']>0>r['npu0_tiles_delta'] for r in ok),
             total_gain_with_one_npu_loss=sum(r['opposing_devices'] and r['tile_delta']>0 for r in ok),
             max_offsetting_tiles=max((r['offsetting_tiles'] for r in ok),default=''),
             all_four_cpus_decline=sum(nneg(r)==4 for r in ok),one_or_more_cpus_decline=sum(nneg(r)>0 for r in ok),
             all_four_cpus_retain_more=sum(min(r['cpu'+str(i)+'_delta_pp'] for i in range(4))>0 for r in ok)))
    if not draft:assert len(cases)==203
    write("control_device_deltas.csv",cases)
    write("control_device_summary.csv",totals)
    return cases


if __name__=='__main__':
    import sys
    if not __debug__:raise RuntimeError('Run without -O')
    compare_devices('--draft' in sys.argv)
