#ifndef __SOC_FINAL_DMA_CLIENT_HH__
#define __SOC_FINAL_DMA_CLIENT_HH__

#include <cstdint>
#include <optional>

#include "base/types.hh"

namespace gem5
{
class SocDmaClient
{
  public:
    virtual ~SocDmaClient() = default;
    virtual void attachBudget() = 0;
    virtual std::optional<Tick> dmaDeadline() const = 0;
    virtual void observeDmaChoice(bool selected) {}
    virtual void grantDma() = 0;
    virtual bool realtime() const { return false; }
    virtual int64_t slack(Tick slot, Tick service) const = 0;
};
}

#endif
