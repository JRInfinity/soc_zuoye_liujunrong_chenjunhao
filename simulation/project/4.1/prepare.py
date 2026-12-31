"""Prepare an isolated simulator/configuration snapshot and the phase workload."""
import argparse
import difflib
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

DIR = Path(__file__).resolve().parent
PROJECT = DIR.parent
OLD = PROJECT / "runs/phase-reversal-stage3.7rm3begk/cases/confirm1-original-rt/attempt-02"
ORIGIN = (Path(__import__("os").environ.get("FINAL_GEM5_WORK", str(Path.home() / "soc-final-build"))))
GEM5 = ORIGIN / "media-guard-build.3KMgsk/built.UtfDY6/gem5.opt"
EXPECTED = "87bc455378ad8fc17499ac2b6311289adeed1336b307df66c206559dd0c4a09e"
EPOCH_NS = 25_000_000

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(8 << 20), b""):
            h.update(block)
    return h.hexdigest()

def create_config():
    src = OLD.parent.parent.parent / "system_confirm.py"
    old = src.read_text()
    new = old
    def replace(a, b):
        nonlocal new
        if new.count(a) != 1:
            raise RuntimeError(f"Patch anchor missing: {a}")
        new = new.replace(a,b)
    replace('def simulate_for(ticks):\n    start = m5.curTick()',
'''def simulate_for(ticks, marker=None):
    start = m5.curTick()
    if marker is not None:
        deadline = start + ticks
        while m5.curTick() < deadline:
            event = m5.simulate(deadline - m5.curTick())
            if event.getCause() == "workbegin" and event.getCode() >= 1000:
                marker(event.getCode(), m5.curTick())
            elif event.getCause() != "simulate() limit reached" or m5.curTick() != deadline:
                raise RuntimeError(f"Unexpected event {event.getCause()} at {m5.curTick()}")
        return m5.curTick()''')
    replace('    args = parser.parse_args()', '''    parser.add_argument("--dynamic-phase-us", type=int)
    parser.add_argument("--dynamic-epoch-ns", type=int, default=25000000)
    args = parser.parse_args()''')
    replace('        cpu.workload = Process(cmd=[binary], pid=100 + index)', '''        command = [binary, str(index)] if args.dynamic_phase_us and index in (1, 3) else [binary]
        cpu.workload = Process(cmd=command, pid=100 + index)''')
    replace('    replay_periods = periods', '''    phase_file = None
    record_phase = None
    dma_launch_tick = workbegin
    if args.dynamic_phase_us:
        if cpu_count != 4 or args.mode not in ("performance", "cpu-only"):
            raise ValueError("Dynamic workload requires four CPUs in a timed ROI")
        phase_file = (out / "switches.tsv").open("w", buffering=1)
        phase_file.write("cpu\\tphase_index\\tstate\\ttarget_tick\\tactual_tick\\terror_ps\\n")
        def record_phase(code, tick):
            index, cpu = divmod(code - 1000, 10)
            target = args.dynamic_epoch_ns * 1000 + index * args.dynamic_phase_us * 1000000
            if cpu not in (1, 3) or tick < target:
                raise ValueError(f"Bad phase marker {code} at {tick}; target {target}")
            state = "stream" if index % 2 else "compute"
            phase_file.write(f"{cpu}\\t{index}\\t{state}\\t{target}\\t{tick}\\t{tick-target}\\n")
        launch = args.dynamic_epoch_ns * 1000 - args.warmup_ticks
        if launch <= workbegin:
            raise ValueError(f"Workloads not ready for common epoch: {markers}")
        dma_launch_tick = simulate_for(launch - workbegin, record_phase)
    replay_periods = periods''')
    replace('        simulate_for(args.warmup_ticks)','        simulate_for(args.warmup_ticks, record_phase)')
    replace('            end = simulate_for(args.roi_ticks // args.roi_slices)','            end = simulate_for(args.roi_ticks // args.roi_slices, record_phase)')
    replace('''                ratios = [(now[0] - prior[0]) / (now[1] - prior[1]) / baseline
                          for now, prior, baseline in zip(current, previous, baseline_wait)]
                previous = current
                max_wait = max(ratios)
                high_wait_streak = high_wait_streak + 1 if max_wait > 1.12 else 0''','''                ratios = [(now[0] - prior[0]) / (now[1] - prior[1]) / baseline
                          if now[1] != prior[1] else None
                          for now, prior, baseline in zip(current, previous, baseline_wait)]
                previous = current
                max_wait = max((value for value in ratios if value is not None), default=None)
                high_wait_streak = high_wait_streak + 1 if max_wait is not None and max_wait > 1.12 else 0''')
    replace('                current = [l1d_read_sample(stats, core) for core in core_names]', '''                # gem5 suppresses zero-valued vectors until a core has a sample.
                if args.dynamic_phase_us:
                    current = [
                        tuple(int(stats.get(f"system.{core}.dcache.ReadReq.{name}::{core}.data", 0))
                              for name in ("missLatency", "misses"))
                        for core in core_names
                    ]
                else:
                    current = [l1d_read_sample(stats, core) for core in core_names]''')
    replace('                elif max_wait < 1.05:', '                elif max_wait is not None and max_wait < 1.05:')
    replace('    (out / "run.json").write_text', '''    if phase_file:
        phase_file.close()
        info.update(dynamic_phase_us=args.dynamic_phase_us, dynamic_epoch_ns=args.dynamic_epoch_ns,
                    dma_launch_tick=dma_launch_tick, calibration_wait_ps=baseline_wait if args.feedback_baseline else None)
    (out / "run.json").write_text''')
    (DIR/"reference_config.py").write_text(old)
    (DIR/"system_dynamic.py").write_text(new)
    (DIR/"dynamic.diff").write_text("".join(difflib.unified_diff(
        old.splitlines(True),new.splitlines(True),fromfile="reference_config.py",tofile="system_dynamic.py")))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("sandbox",type=Path)
    args=parser.parse_args()
    assert not args.sandbox.exists()
    args.sandbox.mkdir()
    for name in ("workload","sim"):
        (args.sandbox/name).mkdir()
    if digest(GEM5) != EXPECTED:
        raise RuntimeError("Frozen gem5 fingerprint changed")
    shutil.copy2(GEM5,args.sandbox/"sim/gem5.opt")
    assert digest(args.sandbox/"sim/gem5.opt")==EXPECTED
    # Copy the only config subtree imported by this model, using no shared links.
    shutil.copytree(ORIGIN/"gem5/configs/learning_gem5",args.sandbox/"sim/configs/learning_gem5",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ORIGIN/"gem5/configs/common",args.sandbox/"sim/configs/common",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pointer_chase","streaming"):
        shutil.copy2(ORIGIN/"workload"/name,args.sandbox/"workload"/name)
    create_config()
    binutils=ORIGIN/"binutils/usr/bin"
    env=dict(os.environ,LD_LIBRARY_PATH=str(ORIGIN/"binutils/usr/lib/x86_64-linux-gnu"))
    commands=[]
    with (DIR/"build_workload.log").open("w") as log:
        for phase in (5000,500,100):
            output=args.sandbox/"workload"/f"phase{phase}"
            assembler=[str(binutils/"riscv64-linux-gnu-as"),"-march=rv64im","-mabi=lp64",
                       "--defsym",f"EPOCH_NS={EPOCH_NS}","--defsym",f"PHASE_NS={phase*1000}",
                       "-o",str(output.with_suffix(".o")),str(DIR/"dynamic.S")]
            linker=[str(binutils/"riscv64-linux-gnu-ld"), "-m","elf64lriscv","-static",
                    "-o",str(output),str(output.with_suffix(".o"))]
            for cmd in (assembler,linker,[str(binutils/"riscv64-linux-gnu-readelf"),"-lWs",str(output)],
                        [str(binutils/"riscv64-linux-gnu-objdump"),"-d",str(output)]):
                from shlex import join
                commands.append(join(cmd))
                log.write(join(cmd)+"\n")
                log.flush()
                subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    (DIR/"build_commands.txt").write_text("\n".join(commands)+"\n")
    (DIR/"build_root.txt").write_text(str(args.sandbox)+"\n")
    version=subprocess.check_output(["git","-C",str(ORIGIN/"gem5"),"rev-parse","HEAD"],text=True)
    sources=[GEM5,*sorted((args.sandbox/"workload").glob("*")),
             args.sandbox/"sim/gem5.opt",args.sandbox/"sim/configs/learning_gem5/part1/caches.py",
             DIR/"dynamic.S",DIR/"reference_config.py",DIR/"system_dynamic.py"]
    (DIR/"versions.txt").write_text("gem5_version=25.1.0.1\ncommit="+version+
                                     "".join(f"{digest(s)}  {s}\n" for s in sources))
    print(f"Workspace {args.sandbox}, build complete, gem5 {EXPECTED}",flush=True)

if __name__=="__main__":
    main()
