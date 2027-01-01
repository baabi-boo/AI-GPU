// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "router.h"

#include <functional>
#include <vector>

namespace vortex::b2::noc {

struct ScheduledFlit {
  uint64_t release = 0;
  Flit data;
};

struct Inhibit {
  uint64_t first = 0;
  uint64_t end = 0;
};

struct Segment {
  uint64_t release = 0;
  uint32_t interval = 1;
  uint32_t length = 1;
  Header identity;
  Block payload{};
};

/// Source order is per physical input. Within each lane the sink
/// returns a credit after the chosen residence time and any holds.
struct Experiment {
  Compass<std::vector<ScheduledFlit>> sources;
  Compass<std::vector<Inhibit>> holds;
  Compass<uint32_t> delay{1, 1, 1, 1, 1};
  Policy policy;
  bool escape = true;
  bool isolate_multicast = false;
  uint64_t deadline = 1000000;

  void append(Direction input, const Segment& packet);
  size_t validate() const;
};

struct PortEvents {
  uint64_t accepted = 0;
  uint64_t delayed = 0;
  uint64_t inhibited = 0;
  uint64_t received = 0;
  uint64_t withheld = 0;
};

struct Outcome {
  bool drained = false;
  uint64_t cycles = 0;
  uint64_t alerts = 0;
  uint64_t isolated = 0;
  uint64_t waiting_for_idle = 0;
  uint64_t exclusive_cycles = 0;
  std::optional<uint64_t> first_fault;
  Compass<PortEvents> ports{};
  Balance pending;
  Performance final;
};

/// Callbacks sample the exact input and currently visible output
/// before a rising edge. The launched crossbar flits enter registers
/// on that edge. Their visibility begins in the next observation.
using RouterObserver = std::function<void(uint64_t, const Arrivals&, const RouterSignals&, const Dispatch&)>;

/// Start a fresh run, resetting the supplied router. On timeout leave
/// its state intact and return the outstanding resources for diagnosis.
/// The experiment and router are borrowed throughout the call. The
/// observer may record a copy of an event but must not modify either.
Outcome run(Router& router, const Experiment& experiment, const RouterObserver& observer = {});

} // namespace vortex::b2::noc
