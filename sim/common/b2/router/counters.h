// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "routing.h"

namespace vortex::b2::noc {

using PerformanceBits = Fields<320>;

/// The core's ten externally visible accumulators, with modular
/// subtraction for adjacent samples spanning a 32-bit wrap.
struct Performance {
  uint32_t injected = 0;
  uint32_t ejected = 0;
  uint32_t routed = 0;
  uint32_t stalls = 0;
  uint32_t allocation_conflicts = 0;
  uint32_t switch_conflicts = 0;
  uint32_t branches = 0;
  uint32_t correctable = 0;
  uint32_t uncorrectable = 0;
  uint32_t watchdog = 0;

  PerformanceBits pack() const;
  static Performance unpack(const PerformanceBits& bits);

  Performance delta(const Performance& earlier) const;
  Performance& operator+=(const Performance& increment);
};

/// Expand sampled counters into non-wrapping totals for long runs.
/// There must be fewer than 2^32 events of each kind between samples.
class Accumulator {
public:
  explicit Accumulator(const Performance& origin = {});

  void observe(const Performance& counters);

  uint64_t value(uint32_t Performance::*field) const;
  uint64_t samples() const {
    return samples_;
  }

private:
  std::array<uint64_t, 10> values_{};
  Performance previous_;
  uint64_t samples_ = 0;
};

} // namespace vortex::b2::noc
