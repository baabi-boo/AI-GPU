// SPDX-License-Identifier: Apache-2.0
#include "routing.h"
#include "b2/noc/protection.h"

namespace vortex::b2::noc {

namespace {

bool horizontal(Direction direction) {
  return direction == Direction::east || direction == Direction::west;
}

Direction select(Coordinate origin, Coordinate target, bool y_first) {
  if (origin.x != target.x && (!y_first || origin.y == target.y)) {
    return origin.x < target.x ? Direction::east : Direction::west;
  }
  if (origin.y != target.y) {
    return origin.y < target.y ? Direction::south : Direction::north;
  }
  return Direction::local;
}

bool legal(Direction from, Direction to, bool y_first) {
  if (from == Direction::local || to == Direction::local) {
    return true;
  }
  if (from == to) {
    return false;
  }
  if (y_first) {
    return !horizontal(from) || horizontal(to);
  }
  return horizontal(from) || !horizontal(to);
}

Direction first(uint8_t ports) {
  if (included(ports, Direction::local)) {
    return Direction::local;
  }
  for (uint8_t p = 0; p < directions; ++p) {
    if ((ports >> p) & 1) {
      return static_cast<Direction>(p);
    }
  }
  throw std::logic_error("empty multicast partition");
}

} // namespace

Direction opposite(Direction direction) {
  if (direction == Direction::local) {
    return direction;
  }
  if (number(direction) >= directions) {
    throw std::out_of_range("invalid router port");
  }
  return static_cast<Direction>(number(direction) ^ 2);
}

uint32_t distance(Coordinate source, Coordinate destination) {
  auto dx = source.x > destination.x ? source.x - destination.x : destination.x - source.x;
  auto dy = source.y > destination.y ? source.y - destination.y : destination.y - source.y;
  return dx + dy;
}

uint32_t Assignment::pack() const {
  Fields<21> result;
  result.put(0, 4, next.y);
  result.put(4, 4, next.x);
  result.put(8, 5, ports);
  result.put(13, 1, output == Direction::local);
  result.put(14, 1, escape);
  result.put(15, 3, number(channel));
  result.put(18, 3, number(output));
  return result.words()[0];
}

Assignment Assignment::unpack(uint32_t value) {
  Fields<21> bits({value});
  Assignment result;
  result.next.y = bits.get(0, 4);
  result.next.x = bits.get(4, 4);
  result.ports = bits.get(8, 5);
  result.escape = bits.get(14, 1);
  result.channel = static_cast<Network>(bits.get(15, 3));
  result.output = static_cast<Direction>(bits.get(18, 3));
  if ((result.output == Direction::local) != bool(bits.get(13, 1))) {
    throw std::invalid_argument("router local flag disagrees with selected direction");
  }
  return result;
}

Location::Location(const Geometry& geometry, uint32_t node)
    : geometry_(geometry)
    , here_(geometry.point(node)) {
  for (uint32_t i = 0; i < geometry_.size(); ++i) {
    auto direction = select(here_, geometry_.point(i), false);
    targets_[number(direction)] |= 1u << i;
  }
}

std::optional<Coordinate> Location::step(Direction direction) const {
  Coordinate next = here_;
  switch (direction) {
  case Direction::north:
    if (!next.y) {
      return {};
    }
    --next.y;
    break;
  case Direction::east:
    if (++next.x == geometry_.x()) {
      return {};
    }
    break;
  case Direction::south:
    if (++next.y == geometry_.y()) {
      return {};
    }
    break;
  case Direction::west:
    if (!next.x) {
      return {};
    }
    --next.x;
    break;
  case Direction::local:
    break;
  default:
    throw std::out_of_range("invalid router port");
  }
  return next;
}

Partition Location::split(uint16_t targets) const {
  Partition result;
  for (size_t p = 0; p < directions; ++p) {
    auto children = targets_[p] & targets;
    if (children) {
      result.ports |= 1u << p;
      result.children[p] = children;
    }
  }
  return result;
}

Routing Location::route(Direction input, const Header& header, bool escape_enabled, bool promote) const {
  if (number(input) >= directions || header.destination.x >= 16 || header.destination.y >= 16) {
    throw std::out_of_range("invalid input to NoC routing");
  }
  Routing result;
  auto& route = result.assignment;
  result.valid = number(header.network) < virtual_channels;
  route.escape = escape_enabled && (header.network == Network::escape
                                || header.route == Route::escape || promote);
  // A packet arriving from an X edge has already consumed the
  // Y-to-X turn. Continue the X dimension if one hop remains.
  bool y_first = route.escape && !horizontal(input);
  if (route.escape) {
    route.channel = Network::escape;
  } else if (result.valid && header.network != Network::escape) {
    route.channel = header.network;
  }
  if (!route.escape && header.multicast && header.route == Route::multicast) {
    auto partition = split(header.receivers);
    if (partition.ports) {
      route.output = first(partition.ports);
      route.ports = partition.ports;
      if (branches(route.ports)) {
        result.child = partition.children[number(route.output)];
      }
    }
  }
  if (!route.ports) {
    auto candidate = select(here_, header.destination, y_first);
    route.output = step(candidate) ? candidate : Direction::local;
    route.ports = port_bit(route.output);
  }
  route.next = step(route.output).value();
  result.legal = legal(input, route.output, y_first);
  result.distance = distance(here_, header.destination);
  if (route.output != Direction::local) {
    result.lookahead = select(route.next, header.destination, y_first);
  }
  return result;
}

Header child_header(const Header& header, Network network,
                    const std::optional<uint16_t>& child, uint32_t width) {
  if (!width || width > 4) {
    throw std::invalid_argument("invalid NoC mesh width");
  }
  Header result = header;
  result.network = network;
  if (child) {
    result.receivers = *child;
    result.multicast = branches(*child);
    result.route = result.multicast ? Route::multicast : Route::xy;
    if (*child && !result.multicast) {
      uint8_t node = 0;
      while (!((*child >> node) & 1)) {
        ++node;
      }
      result.destination.x = node % width;
      result.destination.y = node / width;
    }
  }
  if (network == Network::escape) {
    result.route = Route::escape;
  }
  result.parity = parity(result.body() << 3);
  return result;
}

} // namespace vortex::b2::noc
