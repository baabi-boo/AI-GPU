// SPDX-License-Identifier: Apache-2.0
#include "intake.h"

namespace vortex::b2::noc {

bool Contenders::busy() const {
  for (size_t p = 0; p < directions; ++p) {
    if (refunds[p]) {
      return true;
    }
    for (const auto& demand : requests[p]) {
      if (demand.valid || demand.busy()) {
        return true;
      }
    }
  }
  return false;
}

Grant Resolution::grant(size_t port, size_t vc) const {
  Grant result;
  result.allocate = allocated.at(port).at(vc);
  result.switched = switched[port][vc];
  result.replicated = replicated[port][vc];
  result.retired = result.switched || result.replicated;
  return result;
}

uint8_t Resolution::retirements(size_t port) const {
  uint8_t mask = 0;
  for (size_t i = 0; i < virtual_channels; ++i) {
    if (switched.at(port)[i] || replicated[port][i]) {
      mask |= 1u << i;
    }
  }
  return mask;
}

Intake::Port::Port(const Location& location, Direction source)
    : index(number(source))
    , ingress(location.geometry(), source)
    , routes(location, source)
    , circuits{{Circuit(source, Network::request),
                Circuit(source, Network::snoop),
                Circuit(source, Network::response),
                Circuit(source, Network::data),
                Circuit(source, Network::escape)}} {}

void Intake::Port::reset() {
  ingress.reset();
  routes.reset();
  for (auto& circuit : circuits) {
    circuit.reset();
  }
}

void Intake::Port::advance(const Fronts& heads, const Channels<Demand>& requests,
                           const Arrivals& input, const Alarm& alarm, const Resolution& resolution) {
  Channels<bool> required{};
  Channels<bool> promote{};
  for (size_t i = 0; i < virtual_channels; ++i) {
    required[i] = requests[i].route;
    promote[i] = alarm.promoted(index, i);
  }
  auto decisions = routes.advance(heads, required, promote, input.escape);
  for (size_t i = 0; i < virtual_channels; ++i) {
    circuits[i].advance(heads[i], decisions[i], resolution.grant(index, i),
                        resolution.reserved, promote[i]);
  }
  ingress.advance(input.packets[index], resolution.retirements(index));
}

Intake::Intake(const Location& location)
    : ports_{{Port(location, Direction::north),
              Port(location, Direction::east),
              Port(location, Direction::south),
              Port(location, Direction::west),
              Port(location, Direction::local)}}
    , credits_(location.geometry()) {}

void Intake::reset() {
  for (auto& port : ports_) {
    port.reset();
  }
  credits_.reset();
  watchdog_.reset();
}

const Ingress& Intake::ingress(Direction direction) const {
  return ports_.at(number(direction)).ingress;
}

const Circuit& Intake::circuit(Direction direction, Network network) const {
  return ports_.at(number(direction)).circuits.at(number(network));
}

const RouteTally& Intake::routes(Direction direction) const {
  return ports_.at(number(direction)).routes.stats();
}

Contenders Intake::signals(uint8_t boost) const {
  Contenders result;
  for (size_t p = 0; p < directions; ++p) {
    auto& port = ports_[p];
    result.heads[p] = port.ingress.heads();
    result.refunds[p] = port.ingress.returns();
    for (size_t v = 0; v < virtual_channels; ++v) {
      bool promote = alarm().promoted(p, v);
      result.requests[p][v] = port.circuits[v].signals(result.heads[p][v], promote, boost);
    }
  }
  return result;
}

Grid<bool> Intake::releases(const Contenders& signals, const Resolution& resolution) const {
  Grid<bool> result{};
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto grant = resolution.grant(p, v);
      result[p][v] = ports_[p].circuits[v].releases(signals.heads[p][v], grant);
    }
  }
  return result;
}

bool Intake::busy() const {
  if (!credits().balanced) {
    return true;
  }
  for (auto& port : ports_) {
    if (port.ingress.busy()) {
      return true;
    }
  }
  return signals(0).busy();
}

bool Intake::fault() const {
  auto signals_now = signals(0);
  for (size_t p = 0; p < directions; ++p) {
    auto queues = ports_[p].ingress.signals();
    for (size_t v = 0; v < virtual_channels; ++v) {
      const auto& lane = queues.status[v];
      if (lane.overflow || lane.underflow || lane.framing || lane.sequence || lane.length
          || lane.integrity.header || lane.integrity.uncorrectable || credits().pools[p][v].fault
          || signals_now.requests[p][v].fault || ports_[p].routes.stats().illegal[v]) {
        return true;
      }
    }
  }
  return false;
}

void Intake::advance(const Arrivals& input, const Resolution& resolution) {
  // Reject out-of-width values before modifying any lane. In-range
  // protocol violations go through the ordinary sticky diagnostics.
  input.policy.pack();
  for (size_t p = 0; p < directions; ++p) {
    if (input.packets[p]) {
      input.packets[p]->header.body();
    }
    for (const auto& choice : resolution.allocated[p]) {
      if (choice && number(*choice) >= 8) {
        throw std::out_of_range("virtual channel grant exceeds three bits");
      }
    }
  }
  Transfers traffic{resolution.transmitted, input.refunds};
  auto before = credits_.signals(traffic);
  auto current = signals(input.policy.boost);
  for (size_t p = 0; p < directions; ++p) {
    ports_[p].advance(current.heads[p], current.requests[p], input, alarm(), resolution);
  }
  watchdog_.advance(current.requests, before, resolution.reserved, input.escape, input.policy.starvation);
  credits_.advance(traffic);
}

} // namespace vortex::b2::noc
