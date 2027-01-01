// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "fields.h"

#include <optional>

namespace vortex::b2::noc {

constexpr size_t virtual_networks = 4;
constexpr size_t virtual_channels = 5;
constexpr size_t directions = 5;

enum class Network : uint8_t {
  request,
  snoop,
  response,
  data,
  escape
};

enum class Form : uint8_t {
  head,
  body,
  tail,
  single
};

enum class Route : uint8_t {
  xy,
  escape,
  multicast
};

enum class Direction : uint8_t {
  north,
  east,
  south,
  west,
  local
};

enum class Quality : uint8_t {
  low,
  normal,
  high,
  critical
};

struct Coordinate {
  uint8_t x = 0;
  uint8_t y = 0;
};

class Geometry {
public:
  explicit Geometry(uint32_t x = 2, uint32_t y = 2, uint32_t depth = 8);

  uint32_t x() const {
    return x_;
  }

  uint32_t y() const {
    return y_;
  }

  uint32_t size() const {
    return x_ * y_;
  }

  uint32_t depth() const {
    return depth_;
  }

  Coordinate point(uint32_t node) const;
  uint32_t index(Coordinate point) const;

private:
  uint32_t x_;
  uint32_t y_;
  uint32_t depth_;
};

struct Policy {
  std::array<uint8_t, 4> weight = {1, 2, 4, 8};
  uint8_t boost = 32;
  uint16_t starvation = 2048;
  bool strict = false;

  uint64_t pack() const;
};

struct Header {
  Form form = Form::head;
  Network network = Network::request;
  Quality quality = Quality::low;
  Route route = Route::xy;
  bool die = false;
  Coordinate source;
  Coordinate destination;
  uint8_t id = 0;
  uint8_t sequence = 0;
  bool multicast = false;
  uint16_t receivers = 0;
  uint8_t operation = 0;
  bool poison = false;
  uint8_t parity = 0;

  bool starts() const {
    return form == Form::head || form == Form::single;
  }

  bool ends() const {
    return form == Form::tail || form == Form::single;
  }

  /// The 61 protected bits before padding the low three bits.
  uint64_t body() const;
  static Header unpack(uint64_t body, uint8_t parity);
};

using Block = std::array<uint8_t, 64>;

struct Flit {
  Header header;
  Block payload{};
  uint8_t parity = 0;
};

using Link = std::optional<Flit>;
using Frame = Fields<590>;

/// Raw little-endian link capture with the valid bit at position 589.
Frame pack(const Link& link);
Link unpack(const Frame& frame);

} // namespace vortex::b2::noc
