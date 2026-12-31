#!/usr/bin/env python3
"""Apply the SOC51-52 observational TileNpu patch to an isolated EXTRAS tree.

No compilation or simulation.  Existing timing calls and choices are untouched.
Run from batch root: python3 engineering/patch.py /new/tree/soc_final_npu
Use --check-only to validate anchors and produce no changes anywhere.
"""
from __future__ import annotations
import argparse
import difflib
import hashlib
import json
from pathlib import Path


FILES = ("tile_npu.hh", "tile_npu.cc", "TileNpu.py")
MARKER = "SOC51-52 observational request evidence"


def replace_once(text: str, old: str, new: str) -> str:
    n = text.count(old)
    if n != 1:
        raise RuntimeError(f"expected one anchor, found {n}: {old[:100]!r}")
    return text.replace(old, new, 1)


def transform(files: dict[str, str]) -> dict[str, str]:
    if any(MARKER in s for s in files.values()):
        raise RuntimeError("patch already present; refusing to duplicate instrumentation")
    out = dict(files)
    s = out["TileNpu.py"]
    s = replace_once(s, 'PyBindMethod("verifiedRingSlots")]',
        'PyBindMethod("verifiedRingSlots"), PyBindMethod("requestStateSnapshot")]')
    s = replace_once(s, '    trace = Param.Bool(False, "Print timing events for the two-tile check")',
        '    # SOC51-52 observational request evidence; zero preserves silent old defaults.\n'
        '    request_trace_tiles = Param.Unsigned(0, "Trace W and requests of the first N tiles, without timing changes")\n'
        '    trace = Param.Bool(False, "Print timing events for the two-tile check")')
    out["TileNpu.py"] = s

    s = out["tile_npu.hh"]
    s = replace_once(s, '    std::vector<uint64_t> probeDmaSnapshot() const;',
        '    std::vector<uint64_t> probeDmaSnapshot() const;\n'
        '    std::vector<uint64_t> requestStateSnapshot() const;')
    s = replace_once(s, '        Tick acceptTick = 0;',
        '        Tick acceptTick = 0;\n'
        '        // SOC51-52 observational request evidence (never used by arbitration).\n'
        '        uint64_t evidenceId = 0, evidenceTile = 0;\n'
        '        Tick evidenceReady = 0;\n'
        '        unsigned evidenceAttempts = 0;')
    s = replace_once(s, '    bool detailEnabled() const;',
        '    bool detailEnabled() const;\n'
        '    void requestEvidence(const char *label, const Transfer &transfer, Addr addr) const;\n'
        '    void releaseEvidence(unsigned slot) const;\n'
        '    Tick requestReady(Kind kind, unsigned slot) const;')
    s = replace_once(s, '    std::optional<Tick> traceUntil;',
        '    std::optional<Tick> traceUntil;\n'
        '    // SOC51-52 observational request evidence: lifetime, not statistics-reset state.\n'
        '    std::array<uint64_t, 7> evidenceCounts{};\n'
        '    mutable uint64_t evidenceSequence = 0;\n'
        '    Tick evidenceStart = 0, evidenceFetchTurn = 0;\n'
        '    std::array<Tick, 2> evidenceInputFree{};')
    out["tile_npu.hh"] = s

    s = out["tile_npu.cc"]
    s = replace_once(s, '    active = true;\n    updateComputeState();',
        '    active = true;\n'
        '    evidenceStart = evidenceFetchTurn = curTick();\n'
        '    evidenceInputFree.fill(curTick());\n'
        '    updateComputeState();')
    s = replace_once(s, '    if (params().trace) {\n        std::cout << "NPU_EVENT "',
        '    if (params().request_trace_tiles && tile < params().request_trace_tiles) {\n'
        '        std::cout << "NPU_TILE source=" << name() << " event=" << label\n'
        '                  << " sequence=" << ++evidenceSequence << " tile=" << tile\n'
        '                  << " tick=" << curTick()\n'
        '                  << " slot=" << tile % outputs.size()\n'
        '                  << " compute_due=" << (computeEvent.scheduled() ? computeEvent.when() : 0)\n'
        '                  << " compute_cycles=" << params().compute_cycles\n'
        '                  << " clock_period=" << clockPeriod() << \'\\n\';\n'
        '    }\n'
        '    if (params().trace) {\n        std::cout << "NPU_EVENT "')
    anchor = 'void\nTileNpu::dumpDmaState() const\n'
    methods = '''// SOC51-52 observational request evidence.  Reading this method schedules nothing.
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
              << " inflight=" << inFlight << " retained=" << bool(blocked) << '\\n';
}

void
TileNpu::releaseEvidence(unsigned slot) const
{
    const auto &output = outputs[slot];
    if (!params().request_trace_tiles || *output.tile >= params().request_trace_tiles)
        return;
    std::cout << "NPU_RELEASE source=" << name() << " sequence=" << ++evidenceSequence
              << " tile=" << *output.tile << " slot=" << slot << " tick=" << curTick()
              << " issued=" << output.issued << " responses=" << output.received << '\\n';
}

'''
    s = replace_once(s, anchor, methods + anchor)
    s = replace_once(s, '    input = {};\n    computing.reset();',
        '    evidenceInputFree[slot] = curTick();\n'
        '    input = {};\n    computing.reset();')
    s = replace_once(s, '    const auto [kind, slot] = *candidate;\n    const uint8_t *data',
        '    const auto [kind, slot] = *candidate;\n'
        '    const Tick evidenceReady = requestReady(kind, slot);\n'
        '    const uint64_t evidenceTile = kind == Kind::Weight ? ~uint64_t(0) :\n'
        '        kind == Kind::Input ? nextFetch : *outputs[slot].tile;\n'
        '    const uint8_t *data')
    s = replace_once(s, '            ++nextFetch;\n        }\n        break;',
        '            ++nextFetch;\n'
        '            evidenceFetchTurn = curTick();\n        }\n        break;')
    s = replace_once(s, '    transfer->grantTick = curTick();\n    packet->pushSenderState(transfer);',
        '    transfer->grantTick = curTick();\n'
        '    transfer->evidenceId = evidenceCounts[0]++;\n'
        '    transfer->evidenceTile = evidenceTile;\n'
        '    transfer->evidenceReady = evidenceReady;\n'
        '    packet->pushSenderState(transfer);\n'
        '    requestEvidence("grant", *transfer, packet->getAddr());')
    s = replace_once(s, '    auto *transfer = static_cast<Transfer *>(packet->senderState);\n    if (!port.sendTimingReq(packet)) {',
        '    auto *transfer = static_cast<Transfer *>(packet->senderState);\n'
        '    ++transfer->evidenceAttempts;\n'
        '    requestEvidence("attempt", *transfer, packet->getAddr());\n'
        '    if (!port.sendTimingReq(packet)) {')
    s = replace_once(s, '        ++stats.rejected;\n        if (write)',
        '        ++stats.rejected;\n'
        '        ++evidenceCounts[5];\n'
        '        requestEvidence("rejected", *transfer, packet->getAddr());\n'
        '        if (write)')
    s = replace_once(s, '    probeLastAccept = curTick();\n    if (write) {\n        transfer->acceptTick = curTick();',
        '    probeLastAccept = curTick();\n'
        '    transfer->acceptTick = curTick();\n'
        '    ++evidenceCounts[write ? 2 : 1];\n'
        '    requestEvidence("accepted", *transfer, packet->getAddr());\n'
        '    if (write) {')
    s = replace_once(s, '    ++stats.retries;\n    // Respond immediately',
        '    ++stats.retries;\n'
        '    ++evidenceCounts[6];\n'
        '    requestEvidence("retry", *static_cast<Transfer *>(blocked->senderState), blocked->getAddr());\n'
        '    // Respond immediately')
    s = replace_once(s, '    probeLastResponse = curTick();\n    if (transfer->kind == Kind::Output) {',
        '    probeLastResponse = curTick();\n'
        '    ++evidenceCounts[transfer->kind == Kind::Output ? 4 : 3];\n'
        '    requestEvidence("response", *transfer, packet->getAddr());\n'
        '    if (transfer->kind == Kind::Output) {')
    s = replace_once(s, '            output = {};\n            ++completed;',
        '            releaseEvidence(transfer->slot);\n'
        '            output = {};\n            ++completed;')
    out["tile_npu.cc"] = s
    return out


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    target = args.target.resolve(strict=True)
    if not args.check_only:
        if target.name != "soc_final_npu" or "5.1-5.2" not in target.parts:
            raise RuntimeError("refusing a target outside this batch's isolated soc_final_npu")
    files = {}
    raw = {}
    for name in FILES:
        p = target / name
        if p.is_symlink() or p.stat().st_nlink != 1:
            raise RuntimeError(f"refusing linked source: {p}")
        raw[name] = p.read_bytes()
        files[name] = raw[name].decode("utf-8").replace("\r\n", "\n")
    patched = transform(files)
    rows = []
    for name in FILES:
        after = patched[name].encode("utf-8")
        rows.append({"file": name, "before_bytes": len(raw[name]),
                     "before_sha256": sha(raw[name]), "before_lf_sha256": sha(files[name].encode()),
                     "after_bytes": len(after), "after_sha256": sha(after)})
    if args.check_only:
        print(json.dumps({"check_only": True, "anchors_valid": True, "files": rows}, indent=2))
        return
    here = Path(__file__).resolve().parent
    before_dir, after_dir = here / "source-before", here / "source-after"
    if before_dir.exists() or after_dir.exists():
        raise RuntimeError("patch evidence already exists; preserve prior attempt and use a fresh patch directory")
    before_dir.mkdir()
    after_dir.mkdir()
    changes = []
    for name in FILES:
        (before_dir / name).write_bytes(raw[name])
        (after_dir / name).write_bytes(patched[name].encode("utf-8"))
        changes.extend(difflib.unified_diff(files[name].splitlines(True), patched[name].splitlines(True),
            fromfile="soc_final_npu/" + name, tofile="soc_final_npu/" + name, n=4))
    (here / "instrumentation.diff").write_bytes("".join(changes).encode("utf-8"))
    (here / "patch_receipt.json").write_text(json.dumps({"target": str(target), "files": rows,
        "diff_sha256": sha("".join(changes).encode())}, indent=2) + "\n", encoding="utf-8")
    for name in FILES:
        (target / name).write_bytes(patched[name].encode("utf-8"))
    print(json.dumps({"applied": True, "files": rows}, indent=2))


if __name__ == "__main__":
    main()
