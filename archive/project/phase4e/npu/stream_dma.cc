#include "soc_final_npu/stream_dma.hh"

#include <algorithm>
#include <cstring>
#include <iostream>

#include "base/logging.hh"
#include "sim/core.hh"
#include "sim/se_workload.hh"
#include "sim/system.hh"

namespace gem5
{
StreamDma::Stats::Stats(StreamDma &owner) : statistics::Group(&owner),
    ADD_STAT(rasterLines, statistics::units::Count::get(), "Source or sink line clock events"),
    ADD_STAT(deliveredLines, statistics::units::Count::get(), "Fully written or displayed lines"),
    ADD_STAT(overflowLines, statistics::units::Count::get(), "Source lines lost at full buffer"),
    ADD_STAT(underflowLines, statistics::units::Count::get(), "Display deadlines without a full line"),
    ADD_STAT(issuedBytes, statistics::units::Byte::get(), "Timing accepted payload"),
    ADD_STAT(responseBytes, statistics::units::Byte::get(), "Payload acknowledged by timing responses"),
    ADD_STAT(rejected, statistics::units::Count::get(), "Timing send rejections"),
    ADD_STAT(retries, statistics::units::Count::get(), "Timing retry callbacks"),
    ADD_STAT(newRequests, statistics::units::Count::get(), "New grants, excluding retries")
{}

StreamDma::DmaPort::DmaPort(StreamDma &owner)
    : RequestPort(owner.name() + ".dma"), owner(owner) {}

bool
StreamDma::DmaPort::recvTimingResp(PacketPtr packet)
{
    owner.response(packet);
    return true;
}

void
StreamDma::DmaPort::recvReqRetry()
{
    panic_if(!owner.blocked, "Unexpected stream retry");
    ++owner.retriesCount;
    ++owner.stats.retries;
    owner.issue(owner.blocked);
}

StreamDma::StreamDma(const Params &p) : ClockedObject(p), port(*this), stats(*this),
    rasterEvent([this] { raster(); }, name() + ".raster", false, Event::CPU_Tick_Pri),
    requestor(p.system->getRequestorId(this)), lineBytes(p.width * p.pixel_bytes),
    stride((lineBytes + 63) / 64 * 64), linesPerSecond(uint64_t(p.height) * p.fps),
    display(p.read && !p.paced)
{
    fatal_if(!lineBytes || !linesPerSecond || !p.buffer_lines || !p.max_in_flight ||
             p.ring_lines < p.buffer_lines, "Invalid stream geometry or queue capacity");
}

Port &
StreamDma::getPort(const std::string &name, PortID idx)
{
    return name == "dma" ? port : ClockedObject::getPort(name, idx);
}

void
StreamDma::init()
{
    ClockedObject::init();
    auto *workload = dynamic_cast<SEWorkload *>(params().system->workload);
    fatal_if(!workload || !port.isConnected(), "StreamDma requires SE and a connected DMA port");
    const uint64_t pages = (uint64_t(stride) * params().ring_lines + 4095) / 4096;
    base = workload->allocPhysPages(pages);
    std::cout << "STREAM_DMA_REGION base=" << base << " bytes=" << pages * 4096
              << " name=" << name() << " requestor=" << requestor << '\n';
}

void
StreamDma::start()
{
    panic_if(active || !managed, "Streaming DMA needs one attached budget and a single start");
    active = true;
    epoch = curTick() + params().phase + (display ? params().prefill : 0);
    if (display)
        refill();
    schedule(rasterEvent, rasterTick(0));
}

Tick
StreamDma::rasterTick(uint64_t index) const
{
    // Round each nominal time independently, avoiding cumulative line clock drift.
    const auto tick = (static_cast<unsigned __int128>(index + 1) * sim_clock::Frequency +
                       linesPerSecond - 1) / linesPerSecond;
    return epoch + Tick(tick);
}

bool
StreamDma::addressInUse(uint64_t index) const
{
    const unsigned slot = index % params().ring_lines;
    return std::any_of(lines.begin(), lines.end(), [this, slot](const Line &line) {
        return line.index % params().ring_lines == slot;
    });
}

void
StreamDma::refill()
{
    nextPrefetch = std::max(nextPrefetch, rasterCount);
    while (lines.size() < params().buffer_lines && !addressInUse(nextPrefetch)) {
        lines.push_back({nextPrefetch++, curTick()});
        traceLine("prefetch", lines.back().index, &lines.back(), rasterTick(lines.back().index));
    }
}

void
StreamDma::raster()
{
    const auto index = rasterCount++;
    ++stats.rasterLines;
    if (display) {
        auto line = std::find_if(lines.begin(), lines.end(), [index](const Line &entry) {
            return entry.index == index;
        });
        if (line != lines.end() && line->received == lineBytes) {
            ++delivered;
            ++stats.deliveredLines;
            traceLine("consume", index, &*line, curTick());
            lines.erase(line);
        } else {
            ++underflow;
            ++stats.underflowLines;
            traceLine("underflow", index, line == lines.end() ? nullptr : &*line, curTick(), 0, true);
            if (line != lines.end()) {
                line->expired = true;
                discarded += line->received;
                if (line->received == line->issued) {
                    traceLine("release_expired", index, &*line, curTick());
                    lines.erase(line);
                }
            }
        }
        refill();
    } else if (lines.size() >= params().buffer_lines || addressInUse(index)) {
        ++overflow;
        ++stats.overflowLines;
        traceLine("overflow", index, nullptr, curTick(), 0, true);
    } else {
        lines.push_back({index, curTick() + params().processing});
        ++admitted;
        traceLine("admit", index, &lines.back(), rasterTick(rasterCount + params().buffer_lines - lines.size()));
    }
    schedule(rasterEvent, rasterTick(rasterCount));
}

std::optional<size_t>
StreamDma::candidate() const
{
    const auto found = std::find_if(lines.cbegin(), lines.cend(), [this](const Line &line) {
        return !line.expired && line.ready <= curTick() && line.issued < lineBytes;
    });
    if (found == lines.cend())
        return std::nullopt;
    return std::distance(lines.cbegin(), found);
}

std::optional<Tick>
StreamDma::dmaDeadline() const
{
    if (!active || blocked || inflight >= params().max_in_flight)
        return std::nullopt;
    const auto line = candidate();
    if (!line)
        return std::nullopt;
    return rasterTick(display ? lines[*line].index : rasterCount + params().buffer_lines - lines.size());
}

std::optional<StreamDma::PendingMedia>
StreamDma::pendingMedia() const
{
    if (!realtime())
        return std::nullopt;
    const auto deadline = dmaDeadline();
    if (!deadline)
        return std::nullopt;
    const unsigned bytes = lineBytes - lines[*candidate()].issued;
    return PendingMedia{*deadline, bytes / 64 + (bytes % 64 != 0)};
}

void
StreamDma::observeDmaChoice(bool)
{
    if (!params().trace_count)
        return;
    const auto deadline = dmaDeadline();
    if (!deadline)
        return;
    auto &line = lines[*candidate()];
    if (tracing(line.index) && ++line.eligibleSlots == 1)
        traceLine("first_eligible", line.index, &line, *deadline);
}

Tick
StreamDma::issueSpacing(Tick slot) const
{
    if (!params().online_slack)
        return slot;
    return grantSpacing ? std::clamp(grantSpacing, 2 * slot, 4 * slot) : 4 * slot;
}

int64_t
StreamDma::slack(Tick slot, Tick service) const
{
    const auto &line = lines[*candidate()];
    const Tick spacing = issueSpacing(slot);
    const Tick tail = params().online_slack ? std::max(service, responseTail) : service;
    const Tick estimated = ((lineBytes - line.issued + 63) / 64) * spacing + tail;
    return int64_t(*dmaDeadline()) - int64_t(curTick()) - int64_t(estimated);
}

void
StreamDma::grantDma()
{
    const auto deadline = dmaDeadline();
    panic_if(!deadline, "Ineligible stream grant");
    auto &line = lines[*candidate()];
    const auto bytes = std::min(64u, lineBytes - line.issued);
    const Addr addr = base + stride * (line.index % params().ring_lines) + line.issued;
    auto req = std::make_shared<Request>(addr, bytes, Request::UNCACHEABLE, requestor);
    const auto command = params().read ? MemCmd::ReadReq : MemCmd::WriteReq;
    auto pkt = new Packet(req, command);
    pkt->allocate();
    if (!params().read)
        std::memset(pkt->getPtr<uint8_t>(), line.index & 255, bytes);
    pkt->pushSenderState(new Transfer(line.index, line.issued, curTick()));
    if (params().online_slack && line.lastGrant) {
        const Tick gap = curTick() - *line.lastGrant;
        grantSpacing = grantSpacing ? (15 * grantSpacing + gap) / 16 : gap;
    }
    line.lastGrant = curTick();
    line.issued += bytes;
    traceLine("grant", line.index, &line, *deadline, line.issued - bytes);
    ++newCount;
    ++stats.newRequests;
    issue(pkt);
}

void
StreamDma::issue(PacketPtr packet)
{
    const auto *transfer = static_cast<Transfer *>(packet->senderState);
    if (!port.sendTimingReq(packet)) {
        traceLine("reject", transfer->index, nullptr, -1, transfer->offset);
        blocked = packet;
        ++rejectionCount;
        ++stats.rejected;
        return;
    }
    traceLine("accept", transfer->index, nullptr, -1, transfer->offset);
    blocked = nullptr;
    ++inflight;
    inflightBytes += packet->getSize();
    acceptedBytes += packet->getSize();
    stats.issuedBytes += packet->getSize();
}

void
StreamDma::response(PacketPtr packet)
{
    auto *transfer = static_cast<Transfer *>(packet->popSenderState());
    auto line = std::find_if(lines.begin(), lines.end(), [transfer](const Line &entry) {
        return entry.index == transfer->index;
    });
    panic_if(line == lines.end() || !inflight, "Unmatched stream DMA response");
    const unsigned bytes = packet->getSize();
    --inflight;
    inflightBytes -= bytes;
    respondedBytes += bytes;
    stats.responseBytes += bytes;
    line->received += bytes;
    if (params().online_slack) {
        const Tick latency = curTick() - transfer->grant;
        responseTail = responseTail ? (15 * responseTail + latency) / 16 : latency;
    }
    traceLine("response", line->index, &*line, -1, transfer->offset);
    if (line->expired) {
        discarded += bytes;
        if (line->received == line->issued) {
            traceLine("release_expired", line->index, &*line);
            lines.erase(line);
        }
    } else if (!display && line->received == lineBytes) {
        ++delivered;
        ++stats.deliveredLines;
        traceLine("complete", line->index, &*line);
        lines.erase(line);
    }
    if (display)
        refill();
    delete transfer;
    delete packet;
}

bool
StreamDma::tracing(uint64_t index) const
{
    return index >= params().trace_first && index - params().trace_first < params().trace_count;
}

void
StreamDma::traceLine(const char *event, uint64_t index, const Line *line,
                     int64_t deadline, unsigned offset, bool loss) const
{
    if (!tracing(index) && !(loss && params().trace_losses))
        return;
    std::cout << "STREAM_LINE source=" << name() << " line=" << index
              << " event=" << event << " tick=" << curTick() << " deadline=" << deadline
              << " offset=" << offset << " queue=" << lines.size()
              << " ready=" << (line ? line->ready : 0)
              << " issued=" << (line ? line->issued : 0)
              << " received=" << (line ? line->received : 0)
              << " eligible_slots=" << (line ? line->eligibleSlots : 0) << '\n';
}

std::vector<uint64_t>
StreamDma::snapshot() const
{
    uint64_t bufferedBytes = 0, readyLines = 0;
    for (const auto &line : lines) {
        if (!line.expired) {
            bufferedBytes += line.received;
            readyLines += line.received == lineBytes;
        }
    }
    return {rasterCount, admitted, delivered, overflow, underflow, acceptedBytes, respondedBytes,
            discarded, bufferedBytes, lines.size(), readyLines, inflightBytes,
            blocked ? blocked->getSize() : 0, newCount, rejectionCount, retriesCount, epoch};
}

void
StreamDma::dumpOutputAudit() const
{
    std::cout << "E_MEDIA " << name() << " tick=" << curTick() << " base=" << base
              << " active=" << active << " epoch=" << epoch << " next_index=" << nextPrefetch
              << " raster_due=" << (rasterEvent.scheduled() ? rasterEvent.when() : 0)
              << " in_flight=" << inflight << " retained_addr=" << (blocked ? blocked->getAddr() : 0)
              << " grant_spacing=" << grantSpacing << " response_tail=" << responseTail << " snapshot=";
    const auto state = snapshot();
    for (unsigned i = 0; i < state.size(); ++i)
        std::cout << (i ? "|" : "") << state[i];
    std::cout << '\n';
    for (const auto &line : lines) {
        std::cout << "E_MEDIA_LINE " << name() << " tick=" << curTick() << " line=" << line.index
                  << " ready=" << line.ready << " issued=" << line.issued << " received=" << line.received
                  << " expired=" << line.expired << " eligible=" << line.eligibleSlots
                  << " last_grant=" << line.lastGrant.value_or(0) << '\n';
    }
}
}
