// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "linear.hpp"

namespace aigpu::blas::linear {

/// Each lane visits a strided subsequence of the logical K quartets.
/// The tree reduction runs only after all lanes have finished reading.
class VectorDot {
public:
  Status open(const Operand& left, const Operand& right, Layout orientation) {
    if (!kernels::valid_layout(orientation)) {
      return Status::invalid_layout;
    }
    bool by_row = orientation == Layout::row_major;
    Vectors matrix;
    Vectors vector;
    Status status = Vectors::open(left, Layout::row_major, by_row ? matrix : vector);
    if (status != Status::ok) {
      return status;
    }
    status = Vectors::open(right, Layout::column_major, by_row ? vector : matrix);
    if (status != Status::ok) {
      return status;
    }
    if (vector.count() != 1 || matrix.depth() != vector.depth()) {
      return Status::invalid_shape;
    }
    matrix_ = matrix;
    vector_ = vector;
    return Status::ok;
  }

  Status open(const Operand&&, const Operand&, Layout) = delete;
  Status open(const Operand&, const Operand&&, Layout) = delete;

  Status partial(size_t line, size_t lanes, size_t lane, float& result) const {
    if (!lanes || lane >= lanes || line >= matrix_.count()) {
      return Status::invalid_argument;
    }
    float sum = 0;
    size_t groups = kernels::ceil_div(matrix_.depth(), 4);
    for (size_t group = lane; group < groups; group += lanes) {
      Quartet a;
      Quartet b;
      Status status = matrix_.read(line, group, a);
      if (status != Status::ok) {
        return status;
      }
      status = vector_.read(0, group, b);
      if (status != Status::ok) {
        return status;
      }
      for (size_t i = 0; i < 4; ++i) {
        sum = __builtin_fmaf(a.values[i], b.values[i], sum);
      }
    }
    if (!kernels::finite(sum)) {
      return Status::overflow;
    }
    result = sum;
    return Status::ok;
  }

private:
  Vectors matrix_;
  Vectors vector_;
};

/// State held by each participating lane. Only the first lane writes.
class VectorExecution {
public:
  static Status open(const Product& operation, VectorExecution& output) {
    Status status = operation.check();
    if (status != Status::ok) {
      return status;
    }
    if (operation.output.width() != 1 || operation.mode != Arithmetic::fused) {
      return Status::unsupported;
    }
    VectorExecution result;
    result.operation_ = &operation;
    status = result.primary_.open(operation.left, operation.right, operation.output.layout);
    if (status != Status::ok) {
      return status;
    }
    if (!operation.adapter.absent()) {
      status = result.update_.open(operation.adapter.down, operation.adapter.up,
                                   operation.output.layout);
      if (status != Status::ok) {
        return status;
      }
    }
    status = tensor::Writer::open(operation.output, result.target_);
    if (status != Status::ok) {
      return status;
    }
    if (!operation.saved.absent()) {
      status = tensor::Writer::open(operation.saved, result.cache_);
      if (status != Status::ok) {
        return status;
      }
    }
    status = dnn::Evaluator::open(operation.epilogue, operation.output.rows, operation.output.cols,
                                  result.epilogue_);
    if (status == Status::ok) {
      output = result;
    }
    return status;
  }

  static Status open(const Product&&, VectorExecution&) = delete;

  Status partial(size_t line, size_t lanes, size_t lane, float& primary, float& update) const {
    Status status = primary_.partial(line, lanes, lane, primary);
    if (status != Status::ok) {
      return status;
    }
    update = 0;
    if (!operation_->adapter.absent()) {
      status = update_.partial(line, lanes, lane, update);
    }
    return status;
  }

  Status publish(size_t line, float primary, float update, Metrics& metrics) const {
    if (!operation_ || line >= operation_->output.lines()) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(primary) || !kernels::finite(update)) {
      return Status::overflow;
    }
    float raw = __builtin_fmaf(operation_->adapter.weight, update, primary);
    if (!kernels::finite(raw)) {
      return Status::overflow;
    }
    size_t row;
    size_t col;
    operation_->output.coordinate(line, 0, row, col);
    float output;
    Status status = epilogue_.forward(row, col, raw, output);
    if (status != Status::ok) {
      return status;
    }
    Chunk chunk{line, 0, 1};
    if (!operation_->saved.absent()) {
      status = cache_.store(chunk, {&raw, 1}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return target_.store(chunk, {&output, 1}, metrics);
  }

private:
  const Product* operation_ = nullptr;
  VectorDot primary_;
  VectorDot update_;
  tensor::Writer target_;
  tensor::Writer cache_;
  dnn::Evaluator epilogue_;
};

/// The destination is M x 1 by rows or 1 x N by columns. A whole warp
/// cooperates on one vector element. Host execution uses the same reduction
/// order, including the binary32 rounding at each exchange.
struct alignas(8) WarpVector {
  static constexpr uint32_t maximum_lanes = 32;
  Product product;
  uint32_t lanes = 0;
  uint32_t reserved = 0;

  size_t elements() const {
    return product.elements();
  }

  bool overlaps(Region region) const {
    return product.overlaps(region);
  }

  Status check() const {
    if (reserved || !lanes || lanes > maximum_lanes || (lanes & (lanes - 1))) {
      return Status::invalid_argument;
    }
    Status status = product.check();
    if (status != Status::ok) {
      return status;
    }
    if (product.output.width() != 1) {
      return Status::invalid_shape;
    }
    return product.mode == Arithmetic::fused ? Status::ok : Status::unsupported;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    if (worker >= workers || !lanes || workers % lanes || lanes > maximum_lanes) {
      return Status::invalid_shape;
    }
    if (worker % lanes) {
      return Status::ok;
    }
    kernels::Interval lines;
    Status status = kernels::partition(product.output.lines(), workers / lanes,
                                       worker / lanes, lines);
    if (status != Status::ok) {
      return status;
    }
    VectorExecution state;
    status = VectorExecution::open(product, state);
    if (status != Status::ok) {
      return status;
    }
    for (size_t line = lines.begin; line < lines.end; ++line) {
      float primary[maximum_lanes];
      float update[maximum_lanes];
      for (size_t lane = 0; lane < lanes; ++lane) {
        status = state.partial(line, lanes, lane, primary[lane], update[lane]);
        if (status != Status::ok) {
          return status;
        }
      }
      for (size_t half = lanes / 2; half; half >>= 1) {
        for (size_t i = 0; i < half; ++i) {
          primary[i] += primary[half + i];
          update[i] += update[half + i];
        }
      }
      status = state.publish(line, primary[0], update[0], metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct alignas(8) VectorLaunch {
  tensor::Launch<WarpVector> args;

  Status check() const {
    if (args.dispatch.lanes != args.operation.lanes) {
      return Status::invalid_shape;
    }
    return args.check();
  }
};

static_assert(sizeof(VectorLaunch) == 792);

} // namespace aigpu::blas::linear
