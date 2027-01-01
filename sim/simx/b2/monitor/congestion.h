// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/monitor/sample.h"

namespace vortex::b2::noc {

enum class Severity : uint8_t {
  clear,
  elevated,
  severe,
  critical
};

struct Levels {
  uint8_t warn_high = 64;
  uint8_t warn_low = 40;
  uint8_t severe_high = 128;
  uint8_t severe_low = 96;
  uint8_t critical_high = 192;
  uint8_t critical_low = 152;

  Levels effective() const;
};

struct Pressure {
  uint8_t current = 0;
  uint8_t peak = 0;
};

struct CongestionState {
  Channels<Severity> channel{};
  Channels<Pressure> network{};
  Nodes<Pressure> nodes{};
  Nodes<bool> throttle{};
  Severity severity = Severity::clear;
  int16_t imbalance = 0;
  int16_t peak_imbalance = 0;
  uint8_t average = 0;
  int8_t slope = 0;
  uint8_t duty = 16;
};

struct CongestionTotals {
  Classes<uint32_t> duration{};
  Channels<uint32_t> severe{};
  Nodes<uint32_t> inhibited{};
  uint32_t marks = 0;
  uint32_t escalations = 0;
  uint32_t oscillations = 0;
  uint32_t throttled = 0;
};

/// Hysteretic congestion, bounded-window injection imbalance and
/// phased pacing. Decisions for a given edge use the duty registered
/// before it, even if this edge also reloads the pacing controls.
class Congestion {
public:
  explicit Congestion(const Geometry& geometry, unsigned window = 16);

  void reset();
  void advance(const ActivityMap& activity, bool deadlock, bool enabled = true,
               const Levels& thresholds = {});

  const CongestionState& state() const {
    return state_;
  }

  const CongestionTotals& counters() const {
    return totals_;
  }

private:
  void measure(const ActivityMap& activity, const Levels& thresholds,
               bool deadlock, bool enabled);
  void pace(const ActivityMap& activity, uint8_t severe, bool enabled);

  uint32_t nodes_;
  unsigned window_;
  unsigned index_ = 0;
  std::array<int8_t, 32> history_{};
  uint8_t phase_ = 0;
  uint8_t cooldown_ = 0;
  Severity older_ = Severity::clear;
  CongestionState state_;
  CongestionTotals totals_;
};

} // namespace vortex::b2::noc
