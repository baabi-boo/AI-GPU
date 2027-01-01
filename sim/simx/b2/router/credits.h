// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "circuits.h"

namespace vortex::b2::noc {

/// Outgoing resource accounting. A crossbar may consume one credit on
/// each port. Independent feedback wires can return several at once.
struct Transfers {
  Compass<std::optional<Network>> sent;
  Compass<uint8_t> returns{};
};

struct Pool {
  uint8_t available = 0;
  uint8_t minimum = 0;
  uint8_t outstanding = 0;
  bool low = false;
  bool underflow = false;
  bool overflow = false;
  bool fault = false;

  bool full() const {
    return !outstanding;
  }

  bool empty() const {
    return !available;
  }
};

struct Counts {
  uint32_t consumed = 0;
  uint32_t returned = 0;
  uint16_t streak = 0;
};

struct CreditState {
  Grid<Pool> pools{};
  Compass<Counts> activity{};
  bool balanced = true;
  uint32_t stalls = 0;
};

class Credits {
public:
  explicit Credits(const Geometry& geometry);

  void reset();
  CreditState signals(const Transfers& input) const;
  void advance(const Transfers& input);

  const CreditState& state() const {
    return state_;
  }

private:
  void update(Pool& pool, Counts& counters, bool send, bool refund);
  void check(const Transfers& input) const;

  uint8_t depth_;
  uint8_t threshold_;
  CreditState state_;
};

struct Alarm {
  std::optional<std::pair<size_t, size_t>> promotion;
  uint8_t port_warning = 0;
  bool alert = false;
  uint16_t age = 0;
  size_t oldest_port = 0;
  size_t oldest_channel = 0;
  uint32_t trips = 0;
  uint32_t promotions = 0;
  uint32_t occupied = 0;

  bool promoted(size_t port, size_t channel) const {
    return promotion && promotion->first == port && promotion->second == channel;
  }
};

struct Threshold {
  bool enabled = false;
  uint16_t limit = 0;
  uint8_t available = 0;
  uint8_t reserved = 0;
};

/// The registered escape request nominates one contender on expiry.
/// Allocation still resolves the actual output reservation.
class Watchdog {
public:
  explicit Watchdog(uint8_t cooldown = 4);

  void reset();
  void advance(const Grid<Demand>& requests, Threshold threshold);
  void advance(const Grid<Demand>& requests, const CreditState& credits,
               const Grid<bool>& reserved, bool enabled, uint16_t limit);

  const Alarm& state() const {
    return state_;
  }

private:
  uint8_t interval_;
  uint8_t remaining_ = 0;
  Alarm state_;
};

} // namespace vortex::b2::noc
