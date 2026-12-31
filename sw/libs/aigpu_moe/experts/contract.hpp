// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../map.hpp"

namespace aigpu::moe::experts {

/// Every expert has the same channel dimensions. H and O may differ
/// for cross-domain adapters and expert-parallel output projections.
struct Widths {
  uint32_t input = 0;
  uint32_t hidden = 0;
  uint32_t output = 0;

  Status check(const Spec& spec) const {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    if (!input || !hidden || !output) {
      return Status::invalid_shape;
    }
    if (spec.experts > UINT32_MAX / hidden || spec.experts > UINT32_MAX / output) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

struct GatedValue {
  float product = 0;
  float gate_slope = 0;
  float up_slope = 0;
};

/// A gated MLP computes activation(gate) times up. Optional symmetric
/// clipping precedes the activation on the gate branch and the product
/// on the up branch. Both boundaries take the zero subgradient.
struct Nonlinearity {
  dnn::Function function{dnn::Activation::silu};
  float clip = 0;

  Status check() const {
    if (!kernels::finite(clip)) {
      return Status::nonfinite;
    }
    return clip < 0 ? Status::invalid_argument : function.check();
  }

  template <bool Gradient>
  Status evaluate(float gate, float up, GatedValue& output) const {
    if (!kernels::finite(gate) || !kernels::finite(up)) {
      return Status::nonfinite;
    }
    float a = gate;
    float b = up;
    if (clip) {
      a = kernels::minimum(clip, kernels::maximum(-clip, gate));
      b = kernels::minimum(clip, kernels::maximum(-clip, up));
    }
    dnn::Evaluation activated;
    Status status = function.evaluate<Gradient>(a, activated);
    if (status != Status::ok) {
      return status;
    }
    GatedValue value;
    value.product = activated.value * b;
    if (!kernels::finite(value.product)) {
      return Status::overflow;
    }
    if constexpr (Gradient) {
      if (!clip || kernels::magnitude(gate) < clip) {
        value.gate_slope = activated.derivative * b;
      }
      if (!clip || kernels::magnitude(up) < clip) {
        value.up_slope = activated.value;
      }
      if (!kernels::finite(value.gate_slope)) {
        return Status::overflow;
      }
    }
    output = value;
    return Status::ok;
  }
};

struct alignas(8) Geometry {
  Widths widths;
  Nonlinearity activation;
  uint32_t reserved = 0;

  Status check(const Spec& spec) const {
    Status status = widths.check(spec);
    if (status != Status::ok) {
      return status;
    }
    return reserved ? Status::invalid_argument : activation.check();
  }
};

/// A projection stores one output-major matrix per expert. An optional
/// independent bias matrix uses [experts, output channels].
struct alignas(8) Parameter {
  Tensor matrix;
  Tensor bias;

  bool absent() const {
    return matrix.absent() && bias.absent();
  }

  bool overlaps(Region region) const {
    return matrix.overlaps(region) || bias.overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }

  bool overlaps(const Parameter& other) const {
    return overlaps(other.matrix) || overlaps(other.bias);
  }

  Status check(size_t experts, size_t output, size_t input, Access access = Access::input) const {
    if (!experts || !output || !input) {
      return Status::invalid_shape;
    }
    if (experts > UINT32_MAX / output) {
      return Status::overflow;
    }
    Status status = dnn::require_shape(matrix, experts * output, input, access);
    if (status != Status::ok) {
      return status;
    }
    if (!bias.absent()) {
      status = dnn::require_shape(bias, experts, output, access);
      if (status != Status::ok) {
        return status;
      }
      if (access == Access::writable && matrix.overlaps(bias)) {
        return Status::overlap;
      }
    }
    return Status::ok;
  }

  size_t elements() const {
    return matrix.elements() + bias.elements();
  }
};

struct alignas(8) Parameters {
  Parameter gate;
  Parameter up;
  Parameter down;

  bool overlaps(Region region) const {
    return gate.overlaps(region) || up.overlaps(region) || down.overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }

  bool overlaps(const Parameter& other) const {
    return overlaps(other.matrix) || overlaps(other.bias);
  }

  Status check(const Spec& spec, Widths widths, Access access = Access::input) const {
    Status status = widths.check(spec);
    if (status != Status::ok) {
      return status;
    }
    status = gate.check(spec.experts, widths.hidden, widths.input, access);
    if (status != Status::ok) {
      return status;
    }
    status = up.check(spec.experts, widths.hidden, widths.input, access);
    if (status != Status::ok) {
      return status;
    }
    status = down.check(spec.experts, widths.output, widths.hidden, access);
    if (status != Status::ok) {
      return status;
    }
    if (access == Access::writable && (gate.overlaps(up) || gate.overlaps(down)
        || up.overlaps(down))) {
      return Status::overlap;
    }
    return Status::ok;
  }
};

/// Borrow a checked projection matrix and optional bias. The row
/// coordinate is always computed from an already verified route.
class Projection {
public:
  static Status open(const Parameter& weights, size_t count, Projection& result) {
    if (!count || weights.matrix.rows % count) {
      return Status::invalid_shape;
    }
    Projection next;
    Status status = tensor::Reader::open(weights.matrix, next.matrix_);
    if (status != Status::ok) {
      return status;
    }
    next.channels_ = weights.matrix.rows / count;
    next.has_bias_ = !weights.bias.absent();
    if (next.has_bias_) {
      status = dnn::require_shape(weights.bias, count, next.channels_);
      if (status != Status::ok) {
        return status;
      }
      status = tensor::Reader::open(weights.bias, next.bias_);
      if (status != Status::ok) {
        return status;
      }
    }
    next.experts_ = count;
    result = next;
    return Status::ok;
  }

  static Status open(const Parameter&&, size_t, Projection&) = delete;

  Status start(size_t expert, size_t channel, float& accumulator) const {
    if (expert >= experts_ || channel >= channels_) {
      return Status::invalid_argument;
    }
    accumulator = 0;
    if (!has_bias_) {
      return Status::ok;
    }
    return bias_.read(expert, channel, accumulator);
  }

  Status read(size_t expert, size_t channel, size_t column, float& coefficient) const {
    if (expert >= experts_ || channel >= channels_) {
      return Status::invalid_argument;
    }
    return matrix_.read(expert * channels_ + channel, column, coefficient);
  }

private:
  tensor::Reader matrix_;
  tensor::Reader bias_;
  size_t channels_ = 0;
  size_t experts_ = 0;
  bool has_bias_ = false;
};

static_assert(sizeof(Geometry) == 32 && sizeof(Parameter) == 128 && sizeof(Parameters) == 384);

} // namespace aigpu::moe::experts
