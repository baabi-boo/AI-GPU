// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "activation.hpp"
#include "../aigpu_quant/affine.hpp"

namespace aigpu::dnn {

using tensor::Access;
using tensor::Affine;
using tensor::Tensor;

inline Status require_shape(const Tensor& tensor, size_t rows, size_t cols,
                            Access access = Access::input) {
  if (tensor.rows != rows || tensor.cols != cols) {
    return Status::invalid_shape;
  }
  return tensor.check(access);
}

/// Apply the scalar multiplier, row affine, column affine, scaled residual,
/// activation and optional element-wise gate in that order.
struct alignas(8) Epilogue {
  Tensor residual;
  Tensor gate;
  Affine rows;
  Affine columns;
  Function function;
  float alpha = 1;
  float beta = 0;
  uint32_t reserved = 0;

  Status check(size_t height, size_t width) const {
    if (reserved != 0 || (beta == 0) != residual.absent()) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(alpha) || !kernels::finite(beta)) {
      return Status::nonfinite;
    }
    Status status = function.check();
    if (status != Status::ok) {
      return status;
    }
    status = rows.check(height);
    if (status != Status::ok) {
      return status;
    }
    status = columns.check(width);
    if (status != Status::ok) {
      return status;
    }
    if (!gate.absent()) {
      status = require_shape(gate, height, width);
      if (status != Status::ok) {
        return status;
      }
    }
    return residual.absent() ? Status::ok : require_shape(residual, height, width);
  }

  bool overlaps(kernels::Region region) const {
    return rows.overlaps(region) || columns.overlaps(region)
        || residual.overlaps(region) || gate.overlaps(region);
  }

  bool overlaps(const Tensor& output) const {
    return overlaps(output.data.region()) || overlaps(output.scales.region());
  }
};

/// Partial derivatives for all differentiable matrix inputs of the epilogue.
/// Row and column parameters are treated as fixed calibration values.
struct Adjoint {
  float input = 0;
  float gate = 0;
  float residual = 0;
  float preactivation = 0;
};

class Evaluator {
public:
  static Status open(const Epilogue& spec, size_t rows, size_t cols, Evaluator& result) {
    Status status = spec.check(rows, cols);
    if (status != Status::ok) {
      return status;
    }
    Evaluator evaluator;
    evaluator.spec_ = &spec;
    evaluator.rows_ = rows;
    evaluator.cols_ = cols;
    if (!spec.gate.absent()) {
      status = tensor::Reader::open(spec.gate, evaluator.gate_);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!spec.residual.absent()) {
      status = tensor::Reader::open(spec.residual, evaluator.residual_);
      if (status != Status::ok) {
        return status;
      }
    }
    result = evaluator;
    return Status::ok;
  }

  static Status open(const Epilogue&&, size_t, size_t, Evaluator&) = delete;

  Status forward(size_t row, size_t col, float input, float& output) const {
    float z;
    float gate;
    Status status = resolve(row, col, input, z, gate);
    if (status != Status::ok) {
      return status;
    }
    Evaluation activation;
    status = spec_->function.evaluate<false>(z, activation);
    if (status != Status::ok) {
      return status;
    }
    float value = activation.value * gate;
    if (!kernels::finite(value)) {
      return Status::overflow;
    }
    output = value;
    return Status::ok;
  }

  Status backward(size_t row, size_t col, float input, float upstream, Adjoint& result) const {
    if (!kernels::finite(upstream)) {
      return Status::nonfinite;
    }
    float z;
    float gate;
    Status status = resolve(row, col, input, z, gate);
    if (status != Status::ok) {
      return status;
    }
    Evaluation activation;
    status = spec_->function.evaluate<true>(z, activation);
    if (status != Status::ok) {
      return status;
    }
    Adjoint adj;
    adj.preactivation = (upstream * gate) * activation.derivative;
    adj.residual = adj.preactivation * spec_->beta;
    adj.gate = spec_->gate.absent() ? 0 : upstream * activation.value;
    float gradient = adj.preactivation;
    if (!spec_->columns.gains.absent()) {
      gradient *= spec_->columns.gains.as<const float>()[col];
    }
    if (!spec_->rows.gains.absent()) {
      gradient *= spec_->rows.gains.as<const float>()[row];
    }
    adj.input = gradient * spec_->alpha;
    if (!kernels::finite(adj.input) || !kernels::finite(adj.gate)
        || !kernels::finite(adj.residual) || !kernels::finite(adj.preactivation)) {
      return Status::overflow;
    }
    result = adj;
    return Status::ok;
  }

private:
  Status resolve(size_t row, size_t col, float input, float& z, float& gate) const {
    if (!spec_ || row >= rows_ || col >= cols_) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(input)) {
      return Status::nonfinite;
    }
    z = input * spec_->alpha;
    Status status = spec_->rows.apply(row, z);
    if (status != Status::ok) {
      return status;
    }
    status = spec_->columns.apply(col, z);
    if (status != Status::ok) {
      return status;
    }
    if (spec_->beta != 0) {
      float residual;
      status = residual_.read(row, col, residual);
      if (status != Status::ok) {
        return status;
      }
      z += spec_->beta * residual;
      if (!kernels::finite(z)) {
        return Status::overflow;
      }
    }
    gate = 1;
    return spec_->gate.absent() ? Status::ok : gate_.read(row, col, gate);
  }

  const Epilogue* spec_ = nullptr;
  size_t rows_ = 0;
  size_t cols_ = 0;
  tensor::Reader gate_;
  tensor::Reader residual_;
};

static_assert(sizeof(Epilogue) == 216);

} // namespace aigpu::dnn
