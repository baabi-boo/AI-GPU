// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/hbm.h"

#include <map>
#include <vector>

namespace vortex::b2::hbm {

struct MediaTiming {
  uint32_t read = 12;
  uint32_t write = 8;
  uint32_t column_gap = 1;
  uint32_t pending = 8;
  uint32_t capacity = 65536;
  bool zero_fill = false;

  void validate() const;
};

struct Seed {
  uint64_t address;
  Codeword code;
};

enum class Injection {
  read_error,
  write_error,
  read_upset,
  cell_upset
};

/// Zero-based occurrence at the indicated address in the indicated
/// direction. A cell upset changes stored bits at the selected read.
struct Fault {
  uint64_t address;
  Injection kind;
  uint64_t skip = 0;
  Codeword flips{};
};

struct MediaStats {
  uint64_t reads = 0;
  uint64_t writes = 0;
  uint64_t committed = 0;
  uint64_t unanswered = 0;
  uint64_t delivered = 0;
  uint64_t failures = 0;
  uint64_t injected = 0;
  uint64_t peak_returns = 0;
  uint64_t reordered = 0;
  uint64_t return_stalls = 0;
};

/// A bounded backing service for one physical command stream. Reads
/// sample the codeword in command order, not completion order.
class Media {
public:
  Media(const Layout& layout, uint32_t channel, const MediaTiming& timing,
        const std::vector<Seed>& seeds = {}, const std::vector<Fault>& faults = {});

  /// Discard unreturned completions, retaining all committed writes.
  void reset();
  bool ready(Operation op) const;
  const Completion* completion() const;
  bool advance(const Command* command, bool completion_ready);

  const MediaStats& stats() const {
    return stats_;
  }

  size_t populated() const {
    return contents_.size();
  }

  uint32_t channel() const {
    return channel_;
  }

  size_t pending() const {
    return returns_.size();
  }

  uint64_t cycle() const {
    return cycle_;
  }

private:
  struct Pending {
    uint64_t due;
    Completion record;
  };

  struct Triggers {
    uint64_t reads = 0;
    uint64_t writes = 0;
    std::map<uint64_t, Fault> read;
    std::map<uint64_t, Fault> write;
  };

  void program(const Fault& fault);
  void validate(const Command& command) const;
  void execute(const Command& command);
  Completion access(const Command& command);
  const Fault* injection(uint64_t address, bool write);
  void select();

  Layout layout_;
  uint32_t channel_;
  MediaTiming timing_;
  uint64_t cycle_ = 0;
  uint64_t next_transfer_ = 0;
  std::map<uint64_t, Codeword> contents_;
  std::map<uint64_t, Triggers> faults_;
  std::vector<std::optional<uint32_t>> open_;
  std::vector<Pending> returns_;
  std::optional<size_t> visible_;
  MediaStats stats_{};
};

} // namespace vortex::b2::hbm
