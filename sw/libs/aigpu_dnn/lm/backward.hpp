// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "storage.hpp"

namespace aigpu::dnn::lm {

/// After each block the derivative plane can be reused immediately.
/// Every consumer checks row and class coordinates before reading it.
struct alignas(8) Block {
  Storage data;
  uint32_t index = 0;
  uint32_t reserved = 0;

  Status check() const {
    if (reserved || !data.shape.train() || index >= data.shape.blocks()) {
      return Status::invalid_argument;
    }
    return data.check();
  }

  size_t columns() const {
    Slice slice;
    return data.shape.block(index, slice) == Status::ok ? slice.count() : 0;
  }
};

/// Apply one upstream scalar or a per-token upstream to the weighted
/// loss. An empty normalization denominator has an identically zero
/// gradient. Ignored rows have zero sample weight in the evidence.
struct Adjoint {
  Row row;
  double multiplier = 0;

  static Status load(const Storage& data, size_t index, Adjoint& output) {
    const auto& shape = data.shape;
    if (!shape.train() || index >= shape.config.rows) {
      return Status::invalid_argument;
    }
    auto distributions = data.planes[Distributions].as<const Row>();
    auto evidence = data.planes[Evidence].as<const LossRecord>();
    auto batch = data.planes[Batch].as<const Statistics>();
    auto upstream = data.planes[Upstream].as<const float>();
    size_t cell = shape.reduction() == Reduction::rows ? index : 0;
    Status status = distributions.check(index + 1);
    if (status == Status::ok) {
      status = evidence.check(index + 1);
    }
    if (status == Status::ok) {
      status = batch.check(1);
    }
    if (status == Status::ok) {
      status = upstream.check(cell + 1);
    }
    if (status != Status::ok) {
      return status;
    }
    const auto& domain = distributions[index];
    const auto& sample = evidence[index];
    status = domain.check(shape, index);
    if (status == Status::ok) {
      status = sample.check(index, shape.config.classes);
    }
    if (status == Status::ok) {
      status = batch[0].check(shape.config.rows, shape.config.classes, shape.reduction());
    }
    if (status != Status::ok) {
      return status;
    }
    if (!sample.ignored()
        && (sample.prediction != domain.winner || sample.count != shape.config.classes)) {
      return Status::wrong_order;
    }
    float dy = upstream[cell];
    if (!kernels::finite(dy)) {
      return Status::nonfinite;
    }
    double denominator = batch[0].denominator;
    double scalar = denominator ? dy * sample.weight / denominator : 0;
    if (!__builtin_isfinite(scalar)) {
      return Status::overflow;
    }
    output = {domain, scalar};
    return Status::ok;
  }
};

/// Recompute each projected score once, irrespective of the number
/// of requested pullbacks. Both transposes operate on FP64 deltas.
struct alignas(8) Differentiate {
  Block block;

  bool overlaps(Region region) const {
    return block.data.overlaps(region);
  }

  size_t tasks() const {
    return block.columns() * block.data.shape.config.rows;
  }

  size_t elements() const {
    return 0;
  }

  Status check() const {
    return block.check();
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    kernels::Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    const auto& data = block.data;
    Slice slice;
    Projection projection;
    LabelsView labels(data);
    status = data.shape.block(block.index, slice);
    if (status == Status::ok) {
      status = Projection::open(data, projection);
    }
    if (status == Status::ok) {
      status = labels.open();
    }
    if (status != Status::ok) {
      return status;
    }
    auto deltas = data.planes[Derivatives].as<Delta>();
    TargetRow target;
    Adjoint adjoint;
    for (size_t task = range.begin; task < range.end; ++task) {
      size_t index = task / slice.count();
      size_t column = slice.first + task % slice.count();
      if (task == range.begin || index != target.row) {
        status = labels.row(index, target);
        if (status == Status::ok) {
          status = Adjoint::load(data, index, adjoint);
        }
        if (status != Status::ok) {
          return status;
        }
        const auto& record = data.planes[Evidence].as<const LossRecord>()[index];
        if (record.label != target.primary || record.weight != target.weight) {
          return Status::wrong_order;
        }
      }
      Score score;
      double mass;
      status = projection.value(index, column, score);
      if (status == Status::ok) {
        status = labels.value(target, column, mass);
      }
      if (status != Status::ok) {
        return status;
      }
      const auto& row = adjoint.row;
      if (score.value > row.maximum || (column == row.winner
          && (score.value != row.maximum || score.derivative != row.slope || mass != row.winner_target))) {
        return Status::wrong_order;
      }
      double gradient = row.derivative(column, score.value, mass) * adjoint.multiplier;
      if (!__builtin_isfinite(gradient)) {
        return Status::overflow;
      }
      size_t offset = index * data.shape.chunk() + (column - slice.first);
      deltas[offset] = {gradient, score.derivative, target.row, static_cast<uint32_t>(column)};
    }
    return Status::ok;
  }
};

/// Reduce each parameter across all tokens. A separate task owns the
/// optional unscaled bias. The class axis is disjoint across blocks.
struct alignas(8) Parameters {
  Block block;

  bool overlaps(Region region) const {
    return block.data.overlaps(region);
  }

  size_t tasks() const {
    return block.columns() * channels();
  }

  size_t elements() const {
    return tasks();
  }

  Status check() const {
    return block.data.shape.parameters() ? block.check() : Status::wrong_order;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    const auto& data = block.data;
    const auto& c = data.shape.config;
    Slice slice;
    status = data.shape.block(block.index, slice);
    if (status != Status::ok) {
      return status;
    }
    auto inputs = data.planes[Input].as<const float>();
    auto deltas = data.planes[Derivatives].as<const Delta>();
    size_t stride = channels();
    for (size_t task = range.begin; task < range.end; ++task) {
      size_t column = slice.first + task / stride;
      size_t feature = task % stride;
      bool bias = !data.shape.has(AIGPU_LM_D_WEIGHT) || feature == c.width;
      Total total;
      for (size_t row = 0; row < c.rows; ++row) {
        const auto& delta = deltas[row * data.shape.chunk() + (column - slice.first)];
        status = delta.check(row, column);
        if (status != Status::ok) {
          return status;
        }
        if (bias) {
          total.add(delta.capped());
        } else {
          float value = inputs[row * c.width + feature];
          if (!kernels::finite(value)) {
            return Status::nonfinite;
          }
          product(total, delta.capped(), value);
        }
      }
      if (bias) {
        status = data.write(DBias, column, total.value(), metrics);
      } else {
        status = data.write(DWeight, column * c.width + feature, total.value() * c.scale, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  size_t channels() const {
    const auto& shape = block.data.shape;
    size_t weights = shape.has(AIGPU_LM_D_WEIGHT) ? shape.config.width : 0;
    return weights + shape.has(AIGPU_LM_D_BIAS);
  }
};

/// Accumulate across vocabulary blocks in increasing class order. The
/// alternate representation removes the winning weight times its cap
/// slope, restoring only the exact residual of the uncapped derivatives.
struct alignas(8) Activation {
  Block block;

  bool overlaps(Region region) const {
    return block.data.overlaps(region);
  }

  size_t tasks() const {
    return block.data.shape.input();
  }

  size_t elements() const {
    return size_t(block.index) + 1 == block.data.shape.blocks() ? tasks() : 0;
  }

  Status check() const {
    return block.data.shape.has(AIGPU_LM_D_INPUT) ? block.check() : Status::wrong_order;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    const auto& data = block.data;
    const auto& c = data.shape.config;
    Slice slice;
    status = data.shape.block(block.index, slice);
    if (status != Status::ok) {
      return status;
    }
    Adjoint adjoint;
    for (size_t task = range.begin; task < range.end; ++task) {
      size_t index = task / c.width;
      if (task == range.begin || index != adjoint.row.index) {
        status = Adjoint::load(data, index, adjoint);
        if (status != Status::ok) {
          return status;
        }
      }
      status = accumulate(adjoint, slice, task, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status accumulate(const Adjoint& adjoint, Slice slice, size_t task, Metrics& metrics) const {
    const auto& data = block.data;
    const auto& c = data.shape.config;
    const auto& row = adjoint.row;
    auto weights = data.planes[Weight].as<const float>();
    auto deltas = data.planes[Derivatives].as<const Delta>();
    auto sums = data.planes[Accumulators].as<Accumulator>();
    size_t feature = task % c.width;
    float anchor = weights[size_t(row.winner) * c.width + feature];
    if (!kernels::finite(anchor)) {
      return Status::nonfinite;
    }
    Accumulator sum;
    if (!slice.first) {
      sum.begin(row.index, feature, anchor, row.slope, row.penalty_gradient * adjoint.multiplier);
    } else {
      sum = sums[task];
    }
    Status status = sum.check(row.index, feature, slice.first);
    if (status != Status::ok) {
      return status;
    }
    size_t start = size_t(row.index) * data.shape.chunk();
    for (size_t column = slice.first; column < slice.end; ++column) {
      float weight = weights[column * c.width + feature];
      if (!kernels::finite(weight)) {
        return Status::nonfinite;
      }
      const auto& delta = deltas[start + (column - slice.first)];
      status = sum.add(delta, weight, anchor, row.slope);
      if (status != Status::ok) {
        return status;
      }
    }
    status = sum.check(row.index, feature, slice.end);
    if (status != Status::ok) {
      return status;
    }
    if (slice.end == c.classes) {
      return data.write(DInput, task, sum.value() * c.scale, metrics);
    }
    sums[task] = sum;
    return Status::ok;
  }
};

static_assert(sizeof(Block) == 392 && sizeof(Differentiate) == 392);
static_assert(sizeof(Parameters) == 392 && sizeof(Activation) == 392);

} // namespace aigpu::dnn::lm
