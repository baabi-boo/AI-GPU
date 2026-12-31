// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arbitration.h"

namespace vortex::b2::noc {

/// A partial replication retains the originally requested outputs
/// across retries. Reservations protect even those branches which
/// have already transmitted while the packet remains present.
struct ForkState {
  bool locked = false;
  uint8_t partials = 0;
  uint8_t pending = 0;
};

struct Forks {
  Grid<uint8_t> remaining{};
  Grid<bool> done{};
  Grid<bool> reserved{};
  Crossings branches;
  std::optional<Lane> chosen;
  Network network = Network::request;
  uint8_t launched = 0;
  uint8_t empty = 0;
  uint8_t occupied = 0;
};

struct ReplicationCounts {
  uint32_t branches = 0;
  uint32_t retired = 0;
  uint32_t stalls = 0;
  uint32_t blocked = 0;
  uint32_t tails = 0;
  uint32_t delayed = 0;
};

class Replicator {
public:
  explicit Replicator(const Location& location);

  void reset();
  Forks advance(const Contenders& contenders, const CreditState& credits,
                const Grid<bool>& reserved, const Stalls& switching,
                const Stalls& stalled = {});

  const ReplicationCounts& counters() const {
    return counters_;
  }

  const ForkState& state(Direction input, Network channel) const {
    return state_.at(number(input)).at(number(channel));
  }

  std::optional<Lane> locked() const {
    return locked_;
  }

private:
  std::optional<Lane> select(const Contenders& contenders, Forks& result) const;
  void distribute(const Contenders& contenders, const CreditState& credits,
                  const Grid<bool>& reserved, const Stalls& switching,
                  const Stalls& stalled, Forks& result) const;
  void commit(const Contenders& contenders, const Forks& result);

  Location location_;
  Grid<ForkState> state_{};
  size_t cursor_ = 0;
  std::optional<Lane> locked_;
  ReplicationCounts counters_;
};

} // namespace vortex::b2::noc
