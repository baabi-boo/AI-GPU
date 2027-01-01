// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tmem/transfer.h"

namespace vortex::b2::tmem {

enum class Direction {
  Read,
  Write,
};

/// Admission is all-or-nothing at the input. Individual lanes may issue
/// later from the deferred copy, even without a new request.
struct Selection {
  bool ready = false;
  Transfer granted;
  uint8_t deferred = 0;
  uint8_t unavailable = 0;
  uint8_t combined = 0;
  uint8_t ways = 0;
  uint32_t conflict_cycles = 0;

  bool conflict() const {
    return ways > 1;
  }
};

struct ConflictActivity {
  uint64_t accepted = 0;
  uint64_t serialized = 0;
  uint64_t occupied = 0;
  uint64_t granted = 0;
  uint64_t combined = 0;
  uint64_t stalled = 0;
  std::array<uint64_t, kLanes + 1> peak_demand{};
};

class ConflictQueue {
public:
  explicit ConflictQueue(Direction direction);

  bool ready() const {
    return !buffer_.valid;
  }

  unsigned priority() const {
    return priority_;
  }

  const Transfer& pending() const {
    return buffer_;
  }

  const ConflictActivity& activity() const {
    return activity_;
  }

  Selection observe(const Transfer& input, uint32_t available) const;
  Selection advance(const Transfer& input, uint32_t available);
  void reset();

private:
  Direction direction_;
  Transfer buffer_;
  unsigned priority_ = 0;
  uint32_t conflict_cycles_ = 0;
  ConflictActivity activity_;
};

} // namespace vortex::b2::tmem
