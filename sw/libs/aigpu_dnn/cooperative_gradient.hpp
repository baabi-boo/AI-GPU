// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "normalize.hpp"
#include "softmax.hpp"

namespace aigpu::dnn::detail {

/// Each lane reads its own contiguous range of adjoints, then emits
/// full encoding strips after a butterfly reduction. With no saved
/// record the first pass also computes the distribution of scores.
class SoftmaxGradientTeam {
public:
  using Operation = SoftmaxBackward;
  using Partial = ScoreGradient;

  static Tensor target(const Operation& operation) {
    return operation.d_input;
  }

  static Status check(const Operation& operation) {
    return operation.check();
  }

  Status open(const Operation& operation) {
    Status status = ScoreReader::open(operation.logits, scores_);
    if (status == Status::ok) {
      status = tensor::Reader::open(operation.upstream, gradient_);
    }
    if (status == Status::ok) {
      status = output_.open(operation.targets());
    }
    if (status == Status::ok) {
      op_ = &operation;
    }
    return status;
  }

  Status open(const Operation&&) = delete;

  Status select(size_t row) {
    Status status = op_->logits.domain.select(row, op_->d_input.cols, selected_);
    if (status != Status::ok) {
      return status;
    }
    return scores_.prepare(row, selected_, op_->state, record_);
  }

  Status accumulate(size_t row, kernels::Interval part, Partial& partial) const {
    if (record_.row != row) {
      return Status::wrong_order;
    }
    Selection range = selected_.intersect(part.begin, part.end);
    return ScoreGradient::accumulate(scores_, gradient_, record_, range, op_->representation,
                                     !op_->state.absent(), partial);
  }

  Status finalize(size_t row, const Partial& aggregate, size_t) {
    if (aggregate.kind != op_->representation || aggregate.fixed == op_->state.absent()) {
      return Status::wrong_order;
    }
    if (!aggregate.fixed) {
      record_.sum = aggregate.sum;
    }
    Status status = record_.check(row, selected_, record_.scale, op_->logits.cap);
    if (status == Status::ok) {
      status = aggregate.adjoint.check(record_.sum.count != 0);
    }
    if (status == Status::ok) {
      distribution_.set(record_);
      adjoint_ = aggregate.adjoint;
    }
    return status;
  }

  Status emit(tensor::Chunk chunk, Metrics& metrics) {
    return output_.emit(chunk, metrics, [&](size_t, size_t col, float (&values)[2]) {
      if (!selected_.includes(col)) {
        return Status::ok;
      }
      return differentiate_score(scores_, gradient_, distribution_, adjoint_,
                                 op_->representation, col, values[0],
                                 op_->d_bias.absent() ? nullptr : &values[1]);
    });
  }

private:
  const Operation* op_ = nullptr;
  ScoreReader scores_;
  tensor::Reader gradient_;
  Selection selected_;
  SoftmaxRecord record_;
  Distribution distribution_;
  ScoreAdjoint adjoint_;
  RowWriter<2> output_;
};

/// The normalized values and weighted derivatives use the exact
/// parameters saved by the forward kernel, including its row mask.
/// One warp reduces all derivative sums for a single statistical group.
class NormGradientTeam {
public:
  using Operation = NormalizeBackward;
  using Partial = NormSums;

  static Tensor target(const Operation& operation) {
    return operation.d_input;
  }

  static Status check(const Operation& operation) {
    if (operation.source.norm.groups != 1 || operation.source.state.absent()) {
      return Status::unsupported;
    }
    return operation.check();
  }

  Status open(const Operation& operation) {
    Status status = inputs_.open(operation);
    if (status == Status::ok) {
      status = output_.open(operation.targets());
    }
    if (status == Status::ok) {
      op_ = &operation;
    }
    return status;
  }

  Status open(const Operation&&) = delete;

  Status select(size_t row) {
    const auto& source = op_->source;
    size_t width = source.norm.input.cols;
    Status status = source.norm.domain.select(row, width, selected_);
    if (status == Status::ok) {
      status = source.retrieve(inputs_.forward, row, 0, {0, width}, selected_, record_);
    }
    return status;
  }

  Status accumulate(size_t row, kernels::Interval part, Partial& partial) const {
    Partial local;
    for (size_t col = part.begin; col < part.end; ++col) {
      if (!selected_.includes(col)) {
        continue;
      }
      Operation::Point point;
      Status status = inputs_.read(row, col, record_, point);
      if (status != Status::ok) {
        return status;
      }
      local.add(point.derivative, point.normalized);
    }
    partial = local;
    return Status::ok;
  }

  Status finalize(size_t, const Partial& aggregate, size_t) {
    if (!aggregate.weighted.valid() || !aggregate.projection.valid()) {
      return Status::overflow;
    }
    sums_ = aggregate;
    return Status::ok;
  }

  Status emit(tensor::Chunk chunk, Metrics& metrics) {
    return output_.emit(chunk, metrics, [&](size_t row, size_t col, float (&values)[4]) {
      if (!selected_.includes(col)) {
        return Status::ok;
      }
      return op_->derivatives(inputs_, sums_, record_, row, col, values);
    });
  }

private:
  const Operation* op_ = nullptr;
  Operation::Inputs inputs_;
  Selection selected_;
  NormRecord record_;
  Partial sums_;
  RowWriter<4> output_;
};

} // namespace aigpu::dnn::detail
