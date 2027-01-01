// SPDX-License-Identifier: Apache-2.0
#include "budget.h"

#include <algorithm>
#include <limits>

namespace vortex::b2::noc {

namespace {

uint64_t add_scaled(uint64_t total, uint64_t value, uint64_t multiplier) {
  if (value && multiplier > (std::numeric_limits<uint64_t>::max() - total) / value) {
    throw std::overflow_error("NoC traffic volume overflow");
  }
  return total + value * multiplier;
}

void charge(Volume& volume, Network channel, Quality priority, uint64_t packets, uint64_t flits) {
  volume.packets += packets;
  volume.flits += flits;
  volume.by_channel[number(channel)] += flits;
  volume.by_quality[static_cast<unsigned>(priority)] += flits;
}

template <typename Visitor>
void each_port(const std::vector<DemandMap>& nodes, Visitor visit) {
  for (uint32_t node = 0; node < nodes.size(); ++node) {
    visit(Bottleneck{node, std::nullopt, nodes[node].injected.flits});
    for (uint8_t p = 0; p < directions; ++p) {
      visit(Bottleneck{node, static_cast<Direction>(p), nodes[node].outputs[p].flits});
    }
  }
}

} // namespace

LinkBudget::LinkBudget(const Geometry& geometry)
    : geometry_(geometry)
    , nodes_(geometry.size()) {}

void LinkBudget::reset() {
  std::fill(nodes_.begin(), nodes_.end(), DemandMap{});
  totals_ = {};
}

void LinkBudget::add(const Header& head, uint32_t flits, uint64_t copies) {
  if (!flits || flits > 16 || (flits == 1) != (head.form == Form::single) || !copies) {
    throw std::invalid_argument("expected a packet with 1 to 16 flits and positive multiplicity");
  }
  account(Tree(geometry_, head), flits, copies);
}

void LinkBudget::add(uint32_t node, const Messages& messages, Placement placement, uint64_t copies) {
  Formatter formatter(geometry_, node);
  if (!messages.request && !messages.snoop && !messages.response) {
    throw std::invalid_argument("expected at least one coherence message");
  }
  // A message group is one admission. If a later source is invalid,
  // retain the exact state from before the group.
  LinkBudget next = *this;
  auto offer = [&](const auto& payload) {
    auto head = formatter.first(payload, placement).header;
    if (geometry_.index(head.source) != node) {
      throw std::invalid_argument("message source differs from injection node");
    }
    next.add(head, head.ends() ? 1 : 2, copies);
  };
  if (messages.request) {
    offer(*messages.request);
  }
  if (messages.snoop) {
    offer(*messages.snoop);
  }
  if (messages.response) {
    offer(*messages.response);
  }
  // The topology is fixed. Keep previously returned per-node views
  // valid across both single-packet and grouped updates.
  std::copy(next.nodes_.begin(), next.nodes_.end(), nodes_.begin());
  totals_ = next.totals_;
}

void LinkBudget::account(const Tree& tree, uint32_t flits, uint64_t copies) {
  const auto& counts = tree.counts();
  const auto& first = tree.order().front();
  auto quality = first.header.quality;
  // Check the global envelopes before changing any counter. Every
  // per-port count is bounded by a corresponding aggregate, including
  // the fan-out to each distinct local ejection.
  uint64_t wire_count = add_scaled(0, flits, copies);
  auto next = totals_;
  next.injections = add_scaled(next.injections, 1, copies);
  next.injected_flits = add_scaled(next.injected_flits, flits, copies);
  next.deliveries = add_scaled(next.deliveries, counts.deliveries, copies);
  next.delivered_flits = add_scaled(next.delivered_flits, counts.deliveries, wire_count);
  next.link_flits = add_scaled(next.link_flits, counts.links, wire_count);
  next.separate_link_flits = add_scaled(next.separate_link_flits, counts.replicated_hops, wire_count);
  next.replication_sites = add_scaled(next.replication_sites, counts.forks, copies);
  next.longest = std::max(next.longest, counts.max_hops);

  auto& origin = nodes_[first.node];
  charge(origin.injected, first.header.network, quality, copies, wire_count);
  for (const auto& visit : tree.order()) {
    auto& node = nodes_[visit.node];
    if (visit.delivers()) {
      origin.to_node[visit.node] += wire_count;
    }
    for (uint8_t p = 0; p < directions; ++p) {
      if (included(visit.assignment.ports, static_cast<Direction>(p))) {
        charge(node.outputs[p], visit.assignment.channel, quality, copies, wire_count);
      }
    }
  }
  totals_ = next;
}

std::optional<Bottleneck> LinkBudget::bottleneck() const {
  std::optional<Bottleneck> largest;
  each_port(nodes_, [&](Bottleneck item) {
    if (item.ticks && (!largest || item.ticks > largest->ticks)) {
      largest = item;
    }
  });
  return largest;
}

std::vector<Bottleneck> LinkBudget::exceeding(uint64_t ticks) const {
  std::vector<Bottleneck> result;
  each_port(nodes_, [&](Bottleneck item) {
    if (item.ticks > ticks) {
      result.push_back(item);
    }
  });
  std::stable_sort(result.begin(), result.end(), [](const Bottleneck& x, const Bottleneck& y) {
    return x.ticks > y.ticks;
  });
  return result;
}

uint64_t LinkBudget::horizontal_cut(uint32_t boundary, bool southbound) const {
  if (!boundary || boundary >= geometry_.y()) {
    throw std::out_of_range("expected a boundary between two mesh rows");
  }
  auto direction = southbound ? Direction::south : Direction::north;
  auto row = southbound ? boundary - 1 : boundary;
  uint64_t total = 0;
  for (uint32_t x = 0; x < geometry_.x(); ++x) {
    total += nodes_[row * geometry_.x() + x].outputs[number(direction)].flits;
  }
  return total;
}

uint64_t LinkBudget::vertical_cut(uint32_t boundary, bool eastbound) const {
  if (!boundary || boundary >= geometry_.x()) {
    throw std::out_of_range("expected a boundary between two mesh columns");
  }
  auto direction = eastbound ? Direction::east : Direction::west;
  auto column = eastbound ? boundary - 1 : boundary;
  uint64_t total = 0;
  for (uint32_t y = 0; y < geometry_.y(); ++y) {
    total += nodes_[y * geometry_.x() + column].outputs[number(direction)].flits;
  }
  return total;
}

} // namespace vortex::b2::noc
