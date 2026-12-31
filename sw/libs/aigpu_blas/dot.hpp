// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "structured.hpp"

namespace aigpu::blas::linear {

enum class Arithmetic : uint8_t { fused, compensated, wide };

inline bool supported(Arithmetic mode) {
  return mode == Arithmetic::fused || mode == Arithmetic::compensated || mode == Arithmetic::wide;
}

/// A single sum in deterministic depth order. Compensated products use an
/// FMA residual and Neumaier addition, both in binary32. The wide variant
/// multiplies and accumulates in binary64, then narrows once.
class Sum {
public:
  void add(Arithmetic mode, float left, float right) {
    if (mode == Arithmetic::wide) {
      wide_ += static_cast<double>(left) * right;
    } else if (mode == Arithmetic::compensated) {
      float product = left * right;
      float residual = __builtin_fmaf(left, right, -product);
      float next = sum_ + product;
      float error = kernels::magnitude(sum_) >= kernels::magnitude(product)
                  ? (sum_ - next) + product : (product - next) + sum_;
      correction_ += residual + error;
      sum_ = next;
    } else {
      sum_ = __builtin_fmaf(left, right, sum_);
    }
  }

  Status finish(Arithmetic mode, float& output) const {
    if (!supported(mode)) {
      return Status::unsupported;
    }
    float value;
    if (mode == Arithmetic::wide) {
      value = static_cast<float>(wide_);
    } else {
      value = mode == Arithmetic::compensated ? sum_ + correction_ : sum_;
    }
    if (!kernels::finite(value)) {
      return Status::overflow;
    }
    output = value;
    return Status::ok;
  }

private:
  double wide_ = 0;
  float sum_ = 0;
  float correction_ = 0;
};

/// Orient a matrix as a series of logical vectors. When depth follows the
/// physical line, a quartet consumes a single selector and two stored values.
class Vectors {
public:
  static Status open(const Operand& view, Layout vectors, Vectors& result) {
    if (!kernels::valid_layout(vectors)) {
      return Status::invalid_layout;
    }
    Vectors prepared;
    Status status = OperandReader::open(view, prepared.source_);
    if (status != Status::ok) {
      return status;
    }
    prepared.contiguous_ = view.values.layout == vectors;
    prepared.rows_ = vectors == Layout::row_major;
    prepared.count_ = prepared.rows_ ? view.rows() : view.cols();
    prepared.depth_ = prepared.rows_ ? view.cols() : view.rows();
    result = prepared;
    return Status::ok;
  }

  static Status open(const Operand&&, Layout, Vectors&) = delete;

  size_t count() const {
    return count_;
  }

  size_t depth() const {
    return depth_;
  }

  Status read(size_t vector, size_t group, Quartet& values) const {
    if (contiguous_) {
      return source_.quartet(vector, group, values);
    }
    if (vector >= count_ || group >= kernels::ceil_div(depth_, 4)) {
      return Status::invalid_argument;
    }
    Quartet decoded;
    for (size_t lane = 0; lane < 4; ++lane) {
      size_t k = 4 * group + lane;
      if (k < depth_) {
        size_t row = rows_ ? vector : k;
        size_t col = rows_ ? k : vector;
        Status status = source_.read(row, col, decoded.values[lane]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    values = decoded;
    return Status::ok;
  }

private:
  OperandReader source_;
  size_t depth_ = 0;
  size_t count_ = 0;
  bool contiguous_ = false;
  bool rows_ = false;
};

/// One output strip shares a common left row or right column. The other
/// operand supplies the varying vectors. A strip always ends on a plane
/// chunk boundary, so no two workers need a shared packed byte or scale.
class StripProduct {
public:
  static Status open(const Operand& left, const Operand& right, Layout output,
                     Arithmetic mode, StripProduct& result) {
    if (!supported(mode)) {
      return Status::unsupported;
    }
    if (!kernels::valid_layout(output)) {
      return Status::invalid_layout;
    }
    StripProduct prepared;
    bool rows = output == Layout::row_major;
    Status status = Vectors::open(left, Layout::row_major,
                                  rows ? prepared.shared_ : prepared.varying_);
    if (status != Status::ok) {
      return status;
    }
    status = Vectors::open(right, Layout::column_major,
                           rows ? prepared.varying_ : prepared.shared_);
    if (status != Status::ok) {
      return status;
    }
    if (prepared.shared_.depth() != prepared.varying_.depth()) {
      return Status::invalid_shape;
    }
    prepared.mode_ = mode;
    result = prepared;
    return Status::ok;
  }

  static Status open(const Operand&&, const Operand&, Layout, Arithmetic, StripProduct&) = delete;
  static Status open(const Operand&, const Operand&&, Layout, Arithmetic, StripProduct&) = delete;

  Status compute(Chunk strip, Span<float> values) const {
    if (strip.line >= shared_.count() || !strip.count || strip.count > tensor::chunk_width
        || strip.start >= varying_.count() || strip.count > varying_.count() - strip.start) {
      return Status::invalid_shape;
    }
    Status status = values.check(strip.count);
    if (status != Status::ok) {
      return status;
    }
    Sum sums[tensor::chunk_width];
    size_t quartets = kernels::ceil_div(shared_.depth(), 4);
    for (size_t g = 0; g < quartets; ++g) {
      Quartet common;
      status = shared_.read(strip.line, g, common);
      if (status != Status::ok) {
        return status;
      }
      for (size_t i = 0; i < strip.count; ++i) {
        Quartet other;
        status = varying_.read(strip.start + i, g, other);
        if (status != Status::ok) {
          return status;
        }
        for (size_t lane = 0; lane < 4; ++lane) {
          if (common.values[lane] != 0 && other.values[lane] != 0) {
            sums[i].add(mode_, common.values[lane], other.values[lane]);
          }
        }
      }
    }
    for (size_t i = 0; i < strip.count; ++i) {
      status = sums[i].finish(mode_, values[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Vectors shared_;
  Vectors varying_;
  Arithmetic mode_ = Arithmetic::fused;
};

} // namespace aigpu::blas::linear
