// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tmem/transfer.h"

namespace vortex::b2::tmem {

struct ForwardRequest {
  Transfer a;
  Transfer b;
  BankUpdates writes;
  MergePorts merging;
};

struct Forwarded {
  Returns lanes;
  uint8_t hits = 0;
  uint8_t replaced = 0;
  uint8_t from_merge = 0;
};

struct BothPorts {
  Forwarded a;
  Forwarded b;
};

struct ForwardActivity {
  uint32_t hits = 0;
  uint64_t reads_a = 0;
  uint64_t reads_b = 0;
  uint64_t merge_hits = 0;
  uint64_t replaced = 0;
};

/// Align the prior write, current write and two merge opportunities with
/// the one-cycle read response. Each port has independent destinations.
class Forwarder {
public:
  BothPorts observe(const Returns& a, const Returns& b, const MergePorts& now) const;
  BothPorts advance(const ForwardRequest& input, const Returns& a, const Returns& b);
  void reset();

  const ForwardActivity& activity() const {
    return activity_;
  }

private:
  struct Overlay {
    uint64_t data = 0;
    uint8_t enable = 0;

    void append(uint64_t update, uint8_t mask);
  };

  struct Capture {
    uint8_t valid = 0;
    Locations target{};
    std::array<Overlay, kLanes> combined{};
    uint8_t replace = 0;
    uint8_t merge = 0;
  };

  Capture a_;
  Capture b_;
  BankUpdates previous_;
  ForwardActivity activity_;

  Capture capture(const Transfer& read, const BankUpdates& writes,
                  const MergePorts& merging) const;
  static Forwarded forward(const Capture& record, const Returns& raw, const MergePorts& now);
};

} // namespace vortex::b2::tmem
