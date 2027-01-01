// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tmem/hsiao.h"
#include "tmem/location.h"

namespace vortex::b2::tmem {

struct Read {
  bool valid = false;
  uint16_t address = 0;
};

struct Write {
  bool valid = false;
  uint16_t address = 0;
  uint64_t data = 0;
  uint8_t enable = 0xff;
  Injection injection{};
};

struct BankRequest {
  bool powered = true;
  Read a;
  Read b;
  Write write;
  Read scrub;

  void validate() const;
};

enum class Source {
  None,
  Full,
  Merge,
  Repair,
};

struct Commit {
  Source source = Source::None;
  uint16_t address = 0;
  Encoded value;

  bool writes(uint16_t index) const {
    return source != Source::None && address == index;
  }
};

struct BankView {
  bool write_ready = false;
  bool scrub_ready = false;
  Decoded a;
  Decoded b;
  Decoded auxiliary;
  bool scrub_valid = false;
  bool merge_active = false;
  uint16_t merge_address = 0;
  uint64_t merged_data = 0;
  uint32_t merges = 0;
  Commit commit;

  bool repairing() const {
    return commit.source == Source::Repair;
  }
};

/// Counters at the acceptance and writeback edges, with one integrity
/// observation per completed read, including both reads on a collision.
struct BankActivity {
  uint64_t cycles = 0;
  uint64_t unpowered = 0;
  uint64_t reads = 0;
  uint64_t bypassed = 0;
  uint64_t write_stalls = 0;
  uint64_t scrub_stalls = 0;
  uint64_t complete_writes = 0;
  uint64_t partial_writes = 0;
  uint64_t empty_writes = 0;
  uint64_t scrub_writes = 0;
  uint64_t scrub_superseded = 0;
  uint64_t injections = 0;
  IntegrityReport reads_checked;
  IntegrityReport merge_checked;
  IntegrityReport scrub_checked;
};

/// Two synchronous reads and one write share a single physical image.
/// Partial updates and scrub reads use a third internal read address.
class Bank {
public:
  /// Return the outputs for this cycle without changing storage or counters.
  BankView observe(const BankRequest& request) const;

  /// Return the pre-edge decision and clock the bank once. Reset cancels
  /// all writes and clears the simulated memory.
  BankView advance(const BankRequest& request, bool reset = false);

  void reset();

  Word raw(size_t address) const {
    return memory_.at(address);
  }

  const BankActivity& activity() const {
    return activity_;
  }

  bool pending() const {
    return a_.valid || b_.valid || merge_.valid || scrub_ || repair_.valid;
  }

  bool repairing() const {
    return repair_.valid;
  }

private:
  std::array<Word, kDepth> memory_{};
  Read a_;
  Read b_;
  uint16_t auxiliary_ = 0;
  bool scrub_ = false;
  Write merge_{false, 0, 0, 0};
  Write repair_;
  uint32_t merges_ = 0;
  BankActivity activity_;

  void capture(const BankRequest& request, const BankView& view);
  void account(const BankRequest& request, const BankView& view);
  void schedule_repair(const BankView& view);
  void clear();
};

} // namespace vortex::b2::tmem
