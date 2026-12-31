// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "allocation.h"
#include "crossbar.h"
#include "multicast.h"
#include "b2/router/counters.h"

namespace vortex::b2::noc {

struct RouterSignals {
  Compass<Link> flits;
  Compass<uint8_t> refunds{};
  Grid<bool> occupied{};
  bool alert = false;
  Performance performance;
};

struct Dispatch {
  Switching unicast;
  Forks multicast;
  Allocation channels;
  Compass<Link> launched;
  Grid<bool> completed{};
};

struct TrafficCounts {
  uint32_t local_in = 0;
  uint32_t local_out = 0;
  uint32_t transit_in = 0;
  uint32_t transit_out = 0;
  uint32_t completed = 0;
};

struct Balance {
  uint32_t buffered = 0;
  uint32_t active = 0;
  uint32_t credits_owed = 0;
  uint32_t due_returns = 0;
  uint32_t held_outputs = 0;
  uint32_t queued_outputs = 0;
};

/// Five-port wormhole switch. One instance belongs to the enclosing
/// timing component. Only registered outputs and returned credits
/// cross a router boundary.
class Router {
public:
  explicit Router(const Location& site, const Policy& policy = {});

  void reset(const Policy& policy = {});

  RouterSignals signals() const;
  Dispatch advance(const Arrivals& input);

  bool busy() const;
  Balance balance() const;
  Performance performance() const;

  const Location& location() const {
    return location_;
  }

  const TrafficCounts& traffic() const {
    return traffic_;
  }

  const Intake& intake() const {
    return intake_;
  }

  const Allocator& allocator() const {
    return allocator_;
  }

  const SwitchAllocator& switching() const {
    return switching_;
  }

  const Replicator& replication() const {
    return replication_;
  }

  const Crossbar& crossbar() const {
    return crossbar_;
  }

  const Latch& latch() const {
    return latch_;
  }

private:
  void count(const Compass<Link>& input, const Grid<bool>& completed);

  Location location_;
  Intake intake_;
  Allocator allocator_;
  SwitchAllocator switching_;
  Replicator replication_;
  Crossbar crossbar_;
  Latch latch_;
  TrafficCounts traffic_;
};

} // namespace vortex::b2::noc
