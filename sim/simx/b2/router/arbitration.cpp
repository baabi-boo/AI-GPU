// SPDX-License-Identifier: Apache-2.0
#include "arbitration.h"

namespace vortex::b2::noc {

namespace {

constexpr size_t arity = virtual_channels;
static_assert(arity == directions, "the two switch passes require equal fan-in");

struct Contest {
  Channels<bool> boosted{};
  uint8_t escaping = 0;
  Deficits members{};

  Contest(const Contention& requests, const Policy& policy) {
    for (size_t i = 0; i < arity; ++i) {
      auto& candidate = requests[i];
      if (!candidate) {
        continue;
      }
      unsigned tier = static_cast<unsigned>(candidate->quality);
      if (tier >= members.size() || candidate->age >= 4096) {
        throw std::out_of_range("invalid NoC arbitration candidate");
      }
      bool escape = candidate->escape
                 || (policy.starvation && candidate->age >= policy.starvation);
      bool boost = policy.boost && candidate->age >= policy.boost;
      boosted[i] = boost || escape;
      if (escape) {
        tier = 3;
        escaping |= 1u << i;
      } else if (boost && tier < 3) {
        ++tier;
      }
      members[tier] |= 1u << i;
    }
  }

  Selection pick(uint8_t mask, size_t first, unsigned tier, Service service) const {
    for (size_t offset = 0; offset < arity; ++offset) {
      size_t i = (first + offset) % arity;
      if ((mask >> i) & 1) {
        return {i, tier, service, boosted[i]};
      }
    }
    throw std::logic_error("empty arbitration class");
  }
};

bool eligible(const Demand& demand, const CreditState& credits, const Stalls& stalled) {
  auto port = number(demand.output);
  auto lane = number(demand.channel);
  return demand.select && port < directions && lane < virtual_channels
      && !stalled[port] && !credits.pools[port][lane].empty();
}

} // namespace

Arbiter::Arbiter(const Policy& policy) {
  reset(policy);
}

void Arbiter::reload(const Policy& policy) {
  for (size_t q = 0; q < policy.weight.size(); ++q) {
    counters_.remaining[q] = policy.weight[q] ? policy.weight[q] : q + 1;
  }
}

void Arbiter::reset(const Policy& policy) {
  policy.pack();
  counters_ = {};
  first_ = {};
  escape_first_ = 0;
  reload(policy);
}

Winner Arbiter::choose(const Contention& requests, const Policy& policy) const {
  policy.pack();
  Contest contest(requests, policy);
  if (contest.escaping) {
    return contest.pick(contest.escaping, escape_first_, 3, Service::escape);
  }
  if (policy.strict && contest.members[3]) {
    return contest.pick(contest.members[3], first_[3], 3, Service::critical);
  }
  Winner reload;
  for (unsigned q = 4; q-- > 0;) {
    auto mask = contest.members[q];
    if (!mask) {
      continue;
    }
    if (counters_.remaining[q]) {
      return contest.pick(mask, first_[q], q, Service::normal);
    }
    if (!reload) {
      reload = contest.pick(mask, first_[q], q, Service::reload);
    }
  }
  return reload;
}

void Arbiter::acknowledge(const Selection& winner, const Policy& policy) {
  auto q = winner.tier;
  ++counters_.grants[q];
  auto next = (winner.index + 1) % arity;
  if (winner.service == Service::escape) {
    escape_first_ = next;
    return;
  }
  first_[q] = next;
  if (winner.service != Service::critical) {
    if (winner.service == Service::reload) {
      reload(policy);
      ++counters_.reloads;
    }
    --counters_.remaining[q];
  }
}

Winner Arbiter::advance(const Contention& requests, const Policy& policy, bool acknowledged) {
  auto winner = choose(requests, policy);
  if (winner && acknowledged) {
    acknowledge(*winner, policy);
  }
  return winner;
}

SwitchAllocator::SwitchAllocator(const Policy& policy) {
  reset(policy);
}

void SwitchAllocator::reset(const Policy& policy) {
  for (size_t i = 0; i < directions; ++i) {
    inputs_[i].reset(policy);
    outputs_[i].reset(policy);
  }
  grants_ = {};
  conflicts_ = 0;
  promoted_ = 0;
}

Switching SwitchAllocator::advance(const Grid<Demand>& requests, const CreditState& credits,
                                   const Policy& policy, const Stalls& stalled) {
  Switching result;
  Compass<Contention> second;
  for (size_t p = 0; p < directions; ++p) {
    Contention first;
    for (size_t v = 0; v < virtual_channels; ++v) {
      const auto& item = requests[p][v];
      if (eligible(item, credits, stalled)) {
        first[v] = Candidate{item.quality, item.age, item.escape};
      }
    }
    auto candidate = inputs_[p].choose(first, policy);
    if (candidate) {
      auto v = candidate->index;
      auto output = number(requests[p][v].output);
      second[output][p] = first[v];
      result.nominations[p] = candidate;
    }
  }

  Compass<bool> accepted{};
  for (size_t output = 0; output < directions; ++output) {
    auto award = outputs_[output].advance(second[output], policy, true);
    if (award) {
      size_t p = award->index;
      const auto& selected = *result.nominations[p];
      size_t v = selected.index;
      result.awards[output] = award;
      result.granted[p][v] = true;
      result.crossings[output] = Crosspoint{{p, v}, requests[p][v].channel, {}};
      inputs_[p].acknowledge(selected, policy);
      accepted[p] = true;
      ++grants_[output];
      promoted_ += award->promoted || selected.promoted;
    }
  }
  // Only a first-pass winner losing in the second pass is a
  // switch conflict. No credit or a busy output is not counted.
  for (size_t p = 0; p < directions; ++p) {
    conflicts_ += result.nominations[p].has_value() && !accepted[p];
  }
  return result;
}

SwitchCounts SwitchAllocator::counters() const {
  SwitchCounts result;
  result.conflicts = conflicts_;
  result.promoted = promoted_;
  result.per_port = grants_;
  for (size_t p = 0; p < directions; ++p) {
    const auto& served = outputs_[p].counters();
    result.grants += grants_[p];
    result.reloads += inputs_[p].counters().reloads + served.reloads;
    for (size_t q = 0; q < result.per_class.size(); ++q) {
      result.per_class[q] += served.grants[q];
    }
  }
  return result;
}

const ArbitrationCounts& SwitchAllocator::incoming(Direction port) const {
  return inputs_.at(number(port)).counters();
}

const ArbitrationCounts& SwitchAllocator::outgoing(Direction port) const {
  return outputs_.at(number(port)).counters();
}

} // namespace vortex::b2::noc
