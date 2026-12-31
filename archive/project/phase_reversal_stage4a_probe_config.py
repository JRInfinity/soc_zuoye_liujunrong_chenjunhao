"""SE probe only: execute the instrumented RV64 chain dump in atomic mode."""

import argparse
from pathlib import Path

import m5
from m5.objects import AddrRange, Process, RiscvAtomicSimpleCPU, Root, SEWorkload, SimpleMemory, SrcClockDomain, System, SystemXBar, VoltageDomain


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", required=True, type=Path)
    args = ap.parse_args()
    out = Path(m5.options.outdir).resolve()
    binary = str(args.binary.resolve())
    sys = System(mem_mode="atomic", mem_ranges=[AddrRange("16MiB")], cache_line_size=64)
    sys.clk_domain = SrcClockDomain(clock="1GHz", voltage_domain=VoltageDomain())
    sys.cpu = RiscvAtomicSimpleCPU()
    sys.membus = SystemXBar()
    sys.mem = SimpleMemory(range=sys.mem_ranges[0], latency="20ns")
    sys.mem.port = sys.membus.mem_side_ports
    sys.system_port = sys.membus.cpu_side_ports
    sys.cpu.icache_port = sys.membus.cpu_side_ports
    sys.cpu.dcache_port = sys.membus.cpu_side_ports
    sys.cpu.createInterruptController()
    sys.workload = SEWorkload.init_compatible(binary)
    sys.cpu.workload = Process(cmd=[binary], output=str(out/"observed-chain.u32le"))
    sys.cpu.createThreads()
    Root(full_system=False, system=sys)
    m5.instantiate()
    event = m5.simulate(50_000_000_000)
    print(f"PROBE_EXIT tick={m5.curTick()} code={event.getCode()} cause={event.getCause()}")
    if event.getCode() or event.getCause() != "exiting with last active thread context":
        raise ValueError("Chain probe failed")


if __name__ == "__m5_main__":
    main()
