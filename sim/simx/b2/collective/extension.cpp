// SPDX-License-Identifier: Apache-2.0
#include "extension.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

AgeRequests lanes(const Grid<bool>& busy, const Link& observed) {
  AgeRequests requests;
  requests.active = flatten(busy);
  for (size_t i = 0; i < lane_count; ++i) {
    const auto channel = static_cast<Network>(i % virtual_channels);
    bool priority = observed && observed->header.network == channel
                 && observed->header.quality == Quality::critical;
    if (channel == Network::escape || priority) {
      requests.boost |= 1u << i;
    }
    requests.weights[i] = channel == Network::escape ? 3 : (channel == Network::response ? 2 : 1);
  }
  return requests;
}

bool any_busy(const Channels<bool>& port) {
  return std::any_of(port.begin(), port.end(), [](bool bit) { return bit; });
}

} // namespace

Extension::Extension(const Geometry& geometry, const Policy& policy)
    : geometry_(geometry)
    , collectives_(geometry)
    , reorder_(geometry)
    , trace_(geometry)
    , advisor_(geometry)
    , shaper_(geometry, policy)
    , congestion_(geometry) {}

void Extension::reset(const Policy& policy) {
  shaper_.reset(policy);
  collectives_.reset();
  reorder_.reset();
  trace_.reset();
  advisor_.reset();
  ages_.reset();
  congestion_.reset();
}

Extension::Sample Extension::prepare(const ExtensionInput& input) const {
  input.policy.pack();
  if (input.trace.address >= trace_.depth() || input.trace.rewind) {
    throw std::out_of_range("invalid extension trace access");
  }
  Sample sample;
  sample.tree.die = input.die;
  sample.tree.ready = input.collective_ready;
  sample.tree.network = input.observed;
  if (input.configure) {
    auto command = *input.configure;
    command.depth = 2;
    command.timeout = input.policy.starvation;
    command.validate();
    sample.tree.configure = command;
  }
  sample.decision.collective = collectives_.observes(input.observed);
  sample.order.enabled = input.reorder;
  sample.order.skip = true;
  sample.order.timeout = input.policy.starvation;
  sample.order.flush = input.flush;
  sample.decision.order = reorder_.inspect(input.observed, input.reorder_ready, sample.order);

  sample.shaping.enabled = input.shaping;
  sample.shaping.strict = input.policy.strict;
  sample.shaping.backoff = congestion_.state().severity;
  sample.shaping.alert = 16;
  if (input.rate) {
    if (input.rate->quality > Quality::critical) {
      throw std::out_of_range("invalid extension rate class");
    }
    sample.shaping.update = Rate{input.rate->quality, input.rate->committed, input.rate->peak};
  }

  bool starved = false;
  for (uint32_t n = 0; n < geometry_.size(); ++n) {
    const auto& event = input.activity[n];
    if (event.quality > Quality::critical) {
      throw std::out_of_range("invalid extension injection class");
    }
    starved |= event.starvation;
    sample.activity[n] = event;
    sample.activity[n].active = by_network(event.busy);
    sample.attempts[n] = Attempt{event.quality, 1, event.injected, shaper_.output(n).allowed};
  }

  auto& query = sample.query;
  query.current = input.current;
  query.destination = input.destination;
  query.busy = input.activity[geometry_.index(input.current)].busy;
  query.valid = input.observed.has_value();
  query.network = input.observed ? input.observed->header.network : Network::request;
  query.credits = input.credits;
  query.input = input.input;
  query.hot = congestion_.state().throttle;
  query.adaptive = input.adaptive;
  query.deadlock = input.deadlock;
  query.margin = 16;
  for (size_t p = 0; p < directions; ++p) {
    query.starvation[p] = starved && any_busy(query.busy[p]);
  }
  sample.requests = lanes(query.busy, input.observed);
  sample.priority = AgePolicy{input.policy.boost, 8, input.policy.strict};
  sample.decision.award = ages_.signals(sample.requests, sample.priority);
  query.age = static_cast<uint8_t>(sample.decision.award.oldest);
  return sample;
}

ExtensionDecision Extension::signals(const ExtensionInput& input) const {
  return prepare(input).decision;
}

void Extension::capture(const ExtensionInput& input) {
  Observation watched;
  const auto& output = collectives_.output();
  watched.flit = output.valid ? output.held : input.observed;
  watched.error = input.error;
  watched.deadlock = input.deadlock;
  watched.congestion = congestion_.state().severity;
  CapturePolicy policy;
  policy.enabled = input.capture;
  policy.freeze_on_wrap = input.freeze;
  policy.filter.networks = (1u << virtual_channels) - 1;
  policy.follow = 8;
  trace_.advance(watched, policy, input.trace);
}

ExtensionDecision Extension::advance(const ExtensionInput& input) {
  const auto sample = prepare(input);
  // Validate the remaining route and credit fields before committing
  // any other consumer. Capture still samples the held collective.
  advisor_.advance(sample.query, input.policy);
  capture(input);
  collectives_.advance(sample.tree);
  reorder_.advance(input.observed, input.reorder_ready, sample.order);
  shaper_.advance(sample.attempts, sample.shaping);
  ages_.advance(sample.requests, sample.priority, input.acknowledge);
  congestion_.advance(sample.activity, input.deadlock, input.marking);
  return sample.decision;
}

uint8_t Extension::throttle(uint32_t node) const {
  const auto& permission = shaper_.output(node);
  bool pending = congestion_.state().throttle[node] || permission.alert;
  uint8_t mask = pending ? 7 : 0;
  for (size_t i = 0; i < permission.throttle.size(); ++i) {
    mask |= permission.throttle[i] << i;
  }
  return mask;
}

Performance Extension::performance() const {
  const auto& tree = collectives_.counters();
  const auto& order = reorder_.counters();
  const auto& rate = shaper_.counters();
  const auto& advice = advisor_.counters();
  const auto& age = ages_.counters();
  const auto& load = congestion_.counters();
  const auto& trace = trace_.counters();
  auto flags = collectives_.flags();
  bool fault = flags.error || flags.timeout || reorder_.state().duplicate || reorder_.state().stale;
  for (uint32_t n = 0; n < geometry_.size(); ++n) {
    fault |= reorder_.stream(n).fault;
  }

  // This bus mixes counters and live indicators. Its fields are
  // useful for differential checks but are not packet accounting.
  Performance result;
  result.injected = tree.arrivals + rate.green[0] + rate.yellow[0] + rate.periods + rate.consumed;
  result.ejected = order.retired + order.skip_edges + order.poison + order.bypass;
  result.routed = advice.decisions + advice.diverted + age.grants + advice.selected[0];
  result.stalls = load.throttled + rate.backoff + rate.empty[0]
                + rate.red[0] + rate.red[1] + rate.denied[0];
  result.allocation_conflicts = advice.blocked + age.escalated + age.longest + age.preemptions;
  result.switch_conflicts = order.buffered + order.dropped + order.bursts + load.marks
                          + load.escalations + load.oscillations + load.duration[2] + load.severe[0];
  result.branches = tree.operations + tree.barriers + tree.histogram[1] + age.histogram[3];
  result.correctable = trace.captures + trace.network[0] + trace.dropped + trace.errors;
  result.uncorrectable = unsigned(fault) + unsigned(tree.nan != 0) + tree.ecc;
  result.watchdog = advice.promotions + advice.reasons[1] + tree.timeouts + trace.deadlocks;
  return result;
}

} // namespace vortex::b2::noc
