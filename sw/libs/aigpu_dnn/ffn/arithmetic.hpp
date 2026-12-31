// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::ffn {

/// A rounded activation must not erase a small derivative in its
/// saturated region. Evaluate the two logistic tails independently.
struct Logistic {
  double high;
  double low;

  static Logistic evaluate(double x) {
    double r = exp(-__builtin_fabs(x));
    double large = 1 / (1 + r);
    double small = r / (1 + r);
    return x >= 0 ? Logistic{large, small} : Logistic{small, large};
  }
};

struct ActivationPair {
  double value = 0;
  double slope = 0;

  static Status evaluate(const Config& c, double x, ActivationPair& result) {
    if (!__builtin_isfinite(x)) {
      return Status::nonfinite;
    }
    ActivationPair pair;
    switch (c.activation) {
    case AIGPU_FFN_IDENTITY:
      pair = {x, 1};
      break;
    case AIGPU_FFN_RELU:
      if (x > 0) {
        pair = {x, 1};
      }
      break;
    case AIGPU_FFN_SQUARED_RELU:
      if (x > 0) {
        pair = {x * x, 2 * x};
      }
      break;
    case AIGPU_FFN_SILU: {
      double scaled = c.silu_scale ? c.silu_scale * x : x;
      if (!__builtin_isfinite(scaled)) {
        pair = x > 0 ? ActivationPair{x, 1} : ActivationPair{};
      } else {
        auto p = Logistic::evaluate(scaled);
        pair = {p.high * x, p.high * fma(scaled, p.low, 1)};
      }
      break;
    }
    case AIGPU_FFN_SIGMOID: {
      auto p = Logistic::evaluate(x);
      pair = {p.high, p.high * p.low};
      break;
    }
    case AIGPU_FFN_GELU:
    case AIGPU_FFN_GELU_TANH:
      // Beyond this interval both relevant tails underflow binary64.
      if (__builtin_fabs(x) > 40) {
        pair = x > 0 ? ActivationPair{x, 1} : ActivationPair{};
      } else if (c.activation == AIGPU_FFN_GELU) {
        double cdf = .5 * erfc(-.7071067811865475244 * x);
        double correction = x * .398942280401432678 * exp(-.5 * x * x);
        pair = {x * cdf, cdf + correction};
      } else {
        constexpr double scale = 1.5957691216057307118;
        double u = .044715 * x * x;
        auto p = Logistic::evaluate(scale * x * (1 + u));
        double slope = scale * (1 + 3 * u);
        pair = {x * p.high, p.high * fma(x, p.low * slope, 1)};
      }
      break;
    default:
      return Status::unsupported;
    }
    if (!__builtin_isfinite(pair.value) || !__builtin_isfinite(pair.slope)) {
      return Status::overflow;
    }
    result = pair;
    return Status::ok;
  }
};

/// The derivative is zero at either clipping boundary. The optional
/// shift applies after clipping, as in asymmetric gated MLPs.
struct Product {
  double value = 0;
  double gate = 0;
  double up = 0;

  static Status evaluate(const Model& model, double gate, double up, double factor, Product& result) {
    if (!__builtin_isfinite(gate) || !__builtin_isfinite(up) || !__builtin_isfinite(factor)) {
      return Status::nonfinite;
    }
    const auto& c = model.config;
    bool gate_clipped = false;
    if (c.gate_limit) {
      if (gate >= c.gate_limit) {
        gate = c.gate_limit;
        gate_clipped = true;
      } else if (!model.control(AIGPU_FFN_GATE_MAX_ONLY) && gate <= -c.gate_limit) {
        gate = -c.gate_limit;
        gate_clipped = true;
      }
    }
    bool up_clipped = false;
    if (c.up_limit && __builtin_fabs(up) >= c.up_limit) {
      up = up < 0 ? -c.up_limit : c.up_limit;
      up_clipped = true;
    }
    ActivationPair activation;
    Status status = ActivationPair::evaluate(c, gate, activation);
    if (status != Status::ok) {
      return status;
    }
    double multiplier = model.has(AIGPU_FFN_UP) ? up + c.up_shift : 1;
    Product next;
    next.value = activation.value * multiplier * factor;
    if (model.gate_gradient() && !gate_clipped) {
      next.gate = activation.slope * multiplier * factor;
    }
    if (model.up_gradient() && !up_clipped) {
      next.up = activation.value * factor;
    }
    if (!__builtin_isfinite(next.value) || !__builtin_isfinite(next.gate) || !__builtin_isfinite(next.up)) {
      return Status::overflow;
    }
    result = next;
    return Status::ok;
  }
};

/// Terms may already be FP64 after pre-normalization or masking. Include
/// each product's leading rounding error when forming an affine sum.
inline void multiply(Total& sum, double x, double y) {
  double term = x * y;
  sum.add(term);
  sum.add(fma(x, y, -term));
}

namespace detail {

// Called only with checked frames and in-range cells from a Pass.
inline double gain(const Data& data, size_t column) {
  auto gains = data.source(source(AIGPU_FFN_GAIN));
  return gains.data ? double(gains[column]) + data.model.control(AIGPU_FFN_UNIT_OFFSET) : 1;
}

inline double channel(const Data& data, size_t column) {
  auto scales = data.source(source(AIGPU_FFN_CHANNEL));
  return scales.data ? scales[column] : 1;
}

inline double feature(const Data& data, size_t index) {
  auto transformed = data.temporary(Features);
  return transformed.data ? transformed[index] : data.source(source(AIGPU_FFN_X))[index];
}

inline Status keep(const Data& data, size_t plane, size_t index, double& multiplier) {
  bool enabled;
  Status status = data.enabled(plane, index, enabled);
  if (status == Status::ok) {
    const auto& c = data.model.config;
    double scale = plane == HiddenMask ? c.hidden_multiplier : c.output_multiplier;
    multiplier = enabled ? (scale ? scale : 1) : 0;
  }
  return status;
}

/// Project two rows with a shared read of each input feature. Used
/// both for the initial expansion and the optional checkpoint replay.
inline Status project(const Data& data, size_t index, Product& result) {
  const auto& c = data.model.config;
  size_t token = index / c.hidden;
  size_t column = index % c.hidden;
  bool enabled;
  Status status = data.enabled(Enabled, token, enabled);
  double multiplier;
  if (status == Status::ok) {
    status = keep(data, HiddenMask, index, multiplier);
  }
  if (status != Status::ok) {
    return status;
  }
  if (!enabled || !multiplier) {
    result = {};
    return Status::ok;
  }
  auto gate = data.source(source(AIGPU_FFN_GATE));
  auto up = data.source(source(AIGPU_FFN_UP));
  auto gate_bias = data.source(source(AIGPU_FFN_GATE_BIAS));
  auto up_bias = data.source(source(AIGPU_FFN_UP_BIAS));
  Total a;
  Total b;
  if (gate_bias.data) {
    a.add(gate_bias[column]);
  }
  if (up_bias.data) {
    b.add(up_bias[column]);
  }
  for (size_t j = 0; j < c.input; ++j) {
    double x = feature(data, token * c.input + j);
    size_t position = column * c.input + j;
    multiply(a, x, gate[position]);
    if (up.data) {
      multiply(b, x, up[position]);
    }
  }
  if (!a.valid() || !b.valid()) {
    return Status::overflow;
  }
  return Product::evaluate(data.model, a.value(), b.value(), multiplier, result);
}

/// Before the learnable channel scale. Residual gradients bypass both
/// alpha and the output keep mask, including on dropped branches.
inline Status branch_gradient(const Data& data, size_t index, double& result) {
  bool enabled;
  Status status = data.enabled(Enabled, index / data.model.config.output, enabled);
  double multiplier;
  if (status == Status::ok) {
    status = keep(data, ResultMask, index, multiplier);
  }
  if (status == Status::ok) {
    float dy = data.source(Upstream)[index];
    result = enabled ? double(dy) * data.model.config.alpha * multiplier : 0;
    if (!__builtin_isfinite(result)) {
      return Status::overflow;
    }
  }
  return status;
}

} // namespace detail

} // namespace aigpu::dnn::ffn
