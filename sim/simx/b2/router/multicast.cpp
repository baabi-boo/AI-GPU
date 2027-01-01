// SPDX-License-Identifier: Apache-2.0
#include "multicast.h"

namespace vortex::b2::noc {

namespace {

constexpr size_t slots = virtual_channels * directions;

bool requesting(const Demand& request) {
  return request.valid && request.multicast;
}

void reserve(Grid<bool>& reservations, const Demand& demand) {
  size_t lane = number(demand.channel);
  if (lane >= virtual_channels) {
    lane = 0;
  }
  for (size_t output = 0; output < directions; ++output) {
    if ((demand.ports >> output) & 1) {
      reservations[output][lane] = true;
    }
  }
}

} // namespace

Replicator::Replicator(const Location& location)
    : location_(location) {}

void Replicator::reset() {
  state_ = {};
  cursor_ = 0;
  locked_.reset();
  counters_ = {};
}

std::optional<Lane> Replicator::select(const Contenders& contenders, Forks& result) const {
  std::optional<Lane> selected;
  size_t best = slots;
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      const auto& request = contenders.requests[p][v];
      const auto& state = state_[p][v];
      if (request.ports >> directions) {
        throw std::out_of_range("multicast output mask exceeds port count");
      }
      uint8_t remaining = state.pending ? state.pending : request.ports;
      result.remaining[p][v] = remaining;
      if (!requesting(request)) {
        continue;
      }
      if (state.locked) {
        reserve(result.reserved, request);
      }
      if (!remaining) {
        continue;
      }
      if (!contenders.heads[p][v]) {
        throw std::invalid_argument("multicast request has no head");
      }
      Lane input{p, v};
      size_t turn = (input.index() + slots - cursor_) % slots;
      if (state.locked && locked_ && locked_->index() == input.index()) {
        selected = input;
        best = 0;
      } else if (turn < best) {
        selected = input;
        best = turn;
      }
    }
  }
  return selected;
}

void Replicator::distribute(const Contenders& contenders, const CreditState& credits,
                            const Grid<bool>& reserved, const Stalls& switching,
                            const Stalls& stalled, Forks& result) const {
  auto input = *result.chosen;
  const auto& request = contenders.requests[input.port][input.vc];
  const auto& head = contenders.heads[input.port][input.vc]->header;
  uint8_t remaining = result.remaining[input.port][input.vc];
  auto targets = location_.split(head.receivers);
  result.network = request.channel;
  auto lane = number(request.channel);
  for (size_t output = 0; output < directions; ++output) {
    auto bit = 1u << output;
    if (!(remaining & bit)) {
      continue;
    }
    bool free = lane < virtual_channels && !reserved[output][lane];
    bool empty = lane >= virtual_channels || credits.pools[output][lane].empty();
    if (free) {
      result.reserved[output][lane] = true;
    }
    if (empty) {
      result.empty |= bit;
    }
    if (!free || switching[output] || stalled[output]) {
      result.occupied |= bit;
    } else if (!empty) {
      result.launched |= bit;
      result.branches[output] = Crosspoint{input, request.channel, targets.children[output]};
    }
  }
  result.done[input.port][input.vc] = result.launched == remaining;
}

void Replicator::commit(const Contenders& contenders, const Forks& result) {
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      if (!requesting(contenders.requests[p][v])) {
        state_[p][v] = {};
      }
    }
  }
  // A bubble on a locked input relinquishes the global turn. The
  // channel tracker still retains its route across that bubble.
  if (locked_) {
    auto p = locked_->port;
    auto v = locked_->vc;
    if (!requesting(contenders.requests[p][v]) || !result.remaining[p][v]) {
      locked_.reset();
    }
  }
  if (!result.chosen) {
    return;
  }
  if (!result.launched) {
    counters_.stalls += result.empty != 0;
    counters_.blocked += result.occupied != 0;
    return;
  }
  for (auto& branch : result.branches) {
    counters_.branches += branch.has_value();
  }
  auto input = *result.chosen;
  auto& state = state_[input.port][input.vc];
  locked_ = input;
  state.locked = true;
  if (result.done[input.port][input.vc]) {
    ++counters_.retired;
    state.pending = 0;
    if (contenders.heads[input.port][input.vc]->header.ends()) {
      state = {};
      locked_.reset();
      cursor_ = (input.index() + 1) % slots;
      ++counters_.tails;
    }
  } else {
    ++counters_.delayed;
    state.pending = result.remaining[input.port][input.vc] & ~result.launched;
    if (state.partials < 31) {
      ++state.partials;
    }
  }
}

Forks Replicator::advance(const Contenders& contenders, const CreditState& credits,
                         const Grid<bool>& reserved, const Stalls& switching,
                         const Stalls& stalled) {
  Forks result;
  result.chosen = select(contenders, result);
  if (result.chosen) {
    distribute(contenders, credits, reserved, switching, stalled, result);
  }
  commit(contenders, result);
  return result;
}

} // namespace vortex::b2::noc
