// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "scheduler.h"

namespace vortex::b2::hbm {

enum class Admission : uint8_t {
  ready,
  duplicate,
  full
};

struct PortStats {
  uint64_t accepted = 0;
  uint64_t rejected_on_fault = 0;
  uint64_t full_cycles = 0;
  uint64_t completions = 0;
  uint64_t invalid_completions = 0;
  uint64_t coincident_completions = 0;
  uint64_t corrected_beats = 0;
  uint64_t uncorrectable_beats = 0;
  uint64_t media_errors = 0;
  uint64_t delivered = 0;
  uint64_t failed_responses = 0;
  uint64_t max_response_latency = 0;
  uint64_t peak_slots = 0;
};

struct Statistics {
  uint64_t cycles = 0;
  uint64_t duplicates = 0;
  uint64_t response_stalls = 0;
  size_t live = 0;
};

/// Full-beat native transaction boundary. The host may inspect the
/// offered transfers before advancing, including for zero-delay returns.
class Controller {
public:
  explicit Controller(const Layout& layout = Layout{}, const Timing& timing = {});

  void reset();
  Admission admission(const Request& request) const;
  std::optional<Command> command(uint32_t channel) const;
  const std::optional<Response>& response() const {
    return response_;
  }

  /// Returns true iff the optional request was accepted at this edge.
  bool advance(const Request* request, bool response_ready, const std::vector<Feedback>& feedback);

  const Layout& layout() const {
    return layout_;
  }

  const Statistics& stats() const {
    return stats_;
  }

  const PortStats& port_stats(uint32_t channel) const {
    return ports_.at(channel).stats;
  }

  const ScheduleStats& command_stats(uint32_t channel) const {
    return ports_.at(channel).scheduler.stats();
  }

  bool protocol_fault(uint32_t channel) const {
    return ports_.at(channel).stats.invalid_completions != 0;
  }

  bool refresh_overdue(uint32_t channel) const {
    return ports_.at(channel).scheduler.overdue();
  }

  bool fault(uint32_t channel) const {
    return protocol_fault(channel) || refresh_overdue(channel);
  }

private:
  enum class Phase {
    free,
    queued,
    issued,
    complete
  };

  struct Slot {
    Phase state = Phase::free;
    uint32_t generation = 0;
    uint64_t admitted = 0;
    Response response{};
    Codeword payload{};
  };

  struct Port {
    Scheduler scheduler;
    std::vector<Slot> slots;
    PortStats stats{};
    size_t live = 0;
  };

  struct Offer {
    Admission status;
    uint32_t channel;
    uint32_t slot;
  };

  Offer inspect(const Request& request) const;
  void retire();
  void select_response();
  void issue(uint32_t channel, const Selected& command);
  void complete(uint32_t channel, const Completion& completion,
                std::optional<uint32_t> issued, bool faulted);
  void allocate(const Offer& offer, const Request& request, bool faulted);
  void tick_port(uint32_t channel, const Feedback& feedback,
                 const Offer& offer, const Request* incoming);

  Layout layout_;
  std::vector<Port> ports_;
  size_t response_index_ = 0;
  std::optional<Response> response_;
  size_t cursor_ = 0;
  Statistics stats_{};
};

} // namespace vortex::b2::hbm
