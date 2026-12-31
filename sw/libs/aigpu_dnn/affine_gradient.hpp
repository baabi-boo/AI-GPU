// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "epilogue.hpp"
#include "../aigpu_quant/destinations.hpp"

namespace aigpu::dnn {

enum class Axis : uint8_t { rows, columns };

/// Reduce dL/dz from PointwiseBackward over one dimension in FP64. Here
/// z = column_affine(row_affine(alpha * x)) + beta * residual.
/// The row gradient includes the column gain, when supplied. To compute
/// the column gain gradient the original row transform must be supplied.
struct alignas(8) AffineGradient {
  Tensor d_preactivation;
  Tensor input;
  Tensor d_bias;
  Tensor d_gain;
  Affine rows;
  kernels::Buffer column_gains;
  float alpha = 1;
  Axis axis = Axis::columns;
  uint8_t reserved[3]{};

  tensor::Destinations<2> outputs() const {
    return {{&d_bias, &d_gain}};
  }

  size_t elements() const {
    return outputs().elements();
  }

  bool overlaps(kernels::Region region) const {
    return d_preactivation.overlaps(region) || input.overlaps(region)
        || outputs().overlaps(region) || rows.overlaps(region)
        || column_gains.region().overlaps(region);
  }

  Status check() const {
    if ((axis != Axis::rows && axis != Axis::columns)
        || reserved[0] || reserved[1] || reserved[2]) {
      return Status::invalid_argument;
    }
    Status status = d_preactivation.check();
    if (status != Status::ok) {
      return status;
    }
    size_t height = d_preactivation.rows;
    size_t width = d_preactivation.cols;
    if (d_gain.absent() != input.absent()
        || (input.absent() && (alpha != 1 || !rows.absent()))
        || (axis == Axis::rows && !rows.absent())
        || (axis == Axis::columns && !column_gains.absent())) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(alpha)) {
      return Status::nonfinite;
    }
    if (!input.absent()) {
      status = require_shape(input, height, width);
      if (status != Status::ok) {
        return status;
      }
    }
    status = rows.check(height);
    if (status != Status::ok) {
      return status;
    }
    status = Affine{column_gains, {}}.check(width);
    if (status != Status::ok) {
      return status;
    }
    auto targets = outputs();
    status = targets.check(axis == Axis::rows ? height : 1, axis == Axis::columns ? width : 1);
    if (status != Status::ok) {
      return status;
    }
    if (targets.overlaps(d_preactivation) || targets.overlaps(input)
        || targets.overlaps(column_gains.region()) || rows.overlaps(d_bias) || rows.overlaps(d_gain)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  /// Bind to a checked epilogue. A bias-only request needs no saved input.
  static Status bind(const Epilogue& epilogue, Axis axis, const Tensor& gradient,
                     const Tensor& original, const Tensor& bias, const Tensor& gain,
                     AffineGradient& result) {
    Status status = epilogue.check(gradient.rows, gradient.cols);
    if (status != Status::ok) {
      return status;
    }
    AffineGradient operation;
    operation.axis = axis;
    operation.d_preactivation = gradient;
    operation.input = original;
    operation.d_bias = bias;
    operation.d_gain = gain;
    if (!gain.absent()) {
      operation.alpha = epilogue.alpha;
      if (axis == Axis::columns) {
        operation.rows = epilogue.rows;
      }
    }
    if (axis == Axis::rows) {
      operation.column_gains = epilogue.columns.gains;
    }
    status = operation.check();
    if (status == Status::ok) {
      result = operation;
    }
    return status;
  }

  Status run(size_t workers, size_t worker, tensor::Metrics& metrics) const {
    tensor::Reader gradient;
    Status status = tensor::Reader::open(d_preactivation, gradient);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader source;
    if (!d_gain.absent()) {
      status = tensor::Reader::open(input, source);
      if (status != Status::ok) {
        return status;
      }
    }
    return outputs().assign(workers, worker, metrics, [&](size_t row, size_t col, float* values) {
      return reduce(gradient, source, row, col, values);
    });
  }

private:
  Status reduce(const tensor::Reader& gradient, const tensor::Reader& source,
                size_t row, size_t col, float* values) const {
    size_t length = axis == Axis::rows ? d_preactivation.cols : d_preactivation.rows;
    double bias = 0;
    double gain = 0;
    for (size_t i = 0; i < length; ++i) {
      size_t r = axis == Axis::rows ? row : i;
      size_t c = axis == Axis::columns ? col : i;
      float dz;
      Status status = gradient.read(r, c, dz);
      if (status != Status::ok) {
        return status;
      }
      if (!column_gains.absent()) {
        status = Affine{column_gains, {}}.apply(c, dz);
        if (status != Status::ok) {
          return status;
        }
      }
      bias += dz;
      if (!d_gain.absent()) {
        float x;
        status = source.read(r, c, x);
        if (status != Status::ok) {
          return status;
        }
        x *= alpha;
        status = rows.apply(r, x);
        if (status != Status::ok) {
          return status;
        }
        gain += static_cast<double>(x) * dz;
      }
    }
    values[0] = static_cast<float>(bias);
    values[1] = static_cast<float>(gain);
    return kernels::finite(values[0]) && kernels::finite(values[1]) ? Status::ok : Status::overflow;
  }
};

using ParameterGradient = tensor::Launch<AffineGradient>;
static_assert(sizeof(ParameterGradient) == 352);

} // namespace aigpu::dnn
