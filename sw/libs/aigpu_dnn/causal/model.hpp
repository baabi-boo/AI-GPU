// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/contract.hpp"

namespace aigpu::dnn::causal {

using Config = aigpu_causal_shape;
using Sizes = aigpu_causal_sizes;
using Arrays = aigpu_causal_arrays;
using kernels::Interval;

enum Scratch : size_t {
  Ranks,
  Order,
  Boundary,
  Length,
  Drive,
  Delta,
  ScratchCount
};

/// Ranks are stored in FP64 so every uint32_t token ID and the sentinel
/// for a disabled token are exactly representable in the same arena.
struct Model : batch::Sequence<Config, AIGPU_CAUSAL_COUNT, 3, ScratchCount> {
  bool indexed() const {
    return flag(AIGPU_CAUSAL_ENABLED | AIGPU_CAUSAL_RESET);
  }

  bool cache() const {
    return has(AIGPU_CAUSAL_INPUT_GATE) && !flag(AIGPU_CAUSAL_RECOMPUTE);
  }

  bool input_gradient() const {
    return wants(AIGPU_CAUSAL_X) || wants(AIGPU_CAUSAL_INPUT_GATE);
  }

  bool reverse() const {
    return input_gradient() || wants(AIGPU_CAUSAL_INITIAL);
  }

  bool parameters() const {
    return wants(AIGPU_CAUSAL_FILTER) || wants(AIGPU_CAUSAL_BIAS);
  }

  size_t in_group() const {
    return config.input / config.groups;
  }

  size_t out_group() const {
    return config.output / config.groups;
  }

  size_t history() const {
    return size_t(config.width - 1) * config.dilation;
  }

  size_t input_count() const {
    return rows() * config.input;
  }

  size_t output_count() const {
    return rows() * config.output;
  }

  size_t state_count() const {
    return size_t(config.batches) * config.input * history();
  }

  size_t filter_count() const {
    return size_t(config.output) * in_group() * config.width;
  }

  size_t operand_count(size_t operand) const {
    switch (operand) {
    case AIGPU_CAUSAL_X:
    case AIGPU_CAUSAL_INPUT_GATE:
      return input_count();
    case AIGPU_CAUSAL_FILTER:
      return filter_count();
    case AIGPU_CAUSAL_BIAS:
      return config.output;
    case AIGPU_CAUSAL_INITIAL:
      return state_count();
    case AIGPU_CAUSAL_GATE:
    case AIGPU_CAUSAL_RESIDUAL:
      return output_count();
    default:
      return 0;
    }
  }

  size_t count(size_t plane) const {
    switch (plane) {
    case Ranks:
      return flag(AIGPU_CAUSAL_ENABLED) ? rows() : 0;
    case Order:
      return flag(AIGPU_CAUSAL_ENABLED) ? rows() : 0;
    case Boundary:
      return flag(AIGPU_CAUSAL_RESET) ? rows() : 0;
    case Length:
      return flag(AIGPU_CAUSAL_ENABLED) ? config.batches : 0;
    case Drive:
      return cache() ? input_count() : 0;
    case Delta:
      return reverse() || parameters() ? output_count() : 0;
    case Result:
      return output_count();
    case Final:
      return flag(AIGPU_CAUSAL_FINAL) ? state_count() : 0;
    case Upstream:
      return config.gradients ? output_count() : 0;
    case FinalUpstream:
      return flag(AIGPU_CAUSAL_FINAL_UPSTREAM) ? state_count() : 0;
    case Enabled:
      return flag(AIGPU_CAUSAL_ENABLED) ? rows() : 0;
    case Reset:
      return flag(AIGPU_CAUSAL_RESET) ? rows() : 0;
    default:
      return extent(*this, plane);
    }
  }

  Status check() const {
    constexpr uint32_t modes = AIGPU_CAUSAL_ENABLED | AIGPU_CAUSAL_RESET | AIGPU_CAUSAL_FINAL
                             | AIGPU_CAUSAL_FINAL_UPSTREAM | AIGPU_CAUSAL_RECOMPUTE;
    Status status = flags(modes);
    if (status != Status::ok) {
      return status;
    }
    const auto& c = config;
    if (!c.batches || !c.tokens || !c.input || !c.output || !c.groups || !c.width
        || !c.dilation || c.input % c.groups || c.output % c.groups) {
      return Status::invalid_shape;
    }
    if (c.activation > AIGPU_CAUSAL_SQUARED_RELU || c.input_activation > AIGPU_CAUSAL_SQUARED_RELU
        || c.gate_activation > AIGPU_CAUSAL_SQUARED_RELU) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.beta)) {
      return Status::nonfinite;
    }
    if ((!has(AIGPU_CAUSAL_INPUT_GATE) && (c.input_activation || flag(AIGPU_CAUSAL_RECOMPUTE)))
        || (!has(AIGPU_CAUSAL_GATE) && c.gate_activation)
        || (has(AIGPU_CAUSAL_RESIDUAL) != (c.beta != 0))
        || (c.width == 1 && (has(AIGPU_CAUSAL_INITIAL) || flag(AIGPU_CAUSAL_FINAL)))
        || (flag(AIGPU_CAUSAL_FINAL_UPSTREAM) && (!flag(AIGPU_CAUSAL_FINAL) || !c.gradients))) {
      return Status::invalid_argument;
    }
    size_t span;
    size_t count;
    if (!kernels::checked_mul(c.width - 1, c.dilation, span)
        || !kernels::checked_add(span, c.tokens, span)
        || !kernels::checked_mul(c.batches, c.tokens, count)
        || !kernels::checked_mul(rows(), c.input, count)
        || !kernels::checked_mul(rows(), c.output, count)
        || !kernels::checked_mul(c.output, in_group(), count)
        || !kernels::checked_mul(count, c.width, count)) {
      return Status::overflow;
    }
    if ((has(AIGPU_CAUSAL_INITIAL) || flag(AIGPU_CAUSAL_FINAL))
        && (!kernels::checked_mul(c.batches, c.input, count)
            || !kernels::checked_mul(count, history(), count))) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Data = batch::Frame<Model>;
using Plan = batch::Layout<Model>;

static_assert(sizeof(Model) == 56 && sizeof(Sizes) == 96);
static_assert(sizeof(Arrays) == (2 * AIGPU_CAUSAL_COUNT + 6) * sizeof(void*));
static_assert(sizeof(Data) == 56 + 16 * Model::slots);

} // namespace aigpu::dnn::causal
