
"""Validate last-effective argv against archived plan, gem5 metadata and frozen inputs."""
import json
import shlex
from pathlib import Path
from prepare import DIR, T, read_csv, source_run, write_csv
from run import latest, plan
from sample_metrics import controller_parameters

def main():
    results=[]
    for case,mode,phase,sample in plan("all"):
        path=latest(case)
        receipt=json.loads((path/"receipt.json").read_text())
        meta=json.loads((path/"run.json").read_text())
        argv=shlex.split((path/"command.txt").read_text())
        source=shlex.split((source_run(f"p{phase}-c2")/"command.txt").read_text())
        assert argv==receipt["argv"] and receipt["exit_code"]==0 and argv[0]==source[0],case
        assert receipt["sample_us"]==sample and receipt["phase_us"]==phase,case
        def last(flag, fallback=None):
            return next((argv[i+1] for i in range(len(argv)-2,2,-1) if argv[i]==flag),fallback)
        def inherited(flag):
            return next(source[i+1] for i in range(len(source)-2,2,-1) if source[i]==flag)
        for flag in ("--gem5-source","--binary","--binary-second","--input","--input-second"):
            assert last(flag)==inherited(flag),(case,flag)
        for flag,value in dict(cpu_count=4,npu_count=2,output_ring_tiles=64,max_in_flight=8,
                        compute_cycles=256,compute_cycles_second=256,stream_fps=75,roi_ticks=40_000_000_000,
                        feedback_max_period=68,dynamic_epoch_ns=25_000_000,dynamic_phase_us=phase,
                        roi_slices=800 if sample==50 else 400,
                        feedback_sample_us=sample,budget_period=24).items():
            assert int(last("--"+flag.replace("_","-")))==value,(case,flag,value)
        assert last("--dma-policy")=="rt" and last("--streams")=="isp,display",case
        assert meta["roi_start"]==25_000_000_000 and meta["roi_end"]==65_000_000_000
        assert 50_000_000==meta["roi_start"]-meta["dma_launch_tick"]
        assert last("--mode")==("cpu-only" if mode=="cpu-only" else "performance")
        if mode=="cpu-only":
            assert last("--feedback-baseline") is None and last("--feedback-up-confirm") is None
        else:
            assert Path(last("--feedback-baseline"))==source_run("calibration")/"stats.txt"
            assert last("--feedback-up-confirm")=="2"
        threshold,boost,minimum=controller_parameters(mode)
        assert last("--feedback-severe-threshold")== (str(threshold) if threshold is not None else None)
        assert last("--feedback-severe-step")== (str(boost) if boost is not None else None)
        assert int(last("--feedback-severe-min-misses","0"))==minimum
        results.append(dict(case=case,mode=mode,phase_us=phase,sample_us=sample,initial=24,pmax=68,severe_threshold=threshold,
                            step=boost,min_misses=minimum,snapshots=meta["roi_slices"],decision_count=len(meta["feedback"]),
                            roi_ticks=40_000_000_000,warmup_ticks=50_000_000,last_effective_argv_matches=1))
    write_csv(DIR/"argv_audit.csv",results)

if __name__=="__main__":
    main()
