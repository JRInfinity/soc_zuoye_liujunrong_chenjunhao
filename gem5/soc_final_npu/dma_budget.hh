#ifndef __SOC_FINAL_DMA_BUDGET_HH__
#define __SOC_FINAL_DMA_BUDGET_HH__

#include <array>
#include <cstdint>
#include <optional>
#include <vector>
#include <tuple>
#include "base/statistics.hh"
#include "params/NpuDmaBudget.hh"
#include "sim/clocked_object.hh"
#include "soc_final_npu/dma_client.hh"

namespace gem5
{

class NpuDmaBudget : public ClockedObject
{
  public:
    PARAMS(NpuDmaBudget);
    explicit NpuDmaBudget(const Params &params);
    void init() override;
    void start();
    void setProbeGate(unsigned mask, bool borrow);
    std::vector<uint64_t> probeGateSnapshot() const;
    void setPeriodCycles(unsigned cycles);
    void beginRoi();
    void dumpRoiAudit() const;

  private:
    void step();
    void observeBoundary(std::optional<unsigned> selected);
    std::optional<unsigned> guardedMedia(Tick slot);

    struct Stats : public statistics::Group
    {
        explicit Stats(NpuDmaBudget &owner);
        statistics::Scalar slots;
        statistics::Scalar grants;
        statistics::Scalar agedGrants;
        statistics::Scalar npuRoundRobinReassignments;
        statistics::Scalar mediaGuardTriggers, mediaGuardOverrides;
        statistics::Scalar mediaGuardFromNpu, mediaGuardOverAging;
    } stats;
    EventFunctionWrapper issueEvent;
    unsigned periodCycles;
    unsigned probeMask = 0;
    bool probeBorrow = false;
    uint64_t probeNaturalIdle = 0, probeGateIdle = 0;
    std::array<uint64_t, 4> probeCandidates{}, probeGrants{};
    std::array<uint64_t, 2> probeBlocked{}, probeBorrowed{};
    unsigned turn = 0;
    unsigned npuTurn = 0;
    bool warmupRt = false;
    bool roiBegun = false;
    bool firstRoiSlot = true;
    bool firstRoiGrant = true;
    Tick previousSlot = 0;
    uint64_t warmupSlots = 0;
    uint64_t warmupGrants = 0;
    uint64_t warmupHash = 14695981039346656037ULL;
    uint64_t roiSlots = 0;
    uint64_t roiGrants = 0;
    uint64_t roiHash = 14695981039346656037ULL;
    std::vector<SocDmaClient *> sources;
    std::vector<unsigned> ages;
    std::vector<std::tuple<Tick, unsigned, unsigned>> pendingMedia;
};

} // namespace gem5

#endif
