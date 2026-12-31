// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/monitor/sample.h"

namespace vortex::b2::noc {

struct Blocking {
  uint32_t node = 0;
  Direction port = Direction::north;
  Network channel = Network::request;
};

struct WatchState {
  Nodes<bool> escape{};
  Nodes<uint16_t> age{};
  bool deadlock = false;
  Blocking first;
  uint16_t peak = 0;
  uint32_t trips = 0;
};

/// A node stalls only while a circuit is busy. A change of busy
/// pattern pauses its age unless local starvation overrides it.
class MeshWatch {
public:
  explicit MeshWatch(const Geometry& geometry, uint16_t escape = 32, uint16_t limit = 256);

  void reset();
  void advance(const ActivityMap& wires, const Policy& policy);

  const WatchState& state() const {
    return state_;
  }

private:
  struct Decision {
    Nodes<bool> escape{};
    Nodes<uint32_t> occupied{};
    bool blocked = false;
    uint32_t oldest = 0;
    uint16_t max_age = 0;
  };

  Decision sense(const ActivityMap& wires, uint16_t limit) const;

  uint32_t nodes_;
  uint16_t escape_;
  uint16_t limit_;
  Nodes<uint32_t> previous_{};
  WatchState state_;
};

struct MonitorState {
  Performance aggregate;
  uint32_t cycles_active = 0;
  uint32_t link_transfers = 0;
  uint32_t link_errors = 0;
  uint16_t peak_wait = 0;
};

/// Sample the prior values of cumulative counters once per edge.
/// The active cycle count is a union over directed links.
class PerfMonitor {
public:
  explicit PerfMonitor(const Geometry& geometry);

  void reset();
  void advance(const NetworkTotals& input);

  const MonitorState& state() const {
    return state_;
  }

private:
  uint32_t nodes_;
  size_t links_;
  MonitorState state_;
};

} // namespace vortex::b2::noc
