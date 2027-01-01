// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "device.h"
#include "b2/spans.h"

namespace vortex::b2::axi {

struct Transaction {
  uint64_t address = 0;
  uint64_t bytes = 0;
  uint8_t id = 0;
  uint64_t release = 0;
  uint64_t payload_release = 0;
  hbm::Bytes data{};
  hbm::Bytes enable{};
};

struct Segment {
  Header header;
  uint64_t first;
};

/// Plan an arbitrary byte interval as independent aligned bursts.
/// A page split never touches a beat twice.
class Partition {
public:
  Partition(uint64_t address, uint64_t bytes, uint32_t limit);

  size_t size() const {
    return count_;
  }

  const hbm::Span& span() const {
    return span_;
  }

  Segment segment(size_t index, uint8_t id) const;

  Payload payload(size_t index, uint32_t beat, const hbm::Bytes& data,
                  const hbm::Bytes& enable = {}) const;

  void unpack(size_t index, uint32_t beat, const Beat& data, hbm::Bytes& destination) const;

private:
  Segment locate(size_t index, uint32_t beat) const;

  hbm::Span span_;
  uint32_t limit_;
  uint32_t first_beats_;
  uint32_t first_bursts_;
  uint32_t per_page_;
  size_t count_;
};

struct Stream {
  std::vector<Transaction> transfers;
  std::vector<hbm::Pause> pauses;
  uint32_t max_burst = page / width;
};

struct Port {
  Stream reads;
  Stream writes;
};

struct Replacement {
  SetWindow request;
  uint64_t release = 0;
};

/// Each stream, including management, runs in FIFO order. The two
/// release times allow deliberate write data before or after address.
struct Program {
  std::vector<Replacement> changes;
  std::vector<hbm::Pause> pauses;
  PortsArray<Port> ports;
  uint64_t deadline = 1000000;
  uint64_t beat_limit = 1048576;

  /// Return the aggregate report cost in beats and management replies.
  uint64_t validate() const;
};

struct Timestamp {
  uint64_t sent = 0;
  uint64_t admitted = 0;
  uint64_t retired = 0;
  uint64_t received = 0;
};

struct DecisionRecord {
  Timestamp timing;
  Decision status;
};

struct BurstRecord {
  Timestamp timing{};
  Header header;
  uint64_t first = 0;
  uint64_t first_payload = 0;
  uint64_t last_payload = 0;
  /// One status per read beat or one status for the entire write.
  std::vector<Response> statuses;
};

struct Record {
  hbm::Bytes data;
  std::vector<BurstRecord> bursts;
};

struct History {
  std::vector<Record> records;
  uint64_t address_stalls = 0;
  uint64_t data_stalls = 0;
  uint64_t response_stalls = 0;
  uint64_t failed = 0;
};

struct Statistics {
  History reads;
  History writes;
  std::array<uint64_t, 8> outcomes{};
  uint64_t corrected = 0;
  uint64_t open = 0;
  uint64_t drain = 0;
};

struct Report {
  std::vector<DecisionRecord> changes;
  PortsArray<Statistics> ports{};
  uint64_t elapsed = 0;
  uint64_t management_stalls = 0;
  uint64_t receipt_stalls = 0;
};

using Observer = std::function<void(const Sample&)>;

/// Execute one batch, draining replies to the external host. Burst
/// timestamps are relative to this call. Native samples use the
/// controller's running time since the last coordinated reset.
Report execute(Stack& stack, const Program& program, const Observer& observer = {});

} // namespace vortex::b2::axi
