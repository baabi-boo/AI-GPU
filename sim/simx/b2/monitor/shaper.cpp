// SPDX-License-Identifier: Apache-2.0
#include "shaper.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

size_t tier(Quality quality) {
  if (quality > Quality::critical) {
    throw std::out_of_range("NoC token class out of range");
  }
  return static_cast<size_t>(quality);
}

uint8_t debt_cap(size_t q) {
  return 8 * (q + 1);
}

uint8_t scaled(uint8_t step, size_t q, Severity backoff) {
  if (q == tier(Quality::critical)) {
    return step;
  }
  if (backoff == Severity::critical) {
    return step > 2 ? step >> 2 : 1;
  }
  if (backoff == Severity::severe) {
    return step > 1 ? step >> 1 : 1;
  }
  return step;
}

uint8_t cost(const Attempt& request) {
  return request.cost ? request.cost : 1;
}

Color classify(const Attempt& request, const Shaping& config, const Tokens& tokens) {
  if (!config.enabled || (config.strict && request.quality == Quality::critical)) {
    return Color::green;
  }
  if (tokens.burst >= cost(request)) {
    if (tokens.normal >= cost(request)) {
      return Color::green;
    }
    if (tokens.debt < debt_cap(tier(request.quality))) {
      return Color::yellow;
    }
  }
  return Color::red;
}

} // namespace

Shaper::Shaper(const Geometry& geometry, const Policy& policy)
    : nodes_(geometry.size()) {
  reset(policy);
}

void Shaper::reset(const Policy& policy) {
  policy.pack();
  period_ = 8;
  timer_ = 0;
  totals_ = {};
  decisions_ = {};
  for (size_t q = 0; q < rates_.size(); ++q) {
    Rate rate;
    rate.quality = static_cast<Quality>(q);
    rate.committed = policy.weight[q] ? policy.weight[q] * 2 : 4 * (q + 1);
    rate.peak = rate.committed + 8;
    rate.normal_cap = (q + 1) * 32;
    rate.burst_cap = rate.normal_cap + 32;
    totals_.low_water[q] = rate.burst_cap;
    rates_[q] = rate;
    for (uint32_t node = 0; node < nodes_; ++node) {
      tokens_[node][q] = Tokens{rate.normal_cap, rate.burst_cap, 0};
    }
  }
}

const Tokens& Shaper::balance(uint32_t node, Quality quality) const {
  if (node >= nodes_) {
    throw std::out_of_range("invalid token node");
  }
  return tokens_[node][tier(quality)];
}

const Permission& Shaper::output(uint32_t node) const {
  if (node >= nodes_) {
    throw std::out_of_range("invalid token node");
  }
  return decisions_[node];
}

void Shaper::validate(const Nodes<Attempt>& traffic, const Shaping& config) const {
  if (config.backoff > Severity::critical) {
    throw std::out_of_range("invalid NoC token backoff");
  }
  if (config.update) {
    auto& rate = *config.update;
    tier(rate.quality);
    if (rate.normal_cap >= 4096 || rate.burst_cap >= 4096) {
      throw std::out_of_range("NoC token capacity exceeds twelve bits");
    }
  }
  for (uint32_t node = 0; node < nodes_; ++node) {
    tier(traffic[node].quality);
    if (traffic[node].cost >= 16) {
      throw std::out_of_range("NoC injection cost exceeds four bits");
    }
  }
}

void Shaper::configure(const Rate& update) {
  auto& rate = rates_[tier(update.quality)];
  if (update.committed) {
    rate.committed = update.committed;
  }
  if (update.peak) {
    rate.peak = update.peak;
  }
  if (update.normal_cap) {
    rate.normal_cap = update.normal_cap;
  }
  if (update.burst_cap) {
    rate.burst_cap = update.burst_cap;
  }
  if (update.period) {
    period_ = update.period;
  }
  ++totals_.updates;
}

void Shaper::inspect(uint32_t node, const Attempt& input, const Shaping& config, Epoch& events) {
  auto& advice = decisions_[node];
  uint8_t debt = 0;
  for (size_t q = 0; q < rates_.size(); ++q) {
    const auto& token = tokens_[node][q];
    totals_.low_water[q] = std::min(totals_.low_water[q], token.burst);
    events.empty[q] |= token.normal == 0;
    debt = std::max(debt, token.debt);
    bool strict = config.strict && q == tier(Quality::critical);
    advice.throttle[q] = config.enabled && !strict && (!token.burst || token.debt >= debt_cap(q));
  }
  auto q = tier(input.quality);
  totals_.peak_debt[node] = std::max(totals_.peak_debt[node], debt);
  advice.alert = debt >= (config.alert ? config.alert : 16);
  advice.color = classify(input, config, tokens_[node][q]);
  advice.allowed = advice.color != Color::red;
  if (input.valid) {
    if (advice.color == Color::red) {
      events.red[q] = true;
      ++totals_.denied[node];
    } else if (input.acknowledge) {
      (advice.color == Color::green ? events.green : events.yellow)[q] = true;
    }
  }
}

void Shaper::refill(uint32_t node, Severity backoff) {
  for (size_t q = 0; q < rates_.size(); ++q) {
    const auto& rate = rates_[q];
    auto& token = tokens_[node][q];
    auto committed = scaled(rate.committed, q, backoff);
    auto peak = scaled(rate.peak, q, backoff);
    auto repaid = std::min(token.debt, committed);
    token.debt -= repaid;
    token.normal = std::min<unsigned>(rate.normal_cap, token.normal + committed - repaid);
    token.burst = std::min<unsigned>(rate.burst_cap, token.burst + peak);
  }
}

void Shaper::debit(uint32_t node, const Attempt& input) {
  auto& token = tokens_[node][tier(input.quality)];
  auto charge = cost(input);
  token.burst -= std::min<uint16_t>(charge, token.burst);
  if (decisions_[node].color == Color::green) {
    token.normal -= std::min<uint16_t>(charge, token.normal);
  } else if (token.debt <= 240) {
    token.debt += charge;
  }
  totals_.consumed += charge;
}

void Shaper::advance(const Nodes<Attempt>& traffic, const Shaping& config) {
  validate(traffic, config);
  bool congested = config.backoff >= Severity::severe;
  auto interval = congested ? std::min(240, period_ * 2) : period_;
  Epoch event;
  event.refill = timer_ >= interval;
  if (event.refill) {
    timer_ = 0;
    ++totals_.periods;
  } else {
    ++timer_;
  }
  totals_.backoff += congested && config.enabled;
  for (uint32_t node = 0; node < nodes_; ++node) {
    const auto& input = traffic[node];
    inspect(node, input, config, event);
    if (event.refill) {
      refill(node, config.backoff);
    }
    if (config.enabled && input.valid && input.acknowledge && decisions_[node].allowed) {
      debit(node, input);
    }
  }

  // All writers of a given color/class increment the same prior
  // counter on an edge. Debit volume instead sums all charged nodes.
  for (size_t q = 0; q < rates_.size(); ++q) {
    totals_.green[q] += event.green[q];
    totals_.yellow[q] += event.yellow[q];
    totals_.red[q] += event.red[q];
    totals_.empty[q] += config.enabled && event.empty[q];
  }
  if (config.update) {
    configure(*config.update);
  }
}

} // namespace vortex::b2::noc
