#ifndef __SOC_FINAL_STREAM_DMA_HH__
#define __SOC_FINAL_STREAM_DMA_HH__

#include <deque>
#include <vector>

#include "base/statistics.hh"
#include "mem/port.hh"
#include "params/StreamDma.hh"
#include "sim/clocked_object.hh"
#include "soc_final_npu/dma_client.hh"

namespace gem5
{
class StreamDma : public ClockedObject, public SocDmaClient
{
  public:
    PARAMS(StreamDma);
    explicit StreamDma(const Params &p);
    Port &getPort(const std::string &if_name, PortID idx=InvalidPortID) override;
    void init() override;
    void start();
    std::vector<uint64_t> snapshot() const;
    void dumpOutputAudit() const;
    void attachBudget() override { managed = true; }
    std::optional<Tick> dmaDeadline() const override;
    struct PendingMedia {
        Tick deadline;
        unsigned fragments;
    };
    std::optional<PendingMedia> pendingMedia() const;
    void observeDmaChoice(bool selected) override;
    void grantDma() override;
    bool realtime() const override { return !params().paced; }
    int64_t slack(Tick slot, Tick service) const override;

  private:
    struct Line {
        uint64_t index;
        Tick ready;
        unsigned issued = 0;
        unsigned received = 0;
        bool expired = false;
        unsigned eligibleSlots = 0;
        std::optional<Tick> lastGrant = std::nullopt;
    };
    struct Transfer : Packet::SenderState {
        Transfer(uint64_t index, unsigned offset, Tick grant)
            : index(index), offset(offset), grant(grant) {}
        uint64_t index;
        unsigned offset;
        Tick grant;
    };
    class DmaPort : public RequestPort {
      public:
        explicit DmaPort(StreamDma &owner);
        bool recvTimingResp(PacketPtr packet) override;
        void recvReqRetry() override;
      private:
        StreamDma &owner;
    };
    struct Stats : public statistics::Group {
        explicit Stats(StreamDma &owner);
        statistics::Scalar rasterLines, deliveredLines, overflowLines, underflowLines;
        statistics::Scalar issuedBytes, responseBytes, rejected, retries, newRequests;
    };

    void raster();
    void refill();
    Tick rasterTick(uint64_t index) const;
    bool addressInUse(uint64_t index) const;
    std::optional<size_t> candidate() const;
    Tick issueSpacing(Tick slot) const;
    bool tracing(uint64_t index) const;
    void traceLine(const char *event, uint64_t index, const Line *line,
                   int64_t deadline = -1, unsigned offset = 0, bool loss = false) const;
    void issue(PacketPtr packet);
    void response(PacketPtr packet);

    DmaPort port;
    Stats stats;
    EventFunctionWrapper rasterEvent;
    const RequestorID requestor;
    const unsigned lineBytes, stride;
    const uint64_t linesPerSecond;
    const bool display;
    Addr base = 0;
    Tick epoch = 0;
    bool active = false, managed = false;
    std::deque<Line> lines;
    PacketPtr blocked = nullptr;
    unsigned inflight = 0, inflightBytes = 0;
    uint64_t rasterCount = 0, nextPrefetch = 0, admitted = 0, delivered = 0;
    uint64_t overflow = 0, underflow = 0, discarded = 0, acceptedBytes = 0, respondedBytes = 0;
    uint64_t newCount = 0, rejectionCount = 0, retriesCount = 0;
    Tick grantSpacing = 0, responseTail = 0;
};
}

#endif
