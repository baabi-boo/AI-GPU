// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/monitor/sample.h"

namespace vortex::b2::noc {

enum class Promotion : uint8_t {
  none,
  deadlock,
  age,
  starvation,
  blocked,
  escape
};

struct Consultation {
  bool valid = false;
  Coordinate current;
  Coordinate destination;
  Direction input = Direction::local;
  Network network = Network::request;
  uint8_t age = 0;
  Grid<uint8_t> credits{};
  Grid<bool> busy{};
  Compass<bool> starvation{};
  Nodes<bool> hot{};
  bool deadlock = false;
  bool adaptive = true;
  uint8_t margin = 0;
};

struct Advice {
  bool valid = false;
  Direction output = Direction::local;
  Direction next = Direction::local;
  Network channel = Network::request;
  Route mode = Route::xy;
  Promotion reason = Promotion::none;
  bool promote = false;
  bool legal = true;
  bool diverted = false;
  uint8_t hops = 0;
  uint8_t paths = 0;
  uint8_t permitted = 0;
  Compass<uint8_t> pressure{};
  Channels<uint8_t> load{};
};

struct AdviceTotals {
  Compass<uint32_t> selected{};
  std::array<uint32_t, 6> reasons{};
  uint32_t decisions = 0;
  uint32_t diverted = 0;
  uint32_t promotions = 0;
  uint32_t blocked = 0;
};

/// Registered routing recommendation from a pressure snapshot.
/// Ordinary XY legality and escape selection are separate decisions.
/// The advisor neither consumes credits nor reserves any output.
class Advisor {
public:
  explicit Advisor(const Geometry& geometry);

  void reset();
  void advance(const Consultation& input, const Policy& policy);

  const Advice& output() const {
    return advice_;
  }

  const AdviceTotals& counters() const {
    return totals_;
  }

private:
  void measure(const Consultation& input, const Location& site, Advice& result) const;
  void decide(const Consultation& input, const Policy& policy,
              const Location& site, Advice& result) const;

  Geometry geometry_;
  uint8_t damp_ = 0;
  Advice advice_;
  AdviceTotals totals_;
};

} // namespace vortex::b2::noc
