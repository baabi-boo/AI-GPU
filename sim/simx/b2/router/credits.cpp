// SPDX-License-Identifier: Apache-2.0
#include "credits.h"

namespace vortex::b2::noc {

Credits::Credits(const Geometry& geometry)
    : depth_(geometry.depth())
    , threshold_(depth_ > 4 ? depth_ / 4 : 1) {
  reset();
}

void Credits::reset() {
  state_ = {};
  for (auto& port : state_.pools) {
    for (auto& pool : port) {
      pool.available = depth_;
      pool.minimum = depth_;
    }
  }
}

void Credits::check(const Transfers& input) const {
  for (size_t p = 0; p < directions; ++p) {
    auto sent = input.sent[p];
    if ((input.returns[p] >> virtual_channels) || (sent && number(*sent) >= 8)) {
      throw std::out_of_range("NoC credit input exceeds wire width");
    }
  }
}

CreditState Credits::signals(const Transfers& input) const {
  check(input);
  CreditState result = state_;
  for (size_t p = 0; p < directions; ++p) {
    auto sent = input.sent[p];
    if (sent && number(*sent) >= virtual_channels) {
      result.pools[p][0].fault = true;
    }
  }
  return result;
}

void Credits::update(Pool& pool, Counts& counters, bool send, bool refund) {
  counters.consumed += send;
  counters.returned += refund;
  // A credit arriving on this edge is unavailable to a new sender.
  // On a simultaneous valid send/return, a full lane remains full.
  if (send && pool.empty()) {
    pool.underflow = true;
  } else if (send) {
    --pool.available;
  }
  if (refund && pool.available == depth_) {
    pool.overflow = true;
  } else if (refund) {
    ++pool.available;
  }
  if (pool.available < pool.minimum) {
    pool.minimum = pool.available;
  }
  pool.fault = pool.underflow || pool.overflow;
  pool.outstanding = depth_ - pool.available;
  pool.low = pool.available <= threshold_;
}

void Credits::advance(const Transfers& input) {
  check(input);
  state_.balanced = true;
  bool stalled = false;
  for (size_t p = 0; p < directions; ++p) {
    auto& pools = state_.pools[p];
    auto& counters = state_.activity[p];
    auto sent = input.sent[p];
    if (sent && number(*sent) >= virtual_channels) {
      pools[0].underflow = true;
    }
    bool empty = false;
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto& pool = pools[v];
      empty |= pool.empty();
      update(pool, counters, sent && number(*sent) == v, (input.returns[p] >> v) & 1);
      state_.balanced &= pool.full();
    }
    if (!empty) {
      counters.streak = 0;
    } else if (counters.streak < UINT16_MAX) {
      ++counters.streak;
    }
    stalled |= empty;
  }
  state_.stalls += stalled;
}

Watchdog::Watchdog(uint8_t cooldown)
    : interval_(cooldown) {
  if (!cooldown || cooldown > 15) {
    throw std::invalid_argument("invalid router escape cooldown");
  }
}

void Watchdog::reset() {
  state_ = {};
  remaining_ = 0;
}

void Watchdog::advance(const Grid<Demand>& requests, Threshold threshold) {
  if (threshold.limit >= 4096 || (threshold.available >> directions)
      || (threshold.reserved >> directions)) {
    throw std::out_of_range("router escape control exceeds wire width");
  }
  uint16_t limit = threshold.limit ? threshold.limit : 256;
  uint16_t warn = limit > 4 ? limit - limit / 4 : limit;
  bool active = false;
  uint16_t age = 0;
  Alarm next;
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      const auto& request = requests[p][v];
      if (request.age >= 4096) {
        throw std::out_of_range("router request age exceeds twelve bits");
      }
      if (!request.valid || !request.busy()) {
        continue;
      }
      if (request.age > next.age) {
        next.age = request.age;
        next.oldest_port = p;
        next.oldest_channel = v;
      }
      active |= request.escape;
      if (request.age >= warn) {
        next.port_warning |= 1u << p;
      }
      if (request.age >= limit) {
        next.alert = true;
        if (threshold.enabled && !request.escape && !request.multicast && request.age > age) {
          next.promotion = std::make_pair(p, v);
          age = request.age;
        }
      }
    }
  }

  // Resource tests are global and independent. A credit and an
  // unreserved channel need not belong to the same output here.
  if (remaining_ || !threshold.available || threshold.reserved == (1u << directions) - 1) {
    next.promotion.reset();
  }
  if (next.promotion) {
    remaining_ = interval_;
  } else if (remaining_) {
    --remaining_;
  }
  next.occupied = state_.occupied + active;
  next.trips = state_.trips + (next.alert && !state_.alert);
  next.promotions = state_.promotions + next.promotion.has_value();
  state_ = next;
}

void Watchdog::advance(const Grid<Demand>& requests, const CreditState& credits,
                       const Grid<bool>& reserved, bool enabled, uint16_t limit) {
  Threshold threshold;
  threshold.enabled = enabled;
  threshold.limit = limit;
  auto escape = number(Network::escape);
  for (size_t p = 0; p < directions; ++p) {
    if (!credits.pools[p][escape].empty()) {
      threshold.available |= 1u << p;
    }
    if (reserved[p][escape]) {
      threshold.reserved |= 1u << p;
    }
  }
  advance(requests, threshold);
}

} // namespace vortex::b2::noc
