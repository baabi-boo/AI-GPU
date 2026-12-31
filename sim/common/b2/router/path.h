// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "routing.h"

#include <vector>

namespace vortex::b2::noc {

/// A planned input at one router and the set of outputs which a packet
/// should occupy before any dynamic promotion to an escape channel.
struct Visit {
  Header header;
  Assignment assignment;
  Direction input = Direction::local;
  uint32_t node = 0;
  uint32_t origin = 0;
  uint32_t depth = 0;
  uint16_t targets = 0;

  bool delivers() const {
    return included(assignment.ports, Direction::local);
  }
};

struct Traversals {
  uint32_t injections = 0;
  uint32_t links = 0;
  uint32_t deliveries = 0;
  uint32_t forks = 0;
  uint32_t max_hops = 0;
  uint32_t replicated_hops = 0;
};

/// Static routing oracle. A fork keeps just its own recipients on
/// each output. One-channel multicast paths can delay branching
/// until several hops after injection.
class Tree {
public:
  Tree(const Geometry& geometry, const Header& packet);

  const std::vector<Visit>& order() const {
    return visits_;
  }

  const Traversals& counts() const {
    return counts_;
  }

  uint16_t reached() const {
    return delivered_;
  }

  bool contains(uint32_t node) const;
  const Visit& at(uint32_t node) const;
  std::vector<Direction> path(uint32_t destination) const;

private:
  void enqueue(const Header& packet, Direction input,
               uint32_t node, uint32_t origin, uint32_t depth);
  void extend(const Visit& parent);

  Geometry geometry_;
  std::vector<Visit> visits_;
  std::array<size_t, 16> indices_{};
  uint16_t visited_ = 0;
  uint16_t delivered_ = 0;
  Traversals counts_;
};

} // namespace vortex::b2::noc
