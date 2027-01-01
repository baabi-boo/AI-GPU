// SPDX-License-Identifier: Apache-2.0
#include "conflicts.h"

#include <algorithm>
#include <bitset>
#include <stdexcept>

namespace vortex::b2::tmem {

ConflictQueue::ConflictQueue(Direction direction) : direction_(direction) {
  if (direction != Direction::Read && direction != Direction::Write) {
    throw std::invalid_argument("unknown tensor bank access direction");
  }
}

void ConflictQueue::reset() {
  buffer_ = {};
  priority_ = 0;
  conflict_cycles_ = 0;
  activity_ = {};
}

Selection ConflictQueue::observe(const Transfer& input, uint32_t available) const {
  Selection choice;
  choice.ready = ready();
  choice.conflict_cycles = conflict_cycles_;
  const auto& candidate = choice.ready ? input : buffer_;
  if (choice.ready) {
    input.validate();
  }
  choice.granted = candidate;
  choice.granted.valid = 0;
  BankTargets claimed;
  BankMasks bytes{};
  std::array<uint8_t, kBanks> demand{};

  for (size_t offset = 0; offset < kLanes; ++offset) {
    auto lane = (priority_ + offset) % kLanes;
    if (!candidate.active(lane)) {
      continue;
    }
    auto position = candidate.target[lane];
    auto bank = position.bank;
    auto mask = candidate.enable[lane];
    auto lane_bit = 1u << lane;
    auto bank_bit = 1u << bank;
    choice.ways = std::max(choice.ways, ++demand[bank]);
    if (!(available & bank_bit)) {
      choice.unavailable |= lane_bit;
      continue;
    }
    if (claimed.active(bank)) {
      if (claimed.addresses[bank] != position.word) {
        continue;
      }
      if (direction_ == Direction::Write && (bytes[bank] & mask)) {
        continue;
      }
      choice.combined |= lane_bit;
    } else {
      claimed.valid |= bank_bit;
      claimed.addresses[bank] = position.word;
    }
    bytes[bank] |= mask;
    choice.granted.valid |= lane_bit;
  }

  choice.deferred = candidate.valid & ~choice.granted.valid;
  return choice;
}

Selection ConflictQueue::advance(const Transfer& input, uint32_t available) {
  auto choice = observe(input, available);
  if (choice.ready && input.valid) {
    ++activity_.accepted;
    ++activity_.peak_demand[choice.ways];
    activity_.serialized += choice.deferred != 0;
    buffer_ = input;
  }
  activity_.granted += std::bitset<kLanes>(choice.granted.valid).count();
  activity_.combined += std::bitset<kLanes>(choice.combined).count();
  activity_.occupied += !choice.ready;
  activity_.stalled += choice.unavailable != 0;
  conflict_cycles_ += choice.deferred != 0;
  buffer_.valid = choice.deferred;

  // Rotate once when a group needs serialization, and once on the
  // final deferred issue. A group that finishes immediately does neither.
  if (choice.ready == bool(choice.deferred)) {
    priority_ = (priority_ + 1) % kLanes;
  }
  return choice;
}

} // namespace vortex::b2::tmem
