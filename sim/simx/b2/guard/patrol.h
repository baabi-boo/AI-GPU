// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "scrub.h"

namespace vortex::b2::hbm {

struct Sweep {
  uint8_t tag;
  uint32_t begin;
  uint32_t end;
  uint32_t attempts;
  uint32_t cycles;
  uint16_t gap;
};

enum class Action : uint8_t {
  pause,
  resume,
  stop,
  reserved
};

struct Control {
  uint8_t tag;
  Action action;
};

enum class Termination : uint8_t {
  done,
  stopped,
  time_limit,
  attempt_limit,
  bad_run,
  media_error,
  protocol
};

struct Summary {
  uint8_t tag = 0;
  Termination status = Termination::done;
  uint32_t next = 0;
  uint32_t attempted = 0;
  uint32_t clean = 0;
  uint32_t repaired = 0;
  uint32_t elapsed = 0;
  std::optional<ScrubStatus> failure;
};

struct PatrolInput {
  std::optional<Sweep> sweep;
  std::optional<Control> control;
  bool foreground = false;
  bool ready = false;
  bool admitted = false;
  std::optional<Result> result;
};

struct PatrolStats {
  uint64_t runs = 0;
  uint64_t bad_controls = 0;
  uint64_t invalid_receipts = 0;
  uint64_t paused_cycles = 0;
  uint64_t gap_cycles = 0;
  uint64_t yielded_cycles = 0;
  uint64_t summary_stalls = 0;
};

/// Paces bounded, single-use scrub commands. A deadline prevents new
/// work but cannot cancel an outstanding offer or outstanding repair.
class Patrol {
public:
  explicit Patrol(const Ownership& ownership);

  void reset();
  void advance(const PatrolInput& input);

  bool busy() const {
    return phase_ != Phase::idle;
  }

  bool control_ready() const {
    return busy() && phase_ != Phase::summary;
  }

  bool paused() const;
  const Summary* result() const;

  const ScrubPort& port() const {
    return port_;
  }

  const PatrolStats& stats() const {
    return stats_;
  }

  bool fault() const {
    return port_.fault() || stats_.invalid_receipts;
  }

private:
  enum class Phase {
    idle,
    boundary,
    grant,
    armed,
    revoke,
    command,
    response,
    summary
  };

  uint32_t elapsed_next() const;
  ScrubInput inputs(const PatrolInput& input) const;
  bool owned(const ScrubReceipt& receipt) const;
  void start(const Sweep& sweep);
  void control(const Control& control);
  void finish(Termination reason);
  void complete(const ScrubReceipt& receipt);
  std::optional<Termination> termination() const;

  ScrubPort port_;
  uint32_t beats_;
  Phase phase_ = Phase::idle;
  Sweep run_{};
  Summary summary_{};
  uint16_t gap_ = 0;
  uint8_t ticket_ = 0;
  uint8_t next_ticket_ = 0;
  bool pause_ = false;
  bool stop_ = false;
  PatrolStats stats_{};
};

} // namespace vortex::b2::hbm
