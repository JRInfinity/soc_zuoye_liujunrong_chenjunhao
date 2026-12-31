"""One atomic RV64 CPU, functional chain export only; coordinator invokes."""
import argparse,hashlib,json
from pathlib import Path
import m5
from m5.objects import (AddrRange,Process,RiscvAtomicSimpleCPU,Root,SEWorkload,
    SimpleMemory,SrcClockDomain,System,SystemXBar,VoltageDomain)

def main():
    p=argparse.ArgumentParser();p.add_argument('--binary',type=Path,required=True)
    p.add_argument('--kind',choices=['O','SH','dual'],required=True)
    p.add_argument('--selector',type=int,choices=range(4),default=0);a=p.parse_args()
    out=Path(m5.options.outdir).resolve();binary=a.binary.resolve()
    target=out/'observed-chain.bin'
    if target.exists():raise RuntimeError('fresh outdir required')
    s=System(mem_mode='atomic',mem_ranges=[AddrRange('64MiB')],cache_line_size=64)
    s.clk_domain=SrcClockDomain(clock='1GHz',voltage_domain=VoltageDomain())
    s.cpu=RiscvAtomicSimpleCPU();s.membus=SystemXBar();s.mem=SimpleMemory(range=s.mem_ranges[0],latency='20ns')
    s.mem.port=s.membus.mem_side_ports;s.system_port=s.membus.cpu_side_ports
    s.cpu.icache_port=s.membus.cpu_side_ports;s.cpu.dcache_port=s.membus.cpu_side_ports
    s.cpu.createInterruptController();s.workload=SEWorkload.init_compatible(str(binary))
    s.cpu.workload=Process(cmd=[str(binary),str(a.selector)],output=str(target))
    s.cpu.createThreads();Root(full_system=False,system=s);m5.instantiate()
    event=m5.simulate(100_000_000_000)
    result=dict(kind=a.kind,selector=a.selector,binary=str(binary),binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
        code=int(event.getCode()),cause=event.getCause(),tick=m5.curTick(),dump=str(target),dump_bytes=target.stat().st_size if target.exists() else 0)
    (out/'probe_exit.json').write_text(json.dumps(result,indent=2)+'\n')
    print('CHAIN_PROBE_EXIT '+json.dumps(result,separators=(',',':')))
    if result['code']!=0 or result['cause']!='exiting with last active thread context':raise RuntimeError('RV64 exporter failed')
if __name__=='__m5_main__':main()
