// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dot.hpp"
#include "../aigpu_dnn/epilogue.hpp"

namespace aigpu::blas::linear {

/// Optional low-rank contribution weight * down[M,R] * up[R,N].
/// Project the original input onto R channels once, before this operation.
struct alignas(8) Adapter {
  Operand down;
  Operand up;
  float weight = 0;
  uint32_t reserved = 0;

  bool absent() const {
    return !weight && down.absent() && up.absent() && !reserved;
  }

  bool overlaps(Region region) const {
    return down.overlaps(region) || up.overlaps(region);
  }

  bool overlaps(const Tensor& other) const {
    return down.overlaps(other) || up.overlaps(other);
  }

  Status check(size_t height, size_t width) const {
    if (absent()) {
      return Status::ok;
    }
    if (reserved || !weight) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(weight)) {
      return Status::nonfinite;
    }
    Status status = down.check();
    if (status != Status::ok) {
      return status;
    }
    status = up.check();
    if (status != Status::ok) {
      return status;
    }
    if (down.rows() != height || up.cols() != width || down.cols() != up.rows()) {
      return Status::invalid_shape;
    }
    return Status::ok;
  }
};

/// Scalar mixed-format contraction. Output quantization follows the full
/// epilogue. The optional saved product is always unscaled FP32 and includes
/// the adapter contribution, before any affine or nonlinear transform.
struct alignas(8) Product {
  Operand left;
  Operand right;
  Tensor output;
  Tensor saved;
  dnn::Epilogue epilogue;
  Adapter adapter;
  Arithmetic mode = Arithmetic::fused;
  uint8_t reserved[7]{};

  size_t elements() const {
    return output.elements() + saved.elements();
  }

  bool overlaps(Region region) const {
    return left.overlaps(region) || right.overlaps(region) || output.overlaps(region)
        || saved.overlaps(region) || epilogue.overlaps(region) || adapter.overlaps(region);
  }

  Status check() const {
    for (uint8_t byte : reserved) {
      if (byte) {
        return Status::invalid_argument;
      }
    }
    if (!supported(mode)) {
      return Status::unsupported;
    }
    Status status = left.check();
    if (status != Status::ok) {
      return status;
    }
    status = right.check();
    if (status != Status::ok) {
      return status;
    }
    if (left.cols() != right.rows()) {
      return Status::invalid_shape;
    }
    status = dnn::require_shape(output, left.rows(), right.cols(), Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (!saved.absent()) {
      status = dnn::require_shape(saved, output.rows, output.cols, Access::writable);
      if (status != Status::ok) {
        return status;
      }
      if (saved.layout != output.layout) {
        return Status::invalid_layout;
      }
      if (saved.format != quant::Format::f32 || saved.tensor_scale != 1) {
        return Status::unsupported;
      }
      if (output.elements() > SIZE_MAX / 2) {
        return Status::overflow;
      }
    }
    status = epilogue.check(output.rows, output.cols);
    if (status != Status::ok) {
      return status;
    }
    status = adapter.check(output.rows, output.cols);
    if (status != Status::ok) {
      return status;
    }
    if (reads(output) || reads(saved) || output.overlaps(saved)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval work;
    Status status = kernels::partition(output.chunks(), workers, worker, work);
    if (status != Status::ok || work.begin == work.end) {
      return status;
    }
    StripProduct main;
    StripProduct update;
    status = StripProduct::open(left, right, output.layout, mode, main);
    if (status != Status::ok) {
      return status;
    }
    if (!adapter.absent()) {
      status = StripProduct::open(adapter.down, adapter.up, output.layout, mode, update);
      if (status != Status::ok) {
        return status;
      }
    }
    tensor::Writer result;
    tensor::Writer cache;
    status = tensor::Writer::open(output, result);
    if (status != Status::ok) {
      return status;
    }
    if (!saved.absent()) {
      status = tensor::Writer::open(saved, cache);
      if (status != Status::ok) {
        return status;
      }
    }
    dnn::Evaluator function;
    status = dnn::Evaluator::open(epilogue, output.rows, output.cols, function);
    if (status != Status::ok) {
      return status;
    }
    for (size_t index = work.begin; index < work.end; ++index) {
      Chunk chunk;
      status = output.chunk(index, chunk);
      if (status != Status::ok) {
        return status;
      }
      float values[tensor::chunk_width];
      status = combine(main, update, chunk, values);
      if (status != Status::ok) {
        return status;
      }
      if (!saved.absent()) {
        status = cache.store(chunk, {values, chunk.count}, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      for (size_t i = 0; i < chunk.count; ++i) {
        size_t row;
        size_t col;
        output.coordinate(chunk.line, chunk.start + i, row, col);
        status = function.forward(row, col, values[i], values[i]);
        if (status != Status::ok) {
          return status;
        }
      }
      status = result.store(chunk, {values, chunk.count}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  bool reads(const Tensor& view) const {
    return left.overlaps(view) || right.overlaps(view)
        || epilogue.overlaps(view) || adapter.overlaps(view);
  }

  Status combine(const StripProduct& main, const StripProduct& update, Chunk chunk,
                 float* values) const {
    Status status = main.compute(chunk, {values, chunk.count});
    if (status != Status::ok || adapter.absent()) {
      return status;
    }
    float addition[tensor::chunk_width];
    status = update.compute(chunk, {addition, chunk.count});
    if (status != Status::ok) {
      return status;
    }
    for (size_t lane = 0; lane < chunk.count; ++lane) {
      float sum = __builtin_fmaf(adapter.weight, addition[lane], values[lane]);
      if (!kernels::finite(sum)) {
        return Status::overflow;
      }
      values[lane] = sum;
    }
    return Status::ok;
  }
};

using Multiplication = tensor::Launch<Product>;
static_assert(sizeof(Adapter) == 200 && sizeof(Multiplication) == 784);

} // namespace aigpu::blas::linear
