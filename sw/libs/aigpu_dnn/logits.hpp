// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "summary.hpp"

namespace aigpu::dnn {

/// State of an online log-sum-exp. All terms in mass are expressed
/// relative to the current maximum. Tail excludes its one unit term
/// so log1p retains sub-ULP corrections. Empty sets are merge identities.
struct alignas(8) ExponentialSum {
  double maximum = 0;
  double mass = 0;
  double tail = 0;
  uint32_t count = 0;
  uint32_t argmax = UINT32_MAX;

  Status add(size_t column, double value) {
    if (column >= UINT32_MAX || count == UINT32_MAX) {
      return Status::overflow;
    }
    if (!__builtin_isfinite(value)) {
      return Status::nonfinite;
    }
    if (!count) {
      maximum = value;
      tail = 0;
      argmax = static_cast<uint32_t>(column);
    } else if (value > maximum) {
      tail = mass * exp(maximum - value);
      maximum = value;
      argmax = static_cast<uint32_t>(column);
    } else {
      tail += exp(value - maximum);
      if (value == maximum && column < argmax) {
        argmax = static_cast<uint32_t>(column);
      }
    }
    mass = 1 + tail;
    ++count;
    return Status::ok;
  }

  Status check() const {
    if (!count) {
      return maximum == 0 && mass == 0 && tail == 0 && argmax == UINT32_MAX
           ? Status::ok : Status::malformed;
    }
    if (argmax == UINT32_MAX || !__builtin_isfinite(maximum) || !__builtin_isfinite(mass)
        || !__builtin_isfinite(tail) || tail < 0 || tail > static_cast<double>(count - 1)
        || mass != 1 + tail) {
      return Status::malformed;
    }
    return Status::ok;
  }

  Status merge(const ExponentialSum& other) {
    Status status = other.check();
    if (status != Status::ok || other.count == 0) {
      return status;
    }
    if (!count) {
      *this = other;
      return Status::ok;
    }
    if (other.count > UINT32_MAX - count) {
      return Status::overflow;
    }
    if (other.maximum > maximum) {
      tail = other.tail + mass * exp(maximum - other.maximum);
      maximum = other.maximum;
      argmax = other.argmax;
    } else {
      tail += other.mass * exp(other.maximum - maximum);
      if (other.maximum == maximum) {
        argmax = kernels::minimum(argmax, other.argmax);
      }
    }
    mass = 1 + tail;
    count += other.count;
    return Status::ok;
  }
};

/// Scores are temperature-scaled, shifted by a per-column bias and a
/// per-element bias, then optionally soft-capped. Row scale factors
/// multiply the global scale and are required to be finite and positive.
struct alignas(8) Logits {
  Tensor input;
  Tensor bias;
  Buffer column_bias;
  Buffer row_scales;
  Domain domain;
  float scale = 1;
  float cap = 0;

  bool overlaps(Region region) const {
    return input.overlaps(region) || bias.overlaps(region) || column_bias.region().overlaps(region)
        || row_scales.region().overlaps(region) || domain.overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }

  Status check() const {
    if (!kernels::finite(scale) || !kernels::finite(cap)) {
      return Status::nonfinite;
    }
    if (scale <= 0 || cap < 0) {
      return Status::invalid_argument;
    }
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    if (!bias.absent()) {
      status = require_shape(bias, input.rows, input.cols);
      if (status != Status::ok) {
        return status;
      }
    }
    status = records<float>(column_bias, input.cols, true);
    if (status != Status::ok) {
      return status;
    }
    status = records<float>(row_scales, input.rows, true);
    if (status != Status::ok) {
      return status;
    }
    return domain.check(input.rows, input.cols);
  }
};

struct alignas(8) SoftmaxRecord {
  ExponentialSum sum;
  double scale = 0;
  uint32_t row = 0;
  float cap = 0;

  Status check(size_t index, const Selection& selected, double expected_scale,
               float expected_cap) const {
    if (index != row || scale != expected_scale || cap != expected_cap
        || sum.count != selected.count()) {
      return Status::wrong_order;
    }
    if (sum.count && !selected.includes(sum.argmax)) {
      return Status::malformed;
    }
    return sum.check();
  }
};

struct Score {
  double value = 0;
  double derivative = 1;
};

/// The derivative is with respect to the affine score before soft capping.
/// Its tail uses an exponential to avoid subtracting a rounded one.
inline void softcap(double raw, double cap, Score& result) {
  if (cap == 0) {
    result = {raw, 1};
    return;
  }
  double x = raw / cap;
  result.value = cap * tanh(x);
  double ratio = exp(-2 * __builtin_fabs(x));
  double denominator = 1 + ratio;
  result.derivative = 4 * ratio / (denominator * denominator);
}

struct Distribution {
  SoftmaxRecord state;
  double log_mass = 0;
  double inverse = 0;

  double probability(double score) const {
    return inverse * exp(score - state.sum.maximum);
  }

  /// Subtract the maximum before subtracting log(mass). This preserves
  /// small differences when all logits have a very large common shift.
  double log_probability(double score) const {
    return (score - state.sum.maximum) - log_mass;
  }

  double log_partition() const {
    return state.sum.maximum + log_mass;
  }

  void set(const SoftmaxRecord& record) {
    state = record;
    if (!record.sum.count) {
      log_mass = 0;
      inverse = 0;
    } else {
      log_mass = log1p(record.sum.tail);
      inverse = 1 / record.sum.mass;
    }
  }
};

class ScoreReader {
public:
  static Status open(const Logits& spec, ScoreReader& result) {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    ScoreReader source;
    source.spec_ = &spec;
    status = tensor::Reader::open(spec.input, source.input_);
    if (status != Status::ok) {
      return status;
    }
    if (!spec.bias.absent()) {
      status = tensor::Reader::open(spec.bias, source.bias_);
      if (status != Status::ok) {
        return status;
      }
    }
    result = source;
    return Status::ok;
  }

  static Status open(const Logits&&, ScoreReader&) = delete;

  Status scale(size_t row, double& value) const {
    if (!spec_ || row >= spec_->input.rows) {
      return Status::invalid_argument;
    }
    value = spec_->scale;
    if (!spec_->row_scales.absent()) {
      float local = spec_->row_scales.as<const float>()[row];
      if (!kernels::finite(local)) {
        return Status::nonfinite;
      }
      if (local <= 0) {
        return Status::invalid_argument;
      }
      value *= local;
    }
    return Status::ok;
  }

  Status read(size_t row, size_t col, double scale, Score& score) const {
    float input;
    Status status = input_.read(row, col, input);
    if (status != Status::ok) {
      return status;
    }
    double raw = input * scale;
    if (!spec_->column_bias.absent()) {
      float extra = spec_->column_bias.as<const float>()[col];
      if (!kernels::finite(extra)) {
        return Status::nonfinite;
      }
      raw += extra;
    }
    if (!spec_->bias.absent()) {
      float extra;
      status = bias_.read(row, col, extra);
      if (status != Status::ok) {
        return status;
      }
      raw += extra;
    }
    softcap(raw, spec_->cap, score);
    return __builtin_isfinite(score.value) && __builtin_isfinite(score.derivative)
             ? Status::ok : Status::overflow;
  }

  /// A subsequence can be computed independently and merged with the
  /// other partials. Column indices always refer to the original row.
  Status accumulate(size_t row, double scale, const Selection& selected,
                    ExponentialSum& output) const {
    ExponentialSum result;
    for (size_t col = selected.begin(); col < selected.end(); ++col) {
      if (!selected.includes(col)) {
        continue;
      }
      Score score;
      Status status = read(row, col, scale, score);
      if (status != Status::ok) {
        return status;
      }
      status = result.add(col, score.value);
      if (status != Status::ok) {
        return status;
      }
    }
    output = result;
    return Status::ok;
  }

  /// Resolve the affine scale and optional saved statistics separately
  /// so a fused gradient scan can compute a missing normalizer itself.
  Status prepare(size_t row, const Selection& selected, Buffer saved, SoftmaxRecord& result) const {
    double temperature;
    Status status = scale(row, temperature);
    if (status != Status::ok) {
      return status;
    }
    if (saved.absent()) {
      result = {{}, temperature, static_cast<uint32_t>(row), spec_->cap};
      return Status::ok;
    }
    status = records<SoftmaxRecord>(saved, spec_->input.rows);
    if (status != Status::ok) {
      return status;
    }
    const auto& record = saved.as<const SoftmaxRecord>()[row];
    status = record.check(row, selected, temperature, spec_->cap);
    if (status == Status::ok) {
      result = record;
    }
    return status;
  }

  Status distribution(size_t row, const Selection& selected, Buffer saved,
                      Distribution& result) const {
    SoftmaxRecord record;
    Status status = prepare(row, selected, saved, record);
    if (status == Status::ok && saved.absent()) {
      status = accumulate(row, record.scale, selected, record.sum);
    }
    if (status == Status::ok) {
      result.set(record);
    }
    return status;
  }

private:
  const Logits* spec_ = nullptr;
  tensor::Reader input_;
  tensor::Reader bias_;
};

static_assert(sizeof(ExponentialSum) == 32 && sizeof(SoftmaxRecord) == 48);
static_assert(sizeof(Logits) == 208);

} // namespace aigpu::dnn
