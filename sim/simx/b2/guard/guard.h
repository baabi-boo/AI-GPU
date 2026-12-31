// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/access.h"

namespace vortex::b2::hbm {

struct ClientStats {
  uint64_t accepted = 0;
  uint64_t dependencies = 0;
  uint64_t duplicate_stalls = 0;
  uint64_t scrub_stalls = 0;
  uint64_t capacity_stalls = 0;
  uint64_t contention_stalls = 0;
  uint64_t response_stalls = 0;
  uint64_t retired = 0;
  uint64_t failed = 0;
  uint64_t corrected = 0;
  uint64_t max_latency = 0;
};

struct GuardStats {
  uint64_t cycles = 0;
  uint64_t live = 0;
  uint64_t peak = 0;
  uint64_t local = 0;
  uint64_t reads = 0;
  uint64_t writes = 0;
  uint64_t native_stalls = 0;
  uint64_t masked_merges = 0;
  uint64_t scrub_rewrites = 0;
  uint64_t clean_scrubs = 0;
  uint64_t simultaneous_releases = 0;
  uint64_t unowned_replies = 0;
  uint64_t direction_mismatches = 0;
  uint64_t coincident_replies = 0;
};

/// Serializes accesses to one physical beat across all requesters.
/// A completed owner frees its beat even while its client is stalled.
/// Its tag and response slot remain reserved until client retirement.
class Guard {
public:
  explicit Guard(const Ownership& ownership);

  void reset();

  /// At most one requester receives a grant on each active edge.
  std::optional<uint32_t> admission(const std::vector<Client>& clients) const;
  std::optional<Result> result(uint32_t client) const;

  const std::optional<Request>& request() const {
    return offered_;
  }

  /// Responses are always accepted. A direction mismatch retains
  /// ownership while waiting for an echo of the original transaction.
  std::optional<uint32_t> advance(const std::vector<Client>& clients,
                                  bool ready, const Response* reply);

  const Ownership& ownership() const {
    return ownership_;
  }

  const ClientStats& client_stats(uint32_t client) const {
    return clients_.at(client).stats;
  }

  const GuardStats& stats() const {
    return stats_;
  }

  bool fault() const {
    return stats_.unowned_replies || stats_.direction_mismatches;
  }

private:
  enum class Phase {
    free,
    prepare_read,
    wait_read,
    prepare_write,
    wait_write,
    local,
    done
  };

  struct Slot {
    Phase phase = Phase::free;
    uint32_t owner = 0;
    uint32_t epoch = 0;
    uint64_t accepted = 0;
    uint64_t older = 0;
    Access access{};
    bool corrected = false;
    bool error = false;
    bool suspect = false;
  };

  struct Port {
    uint32_t cursor = 0;
    std::optional<uint32_t> output;
    ClientStats stats{};
  };

  struct Selection {
    std::optional<uint32_t> free;
    std::optional<uint32_t> admitted;
    uint64_t duplicates = 0;
    bool scrubbing = false;
  };

  Selection select(const std::vector<Client>& clients) const;
  void account(const std::vector<Client>& clients, const Selection& selection);
  void allocate(uint32_t index, uint32_t client, const Access& access);
  void publish(uint32_t client, bool ready);
  uint64_t dispatch();
  std::optional<uint32_t> forward(bool ready);
  uint64_t complete(const Response& reply, Identity id, std::optional<uint32_t> issued);

  Ownership ownership_;
  std::vector<Slot> slots_;
  std::vector<Port> clients_;
  uint32_t admission_ = 0;
  uint32_t dispatch_ = 0;
  uint32_t current_ = 0;
  std::optional<Request> offered_;
  GuardStats stats_{};
};

} // namespace vortex::b2::hbm
