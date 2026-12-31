"""Recreate all 8 feedback histories and orig. four per-core, per-slice plots."""
from itertools import product
from collections import Counter, defaultdict
from auditlib import keyed,write,check_run,eq,tiles,passed
from feedback_check import unpack,audit,first_diff
from stage1_check import R,G,PHASES

LAYOUTS=("original","swapped")


def analyze():
    results=keyed("s2_results.csv",("layout","phase","policy"))
    tracks=keyed("s2_tracks.csv",("layout","phase","policy"))
    anchors=keyed("reference/phase_feedback.csv")
    d=keyed("s1_results.csv",("phase","track","policy"))
    assert results.keys()==tracks.keys()==set(product(LAYOUTS,PHASES,(R,G)))
    stats=[]
    baseline=keyed("s2_baselines.csv",("layout","cpu"))
    assert set(baseline)==set(product(LAYOUTS,('0','1','2','3')))
    for (layout,c),r in baseline.items():
        stream=(int(c)%2==1)==(layout=="original")
        assert r["workload"]==("streaming" if stream else "pointer_chase")
        assert int(r["prefix_slices_verified"])==20 and int(r['roi_start'])-int(r['workbegin'])==50_000_000
        assert float(r["ipc_34ms"])>0 and r["calibration_source"]!=r["ipc_source"]
        eq(int(r['wait_ticks_2ms'])/int(r['read_misses_2ms']),r['wait_per_miss_ticks'])
    proof=keyed("s2_conservation_excerpt.csv")
    diverge=keyed('s2_divergence.csv',('layout','phase'))
    halves=keyed('s2_half_windows.csv',('layout','policy','window'))
    assert len(proof)==len(halves)==8 and len(diverge)==4
    checks=[]
    traces=[]
    lines=[]
    branches=[]
    for (layout,phase,pol),t in tracks.items():
        r=results[layout,phase,pol]
        assert t['case']==r['case']
        check_run(r)
        roles=(1,3) if layout=="original" else (0,2)
        count,items=audit(t,r,stream=roles)
        q=proof[r["case"]]
        assert (int(q["slices_verified"]),int(q["deadlines_verified"]))==(340,2754)
        assert int(q["cap_requests"])==count["at_cap_up"] and int(q["last_actual_period"])==count["last_period"]
        assert q["last_pending_request"]==count["last_flag"] and int(q["last_pending_next_period"])==count["last_requested_period"]
        if phase=="half":
            win=[halves[layout,pol,f] for f in ('first17','last17')]
            for field in ('slots','npu0_tiles','npu1_tiles','applied_up','stream_up'):
                assert int(r[field])==sum(int(w[field]) for w in win)
            for field in ('isp_queued','display_buffered_bytes'):
                ddev=field.split('_')[0]
                assert win[0][field.replace(ddev,ddev+"_end")]==win[1][field.replace(ddev,ddev+"_start")]
        stats.append(dict(layout=layout,phase=phase,policy=pol,**count))
        checks.extend(items)
        if layout!="original":continue
        assert unpack(t)==unpack(anchors[f'f75-c256-{phase}-{pol}'])
        ref=d[phase,pol,pol]
        for name in set(ref)&set(r)-{"track","case","policy","phase","layout"}:
            eq(ref[name],r[name],tol=1e-9)
        raw=keyed(f"s2_detail/{phase}_{pol}.csv",("slice",))
        assert len(raw)==340
        tot=Counter()
        for i,a in enumerate(items,1):
            line=raw[str(i)]
            v={k:int(x) for k,x in line.items()}
            assert a['period']==v["period"] and a['slots']==v["slots"]
            waits=[v[f'wait{j}'] for j in range(4)]
            peak=max(waits)
            assert waits[int(a['cpu'])]==peak
            if peak not in (1_120_000,1_050_000):
                true_flag='U' if peak>1_120_000 else 'D' if peak<1_050_000 else 'H'
                assert a['flag']==true_flag
            tot.update(v)
            assert v['isp_new']+v['display_new']<=v['slots']
            traces.append(dict(phase=phase,policy=pol,end_us=i*100,**v,max_core=a['cpu'],flag=a['flag'],
                               action=a['applied_delta'],npu_cumulative=tot['tiles0']+tot['tiles1'],
                               video_cumulative=tot['isp_new']+tot['display_new'],slots_cumulative=tot['slots']))
            if i==170:
                assert tot['tiles0']==int(r['pre_npu0']) and tot['tiles1']==int(r['pre_npu1'])
        assert tot['tiles0']==int(r['npu0_tiles']) and tot['tiles1']==int(r['npu1_tiles'])
        bal=keyed("s1_conservation.csv")[ref["case"]]
        assert tot['isp_new']==int(bal["isp_requests"]) and tot['display_new']==int(bal["display_requests"])
    for layout,phase in product(LAYOUTS,PHASES):
        left,right=(tracks[layout,phase,k] for k in (R,G))
        div=first_diff(left,right)
        ref=diverge[layout,phase]
        j=div['decision_at_slice']
        assert j==int(ref['first_decision_slice'])==int(ref['first_active_slice'])-1
        for pol,tt in [(R,left),(G,right)]:
            p,flags,cores=unpack(tt)
            assert p[j]==int(ref[pol+"_next_period_cycles"])
            assert flags[j-1]==ref[pol+'_feedback'] and cores[j-1]==ref[pol+'_worst_core']
        a,b=[results[layout,phase,k] for k in (R,G)]
        assert tiles(b)-tiles(a)==sum(int(ref[n+'17_tile_delta']) for n in ('first','second'))
        assert int(b['slots'])-int(a['slots'])==sum(int(ref[n+'17_slot_delta']) for n in ('first','second'))
        branches.append(dict(layout=layout,phase=phase,**div))
        if layout=="original":
            a,b=([t for t in traces if t["phase"]==phase and t["policy"]==k] for k in (R,G))
            assert len(a)==len(b)==340
            for x,y in zip(a,b,strict=True):
                assert x["slice"]==y["slice"]
                delta=y['npu_cumulative']-x['npu_cumulative']
                ds=y["slots_cumulative"]-x["slots_cumulative"]
                dv=y["video_cumulative"]-x["video_cumulative"]
                lines.append(dict(phase=phase,slice=x["slice"],end_us=x["end_us"],rt_period=x["period"],g_period=y["period"],
                                  diff_slots=ds,diff_video=dv,diff_tiles=delta,residual_requests=ds-dv-20*delta))
    aggregate=[]
    for layout in LAYOUTS:
        records=[a for a in stats if a["layout"]==layout]
        total=Counter()
        for row in records:
            total.update({k:v for k,v in row.items() if isinstance(v,int) and not k.startswith("last")})
        assert total['applied_up']==sum(total[f"up{i}"] for i in range(4))
        aggregate.append(dict(layout=layout,**total))
        if layout=="original":assert [total[k] for k in ('applied_up','stream_up','up_bursts','isolated_bursts')]==[110,109,107,102]
        print(layout,"stream / up",total["stream_up"],"/",total['applied_up'],
              "isolated / bursts",total['isolated_bursts'],"/",total['up_bursts'])
    assert len(checks)==2720 and len(traces)==1360 and len(lines)==680
    threshold=[]
    for pol,phase in product((R,G),PHASES):
        seq=[r for r in traces if r['phase']==phase and r['policy']==pol]
        ups=[r for r in seq if r['action']==4]
        by_role=lambda r,a,b:max(r[f'wait{a}'],r[f'wait{b}'])>1_120_000
        threshold.append(dict(phase=phase,policy=pol,applied_up=len(ups),
                         stream_above=sum(by_role(r,1,3) for r in ups),
                         chase_above=sum(by_role(r,0,2) for r in ups),
                         both_above=sum(by_role(r,1,3) and by_role(r,0,2) for r in ups)))
    write('s2_simultaneous.csv',threshold)
    write("s2_counts.csv",stats)
    write("s2_totals.csv",aggregate)
    write("s2_steps.csv",checks)
    write("s2_first.csv",branches)
    write("s2_timeline.csv",traces)
    write("s2_differences.csv",lines)
    return aggregate

if __name__=="__main__":
    if not __debug__:raise RuntimeError("Run without -O")
    analyze()
