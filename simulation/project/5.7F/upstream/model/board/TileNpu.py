from m5.objects.ClockedObject import ClockedObject
from m5.params import Param, RequestPort, VectorParam
from m5.proxy import Parent
from m5.SimObject import PyBindMethod


class TileNpu(ClockedObject):
    type = "TileNpu"
    cxx_header = "soc_final_npu/tile_npu.hh"
    cxx_class = "gem5::TileNpu"
    cxx_exports = [PyBindMethod("start"), PyBindMethod("startShared"),
                   PyBindMethod("physicalBase"), PyBindMethod("sampleWait"),
                   PyBindMethod("beginProgressWindow"),
                   PyBindMethod("setTraceWindow"), PyBindMethod("dumpDmaState"),
                   PyBindMethod("probeDmaSnapshot"), PyBindMethod("trialPoolBase"),
                   PyBindMethod("setPageLayout"), PyBindMethod("mappedPages"),
                   PyBindMethod("verifiedRingSlots"), PyBindMethod("requestStateSnapshot")]

    dma = RequestPort("64-byte non-cacheable timing requests")
    system = Param.System(Parent.any, "Shared system")
    compute_cycles = Param.Unsigned(1000, "Compute latency of one 16x16 tile")
    delay_x1_cycles = Param.Unsigned(0, "Odd tile release delay after even tile starts")
    max_in_flight = Param.Unsigned(8, "Outstanding timing transactions")
    output_ring_tiles = Param.Unsigned(2, "Number of output tile addresses in the DMA ring")
    reserved_pages = Param.Unsigned(1, "Contiguous private physical pages reserved at init")
    trial_pool_pages = Param.Unsigned(0, "Private physical pages for the mapping experiment")
    trial_npu_pages = Param.Unsigned(0, "Initial trial pool pages eligible for NPU mapping")
    verify_ring_file = Param.String("", "Dump first acknowledged output for each slot (short functional run)")
    pair_limit = Param.Unsigned(1, "Number of tile pairs, zero for continuous operation")
    input_file = Param.String("", "Raw INT8 matrices W, X0, X1")
    output_file = Param.String("", "Optional dump of Y0, Y1 after write responses")
    # SOC51-52 observational request evidence; zero preserves silent old defaults.
    request_trace_tiles = Param.Unsigned(0, "Trace W and requests of the first N tiles, without timing changes")
    trace = Param.Bool(False, "Print timing events for the two-tile check")


class StreamDma(ClockedObject):
    type = "StreamDma"
    cxx_header = "soc_final_npu/stream_dma.hh"
    cxx_class = "gem5::StreamDma"
    cxx_exports = [PyBindMethod("start"), PyBindMethod("snapshot")]

    dma = RequestPort("Streaming timing DMA")
    system = Param.System(Parent.any, "Shared system")
    width = Param.Unsigned(1920, "Active pixel width")
    height = Param.Unsigned(1080, "Active pixel height")
    fps = Param.Unsigned(60, "Frames per second")
    pixel_bytes = Param.Unsigned(3, "Bytes per active pixel")
    buffer_lines = Param.Unsigned(3, "Finite on-device capacity in lines")
    max_in_flight = Param.Unsigned(8, "Outstanding requests")
    ring_lines = Param.Unsigned(64, "Distinct physical ring line slots")
    processing = Param.Latency("2us", "ISP line processing delay")
    prefill = Param.Latency("50us", "Display prefetch interval before raster start")
    phase = Param.Latency("0ns", "Shift this stream's raster epoch")
    trace_first = Param.Unsigned(0, "First line index to trace")
    trace_count = Param.Unsigned(0, "Number of consecutive lines to trace")
    trace_losses = Param.Bool(False, "Log raster misses independently of the fragment trace window")
    online_slack = Param.Bool(False, "Estimate grant spacing and response tail online")
    read = Param.Bool(False, "Read DMA instead of writes")
    paced = Param.Bool(False, "Generate a periodic DMA line without a display sink")


class NpuDmaBudget(ClockedObject):
    type = "NpuDmaBudget"
    cxx_header = "soc_final_npu/dma_budget.hh"
    cxx_class = "gem5::NpuDmaBudget"
    cxx_exports = [PyBindMethod("start"), PyBindMethod("setPeriodCycles"),
                   PyBindMethod("setProbeGate"), PyBindMethod("probeGateSnapshot")]

    clients = VectorParam.TileNpu([], "NPUs eligible for an issue slot")
    streams = VectorParam.StreamDma([], "Real-time streams eligible for issue")
    period_cycles = Param.Unsigned(8, "Cycles between shared issue opportunities")
    earliest_use = Param.Bool(False, "Use earliest predicted consumption with round-robin ties")
    borrow = Param.Bool(False, "Give an unused fixed slot to the next eligible NPU")
    real_time = Param.Bool(False, "Give eligible stream clients static priority")
    dynamic = Param.Bool(False, "Prioritize remaining buffer time minus estimated transfer time")
    npu_round_robin = Param.Bool(False, "Round-robin among eligible NPUs after dynamic arbitration selects an NPU")
    age_slots = Param.Unsigned(32, "Continuous eligible slots before aging overrides slack")
    service = Param.Latency("80ns", "Estimated downstream service delay in dynamic ranking")
    media_guard_tail = Param.Latency("0ns", "Response margin for the cumulative media guard, zero disables it")
    trace = Param.Bool(False, "Print each grant for the two-tile check")
