#include "soc_final_npu/dma_budget.hh"

#include <algorithm>
#include <iostream>
#include <optional>

#include "base/logging.hh"
#include "soc_final_npu/tile_npu.hh"
#include "soc_final_npu/stream_dma.hh"

namespace gem5
{

NpuDmaBudget::Stats::Stats(NpuDmaBudget &owner)
    : statistics::Group(&owner),
      ADD_STAT(slots, statistics::units::Count::get(), "Shared DMA issue opportunities"),
      ADD_STAT(grants, statistics::units::Count::get(), "Shared issue slots granted to a new request"),
      ADD_STAT(agedGrants, statistics::units::Count::get(), "Dynamic grants selected by aging"),
      ADD_STAT(npuRoundRobinReassignments, statistics::units::Count::get(), "NPU slots reassigned within the NPU group"),
      ADD_STAT(mediaGuardTriggers, statistics::units::Count::get(), "Slots with an at-risk media prefix"),
      ADD_STAT(mediaGuardOverrides, statistics::units::Count::get(), "At-risk slots where the guard changed the winner"),
      ADD_STAT(mediaGuardFromNpu, statistics::units::Count::get(), "Guard overrides of an NPU winner"),
      ADD_STAT(mediaGuardOverAging, statistics::units::Count::get(), "Guard overrides of the dynamic aging winner")
{}

NpuDmaBudget::NpuDmaBudget(const Params &params)
    : ClockedObject(params), stats(*this),
      issueEvent([this] { step(); }, name() + ".issue", false, Event::CPU_Tick_Pri + 1),
      periodCycles(params.period_cycles), warmupRt(params.unified_rt_warmup)
{
    fatal_if(!periodCycles || (params.clients.empty() && params.streams.empty()) ||
             (params.dynamic && !params.age_slots), "DMA budget needs valid slots and clients");
    fatal_if(params.npu_round_robin && (!params.dynamic || params.clients.size() < 2),
             "NPU round robin requires dynamic scheduling and multiple NPUs");
    fatal_if(params.media_guard_tail && (!params.dynamic || params.streams.empty()),
             "The media guard requires dynamic scheduling and a stream");
}

void
NpuDmaBudget::init()
{
    ClockedObject::init();
    for (auto *client : params().clients)
        sources.push_back(client);
    for (auto *stream : params().streams)
        sources.push_back(stream);
    ages.resize(sources.size());
    if (params().media_guard_tail)
        pendingMedia.reserve(params().streams.size());
    for (auto *client : sources)
        client->attachBudget();
}

void
NpuDmaBudget::setProbeGate(unsigned mask, bool borrow)
{
    fatal_if(mask > 3 || params().clients.size() != 2 ||
             params().streams.size() != 2 || !params().real_time ||
             params().dynamic || params().media_guard_tail ||
             params().npu_round_robin,
             "Probe gate requires the two-NPU, two-stream static RT model");
    probeMask = mask;
    probeBorrow = borrow;
}

std::vector<uint64_t>
NpuDmaBudget::probeGateSnapshot() const
{
    std::vector<uint64_t> result = {
        curTick(), probeMask, probeBorrow, turn,
        issueEvent.scheduled() ? issueEvent.when() : 0,
        periodCycles, uint64_t(stats.slots.value()),
        uint64_t(stats.grants.value()), probeNaturalIdle, probeGateIdle
    };
    const auto append = [&result](const auto &counts) {
        result.insert(result.end(), counts.begin(), counts.end());
    };
    append(probeCandidates);
    append(probeBlocked);
    append(probeBorrowed);
    append(probeGrants);
    return result;
}

void
NpuDmaBudget::start()
{
    fatal_if(issueEvent.scheduled(), "DMA budget is already running");
    schedule(issueEvent, clockEdge());
}

void
NpuDmaBudget::setPeriodCycles(unsigned cycles)
{
    fatal_if(!cycles, "DMA budget period must be positive");
    periodCycles = cycles;
}

void
NpuDmaBudget::beginRoi()
{
    fatal_if(roiBegun || !issueEvent.scheduled(), "DMA ROI transition requires a running budget");
    if (params().trace_warmup) {
        std::cout << "BUDGET_BOUNDARY tick=" << curTick() << " previous=" << previousSlot
                  << " next=" << issueEvent.when() << " turn=" << turn << " npu_turn=" << npuTurn
                  << " period=" << periodCycles << " slots=" << warmupSlots << " grants=" << warmupGrants
                  << " hash=" << warmupHash << " ages=";
        for (unsigned i = 0; i < ages.size(); ++i)
            std::cout << (i ? "|" : "") << ages[i];
        std::cout << " unified=" << params().unified_rt_warmup << " target_rt=" << params().real_time
                  << " target_dynamic=" << params().dynamic << " target_age=" << params().age_slots
                  << " target_service=" << params().service << " target_guard=" << params().media_guard_tail
                  << " target_npu_rr=" << params().npu_round_robin << '\n';
    }
    warmupRt = false;
    roiBegun = true;
}

void
NpuDmaBudget::observeBoundary(std::optional<unsigned> selected)
{
    const unsigned code = selected ? *selected + 1 : 0;
    auto &digest = roiBegun ? roiHash : warmupHash;
    // Hash every opportunity, including idle ones, using the same format as 4C.
    for (uint64_t word : {uint64_t(curTick()), uint64_t(code)}) {
        for (unsigned byte = 0; byte < 8; ++byte) {
            digest ^= (word >> (byte * 8)) & 0xff;
            digest *= 1099511628211ULL;
        }
    }
    previousSlot = curTick();
    if (!roiBegun) {
        ++warmupSlots;
        warmupGrants += selected.has_value();
        return;
    }
    ++roiSlots;
    roiGrants += selected.has_value();
    if (firstRoiSlot || (selected && firstRoiGrant)) {
        std::cout << "BUDGET_ROI_SLOT tick=" << curTick() << " source_code=" << code
                  << " turn=" << turn << " first_slot=" << firstRoiSlot
                  << " first_grant=" << (selected && firstRoiGrant)
                  << " rt=" << params().real_time << " dynamic=" << params().dynamic
                  << " guard=" << params().media_guard_tail << '\n';
        firstRoiSlot = false;
        if (selected)
            firstRoiGrant = false;
    }
}

void
NpuDmaBudget::dumpRoiAudit() const
{
    fatal_if(!params().trace_warmup || !roiBegun, "ROI audit requires the traced budget");
    std::cout << "E_GATE tick=" << curTick() << " previous=" << previousSlot
              << " next=" << (issueEvent.scheduled() ? issueEvent.when() : 0)
              << " period=" << periodCycles << " slots=" << roiSlots << " grants=" << roiGrants
              << " hash=" << roiHash << " turn=" << turn << " npu_turn=" << npuTurn << " ages=";
    for (unsigned i = 0; i < ages.size(); ++i)
        std::cout << (i ? "|" : "") << ages[i];
    std::cout << '\n';
}

std::optional<unsigned>
NpuDmaBudget::guardedMedia(Tick slot)
{
    pendingMedia.clear();
    const unsigned firstStream = params().clients.size();
    for (unsigned i = 0; i < params().streams.size(); ++i) {
        if (const auto head = params().streams[i]->pendingMedia())
            pendingMedia.emplace_back(head->deadline, firstStream + i, head->fragments);
    }
    std::sort(pendingMedia.begin(), pendingMedia.end());

    const Tick now = curTick();
    const Tick tail = params().media_guard_tail;
    uint64_t prefix = 0;
    for (const auto &[deadline, source, fragments] : pendingMedia) {
        prefix += fragments;
        // Test deadline <= now + prefix * slot + tail without tick overflow.
        if (deadline <= now || deadline - now <= tail ||
            prefix > (deadline - now - tail - 1) / slot) {
            return std::get<1>(pendingMedia.front());
        }
    }
    return std::nullopt;
}

void
NpuDmaBudget::step()
{
    ++stats.slots;
    std::optional<unsigned> selected;
    std::optional<Tick> earliest;
    int64_t bestSlack = 0;
    unsigned bestAge = 0;
    const bool dynamic = !warmupRt && params().dynamic;
    const bool realTime = warmupRt || params().real_time;
    const bool advanced = realTime || dynamic;
    const unsigned contenders = (params().earliest_use || params().borrow || advanced) ? sources.size() : 1;
    for (unsigned offset = 0; offset < contenders; ++offset) {
        const unsigned index = (turn + offset) % sources.size();
        auto *source = sources[index];
        const auto deadline = source->dmaDeadline();
        if (dynamic) {
            if (!deadline) {
                ages[index] = 0;
                continue;
            }
            const unsigned age = ++ages[index] >= params().age_slots ? ages[index] : 0;
            const int64_t slack = source->slack(clockPeriod() * periodCycles, params().service);
            if (!selected || age > bestAge || (!age && !bestAge && slack < bestSlack)) {
                selected = index;
                bestAge = age;
                bestSlack = slack;
            }
        } else if (realTime && deadline) {
            if (!selected || (source->realtime() && !sources[*selected]->realtime()))
                selected = index;
        } else if (!advanced && deadline && (!earliest || *deadline < *earliest)) {
            earliest = deadline;
            selected = index;
            if (!params().earliest_use)
                break;
        }
    }
    const unsigned npus = params().clients.size();
    if (!warmupRt && params().media_guard_tail) {
        if (const auto guard = guardedMedia(clockPeriod() * periodCycles)) {
            ++stats.mediaGuardTriggers;
            if (guard != selected) {
                ++stats.mediaGuardOverrides;
                if (selected && *selected < npus)
                    ++stats.mediaGuardFromNpu;
                if (bestAge)
                    ++stats.mediaGuardOverAging;
                bestAge = 0;
                selected = guard;
            }
        }
    }
    if (!warmupRt && params().npu_round_robin && selected && *selected < npus) {
        // Leave media grants in place. Use the first eligible NPU from the NPU turn.
        for (unsigned offset = 0; offset < npus; ++offset) {
            const unsigned index = (npuTurn + offset) % npus;
            if (sources[index]->dmaDeadline()) {
                if (*selected != index) {
                    ++stats.npuRoundRobinReassignments;
                    bestAge = 0;
                }
                selected = index;
                npuTurn = (index + 1) % npus;
                break;
            }
        }
    }
    const auto original = selected;
    const bool audit = params().real_time && npus == 2 && sources.size() == 4;
    if (audit) {
        if (original)
            ++probeCandidates[*original];
        else
            ++probeNaturalIdle;
    }
    if (original && *original < npus && (probeMask & (1U << *original))) {
        ++probeBlocked[*original];
        selected.reset();
        const unsigned peer = 1 - *original;
        if (probeBorrow && !(probeMask & (1U << peer)) &&
            sources[peer]->dmaDeadline()) {
            selected = peer;
            ++probeBorrowed[peer];
        } else {
            ++probeGateIdle;
        }
    }
    if (audit && selected)
        ++probeGrants[*selected];
    panic_if(selected && *selected < npus && (probeMask & (1U << *selected)),
             "Masked NPU selected after probe gate");
    if (params().trace_warmup)
        observeBoundary(selected);
    for (unsigned index = 0; index < sources.size(); ++index)
        sources[index]->observeDmaChoice(selected == index);
    if (selected) {
        ++stats.grants;
        if (bestAge)
            ++stats.agedGrants;
        ages[*selected] = 0;
        if (params().trace)
            std::cout << "DMA_GRANT tick=" << curTick() << " client=" << *selected << '\n';
        sources[*selected]->grantDma();
    }
    // An unused fixed slot expires. On a deadline tie, start with the next peer.
    turn = (selected.value_or(original.value_or(turn)) + 1) % sources.size();
    schedule(issueEvent, clockEdge(Cycles(periodCycles)));
}

} // namespace gem5
