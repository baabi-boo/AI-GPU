// SPDX-License-Identifier: Apache-2.0
#include "watch.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

Blocking first_busy(uint32_t node, uint32_t mask) {
  Blocking result;
  result.node = node;
  for (size_t index = 0; index < lane_count; ++index) {
    if ((mask >> index) & 1) {
      result.port = static_cast<Direction>(index / virtual_channels);
      result.channel = static_cast<Network>(index % virtual_channels);
      break;
    }
  }
  return result;
}

} // namespace

MeshWatch::MeshWatch(const Geometry& geometry, uint16_t escape, uint16_t limit)
    : nodes_(geometry.size())
    , escape_(escape)
    , limit_(limit) {
  if (escape < 4 || limit <= escape) {
    throw std::invalid_argument("invalid NoC watchdog thresholds");
  }
}

void MeshWatch::reset() {
  previous_ = {};
  state_ = {};
}

MeshWatch::Decision MeshWatch::sense(const ActivityMap& wires, uint16_t limit) const {
  uint16_t escape = limit ? std::max<unsigned>(4, limit >> 2) : escape_;
  if (!limit) {
    limit = limit_;
  }
  Decision decision;
  for (uint32_t node = 0; node < nodes_; ++node) {
    const auto& entry = wires[node];
    uint32_t busy = flatten(entry.busy);
    auto age = state_.age[node];
    decision.escape[node] = entry.starvation || (busy && age >= escape);
    decision.blocked |= busy && age >= limit;
    decision.occupied[node] = busy;
    if (age > decision.max_age) {
      decision.max_age = age;
      decision.oldest = node;
    }
  }
  return decision;
}

void MeshWatch::advance(const ActivityMap& wires, const Policy& policy) {
  policy.pack();
  auto event = sense(wires, policy.starvation);
  for (uint32_t node = 0; node < nodes_; ++node) {
    auto busy = event.occupied[node];
    auto& age = state_.age[node];
    auto& sensor = wires[node];
    if (!busy || sensor.progress) {
      age = 0;
    } else if (busy == previous_[node] || sensor.starvation) {
      if (age < UINT16_MAX) {
        ++age;
      }
    }
    state_.escape[node] = event.blocked || event.escape[node];
  }
  previous_ = event.occupied;
  state_.peak = std::max(state_.peak, event.max_age);
  if (event.blocked && !state_.deadlock) {
    // The diagnostic uses the global maximum prior age even if
    // that node happens to have gone idle on this observation.
    state_.first = first_busy(event.oldest, event.occupied[event.oldest]);
    ++state_.trips;
  }
  state_.deadlock = event.blocked;
}

PerfMonitor::PerfMonitor(const Geometry& geometry)
    : nodes_(geometry.size())
    , links_(link_count(geometry)) {}

void PerfMonitor::reset() {
  state_ = {};
}

void PerfMonitor::advance(const NetworkTotals& input) {
  Performance aggregate;
  for (uint32_t node = 0; node < nodes_; ++node) {
    const auto& sample = input.nodes[node];
    auto part = sample.router;
    part.injected = sample.injected;
    part.ejected = sample.ejected;
    part.stalls += sample.stalls;
    part.correctable += sample.correctable;
    part.uncorrectable += sample.uncorrectable;
    aggregate += part;
  }
  aggregate.watchdog = input.trips;
  state_.aggregate = aggregate;
  state_.peak_wait = std::max(state_.peak_wait, input.max_wait);

  bool active = false;
  state_.link_transfers = 0;
  state_.link_errors = 0;
  for (size_t index = 0; index < links_; ++index) {
    const auto& wire = input.links[index];
    active |= wire.active;
    state_.link_transfers += wire.transfers;
    state_.link_errors += wire.errors;
  }
  state_.cycles_active += active;
}

} // namespace vortex::b2::noc
