// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/frame.hpp"

namespace aigpu::dnn::ffn {

using Config = aigpu_ffn_shape;
using Sizes = aigpu_ffn_sizes;
using Arrays = aigpu_ffn_arrays;
using kernels::Interval;

enum Scratch : size_t {
  Features,
  Standardized,
  Hidden,
  GateTape,
  UpTape,
  Projected,
  FeatureGradient,
  ScratchCount
};

using Schema = batch::Schema<ScratchCount, AIGPU_FFN_COUNT + 1, AIGPU_FFN_COUNT + 1, 3>;
constexpr size_t Result = Schema::outputs;
constexpr size_t Upstream = Schema::inputs + AIGPU_FFN_COUNT;
constexpr size_t HiddenMask = Schema::controls;
constexpr size_t ResultMask = Schema::controls + 1;
constexpr size_t Enabled = Schema::controls + 2;

constexpr size_t source(size_t operand) {
  return Schema::inputs + operand;
}

constexpr size_t derivative(size_t operand) {
  return Schema::outputs + 1 + operand;
}

constexpr uint32_t bit(size_t operand) {
  return operand < AIGPU_FFN_COUNT ? uint32_t(1) << operand : 0;
}

struct alignas(8) Model : Schema {
  Config config{};

  static constexpr uint32_t required = bit(AIGPU_FFN_X) | bit(AIGPU_FFN_GATE) | bit(AIGPU_FFN_DOWN);
  static constexpr uint32_t valid = (1U << AIGPU_FFN_COUNT) - 1;

  bool has(size_t operand) const {
    return (bit(operand) & (required | config.optional)) != 0;
  }

  bool wants(size_t operand) const {
    return (bit(operand) & config.gradients) != 0;
  }

  bool control(uint32_t setting) const {
    return (config.controls & setting) != 0;
  }

  bool normalized() const {
    return config.normalization != AIGPU_FFN_LINEAR;
  }

  bool transform() const {
    return normalized() || has(AIGPU_FFN_GAIN) || has(AIGPU_FFN_OFFSET);
  }

  bool affine_gradient() const {
    return wants(AIGPU_FFN_GAIN) || wants(AIGPU_FFN_OFFSET);
  }

  bool feature_gradient() const {
    return wants(AIGPU_FFN_X) || affine_gradient();
  }

  bool saved_gradient() const {
    return affine_gradient() || (wants(AIGPU_FFN_X) && normalized());
  }

  bool gate_gradient() const {
    return feature_gradient() || wants(AIGPU_FFN_GATE) || wants(AIGPU_FFN_GATE_BIAS);
  }

  bool up_gradient() const {
    return has(AIGPU_FFN_UP) && (feature_gradient() || wants(AIGPU_FFN_UP) || wants(AIGPU_FFN_UP_BIAS));
  }

  bool hidden_gradient() const {
    return gate_gradient() || up_gradient();
  }

  bool first_parameters() const {
    return wants(AIGPU_FFN_GATE) || wants(AIGPU_FFN_UP)
        || wants(AIGPU_FFN_GATE_BIAS) || wants(AIGPU_FFN_UP_BIAS);
  }

  bool last_parameters() const {
    return wants(AIGPU_FFN_DOWN) || wants(AIGPU_FFN_DOWN_BIAS) || wants(AIGPU_FFN_CHANNEL);
  }

  size_t input_count() const {
    return size_t(config.rows) * config.input;
  }

  size_t hidden_count() const {
    return size_t(config.rows) * config.hidden;
  }

  size_t output_count() const {
    return size_t(config.rows) * config.output;
  }

  size_t operand_count(size_t operand) const {
    if (!has(operand)) {
      return 0;
    }
    switch (operand) {
    case AIGPU_FFN_X:
      return input_count();
    case AIGPU_FFN_GATE:
    case AIGPU_FFN_UP:
      return size_t(config.input) * config.hidden;
    case AIGPU_FFN_DOWN:
      return size_t(config.output) * config.hidden;
    case AIGPU_FFN_GATE_BIAS:
    case AIGPU_FFN_UP_BIAS:
      return config.hidden;
    case AIGPU_FFN_DOWN_BIAS:
    case AIGPU_FFN_CHANNEL:
      return config.output;
    case AIGPU_FFN_GAIN:
    case AIGPU_FFN_OFFSET:
      return config.input;
    case AIGPU_FFN_RESIDUAL:
      return output_count();
    default:
      return 0;
    }
  }

  /// Checkpointing keeps hidden values through the down transpose.
  /// Afterwards that same plane becomes one branch's gradient buffer.
  size_t gate_delta() const {
    return control(AIGPU_FFN_CHECKPOINT) ? Hidden : GateTape;
  }

  size_t up_delta() const {
    return control(AIGPU_FFN_CHECKPOINT) && !gate_gradient() ? Hidden : UpTape;
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Features:
      return transform() ? input_count() : 0;
    case Standardized:
      return normalized() && wants(AIGPU_FFN_GAIN) ? input_count() : 0;
    case Hidden:
      return hidden_count();
    case GateTape:
      return gate_gradient() && gate_delta() == GateTape ? hidden_count() : 0;
    case UpTape:
      return up_gradient() && up_delta() == UpTape ? hidden_count() : 0;
    case Projected:
      return wants(AIGPU_FFN_CHANNEL) ? output_count() : 0;
    case FeatureGradient:
      return saved_gradient() ? input_count() : 0;
    case Result:
      return output_count();
    case Upstream:
      return config.gradients ? output_count() : 0;
    case HiddenMask:
      return control(AIGPU_FFN_HIDDEN_KEEP) ? hidden_count() : 0;
    case ResultMask:
      return control(AIGPU_FFN_OUTPUT_KEEP) ? output_count() : 0;
    case Enabled:
      return control(AIGPU_FFN_ENABLED) ? config.rows : 0;
    default:
      if (slot >= inputs && slot < Upstream) {
        return operand_count(slot - inputs);
      }
      if (slot > Result && slot < inputs) {
        size_t operand = slot - derivative(0);
        return wants(operand) ? operand_count(operand) : 0;
      }
      return 0;
    }
  }

  Status check() const {
    constexpr uint32_t supported = AIGPU_FFN_HIDDEN_KEEP | AIGPU_FFN_OUTPUT_KEEP | AIGPU_FFN_ENABLED
                                 | AIGPU_FFN_UNIT_OFFSET | AIGPU_FFN_CHECKPOINT | AIGPU_FFN_GATE_MAX_ONLY;
    const Config& c = config;
    if (c.reserved || c.reserved_tail || c.normalization > AIGPU_FFN_LAYER
        || c.activation > AIGPU_FFN_SQUARED_RELU || (c.controls & ~supported)
        || (c.optional & ~valid) || (c.gradients & ~valid)) {
      return Status::unsupported;
    }
    if (!c.input || !c.hidden || !c.output || !c.rows) {
      return Status::invalid_shape;
    }
    if ((c.optional & required) || (c.gradients & ~(required | c.optional))
        || (has(AIGPU_FFN_UP_BIAS) && !has(AIGPU_FFN_UP))
        || (control(AIGPU_FFN_UNIT_OFFSET) && !has(AIGPU_FFN_GAIN))
        || (control(AIGPU_FFN_CHECKPOINT) && !hidden_gradient())) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(c.alpha) || !kernels::finite(c.beta) || !kernels::finite(c.epsilon)
        || !kernels::finite(c.silu_scale) || !kernels::finite(c.gate_limit) || !kernels::finite(c.up_limit)
        || !kernels::finite(c.up_shift) || !kernels::finite(c.hidden_multiplier)
        || !kernels::finite(c.output_multiplier)) {
      return Status::nonfinite;
    }
    if (!c.alpha || (has(AIGPU_FFN_RESIDUAL) != (c.beta != 0))
        || (normalized() ? c.epsilon <= 0 : c.epsilon != 0)
        || (c.activation == AIGPU_FFN_SILU ? c.silu_scale < 0 : c.silu_scale != 0)
        || c.gate_limit < 0 || c.up_limit < 0 || (control(AIGPU_FFN_GATE_MAX_ONLY) && !c.gate_limit)
        || (!has(AIGPU_FFN_UP) && (c.up_limit || c.up_shift))
        || (control(AIGPU_FFN_HIDDEN_KEEP) ? c.hidden_multiplier < 1 : c.hidden_multiplier != 0)
        || (control(AIGPU_FFN_OUTPUT_KEEP) ? c.output_multiplier < 1 : c.output_multiplier != 0)) {
      return Status::invalid_argument;
    }
    size_t elements;
    if (!kernels::checked_mul(c.rows, c.input, elements)
        || !kernels::checked_mul(c.rows, c.hidden, elements)
        || !kernels::checked_mul(c.rows, c.output, elements)
        || !kernels::checked_mul(c.input, c.hidden, elements)
        || !kernels::checked_mul(c.output, c.hidden, elements)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;

static_assert(sizeof(Model) == 80 && sizeof(Sizes) == 128);
static_assert(sizeof(Arrays) == (2 * AIGPU_FFN_COUNT + 5) * sizeof(void*));
static_assert(sizeof(Data) == 80 + 16 * Model::slots);

} // namespace aigpu::dnn::ffn
