// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../aigpu_quant/core.hpp"

#include <math.h>

namespace aigpu::dnn {

using kernels::Status;

enum class Activation : uint8_t {
  identity,
  relu,
  clamp,
  leaky_relu,
  elu,
  sigmoid,
  tanh,
  softplus,
  silu,
  gelu,
  gelu_tanh,
  hard_swish,
  mish,
  squared_relu
};

namespace detail {

inline float logistic(float x) {
  float ratio = expf(-kernels::magnitude(x));
  return x >= 0 ? 1.0f / (1.0f + ratio) : ratio / (1.0f + ratio);
}

inline float softplus(float x) {
  return kernels::maximum(0.0f, x) + log1pf(expf(-kernels::magnitude(x)));
}

} // namespace detail

struct Evaluation {
  float value = 0;
  float derivative = 0;
};

/// Both clamp boundaries and the ReLU origin use the zero subgradient.
/// Leaky ReLU and ELU take their negative-branch slope at zero.
struct Function {
  Activation kind = Activation::identity;
  uint8_t reserved[3]{};
  float first = 0;
  float second = 0;

  static Function clamp(float lower, float upper) {
    return {Activation::clamp, {}, lower, upper};
  }

  static Function leaky_relu(float slope) {
    return {Activation::leaky_relu, {}, slope, 0};
  }

  static Function elu(float alpha) {
    return {Activation::elu, {}, alpha, 0};
  }

  Status check() const {
    if (reserved[0] || reserved[1] || reserved[2]) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(first) || !kernels::finite(second)) {
      return Status::nonfinite;
    }
    switch (kind) {
    case Activation::clamp:
      return first <= second ? Status::ok : Status::invalid_argument;
    case Activation::leaky_relu:
    case Activation::elu:
      return first >= 0 && second == 0 ? Status::ok : Status::invalid_argument;
    case Activation::identity:
    case Activation::relu:
    case Activation::sigmoid:
    case Activation::tanh:
    case Activation::softplus:
    case Activation::silu:
    case Activation::gelu:
    case Activation::gelu_tanh:
    case Activation::hard_swish:
    case Activation::mish:
    case Activation::squared_relu:
      return first == 0 && second == 0 ? Status::ok : Status::invalid_argument;
    }
    return Status::unsupported;
  }

  /// Evaluate a validated function. Forward-only callers can skip derivative
  /// arithmetic, including derivative overflow on otherwise finite activations.
  template <bool Gradient>
  Status evaluate(float x, Evaluation& result) const {
    if (!kernels::finite(x)) {
      return Status::nonfinite;
    }
    float y;
    float slope = 0;
    switch (kind) {
    case Activation::identity:
      y = x;
      slope = 1;
      break;
    case Activation::relu:
      y = x > 0 ? x : 0;
      slope = x > 0 ? 1 : 0;
      break;
    case Activation::clamp:
      y = kernels::minimum(kernels::maximum(x, first), second);
      slope = x > first && x < second ? 1 : 0;
      break;
    case Activation::leaky_relu:
      slope = x > 0 ? 1 : first;
      y = x * slope;
      break;
    case Activation::elu:
      if (x > 0) {
        y = x;
        slope = 1;
      } else {
        y = first * expm1f(x);
        if constexpr (Gradient) {
          slope = first * expf(x);
        }
      }
      break;
    case Activation::sigmoid: {
      float small = detail::logistic(-kernels::magnitude(x));
      y = x >= 0 ? 1 - small : small;
      slope = small * (1 - small);
      break;
    }
    case Activation::tanh:
      y = tanhf(x);
      if constexpr (Gradient) {
        float small = detail::logistic(-2 * kernels::magnitude(x));
        slope = 4 * small * (1 - small);
      }
      break;
    case Activation::softplus:
      y = detail::softplus(x);
      if constexpr (Gradient) {
        slope = detail::logistic(x);
      }
      break;
    case Activation::silu: {
      float gate = detail::logistic(x);
      y = x * gate;
      if constexpr (Gradient) {
        slope = gate + y * detail::logistic(-x);
      }
      break;
    }
    case Activation::gelu: {
      if (kernels::magnitude(x) > 16) {
        y = x > 0 ? x : 0;
        slope = x > 0 ? 1 : 0;
      } else {
        float cdf = 0.5f * erfcf(-0.7071067811865475f * x);
        y = x * cdf;
        if constexpr (Gradient) {
          slope = cdf + (x * 0.3989422804014327f) * expf(-0.5f * x * x);
        }
      }
      break;
    }
    case Activation::gelu_tanh: {
      if (kernels::magnitude(x) > 16) {
        y = x > 0 ? x : 0;
        slope = x > 0 ? 1 : 0;
      } else {
        // Evaluate (1 + tanh(t)) / 2 as sigmoid(2t) to retain the negative tail.
        float square = x * x;
        float twice = 1.5957691216057308f * x * (1 + 0.044715f * square);
        float cdf = detail::logistic(twice);
        y = x * cdf;
        if constexpr (Gradient) {
          float rate = 1.5957691216057308f * (1 + 0.134145f * square);
          slope = cdf + y * detail::logistic(-twice) * rate;
        }
      }
      break;
    }
    case Activation::hard_swish:
      if (x <= -3) {
        y = 0;
        slope = 0;
      } else if (x >= 3) {
        y = x;
        slope = 1;
      } else {
        y = x * (x + 3) / 6;
        slope = (2 * x + 3) / 6;
      }
      break;
    case Activation::mish: {
      float gate = tanhf(detail::softplus(x));
      y = x * gate;
      if constexpr (Gradient) {
        slope = gate + x * ((1 - gate) * (1 + gate)) * detail::logistic(x);
      }
      break;
    }
    case Activation::squared_relu: {
      float positive = x > 0 ? x : 0;
      y = positive * positive;
      if constexpr (Gradient) {
        slope = 2 * positive;
      }
      break;
    }
    default:
      return Status::unsupported;
    }
    if (!kernels::finite(y) || (Gradient && !kernels::finite(slope))) {
      return Status::overflow;
    }
    result = {y, Gradient ? slope : 0};
    return Status::ok;
  }
};

static_assert(sizeof(Function) == 12);

} // namespace aigpu::dnn
