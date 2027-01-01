// SPDX-License-Identifier: Apache-2.0
#include "age.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

uint16_t threshold(AgePolicy policy) {
  if (policy.escalation >= 4096) {
    throw std::out_of_range("NoC age threshold exceeds twelve bits");
  }
  return policy.escalation ? policy.escalation : 64;
}

size_t bin(uint16_t age, uint16_t limit) {
  if (age < (limit >> 2)) {
    return 0;
  }
  if (age < (limit >> 1)) {
    return 1;
  }
  return age < limit ? 2 : 3;
}

} // namespace

AgeMatrix::AgeMatrix(unsigned count)
    : count_(count) {
  if (count < 2 || count > max_arbitrands) {
    throw std::invalid_argument("invalid NoC age matrix width");
  }
  mask_ = UINT32_MAX >> (32 - count);
  reset();
}

void AgeMatrix::reset() {
  previous_ = 0;
  totals_ = {};
  lanes_ = {};
  for (unsigned i = 0; i < count_; ++i) {
    lanes_[i].older = (uint32_t{1} << i) - 1;
  }
}

uint16_t AgeMatrix::wait(unsigned index) const {
  if (index >= count_) {
    throw std::out_of_range("invalid NoC age index");
  }
  return lanes_[index].age;
}

uint16_t AgeMatrix::peak(unsigned index) const {
  if (index >= count_) {
    throw std::out_of_range("invalid NoC age index");
  }
  return lanes_[index].peak;
}

AgeAward AgeMatrix::signals(const AgeRequests& requests, AgePolicy policy) const {
  if ((requests.active | requests.boost) & ~mask_) {
    throw std::out_of_range("NoC age request exceeds lane count");
  }
  AgeAward result;
  auto limit = threshold(policy);
  auto warning = limit > 4 ? limit - limit / 4 : limit;
  auto cap = policy.consecutive ? policy.consecutive : 8;
  uint16_t youngest = 4095;
  uint32_t damped = 0;
  uint32_t flagged = 0;
  uint32_t top = 0;
  uint8_t highest = 0;
  for (unsigned i = 0; i < count_; ++i) {
    uint32_t bit = uint32_t{1} << i;
    auto weight = requests.weights[i];
    if (weight > 3) {
      throw std::out_of_range("NoC age weight exceeds two bits");
    }
    if (!(requests.active & bit)) {
      continue;
    }
    const auto& lane = lanes_[i];
    result.oldest = std::max(result.oldest, lane.age);
    youngest = std::min(youngest, lane.age);
    if (lane.age >= warning) {
      flagged |= bit;
    }
    if (lane.age >= limit) {
      result.starving |= bit;
    }
    if (lane.consecutive >= cap) {
      damped |= bit;
    }
    if (weight > highest) {
      highest = weight;
      top = 0;
    }
    if (weight == highest) {
      top |= bit;
    }
  }
  if (!requests.active) {
    return result;
  }

  result.spread = result.oldest - youngest;
  uint32_t eligible = result.starving | (requests.active & requests.boost);
  if (eligible) {
    result.escalated = true;
  } else if (flagged) {
    eligible = flagged;
  } else if (requests.active & ~damped) {
    eligible = requests.active & ~damped;
    if (!policy.strict && (eligible & top)) {
      eligible &= top;
    }
    result.damped = damped != 0;
  } else {
    eligible = requests.active;
  }

  // A cyclic suborder can survive a request withdrawal. If no
  // contender wins every pairwise comparison, choose the first.
  for (unsigned i = 0; i < count_; ++i) {
    auto bit = uint32_t{1} << i;
    if (eligible & bit) {
      bool oldest = !(lanes_[i].older & eligible);
      if (!result.grant || oldest) {
        result.grant = bit;
        result.index = i;
      }
      if (oldest) {
        break;
      }
    }
  }
  return result;
}

void AgeMatrix::reorder(uint32_t active, uint32_t winner) {
  uint32_t incoming = active & ~previous_;
  uint32_t waiting = active & previous_;
  for (unsigned i = 0; i < count_; ++i) {
    auto bit = uint32_t{1} << i;
    auto& lane = lanes_[i];
    if (winner == bit) {
      lane.older = mask_ ^ bit;
      lane.age = 0;
      if (lane.consecutive < UINT8_MAX) {
        ++lane.consecutive;
      }
      continue;
    }
    if (incoming & bit) {
      lane.older |= waiting;
    } else if (waiting & bit) {
      lane.older &= ~incoming;
    }
    lane.older &= ~winner;
    if (!(active & bit)) {
      lane.age = 0;
      lane.consecutive = 0;
    } else {
      if (winner) {
        lane.consecutive = 0;
      }
      lane.peak = std::max(lane.peak, lane.age);
      if (lane.age < 4095) {
        ++lane.age;
      }
    }
  }
  previous_ = active;
}

void AgeMatrix::account(const AgeAward& award, uint16_t limit, bool acknowledge) {
  totals_.spread = award.spread;
  if (award.starving) {
    ++totals_.streak;
    totals_.longest = std::max(totals_.longest, totals_.streak);
  } else {
    totals_.streak = 0;
  }
  if (acknowledge && award.grant) {
    ++totals_.grants;
    ++totals_.served[award.index];
    totals_.escalated += award.escalated;
    totals_.preemptions += award.damped;
    ++totals_.histogram[bin(lanes_[award.index].age, limit)];
  }
}

AgeAward AgeMatrix::advance(const AgeRequests& requests, AgePolicy policy, bool acknowledge) {
  auto result = signals(requests, policy);
  account(result, threshold(policy), acknowledge);
  reorder(requests.active, acknowledge ? result.grant : 0);
  return result;
}

} // namespace vortex::b2::noc
