// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::dnn::optim {

/// Saturate in binary64 before conversion, including when the product
/// of the two binary32 inputs would overflow or flush to zero.
inline Status advance(const Scaling& policy, uint32_t skipped, ScaleState& current) {
  if (!kernels::finite(policy.minimum) || !kernels::finite(policy.maximum)
      || !kernels::finite(policy.growth) || !kernels::finite(policy.backoff)
      || !kernels::finite(current.scale)) {
    return Status::nonfinite;
  }
  if (policy.minimum <= 0 || policy.maximum < policy.minimum || policy.growth <= 1
      || policy.backoff <= 0 || policy.backoff >= 1 || !policy.interval
      || policy.reserved || skipped > 1 || current.tracker >= policy.interval
      || current.scale < policy.minimum || current.scale > policy.maximum) {
    return Status::invalid_argument;
  }
  if (skipped) {
    double scale = static_cast<double>(current.scale) * policy.backoff;
    current.scale = static_cast<float>(kernels::maximum<double>(scale, policy.minimum));
    current.tracker = 0;
  } else if (++current.tracker == policy.interval) {
    double scale = static_cast<double>(current.scale) * policy.growth;
    current.scale = static_cast<float>(kernels::minimum<double>(scale, policy.maximum));
    current.tracker = 0;
  }
  return Status::ok;
}

/// A raw FP32 buffer deliberately preserves NaN and infinity for the AMP
/// decision. Encoded tensors retain the stricter codec validation rules.
struct alignas(8) Gradient {
  Buffer raw;
  Tensor tensor;

  bool overlaps(Region other) const {
    return raw.region().overlaps(other) || tensor.overlaps(other);
  }

  Status check(const Rules& rules) const {
    Status status = rules.check();
    if (status != Status::ok) {
      return status;
    }
    if (overlaps(rules.table.region())) {
      return Status::overlap;
    }
    if (raw.absent()) {
      return require_shape(tensor, rules.shape.rows, rules.shape.cols);
    }
    return tensor.absent() ? records<float>(raw, rules.cells()) : Status::invalid_argument;
  }
};

struct Sample {
  double value = 0;
  bool overflow = false;
  bool clamped = false;
};

class Unscale {
public:
  static Status open(const Rules& rules, const Gradient& gradient, Unscale& output) {
    Status status = gradient.check(rules);
    if (status != Status::ok) {
      return status;
    }
    Unscale reader;
    reader.shape_ = rules.shape;
    if (gradient.raw.absent()) {
      status = tensor::Reader::open(gradient.tensor, reader.reader_);
      if (status != Status::ok) {
        return status;
      }
    } else {
      reader.raw_ = gradient.raw.as<const float>();
    }
    output = reader;
    return Status::ok;
  }

  static Status open(const Rules&, const Gradient&&, Unscale&) = delete;

  /// Evaluate overflow before value clipping. The weight decay term is
  /// applied after both clips by the optimizer and never affects the norm.
  Status read(size_t index, Sample& value) const {
    if (index >= size_t(shape_.rows) * shape_.cols) {
      return Status::invalid_argument;
    }
    float input;
    if (raw_.empty()) {
      Status status = reader_.read(index / shape_.cols, index % shape_.cols, input);
      if (status != Status::ok) {
        return status;
      }
    } else {
      input = raw_[index];
    }
    double result = static_cast<double>(input) / shape_.loss_scale;
    if (!__builtin_isfinite(result) || __builtin_fabs(result) > 0x1.fffffep127) {
      value = {0, true, false};
      return Status::ok;
    }
    bool clipped = shape_.max_value && __builtin_fabs(result) > shape_.max_value;
    if (clipped) {
      result = result < 0 ? -shape_.max_value : shape_.max_value;
    }
    value = {result, false, clipped};
    return Status::ok;
  }

private:
  Configuration shape_{};
  Span<const float> raw_;
  tensor::Reader reader_;
};

static_assert(sizeof(Gradient) == 80 && sizeof(Scaling) == 24 && sizeof(ScaleState) == 8);

} // namespace aigpu::dnn::optim
