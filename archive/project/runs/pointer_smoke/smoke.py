import argparse
import json
import sys
from pathlib import Path

import m5
from m5.objects import (
    AddrRange, BranchPredictor, DDR3_1600_8x8, L2XBar, MemCtrl,
    Process, ReturnAddrStack, RiscvO3CPU, Root, SEWorkload, SimpleBTB,
    SrcClockDomain, System, SystemXBar, TAGE_SC_L_64KB, VoltageDomain,
)


def simulate_for(ticks):
    start = m5.curTick()
    event = m5.simulate(ticks)
    end = m5.curTick()
    if end != start + ticks or event.getCause() != "simulate() limit reached":
        raise RuntimeError(f"Simulation stopped early at {end}: {event.getCause()}")
    return end


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gem5-source", required=True, type=Path)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--mode", required=True, choices=("functional", "performance", "cpu-only"))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--compute-cycles", type=int, default=1000)
    parser.add_argument("--delay-x1-cycles", type=int, default=0)
    parser.add_argument("--max-in-flight", type=int, default=8)
    parser.add_argument("--warmup-ticks", type=int, default=50_000_000)
    parser.add_argument("--roi-ticks", type=int, default=500_000_000)
    args = parser.parse_args()
    functional = args.mode == "functional"
    out = Path(m5.options.outdir).resolve()

    sys.path.insert(0, str(args.gem5_source / "configs"))
    from learning_gem5.part1.caches import L1DCache, L1ICache, L2Cache

    class Lab2BP(BranchPredictor):
        conditionalBranchPred = TAGE_SC_L_64KB()
        btb = SimpleBTB(numEntries=2048)
        ras = ReturnAddrStack(numEntries=48)
        instShiftAmt = 2

    system = System()
    system.clk_domain = SrcClockDomain(clock="1GHz", voltage_domain=VoltageDomain())
    system.mem_mode = "timing"
    system.mem_ranges = [AddrRange("512MiB")]
    system.cache_line_size = 64
    system.exit_on_work_items = True
    system.cpu = RiscvO3CPU(branchPred=Lab2BP())
    system.cpu.icache = L1ICache()
    system.cpu.dcache = L1DCache()
    system.cpu.icache.connectCPU(system.cpu)
    system.cpu.dcache.connectCPU(system.cpu)
    system.l2bus = L2XBar()
    system.cpu.icache.connectBus(system.l2bus)
    system.cpu.dcache.connectBus(system.l2bus)
    system.l2cache = L2Cache()
    system.l2cache.connectCPUSideBus(system.l2bus)
    system.membus = SystemXBar()
    system.l2cache.connectMemSideBus(system.membus)
    system.system_port = system.membus.cpu_side_ports
    system.mem_ctrl = MemCtrl(dram=DDR3_1600_8x8(range=system.mem_ranges[0]))
    system.mem_ctrl.port = system.membus.mem_side_ports

    binary = str(args.binary.resolve())
    system.cpu.createInterruptController()
    system.workload = SEWorkload.init_compatible(binary)
    system.cpu.workload = Process(cmd=[binary])
    system.cpu.createThreads()
    root = Root(full_system=False, system=system)
    m5.instantiate()

    event = m5.simulate(100_000_000_000)
    if event.getCause() != "workbegin":
        raise RuntimeError(f"Missing CPU workbegin at {m5.curTick()}: {event.getCause()}")
    workbegin = m5.curTick()

    if not functional:
        simulate_for(args.warmup_ticks)
    m5.stats.reset()
    start = m5.curTick()

    if functional:
        event = m5.simulate(500_000_000)
        cause = event.getCause()
        if cause != "NPU tile pairs completed":
            raise RuntimeError(f"NPU run incomplete at {m5.curTick()}: {cause}")
        end = m5.curTick()
    else:
        end = simulate_for(args.roi_ticks)
        cause = "simulate() limit reached"

    info = {"mode": args.mode, "workbegin": workbegin,
            "roi_start": start, "roi_end": end, "cause": cause,
            "clock_period_ticks": 1000, "ticks_per_second": 10**12}
    (out / "run.json").write_text(json.dumps(info, indent=2) + "\n")
    print(f"FINAL_ROI {json.dumps(info)}", flush=True)


if __name__ == "__m5_main__":
    main()

