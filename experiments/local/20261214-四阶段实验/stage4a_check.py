"""Test the held-out matrix without revising settings after observing results."""
from itertools import product
from statistics import median
from auditlib import read,write,keyed,eq,tiles,gap,passed,compare,check_run,check_transport,ROOT,sha
from feedback_check import audit
from stage3_check import C1,C2,same_measure
from stage1_check import R,G
from holdout_design import generate
from seed_order import check as seed_design


def quality(a,b):
    if not passed(a) and not passed(b):return "both_fail"
    if not passed(a):return "rescued"
    if not passed(b):return "lost_compliance"
    tile=tiles(b)-tiles(a)
    delay=gap(b)-gap(a)
    if tile==0 and delay==0:return "same"
    if tile>=0 and delay<=0:return "more_tiles_or_shorter_gap"
    if tile<=0 and delay>=0:return "fewer_tiles_or_longer_gap"
    return "tradeoff"


def pair(a,b):
    return dict(**compare(a,b),quality=quality(a,b),
                left_min_ipc=a['min_ipc'],right_min_ipc=b['min_ipc'],
                min_ipc_change_pp=round(100*(float(b['min_ipc'])-float(a['min_ipc'])),6),
                left_low=int(a['low_slices']),right_low=int(b['low_slices']),
                low_delta=int(b['low_slices'])-int(a['low_slices']))


def group_stats(pairs):
    summary=[]
    groups=set((a["group"],a["fps"],a["policy"]) for a in pairs)
    for group,fps,pol in sorted(groups):
        rows=[a for a in pairs if (a["group"],a["fps"],a["policy"])==(group,fps,pol)]
        compliant=[a for a in rows if a["left_pass"] and a["right_pass"]]
        record=dict(group=group,fps=fps,policy=pol,n_pairs=len(rows),eligible=len(compliant),
                    before_pass=sum(r['left_pass'] for r in rows),after_pass=sum(r['right_pass'] for r in rows),
                    lost=sum(r['quality']=="lost_compliance" for r in rows),
                    improved=sum(r['quality']=="more_tiles_or_shorter_gap" for r in rows),
                    tradeoff=sum(r['quality']=="tradeoff" for r in rows))
        for metric in ('speedup_pct','gap_change_pct','min_ipc_change_pp','low_delta'):
            values=[a[metric] for a in compliant if a[metric]!=""]
            for f in (min,median,max):
                record[metric+'_'+f.__name__]=f(values) if values else ""
        summary.append(record)
    return summary


def verify_inputs():
    seeds=keyed('s4a_seeds.csv',('seed_index',))
    builds=keyed('s4a_seed_build.csv',('seed_index',))
    original=(ROOT/'inputs/pointer_chase.S').read_bytes()
    calculated=seed_design()
    assert len(seeds)==len(calculated)==4
    assert len({r['elf_sha256'] for r in seeds.values()})==4
    assert seeds["0"]["elf_sha256"]==keyed("reference/binary_sha256.csv",("artifact",))["pointer_chase"]["sha256"]
    for q in calculated:
        sk=str(q['seed_index'])
        build=builds[sk]
        tagged=original.replace(builds["0"]["seed_hex"].encode("ascii"),build['seed_hex'].encode("ascii"))
        assert sha(tagged)==build['source_sha256']
        assert build["expected_full_sha256"]==q["full_sha256"] and build["expected_first256_sha256"]==q["prefix_sha256"]
        assert int(build["seed_instruction_pc"],16)==0x10130
        assert int(build['node_count'])==65536 and int(build['node_bytes'])==64
        for k in set(seeds[sk])&set(build):assert seeds[sk][k]==build[k]
        r={**build,**seeds[sk]}
        assert int(r['seed_hex'],16)==int(q['seed_hex'],16)
        assert r['observed_first256_sha256']==q['prefix_sha256']
        assert r['observed_full_sha256']==q['full_sha256']
        assert r['execution_and_simulation_match']=='1' and r['probe_exit_code']=='0'
        assert r['probe_elf_sha256']!=r['elf_sha256']
        if 'expected_full_sha256' in r:assert r['expected_full_sha256']==q['full_sha256']
        if 'actual_instruction' in r:
            now,old=(int(r[x],16) for x in ('actual_instruction','original_instruction'))
            assert (now&0xfffff)==(old&0xfffff) and now>>20==int(q['seed_hex'],16)&0xfff
        if 'nodes_va' in r:assert int(r["nodes_va"],16)==0x11200 and int(r['order_va'],16)==0x411200
    controls=keyed('s4a_baselines.csv',("fps","seed_index"))
    assert {tuple(map(int,k)) for k in controls}=={(r['fps'],r['seed_index']) for r in generate()}
    for r in controls.values():
        assert r['same_elf_and_roi']=='1' and int(r['matched_prefix_slices'])==20
        assert int(r['roi_start_tick'])-int(r['workbegin_tick'])==50_000_000
        assert int(r['roi_end_tick'])-int(r['roi_start_tick'])==34_000_000_000
        assert max(map(int,r['workbegin_ticks'].split('|')))==int(r['workbegin_tick'])
        for i in range(4):
            assert int(r[f'cpu{i}_read_misses_2ms'])>0 and float(r[f'cpu{i}_wait_ticks_per_miss'])>0 and float(r[f'cpu{i}_ipc_34ms'])>0
    orig=keyed('s2_baselines.csv',('layout','cpu'))
    for hz in ('105','120'):
        for i in range(4):
            v=orig['original',str(i)]
            for left,right in [('workbegin','workbegin_tick'),('roi_start','roi_start_tick'),
                               ('wait_per_miss_ticks',f'cpu{i}_wait_ticks_per_miss'),
                               ('read_misses_2ms',f'cpu{i}_read_misses_2ms'),('ipc_34ms',f'cpu{i}_ipc_34ms')]:
                assert v[left]==controls[hz,'0'][right]
    for sd in "1230":
        a,b=[r for (fps,seed),r in controls.items() if seed==sd]
        for k in a.keys()-{'fps','calibration','baseline'}:assert a[k]==b[k],(sd,k)
        for k in ('calibration','baseline'):
            assert a[k]!=b[k]
    for f,sd in controls:
        r=controls[f,sd]
        if sd!='0':
            for key,ms in (("calibration",2),("baseline",34)):
                assert f"base-f{f}-s{sd}-w{1000*ms}/attempt-" in r[key]
    assert len({r['workbegin_tick'] for r in controls.values()})==4
    print("4 seed permutations, matched 8 short/long base pairs")


def analyze():
    plan=generate()
    verify_inputs()
    cases=keyed("s4a_results.csv")
    from precision import overlay
    overlay('4A',cases.values())
    track=keyed("s4a_tracks.csv")
    proofs=keyed("s4a_conservation.csv")
    ref=keyed("reference/phase_holdout.csv")
    regression=keyed('s4a_regression.csv')
    assert len(regression)==4
    for name,q in regression.items():
        current=cases[name]
        assert current['mode']==C1 and current['seed_index']=='0'
        for k in ('fps','policy','cap'):assert current[k]==q[k]
        for k,v in dict(slices=340,exact_core_counters=61,exact_counters_including_gap=63,stats_dumps=340,
                        config_exact=1,feedback_exact=1,endpoint_exact=1,exit_code=0).items():
            assert int(q[k])==v,(name,k)
        assert int(q['equal_stats_lines'])>0 and q['source']
    assert len(cases)==32 and cases.keys()==track.keys()==proofs.keys()
    idx={}
    for r in cases.values():
        ident=(int(r['fps']),int(r['seed_index']),r["policy"],r["mode"])
        assert ident not in idx
        idx[ident]=r
    counts=[]
    balance=[]
    all_steps=[]
    paired=[]
    cross=[]
    for spec in plan:
        f,sd,p=spec['fps'],spec['seed_index'],spec['policy']
        m='confirm'+str(spec['confirm'])
        r=idx[f,sd,p,m]
        name=r['case']
        check_run(r)
        assert r['phase']==spec['phase']
        for k in ('cycles','cap','isp_delay_ps'):assert int(r[k])==spec[k]
        if not sd and m==C1:
            assert name in regression
            same_measure(ref[f"f{f}-c16-original-{p}"],r)
        count,steps=audit(track[name],r,cap=spec['cap'],confirm=spec['confirm'])
        for result,computed in [('filtered_up','held_up'),('upper_clamped','at_cap_up'),('up_signals','up_requests')]:
            if r.get(result):assert int(r[result])==count[computed]
        assert not r.get("slowest_core") or int(r['slowest_core'])==min(range(4),key=lambda i:float(r[f'cpu{i}_ratio']))
        counts.append(dict(case=name,**count))
        all_steps.extend(steps)
        balance.append(check_transport(r,proofs[name],spec['isp_deadlines'],spec['display_deadlines']))
        if m==C1:
            paired.append(dict(group=spec['group'],fps=f,seed_index=sd,policy=p,**pair(r,idx[f,sd,p,C2])))
        if p==R:
            cross.append(dict(group=spec['group'],fps=f,seed_index=sd,mode=m,**pair(r,idx[f,sd,G,m])))
    assert len(paired)==len(cross)==16 and len(all_steps)==10880
    # At the first point where C2 defers a slowdown, earlier decisions and control signals must agree.
    prefix=[]
    for r in paired:
        x,y=track[r['left']],track[r['right']]
        u,v=x['periods'].split('|'),y['periods'].split('|')
        j=next((i for i,(a,b) in enumerate(zip(u,v,strict=True)) if a!=b),len(u))
        assert j>0 and x['feedback'][:j]==y['feedback'][:j] and x['worst_cores'][:j]==y['worst_cores'][:j]
        if j<len(u):
            assert x['feedback'][j-1]=='U' and int(u[j])-int(v[j])==4
        prefix.append(dict(fps=r['fps'],seed_index=r['seed_index'],policy=r['policy'],same_slices=j,
                           first_new_slice=j+1 if j<len(u) else "",decision_core=x['worst_cores'][j-1] if j<len(u) else "",
                           C1_period=u[j] if j<len(u) else "",C2_period=v[j] if j<len(u) else ""))
    write('s4a_first_change.csv',prefix)
    write('s4a_checked_counts.csv',counts)
    write('s4a_accounting.csv',balance)
    write('s4a_steps.csv',all_steps)
    write('s4a_pairs.csv',paired)
    write('s4a_policy_pairs.csv',cross)
    write('s4a_summary.csv',group_stats(paired))
    for group in ('unseen','regression'):
        subset=[a for a in paired if a['group']==group]
        print(group,len(subset),'pairs. C1 / C2 passes',sum(r['left_pass'] for r in subset),sum(r['right_pass'] for r in subset))
    return paired

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    analyze()
