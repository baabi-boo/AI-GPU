// SPDX-License-Identifier: Apache-2.0
#include "advisor.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

struct Minimal {
  bool horizontal;
  bool vertical;
  Direction x;
  Direction y;

  Minimal(Coordinate start, Coordinate end)
      : horizontal(start.x != end.x)
      , vertical(start.y != end.y)
      , x(end.x > start.x ? Direction::east : Direction::west)
      , y(end.y > start.y ? Direction::south : Direction::north) {}

  Direction first(bool escape) const {
    if (vertical && (escape || !horizontal)) {
      return y;
    }
    return horizontal ? x : Direction::local;
  }

  bool needs(Direction port) const {
    if (port == Direction::local) {
      return !vertical && !horizontal;
    }
    return (port == x && horizontal) || (port == y && vertical);
  }
};

bool xy_turn(Direction from, Direction to) {
  bool vertical = from == Direction::north || from == Direction::south;
  bool horizontal = to == Direction::east || to == Direction::west;
  return !vertical || !horizontal;
}

Direction lookahead(const Consultation& input, const Advice& result) {
  auto p = input.current;
  switch (result.output) {
  case Direction::north:
    --p.y;
    break;
  case Direction::east:
    ++p.x;
    break;
  case Direction::south:
    ++p.y;
    break;
  case Direction::west:
    --p.x;
    break;
  default:
    return Direction::local;
  }
  return Minimal(p, input.destination).first(result.mode == Route::escape);
}

Promotion reason(const Consultation& input, const Policy& policy, uint8_t pressure) {
  if (input.deadlock) {
    return Promotion::deadlock;
  }
  if (input.network == Network::escape) {
    return Promotion::escape;
  }
  auto limit = policy.starvation ? std::min<unsigned>(policy.starvation, 255) : 48u;
  if (input.age >= limit) {
    return Promotion::age;
  }
  bool starved = false;
  for (bool value : input.starvation) {
    starved |= value;
  }
  if (input.age >= (policy.boost ? policy.boost : 24) && (starved || pressure >= 200)) {
    return Promotion::starvation;
  }
  return Promotion::none;
}

void escape(Advice& result, Direction port) {
  result.channel = Network::escape;
  result.mode = Route::escape;
  result.output = port;
}

} // namespace

Advisor::Advisor(const Geometry& geometry)
    : geometry_(geometry) {}

void Advisor::reset() {
  damp_ = 0;
  advice_ = {};
  totals_ = {};
}

void Advisor::measure(const Consultation& input, const Location& site, Advice& result) const {
  auto lane = number(result.channel);
  auto depth = geometry_.depth();
  Channels<unsigned> scores{};
  Minimal targets(input.current, input.destination);
  for (size_t p = 0; p < directions; ++p) {
    auto port = static_cast<Direction>(p);
    auto next = site.step(port);
    bool allowed = port == Direction::local || (port != input.input && xy_turn(input.input, port));
    if (next && targets.needs(port) && allowed) {
      ++result.paths;
      result.permitted |= port_bit(port);
    }
    unsigned pressure = input.starvation[p] ? 64 : 0;
    if (next && port != Direction::local && input.hot[geometry_.index(*next)]) {
      pressure += 32;
    }
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto amount = input.credits[p][v];
      if (amount >= 32) {
        throw std::out_of_range("NoC advisor credit exceeds five bits");
      }
      unsigned deficit = depth > amount ? depth - amount : 0;
      scores[v] += 2 * deficit;
      if (input.busy[p][v]) {
        pressure += 16;
        scores[v] += 24;
      }
      if (lane == v) {
        pressure += deficit * 6;
        if (!amount) {
          pressure += 64;
        } else if (amount <= 2) {
          pressure += 24;
        }
      }
    }
    result.pressure[p] = std::min(pressure, 255u);
  }
  for (size_t v = 0; v < virtual_channels; ++v) {
    result.load[v] = std::min(scores[v], 255u);
  }
}

void Advisor::decide(const Consultation& input, const Policy& policy,
                     const Location& site, Advice& result) const {
  Minimal target(input.current, input.destination);
  auto normal = target.first(false);
  auto alternate = target.first(true);
  if (normal == Direction::local) {
    return;
  }

  result.output = site.step(normal) ? normal : Direction::local;
  result.reason = reason(input, policy, result.pressure[number(normal)]);
  if (result.reason != Promotion::none) {
    escape(result, site.step(alternate) ? alternate : normal);
    return;
  }
  if (!input.adaptive || !target.horizontal || !target.vertical) {
    if (!included(result.permitted, normal)) {
      result.reason = Promotion::blocked;
      escape(result, site.step(alternate) ? alternate : normal);
      result.legal = false;
    }
    return;
  }

  bool x_allowed = included(result.permitted, target.x);
  bool y_allowed = included(result.permitted, target.y);
  auto x = number(target.x);
  auto y = number(target.y);
  auto lane = number(result.channel);
  bool x_ready = x_allowed && input.credits[x][lane];
  bool y_ready = y_allowed && input.credits[y][lane];
  if (x_ready || y_ready) {
    // The hysteresis adder wraps at the 8-bit pressure width.
    auto margin = input.margin ? input.margin : (damp_ ? 8 : 16);
    auto cost = static_cast<uint8_t>(result.pressure[y] + margin);
    result.diverted = y_ready && (!x_ready || cost < result.pressure[x]);
    result.output = result.diverted ? target.y : target.x;
  } else if (x_allowed || y_allowed) {
    result.output = x_allowed ? target.x : target.y;
    result.diverted = !x_allowed;
  } else {
    result.reason = Promotion::blocked;
    if (input.credits[y][number(Network::escape)]) {
      escape(result, target.y);
    }
  }
  result.legal = xy_turn(input.input, result.output) || result.channel == Network::escape;
}

void Advisor::advance(const Consultation& input, const Policy& policy) {
  policy.pack();
  if (number(input.network) >= 8 || number(input.input) >= directions
      || input.destination.x >= 16 || input.destination.y >= 16) {
    throw std::out_of_range("invalid NoC route consultation");
  }
  Location site(geometry_, geometry_.index(input.current));
  Advice result;
  result.valid = input.valid;
  result.hops = distance(input.current, input.destination) & 15;
  if (number(input.network) < virtual_channels) {
    result.channel = input.network;
  }
  measure(input, site, result);
  decide(input, policy, site, result);
  result.next = lookahead(input, result);
  result.promote = result.valid && result.channel == Network::escape;
  advice_ = result;
  if (result.valid) {
    ++totals_.decisions;
    ++totals_.selected[number(result.output)];
    ++totals_.reasons[static_cast<size_t>(result.reason)];
    totals_.promotions += result.promote;
    totals_.blocked += result.reason == Promotion::blocked;
    if (result.diverted) {
      ++totals_.diverted;
      damp_ = 2;
    } else if (damp_) {
      --damp_;
    }
  }
}

} // namespace vortex::b2::noc
