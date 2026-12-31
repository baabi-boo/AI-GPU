// SPDX-License-Identifier: Apache-2.0
#include "circuits.h"

namespace vortex::b2::noc {

namespace {

bool any_busy(const Grid<bool>& reserved, uint8_t ports, Network network) {
  size_t channel = number(network) < virtual_channels ? number(network) : 0;
  for (size_t p = 0; p < directions; ++p) {
    if (((ports >> p) & 1) && reserved[p][channel]) {
      return true;
    }
  }
  return false;
}

Quality raised(Quality base) {
  if (base == Quality::critical) {
    return base;
  }
  return static_cast<Quality>(static_cast<uint8_t>(base) + 1);
}

} // namespace

RouteUnit::RouteUnit(const Location& location, Direction input)
    : location_(location)
    , input_(input) {
  if (number(input) >= directions) {
    throw std::invalid_argument("invalid NoC routing input");
  }
}

void RouteUnit::reset() {
  stats_ = {};
}

Decisions RouteUnit::signals(const Fronts& heads, const Channels<bool>& required,
                             const Channels<bool>& promotions, bool escape) const {
  Decisions result;
  Header empty;
  for (size_t i = 0; i < virtual_channels; ++i) {
    const auto& header = heads[i] ? heads[i]->header : empty;
    result[i] = location_.route(input_, header, escape, promotions[i]);
    result[i].valid &= heads[i] && required[i];
  }
  return result;
}

Decisions RouteUnit::advance(const Fronts& heads, const Channels<bool>& required,
                             const Channels<bool>& promotions, bool escape) {
  auto decisions = signals(heads, required, promotions, escape);
  for (size_t i = 0; i < virtual_channels; ++i) {
    const auto& path = decisions[i];
    if (path.valid && heads[i]->header.starts()) {
      ++stats_.paths;
      stats_.escapes += path.assignment.escape;
      stats_.multicast += branches(path.assignment.ports);
      stats_.illegal[i] |= !path.legal;
    }
  }
  return decisions;
}

Circuit::Circuit(Direction input, Network initial)
    : input_(input)
    , initial_(initial) {
  if (number(input) >= directions || number(initial) >= virtual_channels) {
    throw std::invalid_argument("invalid NoC circuit");
  }
  reset();
}

void Circuit::reset() {
  state_ = State::idle;
  binding_ = {};
  binding_.channel = initial_;
  fault_ = false;
  age_ = 0;
  counters_ = {};
}

void Circuit::Binding::initialize(const Assignment& route, const Header& header, bool fork) {
  port = route.output;
  channel = route.channel;
  ports = route.ports;
  multicast = fork;
  escape = route.escape || header.network == Network::escape;
  quality = header.quality;
  id = header.id;
  source = header.source;
  destination = header.destination;
  count = 0;
}

void Circuit::Binding::release() {
  // Retain the last selected channel, port and priority through drain.
  multicast = false;
  escape = false;
  ports = 0;
  id = 0;
  source = {};
  destination = {};
  count = 0;
}

bool Circuit::unlocked() const {
  return state_ == State::idle || state_ == State::routing || state_ == State::drain;
}

Demand Circuit::signals(const Link& head, bool promote, uint8_t boost) const {
  Demand result;
  result.state = state_;
  result.valid = head.has_value();
  result.route = head && (state_ == State::routing || (unlocked() && head->header.starts()));
  result.allocate = state_ == State::waiting && head && !binding_.multicast;
  result.select = state_ == State::active && head;
  result.multicast = state_ == State::fork || (state_ != State::idle && binding_.multicast);
  result.escape = binding_.escape;
  result.fault = fault_;
  result.output = binding_.port;
  result.channel = binding_.channel;
  result.ports = binding_.ports;
  result.quality = binding_.quality;
  if (unlocked()) {
    result.quality = head ? head->header.quality : Quality::low;
  }
  if (binding_.escape || (promote && state_ == State::waiting && !binding_.multicast)) {
    result.quality = Quality::critical;
  } else if (boost && age_ >= boost) {
    result.quality = raised(result.quality);
  }
  result.age = age_;
  return result;
}

bool Circuit::releases(const Link& head, const Grant& grant) const {
  if (!head || !head->header.ends()) {
    return false;
  }
  return (state_ == State::active && grant.retired)
      || (state_ == State::fork && grant.replicated);
}

State Circuit::transition(const Link& head, const Routing& path, const Grant& grant,
                          const Grid<bool>& reserved, bool fork, bool release) const {
  if (release) {
    return State::drain;
  }
  if (unlocked()) {
    if (!head || (state_ != State::routing && !head->header.starts())) {
      return State::idle;
    }
    if (!path.valid) {
      return State::routing;
    }
    auto& route = path.assignment;
    if (fork && !any_busy(reserved, route.ports, route.channel)) {
      return State::fork;
    }
    return State::waiting;
  }
  if (state_ == State::waiting) {
    if (!head) {
      return State::idle;
    }
    if (binding_.multicast) {
      if (!any_busy(reserved, binding_.ports, binding_.channel)) {
        return State::fork;
      }
    } else if (grant.allocate) {
      return State::active;
    }
  }
  return state_;
}

bool Circuit::fault(const Link& head, bool retired) const {
  if (state_ != State::active && state_ != State::fork) {
    return false;
  }
  if (retired && binding_.count >= max_packet) {
    return true;
  }
  if (input_ != Direction::local && !binding_.multicast && input_ == binding_.port) {
    return true;
  }
  if (!head) {
    return false;
  }
  const auto& header = head->header;
  if (header.starts()) {
    return binding_.count != 0;
  }
  return header.id != binding_.id || header.source != binding_.source
      || header.destination != binding_.destination;
}

void Circuit::account(bool present, bool progress, bool release) {
  counters_.active += state_ != State::idle;
  counters_.waiting += state_ == State::waiting;
  counters_.forwarded += release;
  if (!present || progress || unlocked()) {
    age_ = 0;
  } else {
    ++counters_.stalled;
    if (age_ < 4095) {
      ++age_;
    }
  }
}

void Circuit::advance(const Link& head, const Routing& route, const Grant& grant,
                      const Grid<bool>& reserved, bool promote) {
  auto& choice = route.assignment;
  bool fork = head && head->header.multicast && head->header.route == Route::multicast
           && branches(choice.ports);
  bool release = releases(head, grant);
  auto next = transition(head, route, grant, reserved, fork, release);
  fault_ |= fault(head, grant.retired);
  account(head.has_value(), grant.progress(), release);
  uint8_t count = binding_.count;
  if (unlocked() && head && head->header.starts() && route.valid) {
    binding_.initialize(choice, head->header, fork);
  }
  if (state_ == State::waiting && !binding_.multicast) {
    if (grant.allocate) {
      binding_.channel = *grant.allocate;
    } else if (promote) {
      binding_.channel = Network::escape;
      binding_.escape = true;
    }
  }
  if (release) {
    binding_.release();
  } else if (grant.retired && count < max_packet) {
    binding_.count = count + 1;
  }
  state_ = next;
}

} // namespace vortex::b2::noc
