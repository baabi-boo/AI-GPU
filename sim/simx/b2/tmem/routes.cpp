// SPDX-License-Identifier: Apache-2.0
#include "routes.h"

#include <algorithm>
#include <bitset>
#include <stdexcept>

namespace vortex::b2::tmem {

uint8_t ReadRoute::saved() const {
  return std::bitset<kLanes>(followers).count();
}

ReadRoute route_reads(const Transfer& lanes) {
  lanes.validate();
  ReadRoute result;
  std::array<uint8_t, kBanks> fanout{};
  for (size_t lane = 0; lane < kLanes; ++lane) {
    if (!lanes.active(lane)) {
      continue;
    }
    auto position = lanes.target[lane];
    auto bank = position.bank;
    result.peak_fanout = std::max(result.peak_fanout, ++fanout[bank]);
    if (!result.banks.active(bank)) {
      result.banks.valid |= 1u << bank;
      result.banks.addresses[bank] = position.word;
      continue;
    }
    if (!result.banks.matches(position)) {
      result.conflicting |= 1u << lane;
    }
    for (size_t prior = 0; prior < lane; ++prior) {
      if (lanes.active(prior) && lanes.target[prior].same_word(position)) {
        result.followers |= 1u << lane;
        break;
      }
    }
  }
  return result;
}

ReadCrossbar::ReadCrossbar(size_t latency) {
  if (!latency || latency > 4096) {
    throw std::invalid_argument("invalid tensor memory response latency");
  }
  pipe_.resize(latency);
}

void ReadCrossbar::reset() {
  std::fill(pipe_.begin(), pipe_.end(), Destinations{});
  slot_ = 0;
  activity_ = {};
}

bool ReadCrossbar::busy() const {
  return std::any_of(pipe_.begin(), pipe_.end(), [](const auto& entry) {
    return entry.valid != 0;
  });
}

Arrivals ReadCrossbar::resolve(const BankReplies& responses) const {
  const auto& destinations = pipe_[slot_];
  Arrivals result;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    auto bank = destinations.banks[lane];
    auto bank_bit = 1u << bank;
    auto lane_bit = 1u << lane;
    result.lanes.data[lane] = responses.data[bank];
    if (!(destinations.valid & lane_bit)) {
      continue;
    }
    if (!(responses.valid & bank_bit)) {
      result.missing |= lane_bit;
      continue;
    }
    result.lanes.valid |= lane_bit;
    if (responses.corrected & bank_bit) {
      result.lanes.corrected |= lane_bit;
    }
    if (responses.failed & bank_bit) {
      result.lanes.failed |= lane_bit;
    }
  }
  return result;
}

ReadEdge ReadCrossbar::advance(const Transfer& lanes, const BankReplies& responses) {
  ReadEdge edge{route_reads(lanes), resolve(responses)};
  auto& destinations = pipe_[slot_];
  destinations.valid = lanes.valid;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    destinations.banks[lane] = lanes.target[lane].bank;
  }
  slot_ = (slot_ + 1) % pipe_.size();
  activity_.coalesced += edge.request.saved();
  activity_.issued += std::bitset<kBanks>(edge.request.banks.valid).count();
  activity_.requested += std::bitset<kLanes>(lanes.valid).count();
  activity_.delivered += std::bitset<kLanes>(edge.response.lanes.valid).count();
  activity_.missing += std::bitset<kLanes>(edge.response.missing).count();
  activity_.conflicts += edge.request.conflicting != 0;
  activity_.peak_fanout = std::max(activity_.peak_fanout, edge.request.peak_fanout);
  return edge;
}

WriteRoute route_writes(const Transfer& lanes, uint32_t available) {
  lanes.validate();
  WriteRoute result;
  auto& banks = result.banks;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    if (!lanes.active(lane)) {
      continue;
    }
    auto position = lanes.target[lane];
    auto bank = position.bank;
    auto mask = lanes.enable[lane];
    auto bank_bit = 1u << bank;
    auto lane_bit = 1u << lane;
    if (!(available & bank_bit)) {
      result.blocked |= lane_bit;
      continue;
    }
    if (!mask) {
      result.accepted |= lane_bit;
      continue;
    }
    if (banks.targets.active(bank)) {
      if (banks.targets.addresses[bank] != position.word) {
        result.mismatched |= lane_bit;
      }
      if (banks.enable[bank] & mask) {
        result.overlapping |= lane_bit;
      }
      if ((result.mismatched | result.overlapping) & lane_bit) {
        continue;
      }
      result.merged |= bank_bit;
    } else {
      banks.targets.valid |= bank_bit;
      banks.targets.addresses[bank] = position.word;
    }
    result.accepted |= lane_bit;
    result.contributors[bank] |= lane_bit;
    banks.data[bank] = merge_bytes(banks.data[bank], lanes.data[lane], mask);
    banks.enable[bank] |= mask;
    if (banks.enable[bank] == 0xff) {
      result.full |= bank_bit;
    }
  }
  result.rejected = lanes.valid & ~result.accepted;
  return result;
}

WriteRoute WriteCrossbar::advance(const Transfer& lanes, uint32_t available) {
  auto route = route_writes(lanes, available);
  auto issued = std::bitset<kBanks>(route.banks.targets.valid).count();
  auto full = std::bitset<kBanks>(route.full).count();
  activity_.issued += issued;
  activity_.merged += std::bitset<kBanks>(route.merged).count();
  activity_.rejected += std::bitset<kLanes>(route.rejected).count();
  activity_.full += full;
  activity_.partial += issued - full;
  for (auto mask : route.banks.enable) {
    activity_.bytes += std::bitset<kWordBytes>(mask).count();
  }
  return route;
}

} // namespace vortex::b2::tmem
