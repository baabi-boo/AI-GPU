// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tmem/transfer.h"

#include <vector>

namespace vortex::b2::tmem {

struct ReadRoute {
  BankTargets banks;
  uint8_t followers = 0;
  uint8_t conflicting = 0;
  uint8_t peak_fanout = 0;

  uint8_t saved() const;
};

/// Pack one physical address per bank in lane order. The caller should
/// serialize conflicting lanes before issue.
ReadRoute route_reads(const Transfer& lanes);

struct Arrivals {
  Returns lanes;
  uint8_t missing = 0;
};

struct ReadActivity {
  uint32_t coalesced = 0;
  uint32_t issued = 0;
  uint64_t requested = 0;
  uint64_t delivered = 0;
  uint64_t missing = 0;
  uint64_t conflicts = 0;
  uint8_t peak_fanout = 0;
};

struct ReadEdge {
  ReadRoute request;
  Arrivals response;
};

/// A fixed-latency demultiplexer. Issue at cycle t associates a bank
/// response with each requesting lane at cycle t + latency.
class ReadCrossbar {
public:
  explicit ReadCrossbar(size_t latency = 1);

  size_t latency() const {
    return pipe_.size();
  }

  bool busy() const;
  Arrivals resolve(const BankReplies& responses) const;
  ReadEdge advance(const Transfer& lanes, const BankReplies& responses);
  void reset();

  const ReadActivity& activity() const {
    return activity_;
  }

private:
  struct Destinations {
    uint8_t valid = 0;
    std::array<uint8_t, kLanes> banks{};
  };

  std::vector<Destinations> pipe_;
  size_t slot_ = 0;
  ReadActivity activity_;
};

struct WriteRoute {
  BankUpdates banks;
  uint8_t accepted = 0;
  uint8_t rejected = 0;
  uint8_t blocked = 0;
  uint8_t mismatched = 0;
  uint8_t overlapping = 0;
  uint32_t merged = 0;
  uint32_t full = 0;
  std::array<uint8_t, kBanks> contributors{};
};

/// A zero byte mask is acknowledged by a ready bank without consuming a
/// write slot. Only enabled bytes from compatible requests are emitted.
WriteRoute route_writes(const Transfer& lanes, uint32_t available);

struct WriteActivity {
  uint32_t issued = 0;
  uint32_t merged = 0;
  uint64_t rejected = 0;
  uint64_t full = 0;
  uint64_t partial = 0;
  uint64_t bytes = 0;
};

class WriteCrossbar {
public:
  WriteRoute advance(const Transfer& lanes, uint32_t available);

  void reset() {
    activity_ = {};
  }

  const WriteActivity& activity() const {
    return activity_;
  }

private:
  WriteActivity activity_;
};

} // namespace vortex::b2::tmem
