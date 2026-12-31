// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "epilogue.hpp"
#include "../aigpu_quant/destinations.hpp"

namespace aigpu::dnn {

struct alignas(8) Pointwise {
  Tensor input;
  Tensor output;
  Epilogue epilogue;

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(output, input.rows, input.cols, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    status = epilogue.check(input.rows, input.cols);
    if (status != Status::ok) {
      return status;
    }
    if (input.overlaps(output) || epilogue.overlaps(output)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(kernels::Region region) const {
    return input.overlaps(region) || output.overlaps(region) || epilogue.overlaps(region);
  }

  Status run(size_t workers, size_t worker, tensor::Metrics& metrics) const {
    tensor::Reader source;
    Status status = tensor::Reader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    Evaluator function;
    status = Evaluator::open(epilogue, input.rows, input.cols, function);
    if (status != Status::ok) {
      return status;
    }
    tensor::Destinations<1> target{{&output}};
    return target.assign(workers, worker, metrics, [&](size_t row, size_t col, float* values) {
      float x;
      Status status = source.read(row, col, x);
      if (status != Status::ok) {
        return status;
      }
      return function.forward(row, col, x, values[0]);
    });
  }
};

/// Recompute the activation from the original input. The input derivative
/// is required. Gate, residual and preactivation derivatives are optional.
struct alignas(8) PointwiseBackward {
  Tensor input;
  Tensor upstream;
  Epilogue epilogue;
  Tensor d_input;
  Tensor d_gate;
  Tensor d_residual;
  Tensor d_preactivation;

  tensor::Destinations<4> outputs() const {
    return {{&d_input, &d_gate, &d_residual, &d_preactivation}};
  }

  size_t elements() const {
    return outputs().elements();
  }

  bool overlaps(kernels::Region region) const {
    return input.overlaps(region) || upstream.overlaps(region)
        || epilogue.overlaps(region) || outputs().overlaps(region);
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(upstream, input.rows, input.cols);
    if (status != Status::ok) {
      return status;
    }
    status = epilogue.check(input.rows, input.cols);
    if (status != Status::ok) {
      return status;
    }
    if ((!d_gate.absent() && epilogue.gate.absent())
        || (!d_residual.absent() && epilogue.residual.absent())) {
      return Status::invalid_argument;
    }
    auto targets = outputs();
    status = targets.check(input.rows, input.cols);
    if (status != Status::ok) {
      return status;
    }
    if (targets.overlaps(input) || targets.overlaps(upstream)) {
      return Status::overlap;
    }
    for (const Tensor* view : targets.views) {
      if (epilogue.overlaps(*view)) {
        return Status::overlap;
      }
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, tensor::Metrics& metrics) const {
    tensor::Reader source;
    tensor::Reader gradient;
    Evaluator function;
    Status status = tensor::Reader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(upstream, gradient);
    if (status != Status::ok) {
      return status;
    }
    status = Evaluator::open(epilogue, input.rows, input.cols, function);
    if (status != Status::ok) {
      return status;
    }
    return outputs().assign(workers, worker, metrics, [&](size_t row, size_t col, float* values) {
      float x;
      float dy;
      Status status = source.read(row, col, x);
      if (status != Status::ok) {
        return status;
      }
      status = gradient.read(row, col, dy);
      if (status != Status::ok) {
        return status;
      }
      Adjoint point;
      status = function.backward(row, col, x, dy, point);
      if (status == Status::ok) {
        values[0] = point.input;
        values[1] = point.gate;
        values[2] = point.residual;
        values[3] = point.preactivation;
      }
      return status;
    });
  }
};

using Forward = tensor::Launch<Pointwise>;
using Backward = tensor::Launch<PointwiseBackward>;

static_assert(sizeof(Forward) == 384 && sizeof(Backward) == 640);

} // namespace aigpu::dnn
