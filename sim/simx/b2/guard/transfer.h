// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "device.h"
#include "b2/spans.h"

namespace vortex::b2::hbm {

/// A byte operation at a host port. Partial reads discard lanes outside
/// the interval. Scrubs target every complete beat the interval touches.
struct Transfer {
  Kind kind = Kind::read;
  uint64_t address = 0;
  uint64_t bytes = 0;
  Bytes data{};
  Bytes enable{};
  uint64_t release = 0;
  bool drain_before = false;
};

struct Stream {
  std::vector<Transfer> transfers;
  std::vector<Pause> pauses;
  uint32_t credits = 8;
};

struct Program {
  std::vector<Stream> clients;
  uint64_t deadline = 1000000;
  uint64_t fragment_limit = 1048576;

  /// Check address arithmetic, payload shape, report bounds and tag
  /// capacity for all clients before submitting any transfer.
  void validate(const Ownership& ownership) const;
};

struct Delivery {
  uint32_t tag = 0;
  uint64_t submitted = 0;
  uint64_t admitted = 0;
  uint64_t retired = 0;
  uint64_t received = 0;
  bool corrected = false;
  bool error = false;
};

struct Outcome {
  /// A failed read fragment retains zeros. Other fragments in the
  /// same transfer remain independently valid and visible.
  Bytes data;
  std::vector<Delivery> fragments;
  uint64_t failed = 0;
  uint64_t corrected = 0;
};

struct StreamReport {
  std::vector<Outcome> transfers;
  uint64_t credit_stalls = 0;
  uint64_t ingress_stalls = 0;
  uint64_t drain_stalls = 0;
  uint64_t sink_stalls = 0;
  uint64_t submitted = 0;
  uint64_t received = 0;
  uint32_t peak_outstanding = 0;
};

struct Execution {
  std::vector<StreamReport> clients;
  uint64_t elapsed = 0;
};

using GuardObserver = std::function<void(const GuardSample&)>;

/// Concurrent host streams. One submission and one response per client
/// per cycle. Use the initialized, isolated platform between resets.
Execution execute(GuardedStack& stack, const Program& program, const GuardObserver& observer = {});

} // namespace vortex::b2::hbm
