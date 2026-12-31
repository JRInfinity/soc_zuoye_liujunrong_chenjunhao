"""Audit the new 68-ms time horizon while keeping the known prefix paired."""
from auditlib import keyed,read,write,check_run,eq,tiles,gap,passed,compare,check_transport
from itertools import product
from feedback_check import audit,unpack
from stage1_check import PHASES,R,G
from stage3_check import C1,C2,same_measure
from holdout_design import deadlines

F,A,B="full68","first34","last34"


def sign(d):
    return (d>0)-(d<0)


def measure(kind,k,window,l,r):
    both=passed(l) and passed(r)
    delta=tiles(r)-tiles(l)
    return dict(kind=kind,series=k,window=window,left=l["case"],right=r["case"],
                left_pass=int(passed(l)),right_pass=int(passed(r)),left_tiles=tiles(l),right_tiles=tiles(r),
                tile_delta=delta,slot_delta=int(r["slots"])-int(l["slots"]),left_min_ipc=l["min_ipc"],right_min_ipc=r["min_ipc"],
                speedup_pct=round(delta*100/tiles(l),6) if both and tiles(l) else "",
                direction_if_pass=sign(delta) if both else "")


def analyze():
    long=keyed("s4b_results.csv",("phase","policy","mode","window"))
    mid=keyed("s4b_midpoint.csv")
    dominance=keyed("s4b_dominance_PC.csv")
    short=keyed("s3_results.csv",("phase","policy","mode"))
    feedback=keyed("s4b_tracks.csv")
    initial=keyed("s3_tracks.csv",("phase","policy","mode"))
    proofs=keyed("s4b_conservation.csv")
    prefix=keyed("s4b_prefix.csv")
    assert prefix.keys()==proofs.keys()|{"cpu-only"}
    assert mid.keys()==dominance.keys()==proofs.keys()==feedback.keys()
    for name,q in prefix.items():
        assert int(q["prefix_slices"])==340 and q['exit_code']=='0'
        assert int(q['exact_fields'])==63 and int(q['sim_stat_lines_equal'])>0
        assert all(int(q[k])==1 for k in ('raw_stats_match','config_match','initial_state_match'))
        if name=='cpu-only':assert int(q["exit_only_tag_fields"])==25
        else:
            assert int(q['exit_only_tag_fields'] or 0)==0
            assert q['feedback_match']==q['delivery_and_pending_match']=='1'
    assert len(feedback)==len(proofs)==8 and len(long)==24
    counts=[]
    steps=[]
    adds=[]
    comps=[]
    acc=[]
    for k in product(PHASES,(R,G),(C1,C2)):
        ph,pol,mode=k
        full,left,right=[long[k+(win,)] for win in (F,A,B)]
        name=full['case']
        assert name==left["case"]==right["case"]
        check_run(full,680)
        check_run(left)
        if right['max_gap0_us'] and right['max_gap1_us']:check_run(right)
        else:
            assert int(right['passes'])==int(passed(right))
            eq(right['min_ipc'],min(float(right[f'cpu{i}_ratio']) for i in range(4)))
            assert 0<int(right['grants'])<=int(right['slots'])
            assert 0<=int(right['low_slices'])<=340
            assert int(right['low_slices'])<=int(right['low_core_slices'])<=int(right['low_slices'])*4
            assert (float(right['worst_slice_ipc'])<.90)==bool(int(right['low_slices']))
            assert all(0<=int(right[f'{k}_loss'])<=2754 for k in ('isp','display'))
        same_measure(left,short[k])
        for field in ("slots","grants","isp_loss","display_loss","npu0_tiles","npu1_tiles","low_slices","low_core_slices","guard_overrides"):
            assert int(full[field])==int(left[field])+int(right[field]),(name,field)
        eq(full["worst_slice_ipc"],min(float(h["worst_slice_ipc"]) for h in (left,right)))
        for i in range(4):
            field=f'cpu{i}_ratio'
            lo,hi=sorted(float(h[field]) for h in (left,right))
            assert lo-1e-8<=float(full[field])<=hi+1e-8
        for i in range(2):
            field=f'max_gap{i}_us'
            assert float(full[field])>=float(left[field])
            if right[field]:
                assert float(full[field])>=float(right[field])
        row,items=audit(feedback[name],full,n=680,confirm=1 if mode==C1 else 2)
        prior=unpack(initial[k])
        for s,t in zip(unpack(feedback[name],680),prior,strict=True):assert s[:340]==t
        assert sum(x["slots"] for x in items[:340])==int(left["slots"])
        counts.append(dict(case=name,slice340=items[339]["period"],signal340=items[339]["flag"],
                           decision340=items[339]['request'],slice341=items[340]["period"],**row))
        steps.extend(items)
        pref=prefix[name]
        assert int(pref['slots_prefix'])==int(left['slots'])
        assert int(pref['old_decision340_not_applied'])==items[339]['request']
        assert int(pref['long_applied_period341'])==items[340]['period']
        delay=16
        for t in items[:340]:delay+=t['slots']*t['period']-100000
        assert 0<delay<=items[339]['period']
        # The initial work marker is shared with stage 3.
        roi=int(keyed("s2_baselines.csv",('layout','cpu'))['original','0']['roi_start'])
        assert int(pref['first_slot_tick341'])==roi+34_000_000_000+delay*1000
        q=mid[name]
        assert int(q['tick_340'])==roi+34_000_000_000 and int(q['final_tick'])==roi+68_000_000_000
        assert q['first_slot_341']==pref['first_slot_tick341']
        assert int(q['period_340'])==items[339]['period'] and q['worst_core_340']==items[339]['cpu']
        v=float(q['max_wait_340'])
        assert q['signal_340']==items[339]['flag']==('U' if v>1.12 else 'D' if v<1.05 else 'H')
        assert int(q['next_340_old_not_applied'])==int(q['period_341_long_applied'])==items[340]['period']
        assert int(q['decision_changes_period'])==int(items[339]['period']!=items[340]['period'])
        assert int(q['next_680_not_applied'])==row['last_requested_period'] and int(q['final_period'])==row['last_period']
        q=dominance[name]
        assert (q['phase'],q['policy'],q['mode'],q['window'])==k+(F,)
        for col in ('applied_up','applied_down','up_bursts','isolated_bursts','stream_up','up0','up1','up2','up3'):
            assert int(q[col])==row[col]
        for field,col in [('up_signals','up_requests'),('filtered_up','held_up'),('upper_clamped','at_cap_up')]:
            assert int(q[field])==row[col]
        assert int(q['down_signals'])==sum(s['flag']=='D' for s in items)
        assert int(q['lower_clamped'])==sum(s['flag']=='D' and s['period']==8 for s in items)
        for marker,p in [('entered_upper',68),('entered_lower',8)]:
            assert int(q[marker])==sum(x['period']!=p and y['period']==p for x,y in zip(items,items[1:]))
        for i in range(4):
            assert int(q[f'max_wait_core{i}_slices'])==sum(s['cpu']==str(i) for s in items)
        for obj in ('isp','display'):
            assert deadlines(75,ph,obj,68000)==5508
            assert deadlines(75,ph,obj,34000,34000)==2754
        acc.append(check_transport(full,proofs[name],5508,5508,n=680))
        comps.append(dict(phase=ph,policy=pol,mode=mode,**measure('within','same_run','B_minus_A',left,right)))
    for ph in PHASES:
        for m in (C1,C2):
            for w in (A,B,F):
                adds.append(dict(phase=ph,**measure("G_minus_RT",m,w,long[ph,R,m,w],long[ph,G,m,w])))
        for pol in (R,G):
            for w in (A,B,F):
                adds.append(dict(phase=ph,**measure("C2_minus_C1",pol,w,long[ph,pol,C1,w],long[ph,pol,C2,w])))
    assert len(adds)==24 and len(steps)==5440
    write("s4b_periods.csv",counts)
    write("s4b_steps.csv",steps)
    write("s4b_accounting.csv",acc)
    write("s4b_pairs.csv",adds)
    write("s4b_halves.csv",comps)
    print("68 ms prefix matches",len(counts),"of 8. Full passes",sum(passed(r) for r in long.values() if r['window']==F))
    return adds

if __name__=="__main__":
    if not __debug__:raise RuntimeError("Run without -O")
    analyze()
