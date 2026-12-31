import argparse
import json
import sys
from pathlib import Path
from activity_driver import ActivityDriver
from address_layout import configure, POOL_PAGES, NPU_POOL_PAGES
from schedule import LAYOUTS, SCENES, target_times
import single_schedule, addrF as single_address_layout
LAYOUTS=LAYOUTS+single_schedule.LAYOUTS

import m5
from m5.objects import (
    AddrRange, BranchPredictor, DDR3_1600_8x8, L2XBar, MemCtrl,
    Process, ReturnAddrStack, RiscvO3CPU, Root, SEWorkload, SimpleBTB,
    SrcClockDomain, System, SystemXBar, TAGE_SC_L_64KB, TileNpu, VoltageDomain,
)


def simulate_for(ticks, marker=None):
    start = m5.curTick()
    if marker is not None:
        deadline = start + ticks
        while m5.curTick() < deadline:
            event = m5.simulate(deadline - m5.curTick())
            if event.getCause() == "workbegin" and event.getCode() >= 1000:
                marker(event.getCode(), m5.curTick())
            elif event.getCause() != "simulate() limit reached" or m5.curTick() != deadline:
                raise RuntimeError(f"Unexpected event {event.getCause()} at {m5.curTick()}")
        return m5.curTick()
    event = m5.simulate(ticks)
    end = m5.curTick()
    if end != start + ticks or event.getCause() != "simulate() limit reached":
        raise RuntimeError(f"Simulation stopped early at {end}: {event.getCause()}")
    return end


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gem5-source", required=True, type=Path)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--binary-second", type=Path)
    parser.add_argument("--cpu-count", type=int)
    parser.add_argument("--mode", required=True, choices=("functional", "performance", "cpu-only"))
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--compute-cycles", type=int, default=1000)
    parser.add_argument("--compute-cycles-second", type=int)
    parser.add_argument("--delay-x1-cycles", type=int, default=0)
    parser.add_argument("--max-in-flight", type=int, default=8)
    parser.add_argument("--output-ring-tiles", type=int, default=2)
    parser.add_argument("--reserved-pages", type=int, default=1)
    parser.add_argument("--warmup-ticks", type=int, default=50_000_000)
    parser.add_argument("--roi-ticks", type=int, default=500_000_000)
    parser.add_argument("--roi-slices", type=int, default=1)
    parser.add_argument("--input-second", type=Path)
    parser.add_argument("--npu-count", type=int)
    parser.add_argument("--dma-policy", choices=("fixed", "rr", "earliest", "rt", "slack", "online", "slack-npu-rr"),
                        default="fixed")
    parser.add_argument("--budget-period", type=int, default=8)
    parser.add_argument("--budget-track", help="Comma-separated fixed replay periods, one per ROI slice")
    parser.add_argument("--age-slots", type=int, default=32)
    parser.add_argument("--dma-service", default="80ns")
    parser.add_argument("--media-guard-tail", help="Enable the cumulative media guard with this response margin")
    parser.add_argument("--stagger-slices", type=int, default=0)
    parser.add_argument("--feedback-baseline", type=Path)
    parser.add_argument("--feedback-max-period", type=int, default=32)
    parser.add_argument("--feedback-up-confirm", type=int, choices=(1, 2), default=1)
    parser.add_argument("--replay-budget", type=Path)
    parser.add_argument("--mechanism-stats", action="store_true")
    parser.add_argument("--mechanism-trace", action="store_true")
    parser.add_argument("--active-npus", choices=("both", "none", "0", "1"), default="both")
    parser.add_argument("--wait-stats", action="store_true")
    parser.add_argument("--progress-stats", action="store_true")
    parser.add_argument("--streams", default="", help="Comma-separated isp, display, paced-read, paced-write")
    parser.add_argument("--stream-active", help="Subset of configured stream types to activate")
    parser.add_argument("--stream-width", type=int, default=1920)
    parser.add_argument("--stream-height", type=int, default=1080)
    parser.add_argument("--stream-fps", type=int, default=60)
    parser.add_argument("--stream-pixel-bytes", type=int, default=3)
    parser.add_argument("--stream-buffer", type=int, default=3)
    parser.add_argument("--stream-ring", type=int, default=64)
    parser.add_argument("--stream-in-flight", type=int, default=8)
    parser.add_argument("--stream-processing", default="2us")
    parser.add_argument("--stream-prefill", default="50us")
    parser.add_argument("--isp-phase", default="0ns", help="Delay ISP raster epoch")
    parser.add_argument("--display-phase", default="0ns", help="Delay Display raster epoch after prefill")
    parser.add_argument("--stream-trace-first", type=int, default=0)
    parser.add_argument("--stream-trace-count", type=int, default=0)
    parser.add_argument("--stream-loss-trace", action="store_true",
                        help="Log every stream overflow and underflow with its raster index")
    parser.add_argument("--shared-pipeline", action="store_true")
    parser.add_argument("--memory-channels", type=int, choices=(1, 2), default=1)
    parser.add_argument("--dram-mapping", choices=("RoRaBaCoCh", "RoCoRaBaCh", "RoRaBaChCo"))
    parser.add_argument("--channel-stripe", type=int, choices=(64, 128, 256), default=64)
    parser.add_argument("--dynamic-phase-us", type=int)
    parser.add_argument("--dynamic-epoch-ns", type=int, default=30000000)
    parser.add_argument("--feedback-sample-us", type=int, choices=(50, 100, 200))
    parser.add_argument("--feedback-severe-threshold", type=float)
    parser.add_argument("--feedback-severe-step", type=int, choices=(4, 8))
    parser.add_argument("--feedback-severe-min-misses", type=int, default=0)
    parser.add_argument("--blind-first-cpu3-us", type=int, choices=(50, 300, 430))
    parser.add_argument("--direction-mode", required=True, choices=("p840","p1240","relax40","boost40","joint40"))
    parser.add_argument("--pm-windows")
    parser.add_argument("--legacy-clock", choices=("sync",))
    parser.add_argument("--layout", choices=("off","contiguous",*LAYOUTS), default="off")
    parser.add_argument("--cpu0-binary", type=Path)
    parser.add_argument("--map-core2", action="store_true")
    parser.add_argument("--second-bank", type=int, choices=(0,1))
    parser.add_argument("--map-probe", choices=("","ring","chain"), default="")
    parser.add_argument("--block-us",type=int,choices=(4,8),default=4)
    args = parser.parse_args()
    if (args.dynamic_epoch_ns not in (25000000,30000000) or args.roi_ticks not in (200_000_000,1_000_000_000,2_000_000_000,3_000_000_000,6_000_000_000,10_000_000_000,40_000_000_000)
            or args.roi_slices != args.roi_ticks//100_000_000 or args.warmup_ticks != 50_000_000
            or args.cpu_count != 4 or args.npu_count != 2 or args.streams != "isp,display"
            or args.dma_policy != "rt" or args.memory_channels != 1 or args.output_ring_tiles != 64
            or args.reserved_pages != 17 or args.compute_cycles != args.compute_cycles_second
            or args.compute_cycles != 256 or args.budget_period not in range(24,49)
            or args.feedback_baseline or args.replay_budget or args.budget_track):
        parser.error("Configuration differs from the registered 5.1+5.2 platform")
    if args.legacy_clock:
        assert (args.dynamic_phase_us,args.blind_first_cpu3_us,args.stream_fps)==(5000,None,75)
    else:
        assert (args.dynamic_phase_us,args.blind_first_cpu3_us)==(500,300) or (args.dynamic_phase_us,args.blind_first_cpu3_us)==(500,430) or (args.dynamic_phase_us,args.blind_first_cpu3_us) in ((100,50),(500,50))
        assert args.stream_fps in (75,90)
    if args.direction_mode:
        assert args.mode=="performance" and args.budget_period==int(args.direction_mode[-2:]) and args.roi_ticks % 1_000_000_000==0
    snapshot_ticks = args.roi_ticks // args.roi_slices
    sample_ticks = args.feedback_sample_us * 1_000_000 if args.feedback_sample_us else snapshot_ticks
    if sample_ticks % snapshot_ticks or args.roi_ticks % sample_ticks:
        parser.error("Sampling must coincide with snapshot boundaries and divide the ROI")
    if (args.feedback_severe_threshold is None) != (args.feedback_severe_step is None):
        parser.error("Specify both severe ratio and step or neither")
    if args.feedback_severe_threshold is not None and (
        not args.feedback_baseline or args.feedback_up_confirm != 2 or not args.feedback_severe_threshold > 1.12
    ):
        parser.error("The severe branch requires C2 and a threshold above 1.12")
    sample_stride = sample_ticks // snapshot_ticks
    cpu_count = args.cpu_count if args.cpu_count is not None else 1 + bool(args.binary_second)
    npu_count = args.npu_count if args.npu_count is not None else 1 + bool(args.input_second)
    stream_types = args.streams.split(",") if args.streams else []
    allowed = {"isp", "display", "paced-read", "paced-write"}
    active_streams = stream_types if args.stream_active is None else args.stream_active.split(",")
    if not set(stream_types) <= allowed or len(set(stream_types)) != len(stream_types) or not set(active_streams) <= set(stream_types):
        parser.error("Invalid or duplicated stream type or activation selection")
    if cpu_count < 1 or npu_count < 0:
        parser.error("CPU count must be positive and NPU count nonnegative")
    if args.stream_trace_first < 0 or not 0 <= args.stream_trace_count <= 32:
        parser.error("Trace must specify at most 32 consecutive media lines")
    if args.dma_policy == "online" and not stream_types:
        parser.error("Online slack requires at least one streaming device")
    if args.dma_policy == "slack-npu-rr" and (npu_count < 2 or not stream_types):
        parser.error("Media slack with NPU round robin requires multiple NPUs and at least one stream")
    if args.roi_slices < 1 or args.roi_ticks < 1 or args.roi_ticks % args.roi_slices:
        parser.error("The measurement interval must divide into positive equal slices")
    functional = args.mode == "functional"
    if args.shared_pipeline and (not functional or cpu_count != 1 or npu_count != 1 or stream_types):
        parser.error("Shared pipeline regression requires one CPU and one NPU in functional mode")
    if args.active_npus in ("0", "1") and (npu_count < 2 or args.mode != "performance" or
                                       args.stagger_slices):
        parser.error("An exclusive NPU run requires dual NPU configuration with a simultaneous launch")
    if args.stagger_slices and (not args.input_second or args.mode != "performance" or
                                not 1 <= args.stagger_slices < args.roi_slices):
        parser.error("Stagger must start the second NPU at an interior performance ROI boundary")
    if args.media_guard_tail is not None and (args.dma_policy not in ("slack", "slack-npu-rr") or
                                            not {"isp", "display"}.intersection(stream_types)):
        parser.error("The media guard requires slack or slack-npu-rr with ISP or Display")
    if args.feedback_baseline and (npu_count + len(stream_types) < 2 or cpu_count < 2 or args.mode != "performance"):
        parser.error("Feedback requires multiple CPUs and DMA sources in performance mode")
    if args.feedback_baseline and not 8 <= args.budget_period <= args.feedback_max_period:
        parser.error("The initial feedback period must be within the common control bounds")
    if args.replay_budget and (npu_count < 2 or args.mode != "performance" or args.feedback_baseline):
        parser.error("Budget replay requires a dual NPU performance run without live feedback")
    periods = [int(period) for period in args.budget_track.split(",")] if args.budget_track else []
    if periods and (args.replay_budget or args.feedback_baseline or args.mode != "performance" or
                    len(periods) != args.roi_slices or min(periods) < 1 or periods[0] != args.budget_period):
        parser.error("Fixed budget track must cover the ROI and start with budget-period")
    if args.mechanism_trace and (not args.mechanism_stats or args.roi_ticks > 500_000_000):
        parser.error("Detailed traces require mechanism statistics and at most a 500-us ROI")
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
    alternating = [str(args.binary.resolve()), str((args.binary_second or args.binary).resolve())]
    binaries = [alternating[index % 2] for index in range(cpu_count)]
    if args.cpu0_binary:
        assert args.layout in LAYOUTS
        binaries[0] = str(args.cpu0_binary.resolve())
    elif args.layout in LAYOUTS:
        raise RuntimeError("Address-layout runs require the mapped CPU0 program")
    cpus = [RiscvO3CPU(cpu_id=i, branchPred=Lab2BP()) for i in range(len(binaries))]
    system.cpu = cpus if cpu_count > 1 else cpus[0]
    if not args.shared_pipeline:
        system.l2bus = L2XBar()
        for cpu in cpus:
            cpu.icache = L1ICache()
            cpu.dcache = L1DCache()
            cpu.icache.connectCPU(cpu)
            cpu.dcache.connectCPU(cpu)
            cpu.icache.connectBus(system.l2bus)
            cpu.dcache.connectBus(system.l2bus)
        system.l2cache = L2Cache()
        system.l2cache.connectCPUSideBus(system.l2bus)
    system.membus = SystemXBar()
    if not args.shared_pipeline:
        system.l2cache.connectMemSideBus(system.membus)
    system.system_port = system.membus.cpu_side_ports
    if args.shared_pipeline:
        # SE does not apply RISC-V MMIO attributes to this page. Use a cacheless
        # timing path for the guest so the noncoherent DMA sees its stores.
        cpus[0].icache_port = system.membus.cpu_side_ports
        cpus[0].dcache_port = system.membus.cpu_side_ports
    dram_options = {"addr_mapping": args.dram_mapping} if args.dram_mapping else {}
    for channel in range(args.memory_channels):
        ctrl_name = "mem_ctrl" if channel == 0 else f"mem_ctrl{channel}"
        if args.memory_channels == 1:
            address_range = system.mem_ranges[0]
        else:
            # The row-before-channel mapping interleaves at aggregate row width.
            stripe = (args.channel_stripe if args.dram_mapping != "RoRaBaChCo" else
                      int(DDR3_1600_8x8.device_rowbuffer_size.value) * int(DDR3_1600_8x8.devices_per_rank.value))
            address_range = AddrRange(start=0, size=system.mem_ranges[0].size(),
                                      intlvHighBit=stripe.bit_length() - 1, intlvBits=1, intlvMatch=channel)
        setattr(system, ctrl_name, MemCtrl(dram=DDR3_1600_8x8(range=address_range, **dram_options)))
        getattr(system, ctrl_name).port = system.membus.mem_side_ports
    input_pair = [args.input, args.input_second or args.input]
    inputs = [input_pair[index % 2] for index in range(npu_count)]
    npus = []
    for index, matrix_input in enumerate(inputs):
        output = f"matrices{index}.out.bin" if npu_count > 1 else "matrices.out.bin"
        npus.append(TileNpu(
            clk_domain=system.clk_domain,
            compute_cycles=args.compute_cycles_second if index % 2 and args.compute_cycles_second is not None
                           else args.compute_cycles,
            delay_x1_cycles=args.delay_x1_cycles,
            max_in_flight=args.max_in_flight,
            output_ring_tiles=args.output_ring_tiles,
            reserved_pages=args.reserved_pages,
            trial_pool_pages=(POOL_PAGES if args.layout in SCENES else single_address_layout.POOL_PAGES) if index == 0 and args.layout in LAYOUTS else 0,
            trial_npu_pages=NPU_POOL_PAGES if index == 0 and args.layout in LAYOUTS else 0,
            verify_ring_file=str(out / f"ring{index}.bin") if args.map_probe=="ring" else "",
            pair_limit=1 if functional else 0,
            input_file=str(matrix_input.resolve()),
            output_file=str(out / output) if functional else "",
            trace=functional, request_trace_tiles=10,
        ))
    if npus:
        system.npu = npus if npu_count > 1 else npus[0]
    for npu in npus:
        npu.dma = system.membus.cpu_side_ports

    streams = []
    if stream_types:
        from m5.objects import StreamDma

        system.stream = [StreamDma(clk_domain=system.clk_domain,
                                   width=args.stream_width, height=args.stream_height, fps=args.stream_fps,
                                   pixel_bytes=args.stream_pixel_bytes, buffer_lines=args.stream_buffer,
                                   ring_lines=args.stream_ring, max_in_flight=args.stream_in_flight,
                                   processing=args.stream_processing, prefill=args.stream_prefill,
                                   phase=args.display_phase if kind in ("display", "paced-read") else args.isp_phase,
                                   trace_first=args.stream_trace_first, trace_count=args.stream_trace_count,
                                   **({"trace_losses": True} if args.stream_loss_trace else {}),
                                   online_slack=args.dma_policy == "online",
                                   read=kind in ("display", "paced-read"), paced=kind.startswith("paced-"))
                         for kind in stream_types]
        streams = list(system.stream)
        for stream in streams:
            stream.dma = system.membus.cpu_side_ports
    budget = None
    if npu_count > 1 or streams:
        from m5.objects import NpuDmaBudget

        system.dma_budget = NpuDmaBudget(clients=npus, period_cycles=args.budget_period,
                                         earliest_use=args.dma_policy == "earliest",
                                         clk_domain=system.clk_domain, trace=functional)
        if args.dma_policy == "rr":
            system.dma_budget.borrow = True
        if streams:
            system.dma_budget.streams = streams
        if args.dma_policy == "rt":
            system.dma_budget.real_time = True
        if args.dma_policy in ("slack", "online", "slack-npu-rr"):
            system.dma_budget.dynamic = True
            system.dma_budget.age_slots = args.age_slots
            system.dma_budget.service = args.dma_service
            if args.media_guard_tail is not None:
                system.dma_budget.media_guard_tail = args.media_guard_tail
            if args.dma_policy == "slack-npu-rr":
                system.dma_budget.npu_round_robin = True
        budget = system.dma_budget

    system.workload = SEWorkload.init_compatible(binaries[0])
    for index, (cpu, binary) in enumerate(zip(cpus, binaries)):
        cpu.createInterruptController()
        command = [binary, str(index)] if args.dynamic_phase_us and index in (1, 3) else [binary]
        if index==0 and args.layout in SCENES:command=[binary,str(SCENES[args.layout][2])]
        cpu.workload = Process(cmd=command, pid=100 + index)
        cpu.createThreads()
    root = Root(full_system=False, system=system)
    m5.instantiate()
    maps = (configure if args.layout in SCENES else single_address_layout.configure)(args.layout,npus,system,cpus,out)
    if args.map_core2:
        from mapF import map_second
        map_second(system,cpus,maps,args.second_bank)
    (out / "mapping.json").write_text(json.dumps(maps,indent=2)+"\n")
    probe = ActivityDriver(m5, simulate_for, system, cpus, npus, streams, budget, args, out)
    if args.shared_pipeline and not cpus[0].workload[0].map(0x50000000, npus[0].physicalBase(), 4096, False):
        raise RuntimeError("Could not map the NPU shared page into the CPU process")

    markers = []
    for _ in cpus:
        event = m5.simulate(500_000_000_000)
        if event.getCause() != "workbegin":
            raise RuntimeError(f"Missing CPU workbegin at {m5.curTick()}: {event.getCause()}")
        if event.getCode()!=0:raise ValueError(f"Early phase marker {event.getCode()} after {markers}")
        markers.append(m5.curTick())
    workbegin = m5.curTick()
    phase_file = None
    record_phase = None
    dma_launch_tick = workbegin
    if args.dynamic_phase_us:
        if cpu_count != 4 or args.mode not in ("performance", "cpu-only"):
            raise ValueError("Dynamic workload requires four CPUs in a timed ROI")
        phase_file = (out / "switches.tsv").open("w", buffering=1)
        phase_file.write("cpu\tphase_index\tstate\ttarget_tick\tactual_tick\terror_ps\n")
        chain_file=(out/"chain.tsv").open("w",buffering=1)
        chain_file.write("code\ttarget_tick\tactual_tick\terror_ps\n")
        def record_phase(code, tick):
            if 9000 <= code < 9300:
                j=code-9000
                step,first={'T275':(275,135),'T725':(725,315)}[args.binary.name]
                when=args.dynamic_epoch_ns*1000+(first+(j-1)*step if j else 0)*1000000
                label=('compute','chase')[j%2]
                assert tick>=when
                with (out/'cpu2_phase.tsv').open('a') as z:
                    if j==0:z.write('idx\ttarget_tick\tactual_tick\tstate\n')
                    z.write(f"{j}\t{when}\t{tick}\t{label}\n")
                return
            if 8000 <= code < 8300:
                j=code-8000
                from extra_map import mark_target
                when,label=mark_target(args.cpu0_binary.name,args.dynamic_epoch_ns,j)
                assert tick>=when
                with (out/'cpu0_phase.tsv').open('a') as z:
                    if j==0:z.write('index\ttarget_tick\tactual_tick\tstate\n')
                    z.write(f"{j}\t{when}\t{tick}\t{label}\n")
                return
            if code in (7001,7002):
                target=args.dynamic_epoch_ns*1000+target_times(args.layout)[code-7001]*1000000
                assert tick>=target
                chain_file.write(f"{code}\t{target}\t{tick}\t{tick-target}\n")
                return
            index, cpu = divmod(code - 1000, 10)
            if args.blind_first_cpu3_us is not None and index:
                first_us = args.blind_first_cpu3_us if cpu == 3 else (180 if args.blind_first_cpu3_us==430 else 50)
                offset_us = first_us + (index - 1) * args.dynamic_phase_us
            else:
                offset_us = index * args.dynamic_phase_us
            target = args.dynamic_epoch_ns * 1000 + offset_us * 1000000
            if cpu not in (1, 3) or tick < target:
                raise ValueError(f"Bad phase marker {code} at {tick}; target {target}")
            state = "stream" if index % 2 else "compute"
            phase_file.write(f"{cpu}\t{index}\t{state}\t{target}\t{tick}\t{tick-target}\n")
        launch = args.dynamic_epoch_ns * 1000 - args.warmup_ticks
        if launch <= workbegin:
            raise ValueError(f"Workloads not ready for common epoch: {markers}")
        dma_launch_tick = simulate_for(launch - workbegin, record_phase)
    replay_periods = periods
    if args.replay_budget:
        reference = json.loads(args.replay_budget.read_text())
        changes = reference["feedback"]
        step = args.roi_ticks // args.roi_slices
        expected_start = workbegin + args.warmup_ticks
        if reference["roi_start"] != expected_start or not changes or any(
            change["tick"] != expected_start + (index + 1) * step for index, change in enumerate(changes)
        ):
            raise ValueError("Budget replay and reference time boundaries differ")
        replay_periods = [change["period_cycles"] for change in changes]
        if replay_periods[0] != args.budget_period:
            raise ValueError("Replay must start with the same budget interval as the reference")
        replay_periods = (replay_periods + [replay_periods[-1]] * args.roi_slices)[:args.roi_slices]
    if args.mechanism_trace:
        for npu in npus:
            npu.setTraceWindow(workbegin + args.warmup_ticks + args.roi_ticks)
    npu_start_ticks = [None] * len(npus)
    if args.mode != "cpu-only":
        indices = range(1 if args.stagger_slices else len(npus))
        if args.active_npus == "none":
            indices = ()
        elif args.active_npus != "both":
            indices = (int(args.active_npus),)
        for index in indices:
            if args.shared_pipeline:
                npus[index].startShared()
            else:
                npus[index].start()
            npu_start_ticks[index] = m5.curTick()
        for kind, stream in zip(stream_types, streams):
            if kind in active_streams:
                stream.start()
        if budget:
            budget.start()

    if not functional:
        simulate_for(args.warmup_ticks, record_phase)
    if args.wait_stats:
        for npu in npus:
            npu.sampleWait()
    m5.stats.reset()
    start = m5.curTick()
    if args.progress_stats:
        for npu in npus:
            npu.beginProgressWindow()
    stream_start = [stream.snapshot() for stream in streams]
    assert probe.start == start
    probe.capture(start, hard=True)
    if args.mechanism_stats:
        for npu in npus:
            npu.dumpDmaState()
    feedback = []
    if args.feedback_baseline:
        from check_run import l1d_read_sample, read_stats

        baseline_stats = read_stats(args.feedback_baseline)
        core_names = [f"cpu{i}" for i in range(cpu_count)]
        baseline_wait = [total / count for total, count in
                         (l1d_read_sample(baseline_stats, core) for core in core_names)]
        previous = [(0, 0)] * cpu_count
        period = args.budget_period
        high_wait_streak = 0
        feedback_stats = out / "stats.txt"
        stats_offset = feedback_stats.stat().st_size

    if args.shared_pipeline:
        causes = [m5.simulate(500_000_000).getCause() for _ in range(2)]
        if sorted(causes) != ["NPU tile pairs completed", "workend"]:
            raise RuntimeError(f"CPU/NPU shared pipeline did not complete: {causes}")
        cause = "guest verified both output tiles"
        end = m5.curTick()
    elif functional:
        for _ in npus:
            event = m5.simulate(500_000_000)
            cause = event.getCause()
            if cause != "NPU tile pairs completed":
                raise RuntimeError(f"NPU run incomplete at {m5.curTick()}: {cause}")
        end = m5.curTick()
    else:
        for index in range(args.roi_slices):
            if replay_periods and index:
                budget.setPeriodCycles(replay_periods[index])
            if args.stagger_slices and index == args.stagger_slices:
                npus[1].start()
                npu_start_ticks[1] = m5.curTick()
            end = probe.advance(args.roi_ticks // args.roi_slices, record_phase)
            if args.wait_stats:
                for npu in npus:
                    npu.sampleWait()
            if index + 1 < args.roi_slices or args.feedback_baseline:
                m5.stats.dump()
            if args.feedback_baseline and (index + 1) % sample_stride == 0:
                stats = read_stats(feedback_stats, stats_offset)
                stats_offset = feedback_stats.stat().st_size
                # gem5 suppresses zero-valued vectors until a core has a sample.
                if args.dynamic_phase_us:
                    current = [
                        tuple(int(stats.get(f"system.{core}.dcache.ReadReq.{name}::{core}.data", 0))
                              for name in ("missLatency", "misses"))
                        for core in core_names
                    ]
                else:
                    current = [l1d_read_sample(stats, core) for core in core_names]
                ratios = [(now[0] - prior[0]) / (now[1] - prior[1]) / baseline
                          if now[1] != prior[1] else None
                          for now, prior, baseline in zip(current, previous, baseline_wait)]
                misses = [now[1] - prior[1] for now, prior in zip(current, previous)]
                previous = current
                max_wait = max((value for value in ratios if value is not None), default=None)
                high_wait_streak = high_wait_streak + 1 if max_wait is not None and max_wait > 1.12 else 0
                next_period = period
                required = args.feedback_severe_min_misses
                threshold = args.feedback_severe_threshold
                severe = threshold is not None and (max_wait is not None and max_wait > threshold)
                eligible = severe and (
                    required == 0 or any(value is not None and value > threshold and count >= required
                                         for value, count in zip(ratios, misses))
                )
                if eligible:
                    next_period = min(period + args.feedback_severe_step, args.feedback_max_period)
                elif high_wait_streak >= args.feedback_up_confirm:
                    next_period = min(period + 4, args.feedback_max_period)
                elif max_wait is not None and max_wait < 1.05:
                    next_period = max(period - 4, 8)
                feedback.append({"tick": end, "period_cycles": period,
                                 "core_wait_ratios": ratios, "next_period_cycles": next_period})
                if index + 1 < args.roi_slices:
                    budget.setPeriodCycles(next_period)
                period = next_period
        cause = "simulate() limit reached"
    if args.mechanism_stats:
        for npu in npus:
            npu.dumpDmaState()

    info = {"mode": args.mode, "workbegin": workbegin,
            "workbegin_ticks": markers, "binaries": binaries,
            "cpu_count": cpu_count, "npu_count": npu_count,
            "memory_channels": args.memory_channels,
            "stream_types": stream_types, "stream_start": stream_start,
            "stream_end": [stream.snapshot() for stream in streams],
            "npu_start_ticks": npu_start_ticks, "feedback": feedback,
            "wait_stats": args.wait_stats, "dma_policy": args.dma_policy, "budget_period": args.budget_period,
            "roi_slices": args.roi_slices, "replay_periods": replay_periods,
            "roi_start": start, "roi_end": end, "cause": cause,
            "clock_period_ticks": 1000, "ticks_per_second": 10**12}
    if phase_file:
        phase_file.close()
        info.update(dynamic_phase_us=args.dynamic_phase_us, dynamic_epoch_ns=args.dynamic_epoch_ns,
                    dma_launch_tick=dma_launch_tick, calibration_wait_ps=baseline_wait if args.feedback_baseline else None)
    info.update(feedback_sample_us=sample_ticks // 1_000_000,
                snapshot_us=snapshot_ticks // 1_000_000,
                feedback_confirmation=args.feedback_up_confirm,
                feedback_severe_threshold=args.feedback_severe_threshold,
                feedback_severe_step=args.feedback_severe_step,
                feedback_severe_min_misses=args.feedback_severe_min_misses)
    if args.blind_first_cpu3_us is not None:
        info["blind_first_cpu3_us"] = args.blind_first_cpu3_us
    if args.map_probe == "ring":
        assert [npu.verifiedRingSlots() for npu in npus] == [64,64]
    info.update(mapping_layout=args.layout,mapping_probe=args.map_probe,
                first_dma_bases=[int(npu.physicalBase()) for npu in npus])
    info.update(online_mode=args.direction_mode, block_us=args.block_us, probe_rows=probe.close(),
                block_us_is_template_only=True, gate_width_source="activity_control.Observer.width",
                gate_widths_us=[0, 4, 8, 12], gate_cell_us=20, gate_boundaries_us=[4, 8, 12, 20],
                gate_control_sample_us=100, gate_initial_open_us=500, gate_borrow=False,
                gate_fixed_period_cycles=40, gate_interval="(begin,end]; post-event setter")
    (out / "run.json").write_text(json.dumps(info, indent=2) + "\n")
    if not args.mechanism_trace and not args.stream_trace_count and not args.stream_loss_trace:
        print(f"FINAL_ROI {json.dumps(info)}", flush=True)


if __name__ == "__m5_main__":
    main()
