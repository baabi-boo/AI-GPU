// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/hbm.h"

#include <vector>

namespace vortex::b2::hbm {

struct Work {
  Location location;
  uint32_t slot;
  bool write;
};

struct Selected {
  Operation op;
  Location location;
  uint32_t slot;
};

struct ScheduleStats {
  uint64_t accepted = 0;
  uint64_t retired = 0;
  uint64_t head_reservations = 0;
  uint64_t peak_pending = 0;
  uint64_t max_latency = 0;
  uint64_t stalled_commands = 0;
  uint64_t reorders = 0;
  uint64_t due_refreshes = 0;
  uint64_t missed_refreshes = 0;
  uint64_t refresh_precharges = 0;
  uint64_t urgent_selections = 0;
  uint64_t waiting_cycles = 0;
  std::array<uint64_t, 5> commands{};
};

/// One command domain. The visible offer and all eligibility decisions
/// are sampled before any handshakes mutate this cycle's state.
class Scheduler {
public:
  explicit Scheduler(const Layout& layout, const Timing& timing = {});

  void reset();
  void advance(const Work* arrival, bool command_ready);

  bool ready() const {
    return pending_.size() < layout_.geometry().slots;
  }

  const std::optional<Selected>& command() const {
    return offered_;
  }

  bool overdue() const {
    return stats_.missed_refreshes != 0;
  }

  const ScheduleStats& stats() const {
    return stats_;
  }

  uint64_t cycle() const {
    return cycle_;
  }

private:
  struct Entry {
    Work work;
    uint64_t admitted;
  };

  struct Bank {
    std::optional<uint32_t> open;
    bool refresh = false;
    uint64_t activate_at = 0;
    uint64_t column_at = 0;
    uint64_t precharge_at = 0;
  };

  struct Fences {
    uint64_t activate_at = 0;
    uint64_t column_at = 0;
  };

  struct Reserve {
    bool urgent = false;
    bool activate = false;
    bool column = false;
    bool write = false;
  };

  uint32_t interval(uint32_t bank) const;
  Reserve head() const;
  bool maintenance();
  void choose();
  std::optional<Operation> eligible(const Work& work, const Reserve& reserve) const;
  void issue(const Selected& selected);
  void activate(Bank& bank, Fences& group, uint32_t row);
  void transfer(Bank& bank, Fences& group, bool write);

  Layout layout_;
  Timing timing_;
  std::vector<Entry> pending_;
  std::vector<Bank> banks_;
  std::vector<Fences> groups_;
  std::vector<bool> seen_;
  Fences global_;
  std::array<uint64_t, 4> activates_{};
  size_t next_activate_ = 0;
  uint64_t read_at_ = 0;
  uint64_t write_at_ = 0;
  uint32_t refresh_bank_ = 0;
  uint64_t due_ = 0;
  uint64_t cycle_ = 0;
  size_t selected_index_ = 0;
  std::optional<Selected> offered_;
  ScheduleStats stats_{};
};

} // namespace vortex::b2::hbm
