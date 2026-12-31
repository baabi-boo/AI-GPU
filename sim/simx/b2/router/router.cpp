// SPDX-License-Identifier: Apache-2.0
#include "router.h"

namespace vortex::b2::noc {

namespace {

void validate(const Arrivals& input) {
  input.policy.pack();
  for (size_t p = 0; p < directions; ++p) {
    if (input.packets[p]) {
      input.packets[p]->header.body();
    }
    if (input.refunds[p] >> virtual_channels) {
      throw std::out_of_range("invalid NoC output credit return");
    }
  }
}

} // namespace

Router::Router(const Location& site, const Policy& policy)
    : location_(site)
    , intake_(site)
    , switching_(policy)
    , replication_(site)
    , crossbar_(site.geometry()) {}

void Router::reset(const Policy& policy) {
  switching_.reset(policy);
  intake_.reset();
  allocator_.reset();
  replication_.reset();
  crossbar_.reset();
  latch_.reset();
  traffic_ = {};
}

RouterSignals Router::signals() const {
  auto& outputs = latch_.output();
  auto current = intake_.signals(0);
  RouterSignals pins;
  pins.flits = outputs.flits;
  pins.refunds = current.refunds;
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      pins.occupied[p][v] = current.requests[p][v].busy();
    }
  }
  pins.alert = intake_.alarm().alert || intake_.fault() || crossbar_.counters().fault() || outputs.fault();
  pins.performance = performance();
  return pins;
}

bool Router::busy() const {
  return latch_.output().busy() || intake_.busy() || allocator_.busy() || replication_.locked().has_value();
}

Balance Router::balance() const {
  Balance result;
  auto ports = intake_.signals(0);
  for (size_t p = 0; p < directions; ++p) {
    auto port = static_cast<Direction>(p);
    auto snapshots = intake_.ingress(port).signals();
    result.queued_outputs += latch_.output().flits[p].has_value();
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto network = static_cast<Network>(v);
      result.buffered += snapshots.status[v].occupancy;
      result.active += ports.requests[p][v].busy();
      result.credits_owed += intake_.credits().pools[p][v].outstanding;
      result.due_returns += (snapshots.credits >> v) & 1;
      result.held_outputs += allocator_.at(port, network).owner.has_value();
    }
  }
  return result;
}

Performance Router::performance() const {
  Performance result;
  result.injected = traffic_.local_in;
  result.ejected = traffic_.local_out;
  result.routed = crossbar_.counters().total();
  result.stalls = intake_.credits().stalls + replication_.counters().stalls;
  result.allocation_conflicts = allocator_.counters().conflicts;
  result.switch_conflicts = switching_.counters().conflicts;
  result.branches = replication_.counters().branches;
  result.correctable = latch_.counters().correctable;
  result.uncorrectable = latch_.counters().uncorrectable;
  for (size_t p = 0; p < directions; ++p) {
    const auto& queue = intake_.ingress(static_cast<Direction>(p)).stats();
    result.correctable += queue.correctable;
    result.uncorrectable += queue.uncorrectable;
  }
  result.watchdog = intake_.alarm().trips;
  return result;
}

void Router::count(const Compass<Link>& input, const Grid<bool>& completed) {
  const auto& output = latch_.output().flits;
  for (size_t p = 0; p < directions; ++p) {
    if (p == number(Direction::local)) {
      traffic_.local_in += input[p].has_value();
      traffic_.local_out += output[p].has_value();
    } else {
      traffic_.transit_in += input[p].has_value();
      traffic_.transit_out += output[p].has_value();
    }
    for (bool released : completed[p]) {
      traffic_.completed += released;
    }
  }
}

Dispatch Router::advance(const Arrivals& input) {
  validate(input);
  Dispatch event;
  Resolution result;
  result.reserved = allocator_.reservations();
  auto current = intake_.signals(input.policy.boost);
  const auto& credits = intake_.credits();

  // Unicast sends take switch priority. A selected multicast then
  // protects its required downstream VCs from fresh allocations.
  event.unicast = switching_.advance(current.requests, credits, input.policy);
  Stalls offered{};
  for (size_t p = 0; p < directions; ++p) {
    offered[p] = event.unicast.crossings[p].has_value();
  }
  event.multicast = replication_.advance(current, credits, result.reserved, offered);
  result.switched = event.unicast.granted;
  result.replicated = event.multicast.done;
  event.completed = intake_.releases(current, result);
  event.channels = allocator_.advance(current.requests, event.completed, event.multicast.reserved,
                                      credits, input.policy, input.escape);
  result.allocated = event.channels.grants;
  event.launched = crossbar_.advance(current.heads, event.unicast.crossings, event.multicast.branches);
  for (size_t p = 0; p < directions; ++p) {
    if (event.launched[p]) {
      result.transmitted[p] = event.launched[p]->header.network;
    }
  }

  // Counters sample the previously registered outputs. Newly launched
  // traffic consumes downstream credits immediately on this edge.
  count(input.packets, event.completed);
  latch_.advance(event.launched);
  intake_.advance(input, result);
  return event;
}

} // namespace vortex::b2::noc
