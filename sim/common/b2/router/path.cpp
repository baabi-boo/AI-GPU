// SPDX-License-Identifier: Apache-2.0
#include "path.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

uint16_t destinations(const Geometry& geometry, const Header& packet) {
  if (packet.multicast) {
    if (!packet.receivers || (packet.receivers >> geometry.size())) {
      throw std::invalid_argument("invalid NoC multicast mask");
    }
    return packet.receivers;
  }
  return 1u << geometry.index(packet.destination);
}

} // namespace

Tree::Tree(const Geometry& geometry, const Header& packet)
    : geometry_(geometry) {
  packet.body();
  if (!packet.starts() || number(packet.network) >= virtual_channels
      || static_cast<uint8_t>(packet.route) > static_cast<uint8_t>(Route::multicast)) {
    throw std::invalid_argument("expected routable NoC packet head");
  }
  if (packet.multicast != (packet.route == Route::multicast)
      || (packet.multicast && packet.network == Network::escape)) {
    throw std::invalid_argument("inconsistent route mode for static NoC path");
  }
  uint32_t node = geometry.index(packet.source);
  auto expected = destinations(geometry, packet);
  visits_.reserve(geometry.size());
  enqueue(packet, Direction::local, node, node, 0);
  ++counts_.injections;
  for (size_t i = 0; i < visits_.size(); ++i) {
    extend(visits_[i]);
  }
  if (delivered_ != expected) {
    throw std::logic_error("static route misses a target");
  }
}

bool Tree::contains(uint32_t node) const {
  return node < geometry_.size() && ((visited_ >> node) & 1);
}

const Visit& Tree::at(uint32_t node) const {
  if (!contains(node)) {
    throw std::out_of_range("router is outside the packet tree");
  }
  return visits_[indices_[node]];
}

std::vector<Direction> Tree::path(uint32_t destination) const {
  auto cursor = &at(destination);
  if (!cursor->delivers()) {
    throw std::invalid_argument("expected a receiving node");
  }
  std::vector<Direction> result;
  result.reserve(cursor->depth);
  while (cursor->input != Direction::local) {
    result.push_back(opposite(cursor->input));
    cursor = &at(cursor->origin);
  }
  std::reverse(result.begin(), result.end());
  return result;
}

void Tree::enqueue(const Header& packet, Direction input,
                   uint32_t node, uint32_t origin, uint32_t depth) {
  if (contains(node)) {
    throw std::logic_error("static route revisits a router");
  }
  Location location(geometry_, node);
  auto choice = location.route(input, packet, true, false);
  if (!choice.valid || !choice.legal) {
    throw std::logic_error("static route requires an illegal turn");
  }
  uint16_t mask = destinations(geometry_, packet);
  Visit visit{packet, choice.assignment, input, node, origin, depth, mask};
  visited_ |= 1u << node;
  indices_[node] = visits_.size();
  visits_.push_back(visit);
  if (visit.delivers()) {
    if (!((mask >> node) & 1)) {
      throw std::logic_error("unexpected endpoint on static route");
    }
    delivered_ |= 1u << node;
    ++counts_.deliveries;
    counts_.replicated_hops += depth;
    counts_.max_hops = std::max(counts_.max_hops, depth);
  }
  counts_.forks += branches(choice.assignment.ports);
}

void Tree::extend(const Visit& parent) {
  Location location(geometry_, parent.node);
  const auto& choice = parent.assignment;
  auto partition = location.split(parent.targets);
  uint16_t pending = parent.targets;
  for (uint8_t i = 0; i < directions; ++i) {
    auto output = static_cast<Direction>(i);
    if (!included(choice.ports, output)) {
      continue;
    }
    auto targets = branches(choice.ports) ? partition.children[i] : parent.targets;
    if (!targets || (targets & pending) != targets) {
      throw std::logic_error("static route has overlapping or empty branches");
    }
    pending ^= targets;
    if (output == Direction::local) {
      continue;
    }
    auto next = location.step(output);
    if (!next) {
      throw std::logic_error("static route crosses mesh perimeter");
    }
    std::optional<uint16_t> child;
    if (branches(choice.ports)) {
      child = targets;
    }
    auto header = child_header(parent.header, choice.channel, child, geometry_.x());
    enqueue(header, opposite(output), geometry_.index(*next), parent.node, parent.depth + 1);
    ++counts_.links;
  }
  if (pending) {
    throw std::logic_error("static route does not partition all recipients");
  }
}

} // namespace vortex::b2::noc
