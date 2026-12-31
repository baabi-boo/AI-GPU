// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "summary.hpp"

namespace aigpu::dnn {

enum class Normalization : uint8_t { layer, rms };
enum class Gain : uint8_t { direct, unit_offset };

/// Saved records are indexed by row then group. Empty groups carry a zero
/// inverse and do not evaluate their affine parameters.
struct alignas(8) NormRecord {
  double center = 0;
  double inverse = 0;
  uint32_t row = 0;
  uint32_t first = 0;
  uint32_t stop = 0;
  uint32_t count = 0;
  float epsilon = 0;
  Normalization kind = Normalization::layer;
  uint8_t reserved[3]{};

  Status check(size_t index, kernels::Interval interval, size_t active, float expected_epsilon,
               Normalization expected_kind) const {
    if (row != index || first != interval.begin || stop != interval.end
        || kind != expected_kind || epsilon != expected_epsilon || count != active) {
      return Status::wrong_order;
    }
    if (reserved[0] || reserved[1] || reserved[2] || !__builtin_isfinite(center)
        || !__builtin_isfinite(inverse) || (kind == Normalization::rms && center != 0)
        || (!count && (inverse != 0 || center != 0)) || (count && inverse <= 0)) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// U = alpha * input + beta * residual + pre_bias
/// Y = (normalize(U) * gain + bias) * gate
/// Groups divide the columns in order. The first groups take any extra
/// lanes. Statistics only include active columns inside the group.
struct alignas(8) Norm {
  Tensor input;
  Tensor residual;
  Tensor gate;
  Domain domain;
  tensor::Affine affine;
  Buffer pre_bias;
  float alpha = 1;
  float beta = 0;
  float epsilon = 1e-5f;
  uint32_t groups = 1;
  Normalization kind = Normalization::layer;
  Gain gain = Gain::direct;
  uint8_t reserved[6]{};

  bool overlaps(Region region) const {
    return input.overlaps(region) || residual.overlaps(region) || gate.overlaps(region)
        || domain.overlaps(region) || affine.overlaps(region) || pre_bias.region().overlaps(region);
  }

  bool overlaps(const Tensor& view) const {
    return overlaps(view.data.region()) || overlaps(view.scales.region());
  }

  Status check() const {
    if ((kind != Normalization::layer && kind != Normalization::rms)
        || (gain != Gain::direct && gain != Gain::unit_offset)) {
      return Status::unsupported;
    }
    for (uint8_t byte : reserved) {
      if (byte) {
        return Status::invalid_argument;
      }
    }
    if (!kernels::finite(alpha) || !kernels::finite(beta) || !kernels::finite(epsilon)) {
      return Status::nonfinite;
    }
    if (epsilon <= 0 || (beta == 0) != residual.absent()
        || (gain == Gain::unit_offset && affine.gains.absent())) {
      return Status::invalid_argument;
    }
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    if (!groups || groups > input.cols) {
      return Status::invalid_shape;
    }
    if (!residual.absent()) {
      status = require_shape(residual, input.rows, input.cols);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!gate.absent()) {
      status = require_shape(gate, input.rows, input.cols);
      if (status != Status::ok) {
        return status;
      }
    }
    status = records<float>(pre_bias, input.cols, true);
    if (status != Status::ok) {
      return status;
    }
    status = affine.check(input.cols);
    return status == Status::ok ? domain.check(input.rows, input.cols) : status;
  }

  Status state_bytes(size_t& bytes) const {
    size_t count;
    if (!input.rows || !groups || groups > input.cols) {
      return Status::invalid_shape;
    }
    if (!kernels::checked_mul(input.rows, groups, count)
        || !kernels::checked_mul(count, sizeof(NormRecord), bytes) || bytes > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }

  Status check_state(Buffer state, bool optional) const {
    if (optional && state.absent()) {
      return Status::ok;
    }
    size_t bytes;
    Status status = state_bytes(bytes);
    return status == Status::ok ? state.check(bytes, alignof(NormRecord)) : status;
  }

  size_t state_index(size_t row, size_t group) const {
    return row * groups + group;
  }

  Status interval(size_t group, kernels::Interval& output) const {
    return kernels::partition(input.cols, groups, group, output);
  }

  /// Locate an in-range column in the balanced group partition.
  size_t group_at(size_t column) const {
    size_t width = input.cols / groups;
    size_t extra = input.cols % groups;
    size_t boundary = (width + 1) * extra;
    if (column < boundary) {
      return column / (width + 1);
    }
    return extra + (column - boundary) / width;
  }
};

/// Reads the fused residual stream and evaluates one group at a time.
/// Every output channel shares the same decoded input and statistics.
class NormReader {
public:
  static Status open(const Norm& spec, NormReader& output) {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    NormReader result;
    result.spec_ = &spec;
    status = tensor::Reader::open(spec.input, result.source_);
    if (status != Status::ok) {
      return status;
    }
    if (!spec.residual.absent()) {
      status = tensor::Reader::open(spec.residual, result.residual_);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!spec.gate.absent()) {
      status = tensor::Reader::open(spec.gate, result.gate_);
      if (status != Status::ok) {
        return status;
      }
    }
    output = result;
    return Status::ok;
  }

  static Status open(const Norm&&, NormReader&) = delete;

  Status read(size_t row, size_t col, float& value) const {
    float input;
    Status status = source_.read(row, col, input);
    if (status != Status::ok) {
      return status;
    }
    double sum = static_cast<double>(input) * spec_->alpha;
    if (spec_->beta != 0) {
      float residual;
      status = residual_.read(row, col, residual);
      if (status != Status::ok) {
        return status;
      }
      sum += static_cast<double>(residual) * spec_->beta;
    }
    if (!spec_->pre_bias.absent()) {
      float offset = spec_->pre_bias.as<const float>()[col];
      if (!kernels::finite(offset)) {
        return Status::nonfinite;
      }
      sum += offset;
    }
    return narrow(sum, value);
  }

  Status gate(size_t row, size_t col, float& value) const {
    if (!spec_ || row >= spec_->input.rows || col >= spec_->input.cols) {
      return Status::invalid_argument;
    }
    value = 1;
    return spec_->gate.absent() ? Status::ok : gate_.read(row, col, value);
  }

  Status affine(size_t col, double& gain, double& bias) const {
    if (!spec_ || col >= spec_->input.cols) {
      return Status::invalid_argument;
    }
    gain = 1;
    bias = 0;
    if (!spec_->affine.gains.absent()) {
      gain = spec_->affine.gains.as<const float>()[col];
      if (spec_->gain == Gain::unit_offset) {
        gain += 1;
      }
    }
    if (!spec_->affine.bias.absent()) {
      bias = spec_->affine.bias.as<const float>()[col];
    }
    return __builtin_isfinite(gain) && __builtin_isfinite(bias) ? Status::ok : Status::nonfinite;
  }

  Status statistics(size_t row, kernels::Interval interval, const Selection& selected,
                    NormRecord& output) const {
    if (!spec_ || row >= spec_->input.rows || interval.begin >= interval.end
        || interval.end > spec_->input.cols) {
      return Status::invalid_shape;
    }
    Moments moments;
    for (size_t col = interval.begin; col < interval.end; ++col) {
      if (selected.includes(col)) {
        float x;
        Status status = read(row, col, x);
        if (status != Status::ok) {
          return status;
        }
        moments.add(x);
      }
    }
    return parameters(row, interval, moments, output);
  }

  Status parameters(size_t row, kernels::Interval interval, const Moments& moments,
                    NormRecord& output) const {
    if (!spec_ || row >= spec_->input.rows || interval.begin >= interval.end
        || interval.end > spec_->input.cols) {
      return Status::invalid_shape;
    }
    Status status = moments.check(interval.end - interval.begin);
    if (status != Status::ok) {
      return status;
    }
    NormRecord state;
    state.row = static_cast<uint32_t>(row);
    state.first = static_cast<uint32_t>(interval.begin);
    state.stop = static_cast<uint32_t>(interval.end);
    state.count = static_cast<uint32_t>(moments.count);
    state.epsilon = spec_->epsilon;
    state.kind = spec_->kind;
    if (moments.count) {
      bool layer = spec_->kind == Normalization::layer;
      double variance = layer ? moments.variance() : moments.mean_square();
      state.center = layer ? moments.mean : 0;
      state.inverse = 1 / sqrt(variance + spec_->epsilon);
      if (!__builtin_isfinite(state.inverse) || state.inverse <= 0) {
        return Status::overflow;
      }
    }
    output = state;
    return Status::ok;
  }

  Status normalize(size_t row, size_t col, const NormRecord& state,
                   float& original, double& normalized) const {
    Status status = read(row, col, original);
    if (status != Status::ok) {
      return status;
    }
    normalized = (original - state.center) * state.inverse;
    return __builtin_isfinite(normalized) ? Status::ok : Status::overflow;
  }

  Status activate(size_t row, size_t col, const NormRecord& state,
                  float& original, float& output) const {
    double x;
    Status status = normalize(row, col, state, original, x);
    if (status != Status::ok) {
      return status;
    }
    double gain;
    double bias;
    status = affine(col, gain, bias);
    if (status != Status::ok) {
      return status;
    }
    float multiplier;
    status = gate(row, col, multiplier);
    if (status != Status::ok) {
      return status;
    }
    return narrow((x * gain + bias) * multiplier, output);
  }

private:
  const Norm* spec_ = nullptr;
  tensor::Reader source_;
  tensor::Reader residual_;
  tensor::Reader gate_;
};

static_assert(sizeof(NormRecord) == 40 && sizeof(Norm) == 304);

} // namespace aigpu::dnn
