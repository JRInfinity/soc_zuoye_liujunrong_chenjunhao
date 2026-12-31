#include "soc_final_npu/tile_npu.hh"

#include <algorithm>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>

#include "base/logging.hh"
#include "mem/port_proxy.hh"
#include "sim/se_workload.hh"
#include "sim/sim_exit.hh"
#include "sim/system.hh"

namespace gem5
{

TileNpu::Stats::Stats(TileNpu &owner)
    : statistics::Group(&owner),
      ADD_STAT(readRequests, statistics::units::Count::get(), "Accepted DMA reads"),
      ADD_STAT(writeRequests, statistics::units::Count::get(), "Accepted DMA writes"),
      ADD_STAT(readResponses, statistics::units::Count::get(), "DMA read responses"),
      ADD_STAT(writeResponses, statistics::units::Count::get(), "DMA write responses"),
      ADD_STAT(rejected, statistics::units::Count::get(), "Rejected send attempts"),
      ADD_STAT(retries, statistics::units::Count::get(), "Request retry callbacks"),
      ADD_STAT(completedTiles, statistics::units::Count::get(), "Tiles with all output writes acknowledged"),
      ADD_STAT(newRequests, statistics::units::Count::get(), "New DMA requests before any retries"),
      ADD_STAT(computeTicks, statistics::units::Tick::get(), "Time performing tile compute"),
      ADD_STAT(inputWaitTicks, statistics::units::Tick::get(), "Idle time blocked only on input"),
      ADD_STAT(outputWaitTicks, statistics::units::Tick::get(), "Idle time blocked only on output"),
      ADD_STAT(bothWaitTicks, statistics::units::Tick::get(), "Idle time blocked on input and output"),
      ADD_STAT(drainTicks, statistics::units::Tick::get(), "Time retiring writes after the final compute"),
      ADD_STAT(writeEligibleSlots, statistics::units::Count::get(), "Opportunities with a locally eligible write"),
      ADD_STAT(blockingWriteEligibleSlots, statistics::units::Count::get(), "Eligible writes to the output slot needed by compute"),
      ADD_STAT(blockingWriteLostSlots, statistics::units::Count::get(), "Eligible blocking writes passed over by arbitration"),
      ADD_STAT(selectedWrites, statistics::units::Count::get(), "New writes selected for issue"),
      ADD_STAT(writesWithEligibleTime, statistics::units::Count::get(), "Selected writes with a recorded first eligible opportunity"),
      ADD_STAT(writeReadyToGrantTicks, statistics::units::Tick::get(), "Summed elapsed compute-ready to write selection"),
      ADD_STAT(writeEligibleToGrantTicks, statistics::units::Tick::get(), "Summed elapsed first eligible opportunity to write selection"),
      ADD_STAT(writeGrantToAcceptTicks, statistics::units::Tick::get(), "Summed write selection to timing request acceptance"),
      ADD_STAT(writeAcceptToResponseTicks, statistics::units::Tick::get(), "Summed accepted write to timing response"),
      ADD_STAT(longestNoProgress, statistics::units::Tick::get(), "Longest completion gap clipped to the ROI"),
      ADD_STAT(outputRowsReady, statistics::units::Count::get(), "Output rows materialized before or during a whole-tile completion"),
      ADD_STAT(earlyWriteSelections, statistics::units::Count::get(), "Writes selected strictly before the tile compute-done tick"),
      ADD_STAT(earlyWriteLeadTicks, statistics::units::Tick::get(), "Sum of compute-done tick minus early selection tick")
{}

TileNpu::DmaPort::DmaPort(TileNpu &owner)
    : RequestPort(owner.name() + ".dma"), owner(owner)
{}

bool
TileNpu::DmaPort::recvTimingResp(PacketPtr packet)
{
    owner.receive(packet);
    return true;
}

void
TileNpu::DmaPort::recvReqRetry()
{
    owner.retry();
}

TileNpu::TileNpu(const TileNpuParams &params)
    : ClockedObject(params), port(*this),
      requestor(params.system->getRequestorId(this)), stats(*this),
      stepEvent([this] { step(); }, name() + ".step", false, Event::CPU_Tick_Pri),
      computeEvent([this] { finishCompute(); }, name() + ".compute"),
      rowEvent([this] { finishRow(); }, name() + ".row"),
      nextRowMode(params.row_output)
{
    fatal_if(!params.compute_cycles || !params.max_in_flight,
             "TileNpu requires positive compute latency and DMA queue capacity");
    fatal_if(params.row_output && params.compute_cycles != 256 && params.compute_cycles != 47,
             "Row output requires the 256-cycle broadcast or 47-cycle systolic schedule");
    const uint64_t region_bytes = uint64_t(params.reserved_pages) * ReservedBytes;
    const uint64_t output_end = (uint64_t(params.output_ring_tiles) + 1) * OutputBytes;
    fatal_if(params.output_ring_tiles < 2 || output_end > region_bytes,
             "TileNpu output ring must contain at least two tiles and fit in the reserved pages");
}

Port &
TileNpu::getPort(const std::string &name, PortID id)
{
    if (name == "dma")
        return port;
    return ClockedObject::getPort(name, id);
}

void
TileNpu::init()
{
    ClockedObject::init();
    auto *workload = dynamic_cast<SEWorkload *>(params().system->workload);
    fatal_if(!workload || !port.isConnected(), "TileNpu requires SE and a DMA connection");
    // init() runs before process initState() assigns guest pages to the ELF.
    base = workload->allocPhysPages(params().reserved_pages);
    fatal_if(base % ReservedBytes || params().system->cacheLineSize() != Line,
             "TileNpu requires a 4 KiB page and 64-byte cache lines");
    std::cout << "NPU_DMA_REGION base=" << base
              << " bytes=" << uint64_t(params().reserved_pages) * ReservedBytes
              << " name=" << name() << " requestor=" << requestor << '\n';
}

Addr
TileNpu::address(Kind kind, unsigned index) const
{
    switch (kind) {
      case Kind::Weight: return base;
      case Kind::Input: return base + Addr(InputBytes) * (1 + index);
      case Kind::Output: return base + Addr(OutputBytes) * (1 + index);
    }
    panic("Invalid DMA kind");
}

void
TileNpu::start()
{
    fatal_if(active || completed, "TileNpu must be started once");
    std::array<uint8_t, InputBytes * 3> bytes;
    std::ifstream file(params().input_file, std::ios::binary);
    file.read(reinterpret_cast<char *>(bytes.data()), bytes.size());
    fatal_if(!file || file.peek() != std::char_traits<char>::eof(),
             "TileNpu input must contain exactly three 16x16 INT8 matrices");
    params().system->physProxy.writeBlob(base, bytes.data(), bytes.size());
    startShared();
}

void
TileNpu::startShared()
{
    fatal_if(active || completed, "TileNpu must be started once");
    active = true;
    updateComputeState();
    wake(clockEdge());
}

void
TileNpu::sampleWait()
{
    if (active && lastProgress) {
        longestGap = std::max(longestGap, curTick() - *lastProgress);
        stats.longestNoProgress = longestGap;
    }
    const Tick elapsed = curTick() - stateSince;
    switch (computeState) {
      case ComputeState::Inactive: break;
      case ComputeState::Computing: stats.computeTicks += elapsed; break;
      case ComputeState::Input: stats.inputWaitTicks += elapsed; break;
      case ComputeState::Output: stats.outputWaitTicks += elapsed; break;
      case ComputeState::Both: stats.bothWaitTicks += elapsed; break;
      case ComputeState::Draining: stats.drainTicks += elapsed; break;
    }
    stateSince = curTick();
}

void
TileNpu::beginProgressWindow()
{
    if (active)
        lastProgress = curTick();
    longestGap = 0;
}

int64_t
TileNpu::slack(Tick slot, Tick service) const
{
    const bool outputBlocked = !computing && outputs[nextCompute % outputs.size()].tile;
    return outputBlocked ? 0 : slot * 2;
}

void
TileNpu::updateComputeState()
{
    sampleWait();
    if (!active) {
        computeState = ComputeState::Inactive;
    } else if (computing) {
        computeState = ComputeState::Computing;
    } else if (params().pair_limit && nextCompute >= 2ULL * params().pair_limit) {
        computeState = ComputeState::Draining;
    } else {
        const bool inputBlocked = !weight.ready || !inputs[nextCompute % inputs.size()].ready;
        const bool outputBlocked = outputs[nextCompute % outputs.size()].tile.has_value();
        computeState = inputBlocked ? (outputBlocked ? ComputeState::Both : ComputeState::Input)
                                    : ComputeState::Output;
    }
}

void
TileNpu::event(const char *label, uint64_t tile) const
{
    if (params().trace) {
        std::cout << "NPU_EVENT " << label << " tile=" << tile
                  << " tick=" << curTick() << '\n';
        if (managed)
            std::cout << "NPU_TRACE " << name() << ' ' << label
                      << " tile=" << tile << " tick=" << curTick() << '\n';
    }
    if (detailEnabled()) {
        std::cout << "TILE_DETAIL " << name() << ' ' << label << " tile=" << tile
                  << " slot=" << tile % outputs.size() << " tick=" << curTick() << '\n';
    }
    if (params().phase4c_trace)
        std::cout << "PIPE_TILE " << name() << ' ' << label << " tile=" << tile
                  << " slot=" << tile % outputs.size() << " tick=" << curTick() << '\n';
}

bool
TileNpu::detailEnabled() const
{
    return traceUntil && curTick() <= *traceUntil;
}

void
TileNpu::setTraceWindow(Tick until)
{
    traceUntil = until;
}

void
TileNpu::dumpDmaState() const
{
    std::cout << "DMA_STATE " << name() << " tick=" << curTick()
              << " next_compute=" << nextCompute << " next_fetch=" << nextFetch
              << " total_completed=" << completed << " in_flight=" << inFlight
              << " retained=" << bool(blocked) << '\n';
    for (unsigned index = 0; index < outputs.size(); ++index) {
        const auto &output = outputs[index];
        std::cout << "DMA_SLOT " << name() << " tick=" << curTick() << " slot=" << index;
        if (output.tile) {
            std::cout << " tile=" << *output.tile << " ready=" << output.ready
                      << " ready_tick=" << output.readyTick << " issued=" << output.issued
                      << " responded=" << output.received;
            if (output.firstEligible)
                std::cout << " first_eligible=" << *output.firstEligible;
        } else {
            std::cout << " tile=free";
        }
        std::cout << '\n';
    }
    if (params().row_output)
        dumpPipelineState();
}

void
TileNpu::dumpPipelineState() const
{
    std::cout << "DMA_PIPELINE " << name() << " tick=" << curTick()
              << " computing=" << (computing ? int(*computing) : -1)
              << " next_compute=" << nextCompute << " next_fetch=" << nextFetch << " completed=" << completed
              << " weight_issued=" << weight.issued << " weight_received=" << weight.received
              << " in_flight=" << inFlight << " retained=" << bool(blocked)
              << " retained_addr=" << (blocked ? blocked->getAddr() : 0)
              << " last_attempt=" << lastAttempt.value_or(0) << '\n';
    for (unsigned slot = 0; slot < outputs.size(); ++slot) {
        const auto &input = inputs[slot];
        const auto &output = outputs[slot];
        std::cout << "DMA_PIPE_SLOT " << name() << " tick=" << curTick() << " slot=" << slot
                  << " x_tile=" << (input.tile ? std::to_string(*input.tile) : "free")
                  << " x_selected=" << input.issued << " x_responded=" << input.received
                  << " y_tile=" << (output.tile ? std::to_string(*output.tile) : "free")
                  << " y_ready=" << output.readyRows << " y_selected=" << output.issued
                  << " y_responded=" << output.received << " compute_done_tick=" << output.computeDoneTick << '\n';
    }
}

void
TileNpu::enableOutputAudit()
{
    fatal_if(active || auditOutput, "Output audit must be enabled once before DMA starts");
    auditOutput = true;
    auditOutstanding.reserve(params().max_in_flight);
}

void
TileNpu::beginOutputWindow(bool rowMode)
{
    fatal_if(!auditOutput || !active || auditRoi, "Output window requires an active audited NPU");
    fatal_if(rowMode && params().compute_cycles != 256 && params().compute_cycles != 47,
             "Row output requires a supported compute schedule");
    dumpOutputAudit();
    std::cout << "E_SWITCH " << name() << " tick=" << curTick()
              << " from=" << nextRowMode << " to=" << rowMode << " next_tile=" << nextCompute << '\n';
    // Ownership stays with the output buffer reserved when the tile began.
    nextRowMode = rowMode;
    auditRoi = true;
}

void
TileNpu::dumpOutputAudit() const
{
    const char *edge = auditRoi ? "end" : "start";
    const auto due = [](const Event &event) { return event.scheduled() ? event.when() : 0; };
    panic_if(auditOutstanding.size() != inFlight, "Audited and actual in-flight counts differ");
    std::cout << "E_NPU_SNAP " << name() << " edge=" << edge << " tick=" << curTick()
              << " mode=" << nextRowMode << " next_compute=" << nextCompute << " next_fetch=" << nextFetch
              << " completed=" << completed << " computing=" << (computing ? int(*computing) : -1)
              << " step_due=" << due(stepEvent) << " compute_due=" << due(computeEvent) << " row_due=" << due(rowEvent)
              << " odd_due=" << oddRelease.value_or(0) << " last_attempt=" << lastAttempt.value_or(0)
              << " weight_issued=" << weight.issued << " weight_received=" << weight.received
              << " weight_ready=" << weight.ready << " in_flight=" << inFlight << " retained=" << bool(blocked) << '\n';
    for (unsigned i = 0; i < outputs.size(); ++i) {
        const auto &x = inputs[i];
        const auto &y = outputs[i];
        std::cout << "E_NPU_SLOT " << name() << " edge=" << edge << " slot=" << i
                  << " x=" << (x.tile ? std::to_string(*x.tile) : "-")
                  << " x_issued=" << x.issued << " x_received=" << x.received << " x_ready=" << x.ready
                  << " y=" << (y.tile ? std::to_string(*y.tile) : "-") << " y_row=" << y.rowMode
                  << " y_roi=" << y.roiOrigin << " y_start=" << y.computeStartTick << " y_done=" << y.computeDoneTick
                  << " y_ready=" << y.readyRows << " y_issued=" << y.issued << " y_received=" << y.received
                  << " y_ready_tick=" << y.readyTick << " y_eligible_tick=" << y.firstEligible.value_or(0) << " row_ticks=";
        for (unsigned row = 0; row < OutputLines; ++row)
            std::cout << (row ? "|" : "") << y.rowReadyTicks[row];
        std::cout << '\n';
    }
    const auto packet = [&](const Transfer &t, bool retained) {
        std::cout << "E_NPU_PACKET " << name() << " edge=" << edge << " retained=" << retained
                  << " kind=" << int(t.kind) << " slot=" << t.slot << " line=" << t.line
                  << " grant=" << t.grantTick << " accept=" << t.acceptTick << " addr=" << t.auditAddr << '\n';
    };
    for (const auto *t : auditOutstanding)
        packet(*t, false);
    if (blocked)
        packet(*static_cast<const Transfer *>(blocked->senderState), true);
    if (!auditRoi)
        return;
    for (unsigned window = 0; window < outputAudit.size(); ++window) {
        const auto &a = outputAudit[window];
        std::cout << "E_NPU_COUNTS " << name() << " window=" << window
                  << " b_starts=" << a.starts[0] << " r_starts=" << a.starts[1]
                  << " b_finishes=" << a.finishes[0] << " r_finishes=" << a.finishes[1]
                  << " ready=" << a.readyRows << " early_ready=" << a.earlyReady
                  << " selected=" << a.selected << " responses=" << a.responses << " eligible=" << a.eligible
                  << " candidates=" << a.candidates << " equal=" << a.equalTick
                  << " wins=" << a.candidateWins << " equal_wins=" << a.equalWins
                  << " early=" << a.early << " equal_selected=" << a.equalSelected << " lead_ps=" << a.earlyLead
                  << " old_ready=" << a.oldReady << " old_selected=" << a.oldSelected
                  << " old_responses=" << a.oldResponses << " old_completed=" << a.oldCompleted
                  << " first_early=";
        if (a.firstEarly) {
            const auto &f = *a.firstEarly;
            std::cout << f.tick << '|' << f.done << '|' << f.tile << '|' << f.line;
        } else {
            std::cout << '-';
        }
        std::cout << " first_roi_tile=" << (firstRoiTile ? std::to_string(*firstRoiTile) : "-")
                  << " first_roi_start=" << firstRoiStart << '\n';
    }
}

void
TileNpu::writeEvent(const char *label, unsigned slot, unsigned line) const
{
    const auto &output = outputs[slot];
    if (auditRoi && !output.roiOrigin) {
        std::cout << "E_CARRY " << name() << " event=" << label << " tile=" << *output.tile
                  << " row=" << line << " mode=" << output.rowMode << " tick=" << curTick() << '\n';
    }
    if (detailEnabled()) {
        std::cout << "WRITE_DETAIL " << name() << ' ' << label
                  << " tile=" << *outputs[slot].tile << " slot=" << slot << " line=" << line
                  << " tick=" << curTick() << '\n';
    }
    if (params().phase4c_trace) {
        const auto tile = *outputs[slot].tile;
        std::cout << "ROW_DMA " << name() << ' ' << label << " tile=" << tile << " slot=" << slot
                  << " row=" << line << " tick=" << curTick()
                  << " addr=" << address(Kind::Output, tile % params().output_ring_tiles) + line * Line
                  << " in_flight=" << inFlight << '\n';
    }
}

void
TileNpu::readEvent(const char *label, Kind kind, unsigned slot, unsigned line) const
{
    if (!params().phase4c_trace)
        return;
    const auto tile = kind == Kind::Weight ? 0 : *inputs[slot].tile;
    std::cout << "TILE_READ " << name() << ' ' << label << " kind=" << (kind == Kind::Weight ? "w" : "x")
              << " tile=" << tile << " slot=" << slot << " row=" << line << " tick=" << curTick()
              << " addr=" << address(kind, slot) + line * Line << " in_flight=" << inFlight << '\n';
}

void
TileNpu::wake(Tick when)
{
    if (!active)
        return;
    if (!stepEvent.scheduled())
        schedule(stepEvent, when);
    else if (when < stepEvent.when())
        reschedule(stepEvent, when);
}

void
TileNpu::step()
{
    if (!active)
        return;
    startCompute();
    updateComputeState();
    if (!managed && !blocked && inFlight < params().max_in_flight) {
        if (lastAttempt == curTick())
            wake(clockEdge(Cycles(1)));
        else if (sendNext() && !blocked)
            wake(clockEdge(Cycles(1)));
    }
    if (oddRelease && *oddRelease > curTick())
        wake(*oddRelease);
}

void
TileNpu::startCompute()
{
    auto &input = inputs[nextCompute % inputs.size()];
    auto &output = outputs[nextCompute % outputs.size()];
    if (computing || !weight.ready || !input.ready || output.tile)
        return;
    panic_if(input.tile != nextCompute, "Input tile order is inconsistent");
    computing = nextCompute % inputs.size();
    output.tile = nextCompute;
    output.computeStartTick = curTick();
    output.computeDoneTick = clockEdge(Cycles(params().compute_cycles));
    output.rowMode = nextRowMode;
    output.roiOrigin = auditRoi;
    if (auditOutput) {
        ++outputAudit[auditRoi].starts[output.rowMode];
        if (auditRoi && !firstRoiTile) {
            firstRoiTile = nextCompute;
            firstRoiStart = curTick();
            std::cout << "E_FIRST " << name() << " tile=" << nextCompute << " mode=" << output.rowMode
                      << " tick=" << curTick() << " done=" << output.computeDoneTick << '\n';
        }
    }
    if (detailEnabled() || params().phase4c_trace)
        event("slot_reserved", nextCompute);
    event("compute_start", nextCompute);
    if (params().delay_x1_cycles && nextCompute % 2 == 0)
        oddRelease = clockEdge(Cycles(params().delay_x1_cycles));
    ++nextCompute;
    schedule(computeEvent, output.computeDoneTick);
    if (output.rowMode)
        schedule(rowEvent, curTick() + rowDelay(0));
}

Tick
TileNpu::rowDelay(unsigned row) const
{
    const unsigned cycles = params().compute_cycles == 256 ? 16 * (row + 1) : 32 + row;
    return cycles * clockPeriod();
}

void
TileNpu::materializeRow(unsigned slot, unsigned row)
{
    const auto &input = inputs[slot];
    auto &output = outputs[slot];
    panic_if(row != output.readyRows || row < output.issued || !output.tile || output.tile != input.tile,
             "Output row may only be materialized once in order for its computing tile");
    for (unsigned column = 0; column < Dim; ++column) {
        int32_t sum = 0;
        for (unsigned k = 0; k < Dim; ++k)
            sum += input.data[row * Dim + k] * weight.data[k * Dim + column];
        const uint32_t bits = static_cast<uint32_t>(sum);
        const unsigned offset = (row * Dim + column) * sizeof(sum);
        for (unsigned byte = 0; byte < sizeof(sum); ++byte)
            output.data[offset + byte] = (bits >> (8 * byte)) & 0xff;
    }
    if (output.rowMode)
        output.rowReadyTicks[row] = curTick();
    ++output.readyRows;
    ++stats.outputRowsReady;
    if (auditOutput) {
        auto &a = outputAudit[auditRoi];
        ++a.readyRows;
        a.earlyReady += curTick() < output.computeDoneTick;
        a.oldReady += auditRoi && !output.roiOrigin;
    }
    if (params().phase4c_trace || (auditRoi && !output.roiOrigin))
        writeEvent("ready", slot, row);
}

void
TileNpu::finishRow()
{
    const unsigned slot = *computing;
    auto &output = outputs[slot];
    const unsigned row = output.readyRows;
    panic_if(!output.rowMode || row >= OutputLines - 1,
             "Only a row-mode tile may execute an intermediate row event");
    materializeRow(slot, row);
    if (output.readyRows < OutputLines - 1)
        schedule(rowEvent, curTick() + rowDelay(row + 1) - rowDelay(row));
    wake(clockEdge());
}

void
TileNpu::finishCompute()
{
    const unsigned slot = *computing;
    auto &input = inputs[slot];
    auto &output = outputs[slot];
    panic_if(output.rowMode && output.readyRows != OutputLines - 1, "A row-ready event was missed");
    for (unsigned row = output.readyRows; row < Dim; ++row)
        materializeRow(slot, row);
    output.ready = true;
    output.readyTick = curTick();
    if (auditOutput) {
        ++outputAudit[auditRoi].finishes[output.rowMode];
        if (auditRoi && !output.roiOrigin)
            writeEvent("compute_done", slot, OutputLines - 1);
    }
    event("compute_done", *input.tile);
    if (detailEnabled())
        event("output_ready", *input.tile);
    input = {};
    computing.reset();
    wake(clockEdge());
}

std::optional<TileNpu::Candidate>
TileNpu::nextTransfer() const
{
    if (weight.issued < InputLines)
        return Candidate{Kind::Weight, 0};

    if ((!params().pair_limit || nextFetch < 2ULL * params().pair_limit) &&
        (nextFetch % 2 == 0 || !params().delay_x1_cycles ||
         (oddRelease && *oddRelease <= curTick()))) {
        const unsigned slot = nextFetch % inputs.size();
        const auto &input = inputs[slot];
        if (!input.tile || input.tile == nextFetch)
            return Candidate{Kind::Input, slot};
    }

    std::optional<unsigned> oldest;
    for (unsigned slot = 0; slot < outputs.size(); ++slot) {
        const auto &output = outputs[slot];
        const unsigned ready = output.rowMode ? output.readyRows : (output.ready ? OutputLines : 0);
        if (output.issued < ready &&
            (!oldest || output.tile < outputs[*oldest].tile))
            oldest = slot;
    }
    if (oldest)
        return Candidate{Kind::Output, *oldest};
    return std::nullopt;
}

bool
TileNpu::sendNext()
{
    const auto candidate = nextTransfer();
    if (!candidate)
        return false;
    const auto [kind, slot] = *candidate;
    const uint8_t *data = nullptr;
    unsigned index = slot;
    unsigned line = 0;
    switch (kind) {
      case Kind::Weight:
        line = weight.issued++;
        break;
      case Kind::Input: {
        auto &input = inputs[slot];
        input.tile = nextFetch;
        line = input.issued++;
        if (input.issued == InputLines) {
            if (nextFetch % 2 == 1)
                oddRelease.reset();
            ++nextFetch;
        }
        break;
      }
      case Kind::Output: {
        auto &output = outputs[slot];
        index = *output.tile % params().output_ring_tiles;
        line = output.issued++;
        data = output.data.data();
        ++stats.selectedWrites;
        const Tick ready = output.rowMode ? output.rowReadyTicks[line] : output.readyTick;
        panic_if(ready > curTick(), "A write was selected before its row was ready");
        stats.writeReadyToGrantTicks += curTick() - ready;
        if (auditOutput) {
            auto &a = outputAudit[auditRoi];
            ++a.selected;
            a.oldSelected += auditRoi && !output.roiOrigin;
            a.equalSelected += computing == slot && curTick() == output.computeDoneTick;
            if (curTick() < output.computeDoneTick) {
                panic_if(!output.rowMode || computing != slot, "An early write must belong to the active row-mode tile");
                ++a.early;
                a.earlyLead += output.computeDoneTick - curTick();
                if (!a.firstEarly)
                    a.firstEarly = WriteWitness{curTick(), output.computeDoneTick, *output.tile, line};
            }
        }
        if (curTick() < output.computeDoneTick) {
            ++stats.earlyWriteSelections;
            stats.earlyWriteLeadTicks += output.computeDoneTick - curTick();
        }
        if (output.firstEligible) {
            ++stats.writesWithEligibleTime;
            stats.writeEligibleToGrantTicks += curTick() - *output.firstEligible;
        }
        output.firstEligible.reset();
        writeEvent("selected", slot, line);
        break;
      }
    }
    if (kind != Kind::Output)
        readEvent("selected", kind, slot, line);
    const auto request = std::make_shared<Request>(address(kind, index) + line * Line,
        Line, Request::UNCACHEABLE, requestor);
    auto *packet = new Packet(request, data ? MemCmd::WriteReq : MemCmd::ReadReq);
    packet->allocate();
    if (data)
        packet->setData(data + line * Line);
    auto *transfer = new Transfer(kind, slot, line);
    transfer->grantTick = curTick();
    if (auditOutput)
        transfer->auditAddr = packet->getAddr();
    packet->pushSenderState(transfer);
    ++stats.newRequests;
    issue(packet);
    return true;
}

void
TileNpu::attachBudget()
{
    fatal_if(managed, "NPU registered with more than one DMA budget");
    managed = true;
}

std::optional<Tick>
TileNpu::dmaDeadline() const
{
    if (!active || blocked || inFlight >= params().max_in_flight || lastAttempt == curTick())
        return std::nullopt;
    const auto candidate = nextTransfer();
    if (!candidate)
        return std::nullopt;
    // Estimate when compute would consume the input or need the output slot.
    uint64_t useTile = nextCompute;
    if (candidate->kind == Kind::Input)
        useTile = nextFetch;
    else if (candidate->kind == Kind::Output)
        useTile = *outputs[candidate->slot].tile + outputs.size();
    const Tick ready = computeEvent.scheduled() ? computeEvent.when() : curTick();
    const uint64_t tilesAhead = useTile > nextCompute ? useTile - nextCompute : 0;
    return ready + tilesAhead * params().compute_cycles * clockPeriod();
}

void
TileNpu::observeDmaChoice(bool selected)
{
    const auto deadline = dmaDeadline();
    if (!deadline)
        return;
    const auto candidate = nextTransfer();
    if (candidate->kind != Kind::Output) {
        if (detailEnabled()) {
            const bool outputBlocked = !computing && outputs[nextCompute % outputs.size()].tile;
            const bool readsWeight = candidate->kind == Kind::Weight;
            const uint64_t useTile = readsWeight ? nextCompute : nextFetch;
            std::cout << "READ_DETAIL " << name() << " eligible kind="
                      << (readsWeight ? "weight" : "input") << " tile=" << useTile
                      << " next_compute=" << nextCompute << " tick=" << curTick()
                      << " selected=" << selected << " output_blocked=" << outputBlocked
                      << " use_tick=" << *deadline << '\n';
        }
        return;
    }
    const unsigned slot = candidate->slot;
    auto &output = outputs[slot];
    if (auditOutput) {
        auto &a = outputAudit[auditRoi];
        ++a.eligible;
        if (computing == slot) {
            panic_if(curTick() > output.computeDoneTick, "An active output passed its compute completion tick");
            if (curTick() < output.computeDoneTick) {
                ++a.candidates;
                a.candidateWins += selected;
            } else {
                ++a.equalTick;
                a.equalWins += selected;
            }
        }
    }
    ++stats.writeEligibleSlots;
    if (!output.firstEligible)
        output.firstEligible = curTick();
    const bool blocks = !computing && nextCompute % outputs.size() == slot;
    if (blocks) {
        ++stats.blockingWriteEligibleSlots;
        if (!selected)
            ++stats.blockingWriteLostSlots;
    }
    if (detailEnabled()) {
        std::cout << "WRITE_DETAIL " << name() << " eligible tile=" << *output.tile
                  << " slot=" << slot << " line=" << output.issued << " tick=" << curTick()
                  << " selected=" << selected << " blocks=" << blocks
                  << " use_tick=" << *deadline << '\n';
    }
}

void
TileNpu::grantDma()
{
    panic_if(!managed || !dmaDeadline() || !sendNext(), "Invalid DMA budget grant");
}

void
TileNpu::issue(PacketPtr packet)
{
    lastAttempt = curTick();
    const bool write = packet->isWrite();
    auto *transfer = static_cast<Transfer *>(packet->senderState);
    if (!port.sendTimingReq(packet)) {
        blocked = packet;
        ++stats.rejected;
        if (write)
            writeEvent("rejected", transfer->slot, transfer->line);
        else
            readEvent("rejected", transfer->kind, transfer->slot, transfer->line);
        return;
    }
    blocked = nullptr;
    ++inFlight;
    if (auditOutput) {
        transfer->acceptTick = curTick();
        auditOutstanding.push_back(transfer);
    }
    if (write) {
        transfer->acceptTick = curTick();
        stats.writeGrantToAcceptTicks += curTick() - transfer->grantTick;
        ++stats.writeRequests;
        writeEvent("accepted", transfer->slot, transfer->line);
    } else {
        ++stats.readRequests;
        readEvent("accepted", transfer->kind, transfer->slot, transfer->line);
    }
}

void
TileNpu::retry()
{
    panic_if(!blocked, "Unexpected DMA retry without a blocked request");
    ++stats.retries;
    const auto *transfer = static_cast<Transfer *>(blocked->senderState);
    if (transfer->kind == Kind::Output)
        writeEvent("retry", transfer->slot, transfer->line);
    else
        readEvent("retry", transfer->kind, transfer->slot, transfer->line);
    // Respond immediately to the crossbar retry grant with the retained packet.
    issue(blocked);
    if (!blocked)
        wake(clockEdge(Cycles(1)));
}

void
TileNpu::receive(PacketPtr packet)
{
    panic_if(!inFlight || packet->isError() || !packet->isResponse(),
             "Invalid DMA timing response");
    std::unique_ptr<Packet> response(packet);
    std::unique_ptr<Transfer> transfer(static_cast<Transfer *>(packet->popSenderState()));
    --inFlight;
    if (auditOutput) {
        const auto found = std::find(auditOutstanding.begin(), auditOutstanding.end(), transfer.get());
        panic_if(found == auditOutstanding.end(), "Response did not match an audited transfer");
        auditOutstanding.erase(found);
    }
    if (transfer->kind == Kind::Output) {
        ++stats.writeResponses;
        stats.writeAcceptToResponseTicks += curTick() - transfer->acceptTick;
        writeEvent("response", transfer->slot, transfer->line);
        auto &output = outputs[transfer->slot];
        if (auditOutput) {
            auto &a = outputAudit[auditRoi];
            ++a.responses;
            a.oldResponses += auditRoi && !output.roiOrigin;
        }
        if (++output.received == OutputLines) {
            panic_if(output.issued != OutputLines || output.readyRows != OutputLines ||
                     output.computeDoneTick > curTick() || computing == transfer->slot,
                     "Output released before all rows were computed, selected and acknowledged");
            event("write_done", *output.tile);
            if (detailEnabled() || params().phase4c_trace)
                event("slot_release", *output.tile);
            if (auditRoi && !output.roiOrigin) {
                ++outputAudit[1].oldCompleted;
                writeEvent("release", transfer->slot, transfer->line);
            }
            output = {};
            ++completed;
            ++stats.completedTiles;
            if (lastProgress) {
                longestGap = std::max(longestGap, curTick() - *lastProgress);
                stats.longestNoProgress = longestGap;
                lastProgress = curTick();
            }
            if (params().pair_limit && completed == 2ULL * params().pair_limit) {
                finish();
                return;
            }
        }
    } else {
        ++stats.readResponses;
        readEvent("response", transfer->kind, transfer->slot, transfer->line);
        auto &buffer = transfer->kind == Kind::Weight ? weight : inputs[transfer->slot];
        std::memcpy(buffer.data.data() + transfer->line * Line,
                    packet->getConstPtr<uint8_t>(), Line);
        if (++buffer.received == InputLines) {
            buffer.ready = true;
            if (buffer.tile)
                event("input_ready", *buffer.tile);
        }
    }
    wake(clockEdge());
}

void
TileNpu::finish()
{
    panic_if(inFlight || blocked || computing, "TileNpu completed with pending transfers");
    active = false;
    updateComputeState();
    if (!params().output_file.empty()) {
        std::array<uint8_t, OutputBytes * 2> bytes;
        params().system->physProxy.readBlob(address(Kind::Output, 0), bytes.data(), bytes.size());
        std::ofstream file(params().output_file, std::ios::binary);
        file.write(reinterpret_cast<const char *>(bytes.data()), bytes.size());
        file.close();
        fatal_if(!file, "Failed to write output dump");
    }
    exitSimLoop("NPU tile pairs completed", 0);
}

} // namespace gem5
