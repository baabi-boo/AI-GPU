// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/frame.hpp"

namespace aigpu::dnn::ssm {

using Config = aigpu_ssm_shape;
using Sizes = aigpu_ssm_sizes;
using Arrays = aigpu_ssm_arrays;
using kernels::Interval;

enum Scratch : size_t {
  Tape,
  Carry,
  Dynamic,
  Partials,
  ScratchCount
};

using Schema = batch::Schema<ScratchCount, AIGPU_SSM_COUNT + 2, AIGPU_SSM_COUNT + 2, 2>;
constexpr size_t Result = Schema::outputs;
constexpr size_t Final = Result + 1;
constexpr size_t Upstream = Schema::inputs + AIGPU_SSM_COUNT;
constexpr size_t FinalUpstream = Upstream + 1;
constexpr size_t Enabled = Schema::controls;
constexpr size_t Reset = Enabled + 1;

constexpr size_t source(size_t operand) {
  return Schema::inputs + operand;
}

constexpr size_t derivative(size_t operand) {
  return Schema::outputs + 2 + operand;
}

constexpr uint32_t bit(size_t operand) {
  return operand < AIGPU_SSM_COUNT ? uint32_t(1) << operand : 0;
}

struct alignas(8) Model : Schema {
  Config config{};

  static constexpr uint32_t required = bit(AIGPU_SSM_SKIP) - 1;
  static constexpr uint32_t valid = (1U << AIGPU_SSM_COUNT) - 1;

  bool has(size_t operand) const {
    return (bit(operand) & (required | config.optional)) != 0;
  }

  bool wants(size_t operand) const {
    return (bit(operand) & config.gradients) != 0;
  }

  bool flag(uint32_t control) const {
    return (config.controls & control) != 0;
  }

  bool step_gradient() const {
    return wants(AIGPU_SSM_DELTA) || wants(AIGPU_SSM_BIAS);
  }

  bool saved() const {
    return step_gradient() || wants(AIGPU_SSM_A);
  }

  bool reverse() const {
    return saved() || wants(AIGPU_SSM_X) || wants(AIGPU_SSM_INITIAL) || wants(AIGPU_SSM_B);
  }

  bool dynamic_gradient(size_t operand) const {
    return wants(operand) && ((operand == AIGPU_SSM_B && !flag(AIGPU_SSM_FIXED_B))
                           || (operand == AIGPU_SSM_C && !flag(AIGPU_SSM_FIXED_C)));
  }

  size_t channels_per_head() const {
    return config.channels / config.heads;
  }

  size_t heads_per_group() const {
    return config.heads / config.groups;
  }

  size_t rows() const {
    return size_t(config.batches) * config.tokens;
  }

  size_t output_count() const {
    return rows() * config.channels;
  }

  size_t state_count() const {
    return size_t(config.batches) * config.channels * config.states;
  }

  size_t dynamic_count() const {
    return rows() * config.groups * config.states;
  }

  size_t a_width() const {
    return flag(AIGPU_SSM_SCALAR_A) ? 1 : config.states;
  }

  size_t coefficient_count(uint32_t fixed) const {
    return flag(fixed) ? size_t(config.channels) * config.states : dynamic_count();
  }

  size_t operand_count(size_t operand) const {
    if (!has(operand)) {
      return 0;
    }
    switch (operand) {
    case AIGPU_SSM_X:
    case AIGPU_SSM_GATE:
      return output_count();
    case AIGPU_SSM_DELTA:
      return rows() * config.heads;
    case AIGPU_SSM_A:
      return config.heads * a_width();
    case AIGPU_SSM_B:
      return coefficient_count(AIGPU_SSM_FIXED_B);
    case AIGPU_SSM_C:
      return coefficient_count(AIGPU_SSM_FIXED_C);
    case AIGPU_SSM_SKIP:
      return flag(AIGPU_SSM_HEAD_SKIP) ? config.heads : config.channels;
    case AIGPU_SSM_BIAS:
      return config.heads;
    case AIGPU_SSM_INITIAL:
      return state_count();
    default:
      return 0;
    }
  }

  /// Static parameter gradients are accumulated once per sequence.
  /// Dynamic B and C belong to one group at one step, never two
  /// sequences. Their partial buffers are recycled across time.
  size_t parameters(size_t operand) const {
    if (!wants(operand) || dynamic_gradient(operand)) {
      return 0;
    }
    return operand >= AIGPU_SSM_A && operand <= AIGPU_SSM_BIAS ? operand_count(operand) : 0;
  }

  size_t parameter_offset(size_t operand) const {
    size_t total = 0;
    for (size_t i = AIGPU_SSM_A; i < operand && i <= AIGPU_SSM_BIAS; ++i) {
      total += parameters(i);
    }
    return total;
  }

  size_t parameter_count() const {
    return parameter_offset(AIGPU_SSM_BIAS + 1);
  }

  size_t windows() const {
    return config.checkpoint ? (config.tokens - 1) / config.checkpoint + 1 : 1;
  }

  size_t tape_length() const {
    if (!saved()) {
      return 1;
    }
    return config.checkpoint ? windows() + config.checkpoint - 1 : config.tokens;
  }

  /// The last state in every window is retained. Other state rows
  /// occupy disjoint offsets within a shared replay window.
  size_t slot(size_t time) const {
    if (!saved()) {
      return 0;
    }
    size_t interval = config.checkpoint;
    if (!interval) {
      return time;
    }
    size_t local = time % interval;
    if (time + 1 == config.tokens || local + 1 == interval) {
      return time / interval;
    }
    return windows() + local;
  }

  size_t count(size_t plane) const {
    switch (plane) {
    case Tape:
      return state_count() * tape_length();
    case Carry:
      return reverse() ? state_count() : 0;
    case Dynamic:
      return dynamic_gradient(AIGPU_SSM_B) || dynamic_gradient(AIGPU_SSM_C)
           ? 2 * size_t(config.batches) * config.groups * config.states : 0;
    case Partials:
      return 2 * size_t(config.batches) * parameter_count();
    case Result:
      return output_count();
    case Final:
      return flag(AIGPU_SSM_FINAL) ? state_count() : 0;
    case Upstream:
      return config.gradients ? output_count() : 0;
    case FinalUpstream:
      return flag(AIGPU_SSM_FINAL_UPSTREAM) ? state_count() : 0;
    case Enabled:
      return flag(AIGPU_SSM_ENABLED) ? rows() : 0;
    case Reset:
      return flag(AIGPU_SSM_RESET) ? rows() : 0;
    default:
      if (plane >= inputs && plane < Upstream) {
        return operand_count(plane - inputs);
      }
      if (plane > Final && plane < inputs) {
        size_t operand = plane - derivative(0);
        return wants(operand) ? operand_count(operand) : 0;
      }
      return 0;
    }
  }

  Status check() const {
    constexpr uint32_t supported = AIGPU_SSM_LOG_A | AIGPU_SSM_SCALAR_A
        | AIGPU_SSM_FIXED_B | AIGPU_SSM_FIXED_C | AIGPU_SSM_HEAD_SKIP
        | AIGPU_SSM_SOFTPLUS | AIGPU_SSM_EXACT_HOLD | AIGPU_SSM_ENABLED
        | AIGPU_SSM_RESET | AIGPU_SSM_FINAL | AIGPU_SSM_FINAL_UPSTREAM;
    const Config& c = config;
    if ((c.controls & ~supported) || (c.optional & ~valid) || (c.gradients & ~valid)) {
      return Status::unsupported;
    }
    if (!c.batches || !c.tokens || !c.channels || !c.states || !c.heads || !c.groups
        || c.channels % c.heads || c.heads % c.groups) {
      return Status::invalid_shape;
    }
    if ((c.optional & required) || (c.gradients & ~(required | c.optional))
        || (flag(AIGPU_SSM_HEAD_SKIP) && !has(AIGPU_SSM_SKIP))
        || (flag(AIGPU_SSM_FINAL_UPSTREAM) && (!flag(AIGPU_SSM_FINAL) || !c.gradients))
        || (c.checkpoint && (c.checkpoint < 2 || c.checkpoint >= c.tokens || !saved()))) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(c.minimum) || !kernels::finite(c.maximum)) {
      return Status::nonfinite;
    }
    if (c.minimum < 0 || c.maximum < 0 || (c.maximum && c.minimum > c.maximum)) {
      return Status::invalid_argument;
    }
    size_t elements;
    if (!kernels::checked_mul(c.channels, c.states, elements)
        || !kernels::checked_mul(elements, c.batches, elements)
        || !kernels::checked_mul(elements, tape_length(), elements)
        || !kernels::checked_mul(c.batches, c.tokens, elements)
        || !kernels::checked_mul(elements, c.channels, elements)) {
      return Status::overflow;
    }
    if ((!flag(AIGPU_SSM_FIXED_B) || !flag(AIGPU_SSM_FIXED_C))
        && (!kernels::checked_mul(rows(), c.groups, elements)
            || !kernels::checked_mul(elements, c.states, elements))) {
      return Status::overflow;
    }
    if ((dynamic_gradient(AIGPU_SSM_B) || dynamic_gradient(AIGPU_SSM_C))
        && (!kernels::checked_mul(c.batches, c.groups, elements)
            || !kernels::checked_mul(elements, c.states, elements)
            || !kernels::checked_mul(elements, 2, elements))) {
      return Status::overflow;
    }
    elements = 0;
    for (size_t i = AIGPU_SSM_A; i <= AIGPU_SSM_BIAS; ++i) {
      if (!kernels::checked_add(elements, parameters(i), elements)) {
        return Status::overflow;
      }
    }
    if (!kernels::checked_mul(elements, c.batches, elements)
        || !kernels::checked_mul(elements, 2, elements)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;

static_assert(sizeof(Model) == 48 && sizeof(Sizes) == 112);
static_assert(sizeof(Arrays) == (2 * AIGPU_SSM_COUNT + 6) * sizeof(void*));
static_assert(sizeof(Data) == 48 + 16 * Model::slots);

} // namespace aigpu::dnn::ssm
