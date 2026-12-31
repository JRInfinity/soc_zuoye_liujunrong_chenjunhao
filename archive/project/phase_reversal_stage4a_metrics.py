"""Verify seed order, paired baselines, closed-loop feedback and Stage 4A outcomes."""

import argparse
import struct
import time
from functools import lru_cache
from itertools import product
from pathlib import Path

from check_run import l1d_read_sample, read_stats
from dram_forensics import command_from, edit_option
from media_boundary import atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_feedback_cap_metrics import FIELDS, GAPS, blocks, remove_options, window_metrics
from media_generalization_metrics import CORES, CORE_FIELDS
from media_order_cross_metrics import FIELDS as CORE_COUNTERS
from media_order_cross_metrics import SOURCES, cfg_equal, compare_diag, point_metrics, same_cpu_pair, snapshots
from media_phase_generalization_metrics import rasters
from media_qos_metrics import miss_rows
from phase_reversal_stage1 import POLICIES, option
from phase_reversal_stage1_metrics import WINDOWS, endpoints, longest_empty_slices, progress, region_lines, ring_lines, transport_slices
from phase_reversal_stage2_metrics import iter_short, media_occupancy, validate_hardware, workload_rows
from phase_reversal_stage3_metrics import attempt_records, controller_counts, deterministic_stats
from phase_reversal_stage4a import CAP, DEADLINES, DELAYS, MODES, RATES, REGRESSION, SLICES, design, hist_controls, hist_run, phase_check
from phase_reversal_stage4a_seed import NODE_COUNT, SEEDS, expected_chain, persist, sha
from scale_metrics import check


def tags(row):
    return {k: row[k] for k in ("case", "fps", "cycles", "phase", "seed_index", "policy", "mode", "cap", "isp_delay_ps", "scope")}


def read_manifest(batch):
    rows = csv_rows(batch/"manifest.csv")
    check(len(rows) == len({r["case"] for r in rows}) == 48, "Wrong Stage 4A manifest")
    group = {kind: [r for r in rows if r["scope"] == kind] for kind in ("baseline", "probe", "holdout", "regression")}
    check(tuple(map(len,group.values())) == (12,4,24,8), "Wrong frozen cases by scope")
    return rows, group


def seed_audit(batch, probes):
    built = csv_rows(batch/"seed_build.csv")
    check(len(built) == len(probes) == len(SEEDS), "Incomplete seed evidence")
    observed_rows, prefixes = [], []
    for build in built:
        seed = int(build["seed_index"])
        r = next(r for r in probes if int(r["seed_index"]) == seed)
        run = Path(r["run"])
        expected = expected_chain(SEEDS[seed])
        out = run/"observed-chain.u32le"
        observed = out.read_bytes()
        check(r["status"] == "complete" and successful(run) and "PROBE_EXIT" in (run/"simulation.log").read_text() and
              len(observed) == NODE_COUNT*4 and observed == expected == (batch/"seeds"/str(seed)/"expected-chain.u32le").read_bytes(),
              f"Executed chain differs from independent xorshift64/Fisher-Yates: {run}")
        check(option(command_from(run),"--binary") == build["probe_elf"] and
              sha(Path(build["main_elf"]).read_bytes()) == build["elf_sha256"] and
              sha(Path(build["probe_elf"]).read_bytes()) == build["probe_elf_sha256"], f"Wrong seed ELF: {run}")
        prefix = observed[:256*4]
        persist(batch/"seeds"/str(seed)/"observed-first256.u32le", prefix)
        check(len(set(struct.unpack(f"<{NODE_COUNT}I",observed))) == NODE_COUNT and
              sha(prefix) == build["expected_first256_sha256"] and sha(observed) == build["expected_full_sha256"],
              f"Bad execution prefix or incomplete cycle: {run}")
        observed_rows.append({**build, "observed_first256_sha256":sha(prefix), "observed_full_sha256":sha(observed),
                              "execution_and_simulation_match":1,"probe_exit_code":0,"probe_run":str(run)})
        prefixes.extend(dict(seed_index=seed, ordinal=i, node_index=value) for i,value in enumerate(struct.unpack("<256I",prefix)))
    check(len({r["observed_full_sha256"] for r in observed_rows}) == len({r["observed_first256_sha256"] for r in observed_rows}) == len(SEEDS),
          "Executed seed sequences repeat")
    atomic_csv(batch/"seed_audit.csv",observed_rows)
    atomic_csv(batch/"seed_first256_indices.csv",prefixes)
    print("SEED AUDIT: four executed RV64 chain probes match independent permutations (all 65536 entries)",flush=True)
    return {int(r["seed_index"]):Path(r["main_elf"]) for r in observed_rows}


def mixed_binding(run, binary):
    listed = info(run)["binaries"]
    check(listed[0] == listed[2] == str(binary) and listed[1] == listed[3] and Path(listed[1]).name == "streaming",f"Changed CPU assignment: {run}")
    for i, program in enumerate(listed):
        process = configuration(run)[f"system.cpu{i}.workload"]
        check(process["cmd"] == program and int(process["pid"]) == 100+i,f"Mixed process ID or ELF: {run}")
    return listed


def control_meta(path, fps, binary, slices, phase):
    a, cfg = info(path), configuration(path)
    listed = mixed_binding(path,binary)
    check(successful(path) and a["mode"] == "cpu-only" and a["roi_slices"] == slices and a["roi_end"]-a["roi_start"] == 100_000_000*slices and
          a["roi_start"]-a["workbegin"] == 50_000_000 and a["clock_period_ticks"] == 1000 and a["binaries"] == listed and
          len(a["workbegin_ticks"]) == 4 and a["workbegin_ticks"][-1] == a["workbegin"] and
          not a["feedback"] and not a["replay_periods"] and a["npu_start_ticks"] == [None,None] and
          all(not any(s) for s in (*a["stream_start"],*a["stream_end"])) and
          all(cfg[f"system.stream{i}"].getint("fps") == fps for i in range(2)) and cfg["system.stream0"].getint("phase") == phase,
          f"CPU-only geometry/ROI/activation mismatch: {path}")
    return a


@lru_cache(maxsize=None)
def paired_controls(fps, seed, cal, base, binary):
    a, b = (control_meta(p,fps,binary,n,DELAYS[fps]) for p,n in ((cal,20),(base,SLICES)))
    check(same_cpu_pair(a,b) and a["workbegin"] == b["workbegin"], f"Mismatched CPU-only controls: {cal} vs {base}")
    validate_hardware(configuration(cal),configuration(base))
    long = blocks(base,baseline=True)
    short = list(iter_short(cal))
    check(len(short) == 20 and all(int(x[k]) == y[k] for x,y in zip(short,long[:20],strict=True) for k in ("simTicks",*CORE_FIELDS)),
          f"CPU-only 2 ms/34 ms raw prefix differs: {cal} vs {base}")
    stats = read_stats(cal/"stats.txt")
    wait = [l1d_read_sample(stats,core) for core in CORES]
    row = dict(fps=fps,seed_index=seed,workbegin_tick=a["workbegin"],roi_start_tick=a["roi_start"],roi_end_tick=b["roi_end"],
               workbegin_ticks="|".join(map(str,a["workbegin_ticks"])),same_elf_and_roi=1,matched_prefix_slices=20,
               **{f"cpu{i}_read_misses_2ms":count for i,(_,count) in enumerate(wait)},
               **{f"cpu{i}_wait_ticks_per_miss":total/count for i,(total,count) in enumerate(wait)},
               **{f"cpu{i}_ipc_34ms":long[-1][f"system.{c}.commitStats0.numInsts"]/long[-1][f"system.{c}.numCycles"] for i,c in enumerate(CORES)},
               calibration=str(cal),baseline=str(base))
    return long,[t/n for t,n in wait],row


def entry_command(entry,run,templates):
    expected = templates[entry["case"]].copy()
    if entry["scope"] == "holdout":
        edit_option(expected,"--feedback-baseline",Path(entry["calibration"])/"stats.txt")
    cmd = command_from(run)
    check(remove_options(cmd) == remove_options(expected),f"Written command differs from frozen case template: {run}")
    return cmd


def option_or(command,flag,default):
    return option(command,flag) if flag in command else default


def validate_mixed(entry, run, templates, binary):
    fps, cap, cycles, delay = map(int,(entry["fps"],entry["cap"],entry["cycles"],entry["isp_delay_ps"]))
    cal,base = (Path(entry[k]) for k in ("calibration","baseline"))
    data = info(run)
    locked = info(Path(entry["source"]))
    cfg = configuration(run)
    old_cfg = configuration(Path(entry["source"]))
    expected = {"--stream-fps":str(fps),"--compute-cycles":str(cycles),"--compute-cycles-second":str(cycles),
                "--roi-slices":"340","--roi-ticks":"34000000000","--budget-period":"24","--feedback-max-period":str(cap),
                "--feedback-baseline":str(cal/"stats.txt"),"--dma-service":"4us","--dma-policy":"rt" if entry["policy"] == "rt" else "slack"}
    cmd = entry_command(entry,run,templates)
    confirmation = option_or(cmd,"--feedback-up-confirm","1")
    check(all(option(cmd,k) == v for k,v in expected.items()) and confirmation == entry["mode"][-1] and
          option_or(cmd,"--isp-phase","0ps") == f"{delay}ps" and option_or(cmd,"--stream-prefill","50us") == "50us" and
          option_or(cmd,"--warmup-ticks","50000000") == "50000000" and mixed_binding(run,binary) == data["binaries"],
          f"Effective argument or CPU assignment mismatch: {run}")
    check(successful(run) and same_cpu_pair(data,info(base)) and same_cpu_pair(data,info(cal)) and
          data["roi_end"] == info(base)["roi_end"] and data["roi_end"]-data["roi_start"] == 34_000_000_000 and
          not data["replay_periods"] and len(data["feedback"]) == SLICES and
          all(data[k] == locked[k] for k in ("mode","cpu_count","npu_count","memory_channels","clock_period_ticks","ticks_per_second",
                                             "stream_types","dma_policy","budget_period","wait_stats","roi_slices","cause")) and
          data["npu_start_ticks"] == [data["workbegin"]]*2 and
          [s[-1] for s in data["stream_start"]] == [data["workbegin"]+delay,data["roi_start"]],f"ROI, timing or paired baseline differs: {run}")
    validate_hardware(cfg,configuration(base))
    validate_hardware(cfg,old_cfg)
    check(len(region_lines(run)) == 4 and region_lines(run) == region_lines(Path(entry["source"])),f"DMA physical ranges changed: {run}")
    check(cfg.sections() == old_cfg.sections(), f"Changed SoC SimObject graph: {run}")
    allowed = {"system.cpu0.workload":{"cmd"},"system.cpu2.workload":{"cmd"},"system.stream0":{"fps","phase"},"system.stream1":{"fps"}}
    for key in cfg.sections():
        actual = {subkey for subkey in cfg[key].keys() | old_cfg[key].keys() if cfg[key].get(subkey) != old_cfg[key].get(subkey)}
        check(actual <= (allowed.get(key,set()) if entry["scope"] == "holdout" else set()),f"Unexpected config changed: {run}/{key}/{actual}")
    return data,cfg,dict(**tags(entry),feedback_confirmation=confirmation,buffer_lines=cfg["system.stream1"].getint("buffer_lines"),
                         display_prefill_ps=cfg["system.stream1"].getint("prefill"), workbegin_tick=data["workbegin"],roi_start_tick=data["roi_start"],
                         roi_end_tick=data["roi_end"],calibration=str(cal),baseline=str(base),
                         **{f"{key[2:].replace('-','_')}_occurrences":cmd.count(key) for key in expected})


def feedback_rows(entry,data,raw,refs):
    required = int(entry["mode"][-1])
    cap = int(entry["cap"])
    previous = [(0,0)]*4
    period, streak = 24,0
    records = []
    for i, (stat, observed) in enumerate(zip(raw,data["feedback"],strict=True),1):
        current = [l1d_read_sample(stat,core) for core in CORES]
        deltas = [(a[0]-b[0],a[1]-b[1]) for a,b in zip(current,previous,strict=True)]
        check(all(t > 0 and n > 0 for t,n in deltas),f"Missing demand-read wait sample: {entry['case']}/{i}")
        waits = [t/n/ref for (t,n),ref in zip(deltas,refs,strict=True)]
        core = waits.index(max(waits))
        signal = "U" if waits[core] > 1.12 else "D" if waits[core] < 1.05 else "H"
        streak = streak+1 if signal == "U" else 0
        proposed = period+4*(streak >= required)-4*(signal == "D")
        next_period = min(cap,max(8,proposed))
        tick = data["roi_start"]+stat["simTicks"]
        applied = i < SLICES
        check(observed == dict(tick=tick,period_cycles=period,core_wait_ratios=waits,next_period_cycles=next_period),
              f"Independent feedback check failed: {entry['case']}/{i}")
        records.append(dict(slice=i,period_cycles=period,signal=signal,worst_core=core,max_wait_ratio=waits[core],high_streak=streak,
                            proposed_period=proposed,next_period_cycles=next_period,applied_next_period=next_period if applied else "",
                            applied_up=int(applied and next_period > period),applied_down=int(applied and next_period < period),
                            filtered_up=int(signal == "U" and streak < required),upper_clamped=int(proposed > cap),lower_clamped=int(proposed < 8),
                            entered_upper=int(applied and next_period > period and next_period == cap),
                            entered_lower=int(applied and next_period < period and next_period == 8),end_tick=tick,
                            **{f"wait{i}":x for i,x in enumerate(waits)},**{f"wait_ticks{i}":x[0] for i,x in enumerate(deltas)},
                            **{f"wait_misses{i}":x[1] for i,x in enumerate(deltas)}))
        period,previous = next_period,current
    last = records[-1]
    n = controller_counts(records)
    check(n["up_signals"] == n["applied_up"]+n["filtered_up"]+n["upper_clamped"]+(last["next_period_cycles"] > last["period_cycles"]) and
          n["down_signals"] == n["applied_down"]+n["lower_clamped"]+(last["next_period_cycles"] < last["period_cycles"]),
          f"Feedback decision counts do not balance: {entry['case']}")
    return records


def join_counters(entry,data,raw,controls,plan,increments):
    tick = data["roi_start"]
    fps = int(entry["fps"])
    clock = data["clock_period_ticks"]
    initial = 24*clock
    gate = data["workbegin"]+((tick-data["workbegin"])//initial+1)*initial
    for stat,control,scheduled,row in zip(raw,controls,plan,increments,strict=True):
        count = row["dma_budget.slots"]
        spacing = control["period_cycles"]*clock
        after = gate+count*spacing
        end = control["end_tick"]
        check(control["slice"] == row["slice"] and control["period_cycles"] == row["period_cycles"] == scheduled["period_cycles"] and
              count == scheduled["expected_slots"] > 0 and tick < gate <= end and after-spacing <= end < after,
              f"DMA event carry or actual opportunities differ: {entry['case']}/{row['slice']}")
        for j,media in enumerate(("isp","display")):
            epoch = data["stream_start"][j][-1]
            got = row[f"stream{j}.rasterLines"]
            expected = ((end-epoch)*fps*1080//10**12)-((tick-epoch)*fps*1080//10**12)
            check(got == expected, f"Wrong raster count: {entry['case']}/{row['slice']}/{media}")
            row[f"{media}_raster_lines"] = got
        t,o,n,a = (row[f"dma_budget.mediaGuard{k}"] for k in ("Triggers","Overrides","FromNpu","OverAging"))
        check(0 <= n <= o <= t <= row["dma_budget.grants"] and 0 <= a <= o and (entry["policy"] == "guard1024" or t == 0),
              f"Media guard accounting differs: {entry['case']}/{row['slice']}")
        row.update(control,start_us=(row["slice"]-1)*100,end_us=row["slice"]*100,slots=count,grants=row["dma_budget.grants"],
                   first_slot_tick=gate,carried_next_slot_tick=after,max_gap0_us_to_here=stat[GAPS[0]]/1e6,max_gap1_us_to_here=stat[GAPS[1]]/1e6)
        tick,gate = end,after


def audit_reference(entry,run,data):
    old = Path(entry["source"])
    old_data = info(old)
    period = [r["period_cycles"] for r in data["feedback"]]
    plan = list(opportunities(period,data))
    compare_diag(run,old,SLICES,plan,True)
    check(data == old_data and blocks(run) == blocks(old) and ring_lines(run) == ring_lines(old) and
          cfg_equal(configuration(run),configuration(old)),f"Regression changed full control, endpoints or SimObject config: {run}")
    exact,hostdiff,dumps = deterministic_stats(run,old)
    return dict(case=entry["case"],fps=entry["fps"],policy=entry["policy"],cap=entry["cap"],slices=SLICES,
                exact_core_counters=len(CORE_COUNTERS),exact_counters_including_gap=len(FIELDS),stats_dumps=dumps,equal_stats_lines=exact,
                host_stat_lines_different=hostdiff,feedback_exact=1,endpoint_exact=1,config_exact=1,
                exit_code=0,source=str(old))


def evaluate(batch,entry,templates,binary):
    run = Path(entry["run"])
    data,cfg,effective = validate_mixed(entry,run,templates,binary)
    fps,seed = int(entry["fps"]),int(entry["seed_index"])
    cal,base = (Path(entry[k]) for k in ("calibration","baseline"))
    denominator,refs,control = paired_controls(fps,seed,cal,base,binary)
    raw = blocks(run)
    control_rows = feedback_rows(entry,data,raw,refs)
    periods = [r["period_cycles"] for r in control_rows]
    check(periods[0] == 24 and all(8 <= p <= CAP[fps] and p%4 == 0 for p in periods),f"Gate bound mismatch: {run}")
    plan = list(opportunities(periods,data))
    meta = dict(**tags(entry),track="live",isp_phase_ticks=DELAYS[fps])
    _,proof,rows = point_metrics(meta,run,{**data,"replay_periods":periods},plan,SLICES,base)
    join_counters(entry,data,raw,control_rows,plan,rows)
    transport_slices(rows,proof,run)
    media_occupancy(data,rows,run)
    raster,_ = rasters(meta,run,data,rows)
    raster = tags(entry) | raster
    losses = miss_rows(run,entry["case"],cfg,data,rows,periods)
    deadlines = tuple(sum(r[f"{media}_raster_lines"] for r in rows) for media in ("isp","display"))
    check(deadlines == DEADLINES[fps] and len(losses) == sum(r["stream0.overflowLines"]+r["stream1.underflowLines"] for r in rows),
          f"Wrong media deadline count or missing trace: {run}")
    if entry["scope"] == "holdout":
        check(abs(raster["nearest_min_ticks"]-raster["line_period_ticks"]/4) <= 1 and
              abs(raster["nearest_max_ticks"]-raster["line_period_ticks"]/4) <= 1,f"Quarter-line phase mismatch: {run}")
    last = rows[-1]
    windows = {}
    for name,start,end in WINDOWS:
        subset = rows[start:end]
        item = dict(**tags(entry),window=name,first_us=start*100,last_us=end*100,
                    **window_metrics(raw,denominator,rows,start,end),**progress(subset),**controller_counts(subset))
        for n in range(2):
            item[f"npu{n}_tiles_per_ms"] = item[f"npu{n}_tiles"]*10/(end-start)
            item[f"npu{n}_max_empty_slices"] = longest_empty_slices(subset,f"npu{n}.completedTiles")
        windows[name] = item
    full,pre = windows["full"],windows["first17"]
    tail = windows["last17"]
    for k in ("slots","grants","npu0_tiles","npu1_tiles","isp_loss","display_loss","isp_raster_lines","display_raster_lines"):
        check(full[k] == pre[k]+tail[k], f"Half-window counts do not add up: {run}/{k}")
    worst_point = min((r[f"{c}_ratio"],i,j) for i,r in enumerate(rows,1) for j,c in enumerate(CORES))
    summary = dict(**tags(entry),track="live",
                   **{k:full[k] for k in ("slots","grants",*(f"{c}_ratio" for c in CORES),"min_ipc","worst_slice_ipc","low_slices",
                                          "low_core_slices","npu0_tiles","npu1_tiles")},
                   max_gap0_us=raw[-1][GAPS[0]]/1e6,max_gap1_us=raw[-1][GAPS[1]]/1e6,
                   **{k:full[k] for k in ("isp_loss","display_loss","guard_overrides")},
                   pre_slots=pre["slots"],pre_npu0=pre["npu0_tiles"],pre_npu1=pre["npu1_tiles"],pre_isp_loss=pre["isp_loss"],
                   pre_display_loss=pre["display_loss"],passes=full["passes"],**controller_counts(rows),
                   slowest_core=min(range(4),key=lambda i:full[f"cpu{i}_ratio"]),worst_slice=worst_point[1],worst_slice_core=worst_point[2],
                   peak_period=max(periods),min_period=min(periods))
    paths = batch/"analysis"/entry["case"]
    paths.mkdir(parents=True,exist_ok=True)
    atomic_csv(paths/"absolute_100us.csv",[dict(slice=i,absolute_tick=data["roi_start"]+r["simTicks"],**r) for i,r in enumerate(raw,1)])
    atomic_csv(paths/"increments_100us.csv",rows)
    states = endpoints(meta,run,data)
    start_states = snapshots(run)
    init = (data["stream_start"], [start_states[f"npu{i}",data["roi_start"]] for i in range(2)],
            [line for line in ring_lines(run) if f"tick={data['roi_start']} " in line])
    compact = dict(case=entry["case"],**{k:proof[k] for k in ("slots","grants","idle",*(f"{tag}_requests" for tag in SOURCES))},
                   isp_deadlines=deadlines[0],display_deadlines=deadlines[1],
                   **{k:proof[k] for k in ("npu0_unfinished_credit_delta","npu1_unfinished_credit_delta","npu_credit_delta")},
                   retry_and_inflight_match=1,endpoint_credit_match=1,segments_checked=SLICES)
    track = dict(case=entry["case"],periods="|".join(map(str,periods)),feedback="".join(r["signal"] for r in rows),
                 worst_cores="".join(str(r["worst_core"]) for r in rows))
    raw_proof = dict(**tags(entry),**{k:v for k,v in proof.items() if k not in tags(entry)},
                     last_signal=last["signal"],last_active_period=last["period_cycles"],last_not_applied_period=last["next_period_cycles"])
    print(f"AUDIT {entry['case']} slots={full['slots']} tiles={full['npu0_tiles']}+{full['npu1_tiles']} "
          f"ipc={full['min_ipc']:.6f} losses={full['isp_loss']}/{full['display_loss']} pass={full['passes']}",flush=True)
    return dict(summary=summary,track=track,compact=compact,raw_proof=raw_proof,windows=windows,states=states,raster=raster,
                losses=losses,effective=effective,control=control,raw=raw,rows=rows,initial=init,run=run)


def compare_pairs(results):
    grouped = {}
    for value in results:
        r = value["summary"]
        key = tuple(r[n] for n in ("scope","fps","cycles","phase","seed_index","policy","cap","isp_delay_ps"))
        bucket = grouped.setdefault(key,{})
        check(r["mode"] not in bucket,f"Duplicate matched policy arm: {key}")
        bucket[r["mode"]] = value
    pairs = []
    for key,bucket in grouped.items():
        check(set(bucket) == set(MODES),f"Missing feedback arm: {key}")
        a,b = (bucket[m] for m in MODES)
        check(a["initial"] == b["initial"],f"Warmup state differs before feedback: {key}")
        first_decision = next((i for i,(x,y) in enumerate(zip(a["rows"],b["rows"],strict=True),1)
                               if x["next_period_cycles"] != y["next_period_cycles"]),None)
        first_period = next((i for i,(x,y) in enumerate(zip(a["rows"],b["rows"],strict=True),1)
                             if x["period_cycles"] != y["period_cycles"]),None)
        first_raw = next((i for i,(x,y) in enumerate(zip(a["raw"],b["raw"],strict=True),1) if x != y),None)
        check((first_period is None and first_decision in (None,SLICES) and first_raw is None) or
              (first_period is not None and first_decision == first_period-1 and first_raw is not None and first_raw >= first_period),
              f"Raw counters differ before first effective update: {key}")
        for window,_,_ in WINDOWS:
            ref,trial = a["windows"][window],b["windows"][window]
            before = ref["npu0_tiles"]+ref["npu1_tiles"]
            after = trial["npu0_tiles"]+trial["npu1_tiles"]
            both = bool(a["summary"]["passes"] and b["summary"]["passes"] and ref["passes"] and trial["passes"])
            old = a["rows"][first_decision-1] if first_decision else {}
            new = b["rows"][first_decision-1] if first_decision else {}
            pairs.append(dict(zip(("scope","fps","cycles","phase","seed_index","policy","cap","isp_delay_ps"),key,strict=True)) |
                         dict(window=window,confirm1_case=ref["case"],confirm2_case=trial["case"],confirm1_pass=ref["passes"],confirm2_pass=trial["passes"],
                              confirm1_tiles=before,confirm2_tiles=after,delta_tiles=after-before,
                              pct_tiles_if_both_pass=100*(after-before)/before if both and before else "",
                              **{f"delta_{k}":trial[k]-ref[k] for k in ("slots","grants","min_ipc","worst_slice_ipc","npu0_tiles","npu1_tiles",
                                                                      "isp_loss","display_loss","low_slices","low_core_slices","applied_up","applied_down")},
                              first_different_decision=first_decision,first_different_active_period=first_period,first_different_raw_counter=first_raw,
                              first_decision_confirm1_next=old.get("next_period_cycles",""),first_decision_confirm2_next=new.get("next_period_cycles",""),
                              first_decision_core=old.get("worst_core",""),first_decision_wait=old.get("max_wait_ratio","")))
    return pairs


def exports(batch,values):
    summaries = [value["summary"] for value in values]
    tracks = [value["track"] for value in values]
    atomic_csv(batch/"results.csv",summaries)
    atomic_csv(batch/"results-part1.csv",summaries[:16])
    atomic_csv(batch/"results-part2.csv",summaries[16:])
    atomic_csv(batch/"tracks.csv",tracks)
    for i in range(0,len(tracks),6):
        atomic_csv(batch/f"tracks-part{i//6+1}.csv",tracks[i:i+6])
    for name,key in (("conservation_summary","compact"),("conservation_details","raw_proof"),("raster_phase","raster"),("effective_parameters","effective")):
        atomic_csv(batch/f"{name}.csv",[value[key] for value in values])
    controls = list({(v["control"]["fps"],v["control"]["seed_index"]):v["control"] for v in values}.values())
    atomic_csv(batch/"baseline_audit.csv",controls)
    baseline_series(batch,controls)
    atomic_csv(batch/"windows.csv",[row for value in values for row in value["windows"].values()])
    atomic_csv(batch/"endpoint_states.csv",[dict(mode=v["summary"]["mode"],seed_index=v["summary"]["seed_index"],fps=v["summary"]["fps"],**row)
                                             for v in values for row in v["states"]])
    comparisons = compare_pairs(values)
    atomic_csv(batch/"paired_windows.csv",comparisons)
    atomic_csv(batch/"paired_effects.csv",[row for row in comparisons if row["window"] == "full"])
    losses = [r for v in values for r in v["losses"]]
    fields = list(losses[0]) if losses else ["case","source","index","event","raster_tick","roi_elapsed_us","interval","issue_period_cycles"]
    atomic_csv(batch/"loss_events.csv",losses,fields)
    evidence = []
    for value in values:
        case = value["summary"]
        for row in workload_rows(case["case"],value["run"]):
            evidence.append(dict(fps=case["fps"],seed_index=case["seed_index"],**row))
    atomic_csv(batch/"workload_evidence.csv",evidence)


def baseline_series(batch,controls):
    for c in controls:
        for key,slices in (("calibration",20),("baseline",SLICES)):
            run = Path(c[key])
            samples = iter_short(run) if key == "calibration" else blocks(run,baseline=True)
            absolute = [{k:int(raw[k]) for k in ("simTicks",*CORE_FIELDS)} for raw in samples]
            check(len(absolute) == slices,f"Missing baseline series: {run}")
            past = {k:0 for k in CORE_FIELDS}
            rows = []
            for i,sample in enumerate(absolute,1):
                increments = {k:sample[k]-past[k] for k in CORE_FIELDS}
                rows.append(dict(slice=i,simTicks=sample["simTicks"],**increments))
                past = sample
            folder = batch/"analysis"/f"base-f{c['fps']}-s{c['seed_index']}-{key}"
            folder.mkdir(parents=True,exist_ok=True)
            atomic_csv(folder/"absolute_100us.csv",[dict(slice=i,**row) for i,row in enumerate(absolute,1)])
            atomic_csv(folder/"increments_100us.csv",rows)


def reference_audit(batch,regressions,templates,binary):
    audits = []
    for e in regressions:
        path = Path(e["run"])
        data,_,_ = validate_mixed(e,path,templates,binary)
        audits.append(audit_reference(e,path,data))
    atomic_csv(batch/"regression_reference.csv",audits)
    print("REGRESSION REFERENCE: four 340-slice default runs match original deterministic statistics and endpoints",flush=True)


def follow(batch,templates,binaries):
    finished = {}
    audited = set()
    while True:
        manifest,groups = read_manifest(batch)
        check(not any(e["status"] in ("failed","blocked") for e in manifest), "Stage 4A run failed; preserve its attempt before retrying")
        if len(audited) < 4:
            refs = [e for e in groups["regression"] if e["mode"] == "confirm1" and e["status"] == "complete"]
            for e in refs:
                if e["case"] in audited:
                    continue
                path = Path(e["run"])
                data,_,_ = validate_mixed(e,path,templates,binaries[0])
                proof = audit_reference(e,path,data)
                current = batch/"regression_reference.csv"
                existing = csv_rows(current) if current.exists() else []
                atomic_csv(current,[x for x in existing if x["case"] != e["case"]]+[proof])
                audited.add(e["case"])
                print(f"REGRESSION REFERENCE: {e['case']} fully matched",flush=True)
        for e in (*groups["holdout"],*groups["regression"]):
            if e["status"] != "complete" or e["case"] in finished:
                continue
            finished[e["case"]] = evaluate(batch,e,templates,binaries[int(e["seed_index"])])
            atomic_csv(batch/"results-partial.csv",[v["summary"] for v in finished.values()])
        if len(finished) == 32:
            check(len(audited) == 4 and all(e["status"] == "complete" for e in manifest),"Incomplete frozen experiment or reference audit")
            attempt_records(batch,manifest)
            exports(batch,[finished[e["case"]] for e in (*groups["holdout"],*groups["regression"])])
            return
        time.sleep(10)


def run(batch, mode):
    phase_check()
    manifest, groups = read_manifest(batch)
    if mode == "baseline-export":
        baseline_series(batch,csv_rows(batch/"baseline_preflight.csv"))
        return
    binaries = seed_audit(batch,groups["probe"])
    if mode == "seed-only":
        return
    gem5 = command_from(hist_run(105,"rt"))[0]
    templates = {row["case"]:cmd for row,cmd in design(batch,binaries,batch/"system_confirm.py",batch/"probe_config.py",gem5)}
    if mode == "follow":
        follow(batch,templates,binaries)
        return
    if mode == "preflight":
        results = []
        refs = {(int(e["fps"]),int(e["seed_index"]),int(e["roi_slices"])):Path(e["run"])
                for e in groups["baseline"] if e["status"] == "complete"}
        for fps,seed in product(RATES,range(1,4)):
            paths = [refs.get((fps,seed,r)) for r in (20,SLICES)]
            if all(paths):
                _,_,proof = paired_controls(fps,seed,*paths,binaries[seed])
                results.append(proof)
        for fps in REGRESSION:
            _,_,proof = paired_controls(fps,0,*hist_controls(fps,"rt"),binaries[0])
            results.append(proof)
        atomic_csv(batch/"baseline_preflight.csv",results)
        print(f"Baseline preflight: {len(results)} ready pairs",flush=True)
        return
    regressions = [e for e in groups["regression"] if e["mode"] == "confirm1"]
    check(len(regressions) == 4 and all(e["status"] == "complete" for e in regressions),"All regression confirm1 runs must finish before acceptance")
    reference_audit(batch,regressions,templates,binaries[0])
    if mode == "references-only":
        return
    check(all(e["status"] == "complete" for e in manifest),"Not all Stage 4A cases have completed")
    attempt_records(batch,manifest)
    values = [evaluate(batch,entry,templates,binaries[int(entry["seed_index"])]) for entry in (*groups["holdout"],*groups["regression"])]
    exports(batch,values)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch",type=Path)
    parser.add_argument("--audit",choices=("full","seed-only","preflight","references-only","follow","baseline-export"),default="full")
    args = parser.parse_args()
    run(args.batch.resolve(),args.audit)
