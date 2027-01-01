// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "program.h"

namespace vortex::b2::axi::driver {

/// Monotone host script intervals. A pause applies to consumption
/// at the host, which can be later than retirement into the FIFO.
class Pauses {
public:
  explicit Pauses(const std::vector<hbm::Pause>& intervals)
      : intervals_(intervals) {}

  bool active(uint64_t cycle);

private:
  const std::vector<hbm::Pause>& intervals_;
  size_t next_ = 0;
};

class Ledger {
public:
  Ledger(const Stream& stream, History& report, bool writing);

  void offer(uint64_t cycle, SimChannel<Header>& requests);
  void payload(uint64_t cycle, SimChannel<Payload>& data);
  void receive(uint64_t cycle, SimChannel<ReadReply>& replies);
  void receive(uint64_t cycle, SimChannel<WriteReply>& replies);

  void observe(uint64_t cycle, const Offer& offer, const Return& output);

  bool done() const {
    return received_.burst == order_.size();
  }

private:
  struct Entry {
    size_t transfer;
    size_t segment;
  };

  struct Cursor {
    size_t burst = 0;
    uint32_t beat = 0;
  };

  BurstRecord& record(size_t index);
  const Transaction& transaction(size_t index) const;
  Payload payload(const Cursor& cursor) const;
  void data(uint64_t cycle, const Payload& payload, bool ready);
  void retire(uint64_t cycle, uint8_t id, Response status, bool last, bool ready);
  void take(uint64_t cycle, uint8_t id, Response status, bool last, const Beat* data);

  const Stream& stream_;
  History& report_;
  bool writing_;
  Pauses pauses_;
  std::vector<Partition> plans_;
  std::vector<Entry> order_;
  size_t sent_ = 0;
  size_t admitted_ = 0;
  Cursor sent_data_{};
  Cursor accepted_data_{};
  Cursor retired_{};
  Cursor received_{};
};

} // namespace vortex::b2::axi::driver
