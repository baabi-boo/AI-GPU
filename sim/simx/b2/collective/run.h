// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "network.h"

#include <functional>

namespace vortex::b2::noc {

struct Invocation {
  uint8_t group = 0;
  Collective op = Collective::allreduce;
  Reduction reduction = Reduction::add;
  LaneType type = LaneType::int32;
  uint16_t participants = 0;
  uint8_t root = 0;
  uint8_t radix = 2;
  uint8_t slice = 0;
  Nodes<Block> input{};
};

/// Breadth-first tree with the root first, then participants in
/// increasing site order. A command is available only for members.
class Fanout {
public:
  Fanout(const Geometry& geometry, const Invocation& task, uint16_t timeout);

  uint16_t participants() const {
    return participants_;
  }

  bool member(uint32_t node) const;
  bool contributes(uint32_t node) const;
  const TreeCommand& command(uint32_t node) const;
  uint16_t children(uint32_t node) const;

private:
  uint16_t participants_;
  Nodes<TreeCommand> commands_{};
};

struct TreeBatch {
  std::vector<Invocation> tasks;
  uint16_t timeout = 512;
  uint32_t deadline = 100000;
};

struct GroupResult {
  Link result;
  uint16_t completed = 0;
  uint16_t expired = 0;
  uint16_t sent_up = 0;
  uint16_t sent_down = 0;
  uint16_t received_down = 0;
  uint64_t root_cycle = 0;
  uint64_t last_done = 0;
};

struct ForestReport {
  std::array<GroupResult, collective_groups> groups{};
  uint64_t elapsed = 0;
  uint64_t posting_stalls = 0;
  uint64_t endpoint_stalls = 0;
  uint64_t blocked_sources = 0;
  uint64_t transfers = 0;
  uint64_t copies = 0;
};

using DistributionObserver = std::function<void(uint64_t, const Distribution&)>;

/// Submit a bounded batch to a drained platform. The caller retains
/// the batch and forest, and may observe the sequence of bus grants.
/// A timeout leaves outstanding channels intact for diagnosis.
ForestReport run(Forest& forest, const TreeBatch& batch,
                 const DistributionObserver& observer = {});

} // namespace vortex::b2::noc
