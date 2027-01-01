// SPDX-License-Identifier: Apache-2.0
#include "allocation.h"

namespace vortex::b2::noc {

namespace {

constexpr size_t slots = directions * virtual_channels;

unsigned rank(const Demand& request, const Policy& policy) {
  unsigned tier = static_cast<unsigned>(request.quality);
  if (tier >= 4 || request.age >= 4096) {
    throw std::out_of_range("invalid NoC allocation priority");
  }
  if (request.escape || (policy.starvation && request.age >= policy.starvation)) {
    return 7;
  }
  if (policy.strict && request.quality == Quality::critical) {
    return 6;
  }
  return tier + (policy.boost && request.age >= policy.boost);
}

size_t target(const Demand& request, size_t source, bool enabled) {
  auto channel = number(request.channel);
  auto escape = number(Network::escape);
  if (request.escape && enabled) {
    return escape;
  }
  if (channel == escape && !enabled) {
    return source;
  }
  return channel;
}

} // namespace

void Allocator::reset() {
  leases_ = {};
  counters_ = {};
}

Grid<bool> Allocator::reservations() const {
  Grid<bool> reserved{};
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      reserved[p][v] = leases_[p][v].owner.has_value();
    }
  }
  return reserved;
}

bool Allocator::busy() const {
  for (const auto& port : leases_) {
    for (const auto& lease : port) {
      if (lease.owner) {
        return true;
      }
    }
  }
  return false;
}

Allocation Allocator::advance(const Grid<Demand>& requests, const Grid<bool>& releases,
                              const Grid<bool>& multicast, const CreditState& credits,
                              const Policy& policy, bool escape) {
  policy.pack();
  Allocation result;
  Nominations winners;
  // Each input VC has exactly one possible output VC after escape
  // resolution. There is no second distinct grant for it to accept.
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      const auto& request = requests[p][v];
      if (!request.allocate) {
        continue;
      }
      size_t port = number(request.output);
      size_t channel = target(request, v, escape);
      auto& reject = result.rejected[p][v];
      if (port >= directions) {
        reject = Rejection::invalid;
        continue;
      }
      ++result.conflicts;
      if (channel >= virtual_channels) {
        reject = Rejection::invalid;
        continue;
      }

      const auto& lease = leases_[port][channel];
      if (lease.owner) {
        reject = Rejection::occupied;
      } else if (multicast[port][channel]) {
        reject = Rejection::multicast;
      } else if (credits.pools[port][channel].empty()) {
        reject = Rejection::empty;
      } else {
        auto priority = rank(request, policy);
        auto& leader = winners[port][channel];
        Lane input{p, v};
        size_t turn = (input.index() + slots - lease.cursor) % slots;
        if (!leader || priority > leader->priority
            || (priority == leader->priority && turn < leader->turn)) {
          leader = Nominee{input, priority, turn};
        }
        reject = Rejection::displaced;
      }
    }
  }
  accept(winners, releases, result);
  return result;
}

void Allocator::accept(const Nominations& winners, const Grid<bool>& release, Allocation& result) {
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto& lease = leases_[p][v];
      auto& owner = lease.owner;
      if (owner && release[owner->port][owner->vc]) {
        owner.reset();
        ++counters_.releases;
      }
      if (winners[p][v]) {
        auto input = winners[p][v]->input;
        owner = input;
        lease.cursor = (input.index() + 1) % slots;
        result.grants[input.port][input.vc] = static_cast<Network>(v);
        result.rejected[input.port][input.vc] = Rejection::none;
        ++result.count;
        --result.conflicts;
      }
    }
  }
  counters_.grants += result.count;
  counters_.conflicts += result.conflicts;
  for (const auto& port : result.rejected) {
    for (auto reason : port) {
      counters_.blocked_reserved += reason == Rejection::occupied;
      counters_.blocked_empty += reason == Rejection::empty;
      counters_.blocked_multicast += reason == Rejection::multicast;
      counters_.displaced += reason == Rejection::displaced;
    }
  }
}

} // namespace vortex::b2::noc
