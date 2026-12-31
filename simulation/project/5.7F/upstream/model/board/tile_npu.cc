#include "soc_final_npu/tile_npu.hh"

#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <set>
#include <algorithm>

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
      ADD_STAT(longestNoProgress, statistics::units::Tick::get(), "Longest completion gap clipped to the ROI")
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
      computeEvent([this] { finishCompute(); }, name() + ".compute")
{
    fatal_if(!params.compute_cycles || !params.max_in_flight,
             "TileNpu requires positive compute latency and DMA queue capacity");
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
    fatal_if(params().trial_npu_pages > params().trial_pool_pages,
             "Invalid NPU experiment pool partition");
    if (params().trial_pool_pages)
        trialBase = workload->allocPhysPages(params().trial_pool_pages);
    initialized = true;
    std::cout << "NPU_DMA_REGION base=" << base
              << " bytes=" << uint64_t(params().reserved_pages) * ReservedBytes
              << " name=" << name() << " requestor=" << requestor << '\n';
}

void
TileNpu::setPageLayout(TileNpu *peer, const std::vector<Addr> &first,
                       const std::vector<Addr> &second)
{
    fatal_if(!peer || peer == this || params().system != peer->params().system ||
             !initialized || !peer->initialized || curTick() != 0 ||
             active || peer->active || inFlight || peer->inFlight || blocked ||
             peer->blocked || !dmaPages.empty() || !peer->dmaPages.empty(),
             "Install an NPU layout once, after both inits and before simulation");
    fatal_if(first.size() != 17 || second.size() != 17 ||
             params().output_ring_tiles != 64 || peer->params().output_ring_tiles != 64 ||
             params().reserved_pages != 17 || peer->params().reserved_pages != 17,
             "Mapped NPU instances require 64 output slots and 17 reserved pages each");
    auto in_region = [](Addr page, Addr begin, unsigned count) {
        return count && page >= begin &&
            page - begin < Addr(count) * ReservedBytes;
    };
    std::set<Addr> pages;
    for (const auto *map : {&first, &second}) {
        for (Addr p : *map) {
            fatal_if(p % ReservedBytes ||
                     !(in_region(p, base, params().reserved_pages) ||
                       in_region(p, peer->base, peer->params().reserved_pages) ||
                       in_region(p, trialBase, params().trial_npu_pages) ||
                       in_region(p, peer->trialBase, peer->params().trial_npu_pages)) ||
                     !pages.insert(p).second,
                     "NPU mapping page is unreserved, unaligned, or aliased");
        }
    }
    dmaPages = first;
    peer->dmaPages = second;
    for (auto *npu : {this, peer}) {
        std::set<Addr> lines;
        auto check = [&lines](Addr addr) {
            fatal_if(addr % Line || !lines.insert(addr).second,
                     "NPU mapped DMA lines are aliased or unaligned");
        };
        for (unsigned i = 0; i < 3 * InputLines; ++i)
            check(npu->dmaAddress(i * Line));
        for (unsigned slot = 0; slot < 64; ++slot)
            for (unsigned i = 0; i < OutputLines; ++i)
                check(npu->address(Kind::Output, slot) + i * Line);
        fatal_if(lines.size() != 1036, "Incomplete NPU output ring map");
        std::cout << "NPU_DMA_ACTIVE name=" << npu->name()
                  << " base=" << npu->physicalBase() << " pages=";
        for (Addr p : npu->dmaPages)
            std::cout << p << ',';
        std::cout << '\n';
    }
}

Addr
TileNpu::dmaAddress(Addr offset) const
{
    return dmaPages.empty() ? base + offset :
        dmaPages.at(offset / ReservedBytes) + offset % ReservedBytes;
}

Addr
TileNpu::address(Kind kind, unsigned index) const
{
    switch (kind) {
      case Kind::Weight: return dmaAddress(0);
      case Kind::Input: return dmaAddress(Addr(InputBytes) * (1 + index));
      case Kind::Output: return dmaAddress(Addr(OutputBytes) * (1 + index));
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
    params().system->physProxy.writeBlob(physicalBase(), bytes.data(), bytes.size());
    startShared();
}

void
TileNpu::startShared()
{
    fatal_if(active || completed, "TileNpu must be started once");
    active = true;
    evidenceStart = evidenceFetchTurn = curTick();
    evidenceInputFree.fill(curTick());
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
    if (params().request_trace_tiles && tile < params().request_trace_tiles) {
        std::cout << "NPU_TILE source=" << name() << " event=" << label
                  << " sequence=" << ++evidenceSequence << " tile=" << tile
                  << " tick=" << curTick()
                  << " slot=" << tile % outputs.size()
                  << " compute_due=" << (computeEvent.scheduled() ? computeEvent.when() : 0)
                  << " compute_cycles=" << params().compute_cycles
                  << " clock_period=" << clockPeriod() << '\n';
    }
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

std::vector<uint64_t>
TileNpu::probeDmaSnapshot() const
{
    return {inFlight, uint64_t(bool(blocked)), completed, nextCompute, nextFetch,
            uint64_t(stats.newRequests.value()), uint64_t(stats.readRequests.value()),
            uint64_t(stats.writeRequests.value()), uint64_t(stats.readResponses.value()),
            uint64_t(stats.writeResponses.value()), uint64_t(stats.rejected.value()),
            uint64_t(stats.retries.value()), probeLastAccept, probeLastResponse, base};
}

// SOC51-52 observational request evidence.  Reading this method schedules nothing.
std::vector<uint64_t>
TileNpu::requestStateSnapshot() const
{
    const uint64_t none = ~uint64_t(0);
    std::vector<uint64_t> result{curTick()};
    result.insert(result.end(), evidenceCounts.begin(), evidenceCounts.end());
    result.insert(result.end(), {inFlight, uint64_t(bool(blocked)),
        stepEvent.scheduled() ? stepEvent.when() : 0,
        computeEvent.scheduled() ? computeEvent.when() : 0,
        nextCompute, nextFetch, completed, uint64_t(active), uint64_t(managed),
        computing ? uint64_t(*computing) : none, oddRelease.value_or(0),
        evidenceFetchTurn});
    const auto append = [&result, none](const auto &buffer) {
        result.insert(result.end(), {buffer.tile.value_or(none), uint64_t(buffer.issued),
            uint64_t(buffer.received), uint64_t(buffer.ready), buffer.readyTick,
            buffer.firstEligible.value_or(0)});
    };
    append(weight);
    for (const auto &input : inputs) append(input);
    for (const auto &output : outputs) append(output);
    return result;
}

Tick
TileNpu::requestReady(Kind kind, unsigned slot) const
{
    if (kind == Kind::Weight)
        return evidenceStart;
    if (kind == Kind::Output)
        return outputs[slot].readyTick;
    Tick ready = std::max(evidenceInputFree[slot], evidenceFetchTurn);
    if (nextFetch % 2 && params().delay_x1_cycles && oddRelease)
        ready = std::max(ready, *oddRelease);
    return ready;
}

void
TileNpu::requestEvidence(const char *label, const Transfer &transfer, Addr addr) const
{
    if (!params().request_trace_tiles ||
        (transfer.kind != Kind::Weight && transfer.evidenceTile >= params().request_trace_tiles))
        return;
    const char *kind = transfer.kind == Kind::Weight ? "weight" :
                       transfer.kind == Kind::Input ? "input" : "output";
    std::cout << "NPU_REQUEST source=" << name() << " event=" << label
              << " sequence=" << ++evidenceSequence << " id=" << transfer.evidenceId
              << " kind=" << kind << " tile=" << transfer.evidenceTile
              << " slot=" << transfer.slot << " line=" << transfer.line
              << " addr=" << addr << " bytes=" << Line
              << " tick=" << curTick() << " ready=" << transfer.evidenceReady
              << " grant=" << transfer.grantTick << " accept=" << transfer.acceptTick
              << " attempts=" << transfer.evidenceAttempts
              << " inflight=" << inFlight << " retained=" << bool(blocked) << '\n';
}

void
TileNpu::releaseEvidence(unsigned slot) const
{
    const auto &output = outputs[slot];
    if (!params().request_trace_tiles || *output.tile >= params().request_trace_tiles)
        return;
    std::cout << "NPU_RELEASE source=" << name() << " sequence=" << ++evidenceSequence
              << " tile=" << *output.tile << " slot=" << slot << " tick=" << curTick()
              << " issued=" << output.issued << " responses=" << output.received << '\n';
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
}

void
TileNpu::writeEvent(const char *label, unsigned slot, unsigned line) const
{
    if (detailEnabled()) {
        std::cout << "WRITE_DETAIL " << name() << ' ' << label
                  << " tile=" << *outputs[slot].tile << " slot=" << slot << " line=" << line
                  << " tick=" << curTick() << '\n';
    }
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
    if (detailEnabled())
        event("slot_reserved", nextCompute);
    event("compute_start", nextCompute);
    if (params().delay_x1_cycles && nextCompute % 2 == 0)
        oddRelease = clockEdge(Cycles(params().delay_x1_cycles));
    ++nextCompute;
    schedule(computeEvent, clockEdge(Cycles(params().compute_cycles)));
}

void
TileNpu::finishCompute()
{
    const unsigned slot = *computing;
    auto &input = inputs[slot];
    auto &output = outputs[slot];
    for (unsigned row = 0; row < Dim; ++row) {
        for (unsigned column = 0; column < Dim; ++column) {
            int32_t sum = 0;
            for (unsigned k = 0; k < Dim; ++k)
                sum += input.data[row * Dim + k] * weight.data[k * Dim + column];
            uint32_t bits = static_cast<uint32_t>(sum);
            const unsigned offset = (row * Dim + column) * sizeof(sum);
            for (unsigned byte = 0; byte < sizeof(sum); ++byte)
                output.data[offset + byte] = (bits >> (8 * byte)) & 0xff;
        }
    }
    output.ready = true;
    output.readyTick = curTick();
    event("compute_done", *input.tile);
    if (detailEnabled())
        event("output_ready", *input.tile);
    evidenceInputFree[slot] = curTick();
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
        if (output.ready && output.issued < OutputLines &&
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
    const Tick evidenceReady = requestReady(kind, slot);
    const uint64_t evidenceTile = kind == Kind::Weight ? ~uint64_t(0) :
        kind == Kind::Input ? nextFetch : *outputs[slot].tile;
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
            evidenceFetchTurn = curTick();
        }
        break;
      }
      case Kind::Output: {
        auto &output = outputs[slot];
        index = *output.tile % params().output_ring_tiles;
        line = output.issued++;
        data = output.data.data();
        ++stats.selectedWrites;
        stats.writeReadyToGrantTicks += curTick() - output.readyTick;
        if (output.firstEligible) {
            ++stats.writesWithEligibleTime;
            stats.writeEligibleToGrantTicks += curTick() - *output.firstEligible;
        }
        output.firstEligible.reset();
        writeEvent("selected", slot, line);
        break;
      }
    }
    const auto request = std::make_shared<Request>(address(kind, index) + line * Line,
        Line, Request::UNCACHEABLE, requestor);
    auto *packet = new Packet(request, data ? MemCmd::WriteReq : MemCmd::ReadReq);
    packet->allocate();
    if (data)
        packet->setData(data + line * Line);
    auto *transfer = new Transfer(kind, slot, line);
    transfer->grantTick = curTick();
    transfer->evidenceId = evidenceCounts[0]++;
    transfer->evidenceTile = evidenceTile;
    transfer->evidenceReady = evidenceReady;
    packet->pushSenderState(transfer);
    requestEvidence("grant", *transfer, packet->getAddr());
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
    ++transfer->evidenceAttempts;
    requestEvidence("attempt", *transfer, packet->getAddr());
    if (!port.sendTimingReq(packet)) {
        blocked = packet;
        ++stats.rejected;
        ++evidenceCounts[5];
        requestEvidence("rejected", *transfer, packet->getAddr());
        if (write)
            writeEvent("rejected", transfer->slot, transfer->line);
        return;
    }
    blocked = nullptr;
    ++inFlight;
    probeLastAccept = curTick();
    transfer->acceptTick = curTick();
    ++evidenceCounts[write ? 2 : 1];
    requestEvidence("accepted", *transfer, packet->getAddr());
    if (write) {
        stats.writeGrantToAcceptTicks += curTick() - transfer->grantTick;
        ++stats.writeRequests;
        writeEvent("accepted", transfer->slot, transfer->line);
    } else {
        ++stats.readRequests;
    }
}

void
TileNpu::retry()
{
    panic_if(!blocked, "Unexpected DMA retry without a blocked request");
    ++stats.retries;
    ++evidenceCounts[6];
    requestEvidence("retry", *static_cast<Transfer *>(blocked->senderState), blocked->getAddr());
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
    probeLastResponse = curTick();
    ++evidenceCounts[transfer->kind == Kind::Output ? 4 : 3];
    requestEvidence("response", *transfer, packet->getAddr());
    if (transfer->kind == Kind::Output) {
        ++stats.writeResponses;
        stats.writeAcceptToResponseTicks += curTick() - transfer->acceptTick;
        writeEvent("response", transfer->slot, transfer->line);
        auto &output = outputs[transfer->slot];
        if (++output.received == OutputLines) {
            event("write_done", *output.tile);
            if (detailEnabled())
                event("slot_release", *output.tile);
            if (!params().verify_ring_file.empty())
                inspectRing(static_cast<unsigned>(*output.tile % params().output_ring_tiles), output);
            releaseEvidence(transfer->slot);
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
TileNpu::inspectRing(unsigned slot, const Buffer<Output> &output)
{
    fatal_if(params().output_ring_tiles != verifiedRing.size(),
             "Ring functional verification requires 64 slots");
    if (verifiedRing.at(slot))
        return;
    Output bytes;
    params().system->physProxy.readBlob(address(Kind::Output, slot),
                                       bytes.data(), bytes.size());
    fatal_if(bytes != output.data, "Mapped NPU memory differs from acknowledged tile data");
    std::ofstream file(params().verify_ring_file, std::ios::binary | std::ios::app);
    const std::array<uint8_t, 2> header{uint8_t(slot), uint8_t(*output.tile % 2)};
    file.write(reinterpret_cast<const char *>(header.data()), header.size());
    file.write(reinterpret_cast<const char *>(bytes.data()), bytes.size());
    file.close();
    fatal_if(!file, "Could not save NPU ring functional evidence");
    verifiedRing[slot] = true;
    ++ringChecks;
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
