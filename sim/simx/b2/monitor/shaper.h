// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "congestion.h"

namespace vortex::b2::noc {

enum class Color : uint8_t {
  green,
  yellow,
  red
};

struct Rate {
  Quality quality = Quality::low;
  uint8_t committed = 0;
  uint8_t peak = 0;
  uint16_t normal_cap = 0;
  uint16_t burst_cap = 0;
  uint8_t period = 0;
};

struct Shaping {
  bool enabled = true;
  bool strict = false;
  Severity backoff = Severity::clear;
  uint8_t alert = 0;
  std::optional<Rate> update;
};

struct Attempt {
  Quality quality = Quality::normal;
  uint8_t cost = 1;
  bool valid = false;
  bool acknowledge = false;
};

struct Tokens {
  uint16_t normal = 0;
  uint16_t burst = 0;
  uint8_t debt = 0;
};

struct Permission {
  Classes<bool> throttle{};
  bool allowed = true;
  Color color = Color::green;
  bool alert = false;
};

struct RateTotals {
  Nodes<uint8_t> peak_debt{};
  Nodes<uint32_t> denied{};
  Classes<uint16_t> low_water{};
  Classes<uint32_t> green{};
  Classes<uint32_t> yellow{};
  Classes<uint32_t> red{};
  Classes<uint32_t> empty{};
  uint32_t periods = 0;
  uint32_t backoff = 0;
  uint32_t consumed = 0;
  uint32_t updates = 0;
};

/// Two rates per service class and independent 12-bit balances per
/// node. Advice is registered. Charging uses current eligibility and
/// the supplied acknowledgement, which can be a prior grant.
class Shaper {
public:
  explicit Shaper(const Geometry& geometry, const Policy& policy = {});

  void reset(const Policy& policy = {});
  void advance(const Nodes<Attempt>& traffic, const Shaping& config);

  const Tokens& balance(uint32_t node, Quality quality) const;
  const Permission& output(uint32_t node) const;

  const RateTotals& counters() const {
    return totals_;
  }

private:
  struct Epoch {
    Classes<bool> green{};
    Classes<bool> yellow{};
    Classes<bool> red{};
    Classes<bool> empty{};
    bool refill = false;
  };

  void validate(const Nodes<Attempt>& traffic, const Shaping& config) const;
  void configure(const Rate& update);
  void inspect(uint32_t node, const Attempt& input, const Shaping& config, Epoch& events);
  void refill(uint32_t node, Severity backoff);
  void debit(uint32_t node, const Attempt& input);

  uint32_t nodes_;
  Nodes<Classes<Tokens>> tokens_{};
  Nodes<Permission> decisions_{};
  Classes<Rate> rates_{};
  uint8_t period_ = 8;
  uint8_t timer_ = 0;
  RateTotals totals_;
};

} // namespace vortex::b2::noc
