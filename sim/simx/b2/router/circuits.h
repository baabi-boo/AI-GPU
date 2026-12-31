// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "ingress.h"

namespace vortex::b2::noc {

struct RouteTally {
  Channels<bool> illegal{};
  uint32_t paths = 0;
  uint32_t escapes = 0;
  uint32_t multicast = 0;
};

using Decisions = Channels<Routing>;

/// Compute one route per input queue. Only requested heads increment
/// the route monitors, regardless of later arbitration stalls.
class RouteUnit {
public:
  RouteUnit(const Location& location, Direction input);
  void reset();

  Decisions signals(const Fronts& heads, const Channels<bool>& required,
                    const Channels<bool>& promotions, bool escape) const;
  Decisions advance(const Fronts& heads, const Channels<bool>& required,
                    const Channels<bool>& promotions, bool escape);

  const RouteTally& stats() const {
    return stats_;
  }

private:
  Location location_;
  Direction input_;
  RouteTally stats_{};
};

enum class State : uint8_t {
  idle,
  routing,
  waiting,
  active,
  fork,
  drain
};

struct Utilization {
  uint32_t active = 0;
  uint32_t stalled = 0;
  uint32_t waiting = 0;
  uint32_t forwarded = 0;
};

struct Grant {
  std::optional<Network> allocate;
  bool switched = false;
  bool replicated = false;
  bool retired = false;

  bool progress() const {
    return switched || replicated || retired;
  }
};

struct Demand {
  State state = State::idle;
  bool valid = false;
  bool route = false;
  bool allocate = false;
  bool select = false;
  bool multicast = false;
  bool escape = false;
  bool fault = false;
  Direction output = Direction::local;
  Network channel = Network::request;
  uint8_t ports = 0;
  Quality quality = Quality::low;
  uint16_t age = 0;

  bool busy() const {
    return state != State::idle;
  }
};

/// Packet-level state retained across empty cycles in a wormhole.
/// The head pins the egress and identity until the tail releases it.
class Circuit {
public:
  explicit Circuit(Direction input, Network initial);

  void reset();
  Demand signals(const Link& head, bool promote, uint8_t boost) const;
  bool releases(const Link& head, const Grant& grant) const;
  void advance(const Link& head, const Routing& route, const Grant& grant,
               const Grid<bool>& reserved, bool promote);

  const Utilization& counters() const {
    return counters_;
  }

private:
  struct Binding {
    Direction port = Direction::local;
    Network channel = Network::request;
    uint8_t ports = 0;
    bool multicast = false;
    bool escape = false;
    Quality quality = Quality::low;
    uint8_t id = 0;
    Coordinate source;
    Coordinate destination;
    uint8_t count = 0;

    void initialize(const Assignment& route, const Header& header, bool fork);
    void release();
  };

  bool unlocked() const;
  State transition(const Link& head, const Routing& path, const Grant& grant,
                   const Grid<bool>& reserved, bool fork, bool release) const;
  bool fault(const Link& head, bool retired) const;
  void account(bool present, bool progress, bool release);

  Direction input_;
  Network initial_;
  State state_ = State::idle;
  Binding binding_;
  bool fault_ = false;
  uint16_t age_ = 0;
  Utilization counters_{};
};

} // namespace vortex::b2::noc
