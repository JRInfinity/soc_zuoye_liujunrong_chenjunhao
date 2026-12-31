#ifndef __SOC_FINAL_DMA_BUDGET_HH__
#define __SOC_FINAL_DMA_BUDGET_HH__

#include <vector>
#include <array>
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
    void setPeriodCycles(unsigned cycles);
    void setProbeGate(unsigned mask, bool borrow);
    std::vector<uint64_t> probeGateSnapshot() const;

  private:
    void step();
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
    unsigned turn = 0;
    unsigned npuTurn = 0;
    unsigned probeMask = 0;
    bool probeBorrow = false;
    uint64_t probeNaturalIdle = 0, probeGateIdle = 0;
    std::array<uint64_t, 4> probeCandidates{}, probeGrants{};
    std::array<uint64_t, 2> probeBlocked{}, probeBorrowed{};

    std::vector<SocDmaClient *> sources;
    std::vector<unsigned> ages;
    std::vector<std::tuple<Tick, unsigned, unsigned>> pendingMedia;
};

} // namespace gem5

#endif
