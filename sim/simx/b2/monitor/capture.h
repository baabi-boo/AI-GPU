// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "congestion.h"

#include <vector>

namespace vortex::b2::noc {

struct CaptureFilter {
  std::optional<uint8_t> node;
  uint8_t networks = 0;
  std::optional<Quality> minimum;
  std::optional<uint8_t> operation;
  bool match_valid = true;
  bool errors = true;
  bool deadlocks = true;
  bool poison = true;
};

struct CapturePolicy {
  CaptureFilter filter;
  bool enabled = true;
  bool freeze_on_wrap = false;
  uint8_t holdoff = 0;
  uint16_t follow = 0;
};

struct Observation {
  Link flit;
  bool error = false;
  bool deadlock = false;
  Severity congestion = Severity::clear;
};

struct CaptureAccess {
  bool clear = false;
  bool resume = false;
  bool read = false;
  bool cursor = false;
  bool rewind = false;
  uint16_t address = 0;
};

struct Captured {
  bool valid = false;
  uint32_t timestamp = 0;
  Header header;
  uint64_t data = 0;
  uint8_t flags = 0;
};

struct CaptureState {
  bool wrapped = false;
  bool frozen = false;
  bool triggered = false;
  uint32_t cycle = 0;
  uint32_t count = 0;
  size_t writer = 0;
  size_t cursor = 0;
  size_t first = 0;
  uint8_t holdoff = 0;
  uint16_t remaining = 0;
  bool armed = false;
  Captured read;
};

struct CaptureTotals {
  Channels<uint32_t> network{};
  Classes<uint32_t> quality{};
  uint16_t sources = 0;
  uint32_t errors = 0;
  uint32_t deadlocks = 0;
  uint32_t captures = 0;
  uint32_t dropped = 0;
  uint32_t digest = 0;
};

/// Circular flit history with synchronous reads. A register clear
/// preserves the time base. A full reset also restarts timestamps.
class Capture {
public:
  explicit Capture(const Geometry& geometry, size_t depth = 64);

  void reset();
  void advance(const Observation& input, const CapturePolicy& policy,
               const CaptureAccess& control = {});

  const CaptureState& state() const {
    return state_;
  }

  const CaptureTotals& counters() const {
    return totals_;
  }

  size_t depth() const {
    return buffer_.size();
  }

  /// Value at a chronological offset from the oldest retained entry.
  Captured at(size_t offset) const;

private:
  struct Trigger {
    bool error;
    bool deadlock;
    bool poison;
    bool severe;
    bool match;
    uint8_t source;

    bool fault() const {
      return error || deadlock || poison;
    }

    bool active() const {
      return fault() || severe || match;
    }

    uint8_t flags() const;
  };

  Trigger evaluate(const Observation& input, const CaptureFilter& filter) const;
  void record(const Observation& input, const Trigger& cause, const CapturePolicy& policy);
  void read(const CaptureAccess& control);

  uint32_t width_;
  std::vector<Captured> buffer_;
  CaptureState state_;
  CaptureTotals totals_;
};

} // namespace vortex::b2::noc
