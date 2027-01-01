// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arbitration.h"

namespace vortex::b2::noc {

enum class Rejection {
  none,
  invalid,
  occupied,
  multicast,
  empty,
  displaced
};

struct Allocation {
  Grid<std::optional<Network>> grants;
  Grid<Rejection> rejected{};
  uint32_t count = 0;
  uint32_t conflicts = 0;
};

struct Lease {
  std::optional<Lane> owner;
  size_t cursor = 0;
};

struct AllocationCounts {
  uint32_t grants = 0;
  uint32_t conflicts = 0;
  uint32_t releases = 0;
  uint32_t blocked_reserved = 0;
  uint32_t blocked_empty = 0;
  uint32_t blocked_multicast = 0;
  uint32_t displaced = 0;
};

/// One owner per downstream virtual channel. A grant takes effect
/// after the current packet-retirement decision. Storage released on
/// that edge is eligible for a new owner on the next edge.
class Allocator {
public:
  void reset();

  Allocation advance(const Grid<Demand>& requests, const Grid<bool>& releases,
                     const Grid<bool>& multicast, const CreditState& credits,
                     const Policy& policy, bool escape);

  bool busy() const;
  Grid<bool> reservations() const;

  const Lease& at(Direction port, Network network) const {
    return leases_.at(number(port)).at(number(network));
  }

  const AllocationCounts& counters() const {
    return counters_;
  }

private:
  struct Nominee {
    Lane input;
    unsigned priority;
    size_t turn;
  };

  using Nominations = Grid<std::optional<Nominee>>;

  void accept(const Nominations& winners, const Grid<bool>& release, Allocation& result);

  Grid<Lease> leases_{};
  AllocationCounts counters_;
};

} // namespace vortex::b2::noc
