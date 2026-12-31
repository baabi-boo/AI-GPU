// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/contract.hpp"

namespace aigpu::dnn::delta {

using Config = aigpu_delta_shape;
using Sizes = aigpu_delta_sizes;
using Arrays = aigpu_delta_arrays;
using kernels::Interval;

enum Scratch : size_t {
  Tape,
  Carry,
  QueryNorm,
  KeyNorm,
  BetaPair,
  Retention,
  StepSlope,
  RateSlope,
  ValueRetention,
  QueryAdjoint,
  KeyAdjoint,
  DecayAdjoint,
  RatePartial,
  BiasPartial,
  ScratchCount
};

struct Model : batch::Sequence<Config, AIGPU_DELTA_COUNT, 7, ScratchCount> {
  bool normalized() const {
    return flag(AIGPU_DELTA_NORMALIZE_Q | AIGPU_DELTA_NORMALIZE_K);
  }

  bool prepared() const {
    return normalized() || has(AIGPU_DELTA_BETA) || has(AIGPU_DELTA_DECAY)
                         || has(AIGPU_DELTA_VALUE_DECAY);
  }

  bool step() const {
    return wants(AIGPU_DELTA_DECAY) || wants(AIGPU_DELTA_DT_BIAS);
  }

  bool decay() const {
    return step() || wants(AIGPU_DELTA_LOG_A);
  }

  bool parameters() const {
    return wants(AIGPU_DELTA_LOG_A) || wants(AIGPU_DELTA_DT_BIAS);
  }

  bool shared() const {
    return wants(AIGPU_DELTA_Q) || wants(AIGPU_DELTA_K);
  }

  bool saved() const {
    return shared() || wants(AIGPU_DELTA_BETA) || decay() || wants(AIGPU_DELTA_VALUE_DECAY);
  }

  bool recurrent() const {
    return (config.gradients & ~(bit(AIGPU_DELTA_Q) | bit(AIGPU_DELTA_GATE))) != 0;
  }

  bool reverse() const {
    return recurrent() || wants(AIGPU_DELTA_Q);
  }

  size_t fanout() const {
    return config.heads / config.groups;
  }

  size_t decays() const {
    return flag(AIGPU_DELTA_KEY_DECAY) ? config.keys : 1;
  }

  size_t vectors() const {
    return rows() * config.groups;
  }

  size_t samples() const {
    return rows() * config.heads;
  }

  size_t heads() const {
    return size_t(config.batches) * config.heads;
  }

  size_t states() const {
    return heads() * config.keys * config.values;
  }

  size_t windows() const {
    return config.checkpoint ? kernels::ceil_div(config.tokens, config.checkpoint) : 1;
  }

  /// A window's last matrix is retained until its neighbors finish
  /// using it. Every other matrix can share a slot across windows.
  size_t length() const {
    if (!saved()) {
      return 1;
    }
    return config.checkpoint ? (windows() - 1) + config.checkpoint : config.tokens;
  }

  size_t slot(size_t time) const {
    if (!saved()) {
      return 0;
    }
    if (!config.checkpoint) {
      return time;
    }
    size_t local = time % config.checkpoint;
    return time + 1 == config.tokens || local + 1 == config.checkpoint
         ? time / config.checkpoint : windows() + local;
  }

  Interval window(size_t index) const {
    if (!config.checkpoint) {
      return {0, config.tokens};
    }
    size_t start = index * config.checkpoint;
    return {start, start + kernels::minimum<size_t>(config.tokens - start, config.checkpoint)};
  }

  size_t operand_count(size_t index) const {
    switch (index) {
    case AIGPU_DELTA_Q:
    case AIGPU_DELTA_K:
      return vectors() * config.keys;
    case AIGPU_DELTA_V:
    case AIGPU_DELTA_GATE:
    case AIGPU_DELTA_VALUE_DECAY:
      return samples() * config.values;
    case AIGPU_DELTA_BETA:
      return samples();
    case AIGPU_DELTA_DECAY:
      return samples() * decays();
    case AIGPU_DELTA_LOG_A:
    case AIGPU_DELTA_DT_BIAS:
      return config.heads;
    case AIGPU_DELTA_INITIAL:
      return states();
    default:
      return 0;
    }
  }

  size_t count(size_t plane) const {
    switch (plane) {
    case Tape:
      return states() * length();
    case Carry:
      return recurrent() ? states() * 2 : 0;
    case QueryNorm:
      return flag(AIGPU_DELTA_NORMALIZE_Q) ? vectors() : 0;
    case KeyNorm:
      return flag(AIGPU_DELTA_NORMALIZE_K) ? vectors() : 0;
    case BetaPair:
      return flag(AIGPU_DELTA_SIGMOID_BETA) ? samples() * 2 : 0;
    case Retention:
      return has(AIGPU_DELTA_DECAY) ? samples() * decays() : 0;
    case StepSlope:
      return step() && flag(AIGPU_DELTA_SOFTPLUS) ? samples() * decays() : 0;
    case RateSlope:
      return wants(AIGPU_DELTA_LOG_A) ? samples() * decays() : 0;
    case ValueRetention:
      return has(AIGPU_DELTA_VALUE_DECAY) ? samples() * config.values : 0;
    case QueryAdjoint:
      return wants(AIGPU_DELTA_Q) ? 2 * size_t(config.batches) * config.groups * config.keys : 0;
    case KeyAdjoint:
      return wants(AIGPU_DELTA_K) ? 2 * size_t(config.batches) * config.groups * config.keys : 0;
    case DecayAdjoint:
      return decay() ? 2 * heads() * decays() : 0;
    case RatePartial:
      return wants(AIGPU_DELTA_LOG_A) ? 2 * heads() : 0;
    case BiasPartial:
      return wants(AIGPU_DELTA_DT_BIAS) ? 2 * heads() : 0;
    case Result:
      return samples() * config.values;
    case Final:
      return flag(AIGPU_DELTA_FINAL) ? states() : 0;
    case Upstream:
      return config.gradients ? samples() * config.values : 0;
    case FinalUpstream:
      return flag(AIGPU_DELTA_FINAL_UPSTREAM) ? states() : 0;
    case Enabled:
      return flag(AIGPU_DELTA_ENABLED) ? rows() : 0;
    case Reset:
      return flag(AIGPU_DELTA_RESET) ? rows() : 0;
    default:
      return extent(*this, plane);
    }
  }

  Status check() const {
    constexpr uint32_t allowed = AIGPU_DELTA_NORMALIZE_Q | AIGPU_DELTA_NORMALIZE_K
        | AIGPU_DELTA_SIGMOID_BETA | AIGPU_DELTA_KEY_DECAY | AIGPU_DELTA_SOFTPLUS
        | AIGPU_DELTA_ADDITIVE | AIGPU_DELTA_SILU_GATE | AIGPU_DELTA_ENABLED
        | AIGPU_DELTA_RESET | AIGPU_DELTA_FINAL | AIGPU_DELTA_FINAL_UPSTREAM;
    Status status = flags(allowed);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (!c.batches || !c.tokens || !c.heads || !c.groups || c.heads % c.groups
        || !c.keys || !c.values) {
      return Status::invalid_shape;
    }
    if ((flag(AIGPU_DELTA_SIGMOID_BETA) && !has(AIGPU_DELTA_BETA))
        || (flag(AIGPU_DELTA_KEY_DECAY | AIGPU_DELTA_SOFTPLUS) && !has(AIGPU_DELTA_DECAY))
        || ((has(AIGPU_DELTA_LOG_A) || has(AIGPU_DELTA_DT_BIAS)) && !flag(AIGPU_DELTA_SOFTPLUS))
        || (flag(AIGPU_DELTA_SILU_GATE) && !has(AIGPU_DELTA_GATE))
        || (flag(AIGPU_DELTA_FINAL_UPSTREAM) && (!flag(AIGPU_DELTA_FINAL) || !c.gradients))
        || (c.checkpoint && (c.checkpoint < 2 || c.checkpoint >= c.tokens || !saved()))) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(c.scale) || !kernels::finite(c.epsilon)) {
      return Status::nonfinite;
    }
    if (!(c.scale > 0) || (normalized() ? c.epsilon <= 0 : c.epsilon != 0)) {
      return Status::invalid_argument;
    }
    size_t n;
    size_t state;
    size_t sample;
    // A bound on B*H*D*V also covers all per-head and per-group
    // temporary gradients. Each compensated sum requires two doubles.
    if (!kernels::checked_mul(c.batches, c.heads, n)
        || !kernels::checked_mul(n, c.keys, state)
        || !kernels::checked_mul(state, c.values, state)
        || !kernels::checked_mul(state, 2, n)
        || !kernels::checked_mul(state, length(), n)
        || !kernels::checked_mul(c.batches, c.tokens, n)
        || !kernels::checked_mul(n, c.heads, sample)
        || !kernels::checked_mul(sample, 2, n)
        || !kernels::checked_mul(sample, c.values, n)
        || !kernels::checked_mul(rows(), c.groups, n)
        || !kernels::checked_mul(n, c.keys, n)
        || !kernels::checked_mul(sample, decays(), n)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;

static_assert(sizeof(Model) == 48);
static_assert(sizeof(Data) == 48 + Model::slots * 16);

} // namespace aigpu::dnn::delta
