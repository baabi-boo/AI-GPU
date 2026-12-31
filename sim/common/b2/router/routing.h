// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/noc/flit.h"

namespace vortex::b2::noc {

template <typename T>
using Channels = std::array<T, virtual_channels>;

template <typename T>
using Compass = std::array<T, directions>;

template <typename T>
using Grid = Compass<Channels<T>>;

using Fronts = Channels<Link>;

constexpr uint8_t number(Network network) {
  return static_cast<uint8_t>(network);
}

constexpr uint8_t number(Direction direction) {
  return static_cast<uint8_t>(direction);
}

constexpr uint8_t port_bit(Direction direction) {
  if (number(direction) >= directions) {
    throw std::out_of_range("invalid router port");
  }
  return 1u << number(direction);
}

constexpr bool included(uint8_t mask, Direction direction) {
  return (mask & port_bit(direction)) != 0;
}

constexpr bool branches(uint16_t mask) {
  return (mask & (mask - 1)) != 0;
}

constexpr bool operator==(Coordinate a, Coordinate b) {
  return a.x == b.x && a.y == b.y;
}

constexpr bool operator!=(Coordinate a, Coordinate b) {
  return !(a == b);
}

Direction opposite(Direction direction);
uint32_t distance(Coordinate source, Coordinate destination);

struct Partition {
  uint8_t ports = 0;
  Compass<uint16_t> children{};
};

/// A route assignment is the stable part of a path that the channel
/// tracker can retain after the packet head has left the queue.
struct Assignment {
  Direction output = Direction::local;
  Network channel = Network::request;
  bool escape = false;
  uint8_t ports = 0;
  Coordinate next;

  uint32_t pack() const;
  static Assignment unpack(uint32_t value);
};

struct Routing {
  Assignment assignment;
  bool valid = false;
  bool legal = true;
  uint8_t distance = 0;
  Direction lookahead = Direction::local;
  uint16_t child = 0;
};

/// One router's geometry. Its multicast split masks depend on location
/// alone, so any new destination set needs five intersections.
class Location {
public:
  Location(const Geometry& geometry, uint32_t node);

  const Geometry& geometry() const {
    return geometry_;
  }

  Coordinate here() const {
    return here_;
  }

  std::optional<Coordinate> step(Direction direction) const;
  Partition split(uint16_t targets) const;
  Routing route(Direction input, const Header& header, bool escape_enabled, bool promote) const;

private:
  Geometry geometry_;
  Coordinate here_;
  Compass<uint16_t> targets_{};
};

/// A branch carrying a singleton target becomes a unicast. The
/// payload still carries the original coherence recipient set.
Header child_header(const Header& header, Network network,
                    const std::optional<uint16_t>& child, uint32_t width);

} // namespace vortex::b2::noc
