#ifndef __SOC_FINAL_TILE_NPU_HH__
#define __SOC_FINAL_TILE_NPU_HH__

#include <array>
#include <cstdint>
#include <optional>
#include <vector>

#include "base/statistics.hh"
#include "mem/port.hh"
#include "params/TileNpu.hh"
#include "sim/clocked_object.hh"
#include "soc_final_npu/dma_client.hh"

namespace gem5
{

class TileNpu : public ClockedObject, public SocDmaClient
{
  public:
    PARAMS(TileNpu);
    explicit TileNpu(const TileNpuParams &params);
    Port &getPort(const std::string &name, PortID id=InvalidPortID) override;
    void init() override;
    void start();
    void startShared();
    Addr physicalBase() const { return dmaAddress(0); }
    Addr trialPoolBase() const { return trialBase; }
    void setPageLayout(TileNpu *peer, const std::vector<Addr> &first,
                       const std::vector<Addr> &second);
    std::vector<Addr> mappedPages() const { return dmaPages; }
    unsigned verifiedRingSlots() const { return ringChecks; }
    void sampleWait();
    void beginProgressWindow();
    void setTraceWindow(Tick until);
    void dumpDmaState() const;
    std::vector<uint64_t> probeDmaSnapshot() const;
    std::vector<uint64_t> requestStateSnapshot() const;
    void attachBudget() override;
    std::optional<Tick> dmaDeadline() const override;
    void observeDmaChoice(bool selected) override;
    void grantDma() override;
    int64_t slack(Tick slot, Tick service) const override;

  private:
    static constexpr unsigned Dim = 16;
    static constexpr unsigned Line = 64;
    static constexpr unsigned InputBytes = Dim * Dim;
    static constexpr unsigned OutputBytes = InputBytes * sizeof(int32_t);
    static constexpr unsigned OutputLines = OutputBytes / Line;
    static constexpr unsigned InputLines = InputBytes / Line;
    static constexpr unsigned ReservedBytes = 4096;

    using Input = std::array<int8_t, InputBytes>;
    using Output = std::array<uint8_t, OutputBytes>;

    template <class Data>
    struct Buffer
    {
        Data data{};
        std::optional<uint64_t> tile;
        unsigned issued = 0;
        unsigned received = 0;
        bool ready = false;
        Tick readyTick = 0;
        std::optional<Tick> firstEligible;
    };

    enum class Kind { Weight, Input, Output };
    enum class ComputeState { Inactive, Computing, Input, Output, Both, Draining };

    struct Candidate
    {
        Kind kind;
        unsigned slot;
    };

    struct Transfer : Packet::SenderState
    {
        Transfer(Kind kind, unsigned slot, unsigned line)
            : kind(kind), slot(slot), line(line) {}
        Kind kind;
        unsigned slot;
        unsigned line;
        Tick grantTick = 0;
        Tick acceptTick = 0;
        // SOC51-52 observational request evidence (never used by arbitration).
        uint64_t evidenceId = 0, evidenceTile = 0;
        Tick evidenceReady = 0;
        unsigned evidenceAttempts = 0;
    };

    class DmaPort : public RequestPort
    {
      public:
        explicit DmaPort(TileNpu &owner);
      private:
        bool recvTimingResp(PacketPtr packet) override;
        void recvReqRetry() override;
        TileNpu &owner;
    };

    struct Stats : public statistics::Group
    {
        explicit Stats(TileNpu &owner);
        statistics::Scalar readRequests;
        statistics::Scalar writeRequests;
        statistics::Scalar readResponses;
        statistics::Scalar writeResponses;
        statistics::Scalar rejected;
        statistics::Scalar retries;
        statistics::Scalar completedTiles;
        statistics::Scalar newRequests;
        statistics::Scalar computeTicks;
        statistics::Scalar inputWaitTicks;
        statistics::Scalar outputWaitTicks;
        statistics::Scalar bothWaitTicks;
        statistics::Scalar drainTicks;
        statistics::Scalar writeEligibleSlots;
        statistics::Scalar blockingWriteEligibleSlots;
        statistics::Scalar blockingWriteLostSlots;
        statistics::Scalar selectedWrites;
        statistics::Scalar writesWithEligibleTime;
        statistics::Scalar writeReadyToGrantTicks;
        statistics::Scalar writeEligibleToGrantTicks;
        statistics::Scalar writeGrantToAcceptTicks;
        statistics::Scalar writeAcceptToResponseTicks;
        statistics::Scalar longestNoProgress;
    };

    void wake(Tick when);
    void step();
    void startCompute();
    void finishCompute();
    void updateComputeState();
    std::optional<Candidate> nextTransfer() const;
    bool sendNext();
    void issue(PacketPtr packet);
    void retry();
    void receive(PacketPtr packet);
    void finish();
    void event(const char *name, uint64_t tile) const;
    void writeEvent(const char *label, unsigned slot, unsigned line) const;
    bool detailEnabled() const;
    void requestEvidence(const char *label, const Transfer &transfer, Addr addr) const;
    void releaseEvidence(unsigned slot) const;
    Tick requestReady(Kind kind, unsigned slot) const;
    Addr address(Kind kind, unsigned index) const;
    Addr dmaAddress(Addr offset) const;
    void inspectRing(unsigned slot, const Buffer<Output> &output);

    DmaPort port;
    const RequestorID requestor;
    Stats stats;
    EventFunctionWrapper stepEvent;
    EventFunctionWrapper computeEvent;
    Buffer<Input> weight;
    std::array<Buffer<Input>, 2> inputs;
    std::array<Buffer<Output>, 2> outputs;
    std::optional<Tick> oddRelease;
    std::optional<unsigned> computing;
    uint64_t nextCompute = 0;
    uint64_t nextFetch = 0;
    uint64_t completed = 0;
    Addr base = 0, trialBase = 0;
    bool initialized = false;
    std::vector<Addr> dmaPages;
    std::array<bool, 64> verifiedRing{};
    unsigned ringChecks = 0;
    PacketPtr blocked = nullptr;
    std::optional<Tick> lastAttempt;
    unsigned inFlight = 0;
    bool active = false;
    bool managed = false;
    Tick stateSince = 0;
    std::optional<Tick> lastProgress;
    Tick longestGap = 0;
    Tick probeLastAccept = 0, probeLastResponse = 0;
    ComputeState computeState = ComputeState::Inactive;
    std::optional<Tick> traceUntil;
    // SOC51-52 observational request evidence: lifetime, not statistics-reset state.
    std::array<uint64_t, 7> evidenceCounts{};
    mutable uint64_t evidenceSequence = 0;
    Tick evidenceStart = 0, evidenceFetchTurn = 0;
    std::array<Tick, 2> evidenceInputFree{};
};

} // namespace gem5

#endif
