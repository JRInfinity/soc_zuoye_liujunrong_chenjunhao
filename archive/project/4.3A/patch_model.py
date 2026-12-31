"""Apply auditable insertions to the isolated simulator, recording both sides."""
import difflib
from pathlib import Path
import shutil

BATCH = Path(__file__).resolve().parent
ROOT = Path((BATCH / "build_root.txt").read_text().strip()).resolve()
assert ROOT == Path('build-work').resolve() / BATCH.name
ORIGINAL = Path('build-work').resolve() / "soc-final-build"
BEFORE = BATCH / "source-before"
AFTER = BATCH / "source-after"
CHANGES = {}

def change(path, anchor, replacement):
    if path not in CHANGES:
        source = ORIGINAL / path
        CHANGES[path] = source.read_text() if source.exists() else ""
    current = CHANGES[path]
    if current.count(anchor) != 1:
        raise ValueError(f"{path}: expected a single anchor {anchor!r}")
    CHANGES[path] = current.replace(anchor, replacement, 1)

def insert(path, anchor, addition):
    change(path, anchor, anchor + addition)

def add(path, content):
    assert not (ORIGINAL / path).exists() and path not in CHANGES
    CHANGES[path] = content

tile = "soc_final_npu/TileNpu.py"
change(tile, '    cxx_exports = [PyBindMethod("start"), PyBindMethod("setPeriodCycles")]', '''
    cxx_exports = [PyBindMethod("start"), PyBindMethod("setPeriodCycles"),
                   PyBindMethod("setProbeGate"), PyBindMethod("probeGateSnapshot")]
'''.strip('\n'))
insert(tile, 'PyBindMethod("setTraceWindow"), PyBindMethod("dumpDmaState")', ',\n                   PyBindMethod("probeDmaSnapshot")')
insert("soc_final_npu/dma_budget.hh", "#include <vector>", '\n#include <array>')
insert("soc_final_npu/dma_budget.hh", "    void setPeriodCycles(unsigned cycles);", '''
    void setProbeGate(unsigned mask, bool borrow);
    std::vector<uint64_t> probeGateSnapshot() const;''')
insert("soc_final_npu/dma_budget.hh", "    unsigned npuTurn = 0;", '''
    unsigned probeMask = 0;
    bool probeBorrow = false;
    uint64_t probeNaturalIdle = 0, probeGateIdle = 0;
    std::array<uint64_t, 4> probeCandidates{}, probeGrants{};
    std::array<uint64_t, 2> probeBlocked{}, probeBorrowed{};
''')
insert("soc_final_npu/dma_budget.cc", "std::optional<unsigned>\nNpuDmaBudget::guardedMedia", "")
anchor = "std::optional<unsigned>\nNpuDmaBudget::guardedMedia"
change("soc_final_npu/dma_budget.cc", anchor, '''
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
    for (const auto &counts : {std::span<const uint64_t>(probeCandidates),
                               std::span<const uint64_t>(probeBlocked),
                               std::span<const uint64_t>(probeBorrowed),
                               std::span<const uint64_t>(probeGrants)})
        result.insert(result.end(), counts.begin(), counts.end());
    return result;
}

'''.lstrip('\n').replace('    for (const auto &counts : {std::span<const uint64_t>(probeCandidates),\n                               std::span<const uint64_t>(probeBlocked),\n                               std::span<const uint64_t>(probeBorrowed),\n                               std::span<const uint64_t>(probeGrants)})\n        result.insert(result.end(), counts.begin(), counts.end());', '''    const auto append = [&result](const auto &counts) {
        result.insert(result.end(), counts.begin(), counts.end());
    };
    append(probeCandidates);
    append(probeBlocked);
    append(probeBorrowed);
    append(probeGrants);''') + anchor)
anchor = "    for (unsigned index = 0; index < sources.size(); ++index)\n        sources[index]->observeDmaChoice(selected == index);"
change("soc_final_npu/dma_budget.cc", anchor, '''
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
'''.lstrip('\n') + anchor)
change("soc_final_npu/dma_budget.cc",
       "turn = (selected.value_or(turn) + 1) % sources.size();",
       "turn = (selected.value_or(original.value_or(turn)) + 1) % sources.size();")

insert("soc_final_npu/tile_npu.hh", "    void dumpDmaState() const;", "\n    std::vector<uint64_t> probeDmaSnapshot() const;")
insert("soc_final_npu/tile_npu.hh", "    Tick longestGap = 0;", "\n    Tick probeLastAccept = 0, probeLastResponse = 0;")
insert("soc_final_npu/tile_npu.cc", "    ++inFlight;", "\n    probeLastAccept = curTick();")
insert("soc_final_npu/tile_npu.cc", "    --inFlight;", "\n    probeLastResponse = curTick();")
anchor = "void\nTileNpu::dumpDmaState() const"
change("soc_final_npu/tile_npu.cc", anchor, '''
std::vector<uint64_t>
TileNpu::probeDmaSnapshot() const
{
    return {inFlight, uint64_t(bool(blocked)), completed, nextCompute, nextFetch,
            uint64_t(stats.newRequests.value()), uint64_t(stats.readRequests.value()),
            uint64_t(stats.writeRequests.value()), uint64_t(stats.readResponses.value()),
            uint64_t(stats.writeResponses.value()), uint64_t(stats.rejected.value()),
            uint64_t(stats.retries.value()), probeLastAccept, probeLastResponse, base};
}

'''.lstrip('\n') + anchor)

for path, cls in (("gem5/src/mem/MemCtrl.py", '    cxx_class = "gem5::memory::MemCtrl"'),
                  ("gem5/src/mem/cache/Cache.py", '    cxx_class = "gem5::Cache"')):
    text = (ORIGINAL / path).read_text()
    anchor = 'from m5.citations import add_citation\n' if 'MemCtrl.py' in path else 'from m5.SimObject import SimObject'
    if 'MemCtrl.py' in path:
        insert(path, anchor, 'from m5.SimObject import PyBindMethod\n')
        insert(path, cls, '''
    cxx_exports = [PyBindMethod("enableProbeAudit"), PyBindMethod("probeRequestors"),
                   PyBindMethod("probeMemorySnapshot"), PyBindMethod("probeBankSnapshot"),
                   PyBindMethod("probeEvictions")]''')
    else:
        change(path, anchor, 'from m5.SimObject import PyBindMethod, SimObject')
        insert(path, cls, '''
    cxx_exports = [PyBindMethod("enableReadTargetProbe"), PyBindMethod("readTargetSnapshot")]''')

path = "gem5/src/mem/cache/cache.hh"
insert(path, "class Cache : public BaseCache\n{", '''
  public:
    void enableReadTargetProbe(std::string requestor, Tick epoch, Tick window);
    std::vector<uint64_t> readTargetSnapshot();
  private:
    RequestorID targetProbeId = Request::invldRequestorId;
    Tick targetProbeEpoch = 0, targetProbeWindow = 0;
    uint64_t targetProbeCount = 0, targetProbeLatency = 0;
    uint64_t targetProbeCrossCount = 0, targetProbeCrossLatency = 0;
''')
path = "gem5/src/mem/cache/cache.cc"
anchor = '                if (tgt_pkt->cmd == MemCmd::LockedRMWReadReq) {'
change(path, anchor, '''
                if (targetProbeWindow && tgt_pkt->cmd == MemCmd::ReadReq &&
                    tgt_pkt->req->requestorId() == targetProbeId &&
                    curTick() > targetProbeEpoch) {
                    const Tick delay = completion_time - target.recvTime;
                    const Tick left = targetProbeEpoch +
                        ((curTick() - targetProbeEpoch - 1) / targetProbeWindow)
                        * targetProbeWindow;
                    ++targetProbeCount;
                    targetProbeLatency += delay;
                    if (target.recvTime < left) {
                        ++targetProbeCrossCount;
                        targetProbeCrossLatency += delay;
                    }
                }

'''.lstrip('\n') + anchor)
anchor = "void\nCache::serviceMSHRTargets"
change(path, anchor, '''
void
Cache::enableReadTargetProbe(std::string requestor, Tick epoch, Tick window)
{
    targetProbeId = system->lookupRequestorId(requestor);
    fatal_if(targetProbeId >= system->maxRequestors() || !window,
             "Invalid L1D target probe requestor or window");
    targetProbeEpoch = epoch;
    targetProbeWindow = window;
}

std::vector<uint64_t>
Cache::readTargetSnapshot()
{
    fatal_if(!targetProbeWindow, "Read target probe is not enabled");
    auto &native = *stats.cmd[MemCmd::ReadReq];
    return {targetProbeCount, targetProbeLatency,
            targetProbeCrossCount, targetProbeCrossLatency,
            uint64_t(native.misses[targetProbeId].value()),
            uint64_t(native.missLatency[targetProbeId].value())};
}

'''.lstrip('\n') + anchor)

path = "gem5/src/mem/mem_ctrl.hh"
insert(path, '#include "mem/qos/mem_ctrl.hh"', "\n#include <array>\n#include <map>\n#include <tuple>")
insert(path, "class MemCtrl : public qos::MemCtrl\n{", '''
  public:
    void enableProbeAudit();
    std::vector<std::string> probeRequestors() const;
    std::vector<uint64_t> probeMemorySnapshot() const;
    std::vector<std::vector<uint64_t>> probeBankSnapshot() const;
    std::vector<std::vector<uint64_t>> probeEvictions() const;
    void recordProbeBurst(const MemPacket &packet, unsigned row_state,
                          Tick column_at, unsigned burst_bytes);

  private:
    struct ProbeDirection {
        uint64_t ingress = 0, forwardedOrMerged = 0, rejected = 0;
        uint64_t selected = 0, usefulBytes = 0, burstBytes = 0;
        Tick latestColumn = 0, latestDataEnd = 0;
    };
    // Direction 0 is read, direction 1 is write. Rows are actual open-row
    // states seen by the DRAM interface just before it decides PRE/ACT.
    using ProbeBankKey = std::tuple<RequestorID, unsigned, unsigned, unsigned>;
    using ProbeEvictionKey = std::tuple<RequestorID, RequestorID,
                                        unsigned, unsigned>;
    std::vector<std::array<ProbeDirection, 2>> probeBySource;
    std::map<ProbeBankKey, std::array<uint64_t, 10>> probeBanks;
    std::map<std::pair<unsigned, unsigned>, RequestorID> probeOpeners;
    std::map<ProbeEvictionKey, uint64_t> probeReplacements;
''')
path = "gem5/src/mem/mem_ctrl.cc"
insert(path, "        stats.requestorReadAccesses[pkt->requestorId()]++;", '''
        if (!probeBySource.empty())
            ++probeBySource.at(pkt->requestorId())[0].ingress;''')
insert(path, "        stats.requestorWriteAccesses[pkt->requestorId()]++;", '''
        if (!probeBySource.empty())
            ++probeBySource.at(pkt->requestorId())[1].ingress;''')
insert(path, "                        stats.servicedByWrQ++;", '''
                        if (!probeBySource.empty())
                            ++probeBySource.at(pkt->requestorId())[0].forwardedOrMerged;''')
insert(path, "            stats.mergedWrBursts++;", '''
            if (!probeBySource.empty())
                ++probeBySource.at(pkt->requestorId())[1].forwardedOrMerged;''')
for prefix, direction in (("Rd", 0), ("Wr", 1)):
    insert(path, f"            stats.num{prefix}Retry++;", f'''
            if (!probeBySource.empty())
                ++probeBySource.at(pkt->requestorId())[{direction}].rejected;''')
anchor = "Tick\nMemCtrl::doBurstAccess"
change(path, anchor, '''
void
MemCtrl::enableProbeAudit()
{
    fatal_if(!probeBySource.empty(), "MemCtrl audit already enabled");
    probeBySource.resize(system()->maxRequestors());
}

std::vector<std::string>
MemCtrl::probeRequestors() const
{
    std::vector<std::string> names;
    for (size_t id = 0; id < probeBySource.size(); ++id)
        names.push_back(system()->getRequestorName(id));
    return names;
}

void
MemCtrl::recordProbeBurst(const MemPacket &packet, unsigned row_state,
                          Tick column_at, unsigned burst_bytes)
{
    if (probeBySource.empty())
        return;
    const unsigned direction = packet.isRead() ? 0 : 1;
    const auto id = packet.requestorId();
    auto &source = probeBySource.at(id)[direction];
    ++source.selected;
    source.usefulBytes += packet.size;
    source.burstBytes += burst_bytes;
    source.latestColumn = std::max(source.latestColumn, column_at);
    source.latestDataEnd = std::max(source.latestDataEnd, packet.readyTime);
    const unsigned rank = packet.rank;
    const unsigned bank = packet.bank;
    const auto pair = std::make_pair(rank, bank);
    auto &counters = probeBanks[{id, direction, rank, bank}];
    ++counters[0];                  // Scheduled burst
    ++counters.at(1 + row_state);  // Hit / no open row / different row
    counters[4] += curTick() - packet.entryTime;
    counters[5] += column_at - packet.entryTime;
    counters[6] += packet.readyTime - packet.entryTime;
    counters[7] += totalReadQueueSize;
    counters[8] += totalWriteQueueSize;
    counters[9] += packet.size;
    if (row_state != 0) {
        const auto before = probeOpeners.find(pair);
        if (row_state == 2) {
            const RequestorID opener = before != probeOpeners.end()
                ? before->second : Request::invldRequestorId;
            ++probeReplacements[{opener, id, rank, bank}];
        }
        probeOpeners[pair] = id;
    }
}

std::vector<uint64_t>
MemCtrl::probeMemorySnapshot() const
{
    std::vector<std::array<uint64_t, 2>> pending(probeBySource.size());
    for (const auto &q : readQueue)
        for (const auto *packet : q)
            ++pending.at(packet->requestorId())[0];
    for (const auto &q : writeQueue)
        for (const auto *packet : q)
            ++pending.at(packet->requestorId())[1];
    std::vector<uint64_t> result = {curTick(), totalReadQueueSize,
                                    totalWriteQueueSize, respQueue.size()};
    for (size_t i = 0; i < probeBySource.size(); ++i) {
        for (unsigned direction = 0; direction < 2; ++direction) {
            const auto &s = probeBySource[i][direction];
            result.insert(result.end(), {pending[i][direction],
                s.latestColumn, s.latestDataEnd, s.ingress, s.forwardedOrMerged,
                s.rejected, s.selected, s.usefulBytes, s.burstBytes});
        }
    }
    return result;
}

std::vector<std::vector<uint64_t>>
MemCtrl::probeBankSnapshot() const
{
    std::vector<std::vector<uint64_t>> rows;
    for (const auto &[key, c] : probeBanks) {
        const auto &[id, direction, rank, bank] = key;
        auto &row = rows.emplace_back(std::initializer_list<uint64_t>{
            id, direction, rank, bank});
        row.insert(row.end(), c.begin(), c.end());
    }
    return rows;
}

std::vector<std::vector<uint64_t>>
MemCtrl::probeEvictions() const
{
    std::vector<std::vector<uint64_t>> rows;
    for (const auto &[key, count] : probeReplacements) {
        const auto &[opener, issuer, rank, bank] = key;
        rows.push_back({opener, issuer, rank, bank, count});
    }
    return rows;
}

'''.lstrip('\n') + anchor)
path = "gem5/src/mem/dram_interface.cc"
insert(path, "    bool row_hit = true;", '''
    const unsigned probe_row_state = bank_ref.openRow == mem_pkt->row ? 0 :
                                    (bank_ref.openRow == Bank::NO_ROW ? 1 : 2);''')
insert(path, "        mem_pkt->readyTime = cmd_at + tWL + tBURST;\n    }", '''
    ctrl->recordProbeBurst(*mem_pkt, probe_row_state, cmd_at, burstSize);''')
diff = []
for path, edited in CHANGES.items():
    source = ORIGINAL / path
    previous = BEFORE / path
    previous.parent.mkdir(exist_ok=True, parents=True)
    if source.exists():
        if previous.exists():
            assert previous.read_bytes() == source.read_bytes(), path
        else:
            shutil.copyfile(source, previous)
    dst = AFTER / path
    dst.parent.mkdir(exist_ok=True, parents=True)
    dst.write_text(edited, newline="\n")
    target = (ROOT / path).resolve()
    assert target.is_relative_to(ROOT) and (not target.exists() or target.stat().st_nlink == 1), target
    shutil.copyfile(dst, target)
    diff.extend(difflib.unified_diff(
        previous.read_text().splitlines(keepends=True) if previous.exists() else [],
        edited.splitlines(keepends=True), f"a/{path}", f"b/{path}"))
(BATCH / "model.patch").write_text("".join(diff), newline="\n")
print("Patched", len(CHANGES), "files", ROOT)
