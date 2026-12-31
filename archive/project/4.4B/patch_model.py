"""Apply the 4.4B changes only to the isolated EXTRAS copy."""
import difflib
from pathlib import Path
import os

BATCH=Path(__file__).resolve().parent
ROOT=Path((BATCH/"build_root.txt").read_text().strip())
SOURCE=BATCH.parent/"4.3A"/"source-after"/"soc_final_npu"
assert ROOT==Path('build-work').resolve()/BATCH.name and ROOT.resolve()==ROOT
EXTRAS=ROOT/"soc_final_npu"

def replace(text,old,new):
    assert text.count(old)==1,old
    return text.replace(old,new)

def patch(name,text):
    if name=="TileNpu.py":
        text=replace(text,'PyBindMethod("probeDmaSnapshot")]',
            '''PyBindMethod("probeDmaSnapshot"), PyBindMethod("trialPoolBase"),
                   PyBindMethod("setPageLayout"), PyBindMethod("mappedPages"),
                   PyBindMethod("verifiedRingSlots")]''')
        return replace(text,'    pair_limit =',
            '''    trial_pool_pages = Param.Unsigned(0, "Private physical pages for the mapping experiment")
    trial_npu_pages = Param.Unsigned(0, "Initial trial pool pages eligible for NPU mapping")
    verify_ring_file = Param.String("", "Dump first acknowledged output for each slot (short functional run)")
    pair_limit =''')
    if name=="tile_npu.hh":
        text=replace(text,"#include <optional>","#include <optional>\n#include <vector>")
        text=replace(text,"    Addr physicalBase() const { return base; }",
            '''    Addr physicalBase() const { return dmaAddress(0); }
    Addr trialPoolBase() const { return trialBase; }
    void setPageLayout(TileNpu *peer, const std::vector<Addr> &first,
                       const std::vector<Addr> &second);
    std::vector<Addr> mappedPages() const { return dmaPages; }
    unsigned verifiedRingSlots() const { return ringChecks; }''')
        text=replace(text,"    Addr address(Kind kind, unsigned index) const;",
            '''    Addr address(Kind kind, unsigned index) const;
    Addr dmaAddress(Addr offset) const;
    void inspectRing(unsigned slot, const Buffer<Output> &output);''')
        return replace(text,"    Addr base = 0;",
            '''    Addr base = 0, trialBase = 0;
    bool initialized = false;
    std::vector<Addr> dmaPages;
    std::array<bool, 64> verifiedRing{};
    unsigned ringChecks = 0;''')
    assert name=="tile_npu.cc"
    text=replace(text,"#include <memory>","#include <memory>\n#include <set>\n#include <algorithm>")
    text=replace(text,"    std::cout << \"NPU_DMA_REGION base=\" << base",
        '''    fatal_if(params().trial_npu_pages > params().trial_pool_pages,
             "Invalid NPU experiment pool partition");
    if (params().trial_pool_pages)
        trialBase = workload->allocPhysPages(params().trial_pool_pages);
    initialized = true;
    std::cout << "NPU_DMA_REGION base=" << base''')
    text=replace(text,'''Addr
TileNpu::address(Kind kind, unsigned index) const
{
    switch (kind) {
      case Kind::Weight: return base;
      case Kind::Input: return base + Addr(InputBytes) * (1 + index);
      case Kind::Output: return base + Addr(OutputBytes) * (1 + index);
    }
    panic("Invalid DMA kind");
}''',
        '''void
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
        std::cout << '\\n';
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
}''')
    text=replace(text,"params().system->physProxy.writeBlob(base, bytes.data(), bytes.size());",
                 "params().system->physProxy.writeBlob(physicalBase(), bytes.data(), bytes.size());")
    text=replace(text,'''            output = {};
            ++completed;''','''            if (!params().verify_ring_file.empty())
                inspectRing(static_cast<unsigned>(*output.tile % params().output_ring_tiles), output);
            output = {};
            ++completed;''')
    return replace(text,'''void
TileNpu::finish()
{''',
        '''void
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
{''')

def main():
    paths=("TileNpu.py","tile_npu.hh","tile_npu.cc")
    changes=[]
    for name in paths:
        old=(SOURCE/name).read_text()
        new=patch(name,old)
        p=EXTRAS/name
        assert not p.is_symlink() and p.stat().st_nlink==1
        assert p.read_text() in (old,new),name
        p.write_text(new)
        for label,content in (("source-before",old),("source-after",new)):
            dest=BATCH/label/"soc_final_npu"/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_text(content)
        changes.extend(difflib.unified_diff(old.splitlines(True),new.splitlines(True),
            fromfile="a/soc_final_npu/"+name,tofile="b/soc_final_npu/"+name))
    (BATCH/"model.patch").write_text("".join(changes))

if __name__=="__main__":
    main()
