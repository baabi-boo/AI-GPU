// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "register.h"

namespace vortex::b2::noc {

struct OrderControl {
  bool enabled = true;
  bool skip = false;
  uint16_t timeout = 0;
  uint16_t flush = 0;
};

struct Stream {
  uint8_t head = 0;
  uint8_t occupancy = 0;
  uint8_t peak = 0;
  uint16_t valid = 0;
  uint16_t age = 0;
  uint16_t max_age = 0;
  uint16_t epochs = 0;
  bool fault = false;

  bool present(uint8_t sequence) const;
  uint8_t acknowledgement() const;
  bool gap() const;
  bool overdue(const OrderControl& policy) const;
};

struct OrderTotals {
  uint32_t retired = 0;
  uint32_t buffered = 0;
  uint32_t dropped = 0;
  uint32_t skip_edges = 0;
  uint32_t poison = 0;
  uint32_t bypass = 0;
  uint32_t bursts = 0;
};

struct OrderStatus {
  OutputRegister output;
  bool duplicate = false;
  bool stale = false;
};

enum class Arrival {
  none,
  bypass,
  invalid,
  duplicate,
  stale,
  head,
  ahead
};

struct Admission {
  Arrival arrival = Arrival::none;
  uint32_t node = 0;
  bool ready = true;
  bool fault = false;
  bool skip_conflict = false;
};

/// Sixteen slots per source, with a modulo-sixteen receive window
/// spanning the eight positions starting at the expected sequence.
class Reorder {
public:
  explicit Reorder(const Geometry& geometry);

  void reset();
  Admission inspect(const Link& input, bool ready, const OrderControl& policy) const;
  Admission advance(Link input, bool ready, const OrderControl& policy);

  const Stream& stream(uint32_t node) const;

  const OrderStatus& state() const {
    return status_;
  }

  const OrderTotals& counters() const {
    return totals_;
  }

private:
  void sample();
  uint32_t candidate() const;
  void release(uint32_t node);
  void wait(const OrderControl& policy, uint32_t selected);
  void accept(const Admission& decision, const Link& input);

  Geometry geometry_;
  Nodes<std::array<Flit, 16>> slots_{};
  Nodes<Stream> streams_{};
  uint32_t cursor_ = 0;
  OrderStatus status_;
  OrderTotals totals_;
};

} // namespace vortex::b2::noc
