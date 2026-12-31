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
    Addr physicalBase() const { return base; }
    void sampleWait();
    void beginProgressWindow();
    void setTraceWindow(Tick until);
    void dumpDmaState() const;
    void dumpPipelineState() const;
    void enableOutputAudit();
    void beginOutputWindow(bool rowMode);
    void dumpOutputAudit() const;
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

    struct OutputBuffer : Buffer<Output>
    {
        std::array<Tick, OutputLines> rowReadyTicks{};
        unsigned readyRows = 0;
        Tick computeDoneTick = 0;
        Tick computeStartTick = 0;
        bool rowMode = false;
        bool roiOrigin = false;
    };

    struct WriteWitness
    {
        Tick tick = 0, done = 0;
        uint64_t tile = 0;
        unsigned line = 0;
    };

    struct OutputAudit
    {
        uint64_t starts[2]{};
        uint64_t finishes[2]{};
        uint64_t readyRows = 0, earlyReady = 0, selected = 0, responses = 0;
        uint64_t eligible = 0, candidates = 0, equalTick = 0;
        uint64_t candidateWins = 0, equalWins = 0, early = 0, equalSelected = 0;
        uint64_t oldReady = 0, oldSelected = 0, oldResponses = 0, oldCompleted = 0;
        Tick earlyLead = 0;
        std::optional<WriteWitness> firstEarly;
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
        Addr auditAddr = 0;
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
        statistics::Scalar outputRowsReady;
        statistics::Scalar earlyWriteSelections;
        statistics::Scalar earlyWriteLeadTicks;
    };

    void wake(Tick when);
    void step();
    void startCompute();
    void finishCompute();
    void finishRow();
    void materializeRow(unsigned slot, unsigned row);
    Tick rowDelay(unsigned row) const;
    void updateComputeState();
    std::optional<Candidate> nextTransfer() const;
    bool sendNext();
    void issue(PacketPtr packet);
    void retry();
    void receive(PacketPtr packet);
    void finish();
    void event(const char *name, uint64_t tile) const;
    void writeEvent(const char *label, unsigned slot, unsigned line) const;
    void readEvent(const char *label, Kind kind, unsigned slot, unsigned line) const;
    bool detailEnabled() const;
    Addr address(Kind kind, unsigned index) const;

    DmaPort port;
    const RequestorID requestor;
    Stats stats;
    EventFunctionWrapper stepEvent;
    EventFunctionWrapper computeEvent;
    EventFunctionWrapper rowEvent;
    Buffer<Input> weight;
    std::array<Buffer<Input>, 2> inputs;
    std::array<OutputBuffer, 2> outputs;
    std::optional<Tick> oddRelease;
    std::optional<unsigned> computing;
    uint64_t nextCompute = 0;
    uint64_t nextFetch = 0;
    uint64_t completed = 0;
    Addr base = 0;
    PacketPtr blocked = nullptr;
    std::optional<Tick> lastAttempt;
    unsigned inFlight = 0;
    bool active = false;
    bool managed = false;
    bool nextRowMode = false;
    bool auditOutput = false;
    bool auditRoi = false;
    std::array<OutputAudit, 2> outputAudit{};
    std::vector<const Transfer *> auditOutstanding;
    std::optional<uint64_t> firstRoiTile;
    Tick firstRoiStart = 0;
    Tick stateSince = 0;
    std::optional<Tick> lastProgress;
    Tick longestGap = 0;
    ComputeState computeState = ComputeState::Inactive;
    std::optional<Tick> traceUntil;
};

} // namespace gem5

#endif
