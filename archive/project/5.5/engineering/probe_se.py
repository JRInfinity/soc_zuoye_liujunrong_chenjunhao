"""Independent one-CPU SE chain exporter; run ONLY by main coordinator.

gem5.opt --outdir=NEW_OUT engineering/probe_se.py \
  --binary engineering/pointer-dual-probe --selector 0

The probe ELF itself has a NOBITS LOAD at 0x60000000 spanning both 4MiB
chains; the main ELF has no such LOAD. This script never imports the main SoC.
"""
import argparse
from pathlib import Path
import hashlib
import json
import m5
from m5.objects import (AddrRange,Process,RiscvAtomicSimpleCPU,Root,SEWorkload,
    SimpleMemory,SrcClockDomain,System,SystemXBar,VoltageDomain)

def main():
    p=argparse.ArgumentParser();p.add_argument("--binary",type=Path,required=True)
    p.add_argument("--selector",type=int,choices=range(4),required=True);a=p.parse_args()
    out=Path(m5.options.outdir).resolve();binary=a.binary.resolve()
    target=out/"observed-dual.bin"
    if target.exists():raise RuntimeError("fresh outdir required; refusing to overwrite a chain dump")
    system=System(mem_mode="atomic",mem_ranges=[AddrRange("64MiB")],cache_line_size=64)
    system.clk_domain=SrcClockDomain(clock="1GHz",voltage_domain=VoltageDomain())
    system.cpu=RiscvAtomicSimpleCPU()
    system.membus=SystemXBar();system.mem=SimpleMemory(range=system.mem_ranges[0],latency="20ns")
    system.mem.port=system.membus.mem_side_ports
    system.system_port=system.membus.cpu_side_ports
    system.cpu.icache_port=system.membus.cpu_side_ports
    system.cpu.dcache_port=system.membus.cpu_side_ports
    system.cpu.createInterruptController()
    system.workload=SEWorkload.init_compatible(str(binary))
    system.cpu.workload=Process(cmd=[str(binary),str(a.selector)],output=str(target))
    system.cpu.createThreads();Root(full_system=False,system=system)
    m5.instantiate()
    event=m5.simulate(100_000_000_000)
    result=dict(selector=a.selector,binary=str(binary),binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
        code=int(event.getCode()),cause=event.getCause(),tick=m5.curTick(),
        dump=str(target),dump_bytes=target.stat().st_size if target.exists() else 0)
    (out/"probe_exit.json").write_text(json.dumps(result,indent=2)+"\n")
    print("DUAL_PROBE_EXIT "+json.dumps(result,separators=(",",":")))
    if result["code"]!=0 or result["cause"]!="exiting with last active thread context":
        raise RuntimeError("RV64 exporter did not finish successfully")
if __name__=="__m5_main__":main()
