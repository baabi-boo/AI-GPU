// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "path.h"
#include "b2/noc/payload.h"

namespace vortex::b2::noc {

/// Traffic crossing a physical output including the local ejection.
/// Per-class totals refer to the injected QoS before any age boost.
struct Volume {
  uint64_t packets = 0;
  uint64_t flits = 0;
  Channels<uint64_t> by_channel{};
  std::array<uint64_t, 4> by_quality{};
};

struct DemandMap {
  Volume injected;
  Compass<Volume> outputs;
  std::array<uint64_t, 16> to_node{};
};

struct TrafficTotals {
  uint64_t injections = 0;
  uint64_t deliveries = 0;
  uint64_t injected_flits = 0;
  uint64_t delivered_flits = 0;
  uint64_t link_flits = 0;
  uint64_t separate_link_flits = 0;
  uint64_t replication_sites = 0;
  uint32_t longest = 0;

  uint64_t avoided() const {
    return separate_link_flits - link_flits;
  }
};

struct Bottleneck {
  uint32_t node = 0;
  std::optional<Direction> egress;
  uint64_t ticks = 0;
};

/// Project a workload onto a static mesh. This accounts for every
/// switch output needed by a packet once per flit, including each
/// shared leg of a multicast tree only once. The plan assumes no
/// promotion, retries, or extra transactions from the NIU.
class LinkBudget {
public:
  explicit LinkBudget(const Geometry& geometry);

  void reset();
  void add(const Header& head, uint32_t flits, uint64_t copies = 1);
  void add(uint32_t node, const Messages& messages, Placement placement = {}, uint64_t copies = 1);

  const DemandMap& node(uint32_t index) const {
    return nodes_.at(index);
  }

  const TrafficTotals& totals() const {
    return totals_;
  }

  /// A serialization bound in link ticks with one flit per direction
  /// per tick. No router delay or queueing estimate is included.
  std::optional<Bottleneck> bottleneck() const;
  std::vector<Bottleneck> exceeding(uint64_t ticks) const;
  uint64_t horizontal_cut(uint32_t boundary, bool southbound) const;
  uint64_t vertical_cut(uint32_t boundary, bool eastbound) const;

private:
  void account(const Tree& tree, uint32_t flits, uint64_t copies);

  Geometry geometry_;
  std::vector<DemandMap> nodes_;
  TrafficTotals totals_;
};

} // namespace vortex::b2::noc
