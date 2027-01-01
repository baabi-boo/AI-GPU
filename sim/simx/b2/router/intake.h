// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "credits.h"

namespace vortex::b2::noc {

struct Arrivals {
  Compass<Link> packets;
  Compass<uint8_t> refunds{};
  Policy policy;
  bool escape = true;
};

struct Contenders {
  Grid<Link> heads;
  Grid<Demand> requests{};
  Compass<uint8_t> refunds{};

  bool busy() const;
};

struct Resolution {
  Grid<std::optional<Network>> allocated;
  Grid<bool> switched{};
  Grid<bool> replicated{};
  Grid<bool> reserved{};
  Compass<std::optional<Network>> transmitted;

  Grant grant(size_t port, size_t vc) const;
  uint8_t retirements(size_t port) const;
};

/// The input pipeline evaluates requests against the state visible
/// before an edge. A switch grant can release a reservation on that
/// edge, while the new head becomes visible only on the next cycle.
class Intake {
public:
  explicit Intake(const Location& location);

  void reset();
  Contenders signals(uint8_t boost) const;
  Grid<bool> releases(const Contenders& signals, const Resolution& resolution) const;
  void advance(const Arrivals& input, const Resolution& resolution);

  const Ingress& ingress(Direction direction) const;
  const Circuit& circuit(Direction direction, Network network) const;
  const RouteTally& routes(Direction direction) const;

  const Alarm& alarm() const {
    return watchdog_.state();
  }

  const CreditState& credits() const {
    return credits_.state();
  }

  bool busy() const;
  bool fault() const;

private:
  struct Port {
    Port(const Location& location, Direction source);

    void reset();
    void advance(const Fronts& heads, const Channels<Demand>& requests,
                 const Arrivals& input, const Alarm& alarm, const Resolution& resolution);

    size_t index;
    Ingress ingress;
    RouteUnit routes;
    Channels<Circuit> circuits;
  };

  Compass<Port> ports_;
  Credits credits_;
  Watchdog watchdog_;
};

} // namespace vortex::b2::noc
