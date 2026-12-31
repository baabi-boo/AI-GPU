// SPDX-License-Identifier: Apache-2.0
#include "congestion.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

uint8_t update(Pressure& reading, unsigned value) {
  reading.current = std::min(value, 255u);
  reading.peak = std::max(reading.current, reading.peak);
  return reading.current;
}

Severity hysteresis(const Levels& levels, Severity level, uint8_t pressure, bool critical) {
  if (critical || pressure >= levels.critical_high) {
    return Severity::critical;
  }
  if (level <= Severity::elevated && pressure >= levels.severe_high) {
    return Severity::severe;
  }
  if (level == Severity::clear) {
    return pressure >= levels.warn_high ? Severity::elevated : Severity::clear;
  }
  if (pressure < levels.warn_low) {
    return Severity::clear;
  }
  if (level == Severity::elevated || pressure < levels.severe_low) {
    return Severity::elevated;
  }
  if (level == Severity::severe || pressure < levels.critical_low) {
    return Severity::severe;
  }
  return Severity::critical;
}

uint8_t next_duty(const CongestionState& state, bool enabled) {
  auto current = state.duty;
  if (!enabled) {
    return 16;
  }
  switch (state.severity) {
  case Severity::critical:
    return 4;
  case Severity::severe:
    return current > 8 ? current / 2 : 6;
  case Severity::elevated:
    if (state.slope > 8) {
      return current > 8 ? current - 3 : 8;
    }
    return current > 10 ? current - 2 : 10;
  default:
    return current < 16 ? current + 1 : 16;
  }
}

} // namespace

Levels Levels::effective() const {
  Levels defaults;
  return {warn_high ? warn_high : defaults.warn_high,
          warn_low ? warn_low : defaults.warn_low,
          severe_high ? severe_high : defaults.severe_high,
          severe_low ? severe_low : defaults.severe_low,
          critical_high ? critical_high : defaults.critical_high,
          critical_low ? critical_low : defaults.critical_low};
}

Congestion::Congestion(const Geometry& geometry, unsigned window)
    : nodes_(geometry.size())
    , window_(window) {
  if (window < 4 || window > history_.size()) {
    throw std::invalid_argument("invalid congestion observation window");
  }
}

void Congestion::reset() {
  index_ = 0;
  history_ = {};
  phase_ = 0;
  cooldown_ = 0;
  older_ = Severity::clear;
  state_ = {};
  totals_ = {};
}

void Congestion::measure(const ActivityMap& activity, const Levels& levels,
                         bool deadlock, bool enabled) {
  int delta = 0;
  bool starving = false;
  Channels<unsigned> scores{};
  for (uint32_t n = 0; n < nodes_; ++n) {
    auto& input = activity[n];
    delta += int(input.injected) - int(input.ejected);
    starving |= input.starvation;
    unsigned pressure = input.starvation ? 64 : 0;
    for (size_t v = 0; v < virtual_channels; ++v) {
      scores[v] += input.active[v] ? 8 : 0;
      for (auto& port : input.busy) {
        if (port[v]) {
          pressure += 10;
          scores[v] += 4;
        }
      }
    }
    update(state_.nodes[n], pressure);
  }

  // The two traffic windows only feed their signed difference.
  // Store the difference at each age, which is bounded by 16.
  state_.imbalance += delta - history_[index_];
  history_[index_] = delta;
  index_ = (index_ + 1) % window_;
  state_.peak_imbalance = std::max(state_.peak_imbalance, state_.imbalance);
  auto penalty = std::clamp<int>(state_.imbalance, 0, 64) * 2 + (starving ? 48 : 0);
  unsigned total = 0;
  state_.severity = Severity::clear;
  for (size_t v = 0; v < virtual_channels; ++v) {
    auto pressure = update(state_.network[v], scores[v] + penalty);
    total += pressure;
    auto& next = state_.channel[v];
    next = enabled ? hysteresis(levels, next, pressure, deadlock) : Severity::clear;
    state_.severity = std::max(state_.severity, next);
    totals_.severe[v] += next >= Severity::severe;
  }
  int average = total / virtual_channels;
  state_.slope = std::clamp(average - state_.average, -128, 127);
  state_.average = average;
}

void Congestion::pace(const ActivityMap& activity, uint8_t severe, bool enabled) {
  bool previous = false;
  for (uint32_t n = 0; n < nodes_; ++n) {
    previous |= state_.throttle[n];
    unsigned phase = (phase_ + 3 * n) & 15;
    unsigned duty = state_.duty;
    if (state_.nodes[n].current >= severe && duty > 2) {
      duty -= 2;
    }
    bool exempt = activity[n].starvation && state_.severity < Severity::critical;
    state_.throttle[n] = enabled && !exempt && phase >= duty;
    totals_.inhibited[n] += state_.throttle[n];
  }
  totals_.throttled += previous;
  phase_ = (phase_ + 1) & 15;
  if (cooldown_) {
    --cooldown_;
  } else {
    state_.duty = next_duty(state_, enabled);
    cooldown_ = 3;
  }
}

void Congestion::advance(const ActivityMap& activity, bool deadlock, bool enabled,
                         const Levels& thresholds) {
  auto previous = state_.severity;
  auto levels = thresholds.effective();
  measure(activity, levels, deadlock, enabled);
  pace(activity, levels.severe_high, enabled);
  auto current = state_.severity;
  ++totals_.duration[static_cast<unsigned>(current)];
  totals_.marks += current != Severity::clear;
  totals_.escalations += current > previous;
  totals_.oscillations += enabled && previous != current && current == older_;
  older_ = previous;
}

} // namespace vortex::b2::noc
