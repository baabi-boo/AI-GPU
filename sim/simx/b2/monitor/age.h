// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/monitor/sample.h"

namespace vortex::b2::noc {

constexpr size_t max_arbitrands = 32;

struct AgePolicy {
  uint16_t escalation = 0;
  uint8_t consecutive = 0;
  bool strict = false;
};

struct AgeRequests {
  uint32_t active = 0;
  uint32_t boost = 0;
  std::array<uint8_t, max_arbitrands> weights{};
};

struct AgeAward {
  uint32_t starving = 0;
  uint32_t grant = 0;
  uint16_t oldest = 0;
  uint16_t spread = 0;
  uint8_t index = 0;
  bool escalated = false;
  bool damped = false;
};

struct AgeTotals {
  uint32_t grants = 0;
  uint32_t escalated = 0;
  uint32_t preemptions = 0;
  uint32_t streak = 0;
  uint32_t longest = 0;
  uint16_t spread = 0;
  Classes<uint32_t> histogram{};
  std::array<uint16_t, max_arbitrands> served{};
};

/// Pairwise relative order is retained through inactivity. Fresh
/// contenders lose to already waiting peers and each accepted grant
/// moves its winner to the back of that order.
class AgeMatrix {
public:
  explicit AgeMatrix(unsigned count = lane_count);

  void reset();
  AgeAward signals(const AgeRequests& requests, AgePolicy policy) const;
  AgeAward advance(const AgeRequests& requests, AgePolicy policy, bool acknowledge);

  const AgeTotals& counters() const {
    return totals_;
  }

  uint16_t wait(unsigned index) const;
  uint16_t peak(unsigned index) const;

private:
  struct History {
    uint32_t older = 0;
    uint16_t age = 0;
    uint16_t peak = 0;
    uint8_t consecutive = 0;
  };

  void reorder(uint32_t active, uint32_t winner);
  void account(const AgeAward& award, uint16_t threshold, bool acknowledge);

  unsigned count_;
  uint32_t mask_;
  uint32_t previous_ = 0;
  std::array<History, max_arbitrands> lanes_{};
  AgeTotals totals_;
};

} // namespace vortex::b2::noc
