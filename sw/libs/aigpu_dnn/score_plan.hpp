// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cooperative.hpp"
#include "shards.hpp"

namespace aigpu::dnn {

/// Scheduling policy is separate from execution. A caller can inspect
/// the selected topology or request it explicitly before allocating.
enum class Topology : uint8_t { automatic, rows, warp, split };

struct ScoreLimits {
  uint32_t blocks = 0;
  uint32_t lanes = 0;
  size_t workspace = 0;
  Topology topology = Topology::automatic;
  uint32_t max_parts = UINT32_MAX;
  uint32_t columns_per_piece = 256;

  Status check() const {
    if (!blocks || !lanes || lanes > WarpSoftmax::maximum_width || (lanes & (lanes - 1))
        || !max_parts || !columns_per_piece) {
      return Status::invalid_argument;
    }
    if (blocks > UINT32_MAX / lanes) {
      return Status::overflow;
    }
    if (topology != Topology::automatic && topology != Topology::rows
        && topology != Topology::warp && topology != Topology::split) {
      return Status::unsupported;
    }
    return Status::ok;
  }
};

class ScorePlan {
public:
  static Status choose(const Softmax& op, ScoreLimits limits, ScorePlan& result) {
    Status status = op.check();
    if (status != Status::ok) {
      return status;
    }
    return choose(op.output, false, false, limits, result);
  }

  static Status choose(const SoftmaxBackward& op, ScoreLimits limits, ScorePlan& result) {
    Status status = op.check();
    if (status != Status::ok) {
      return status;
    }
    return choose(op.d_input, true, !op.state.absent(), limits, result);
  }

  size_t bytes() const {
    return bytes_;
  }

  size_t parts() const {
    return parts_;
  }

  uint32_t workers() const {
    return blocks_ * lanes_;
  }

  uint32_t lanes() const {
    return lanes_;
  }

  Topology topology() const {
    return topology_;
  }

  /// The operation may use different input and output storage at each call
  /// as long as the logical geometry and chosen direction remain compatible.
  Status bind(const Softmax& op, Buffer scratch, uint64_t generation, ApplyScores& result) const {
    Status status = op.check();
    if (status != Status::ok) {
      return status;
    }
    if (backward_) {
      return Status::wrong_order;
    }
    if (op.overlaps(scratch.region())) {
      return Status::overlap;
    }
    return bind({{op.logits, {}, {}, op.representation}, op.output, {}},
                scratch, generation, result);
  }

  Status bind(const SoftmaxBackward& op, Buffer scratch, uint64_t generation,
              ApplyScores& result) const {
    Status status = op.check();
    if (status != Status::ok) {
      return status;
    }
    if (!backward_ || (topology_ == Topology::split && !op.state.absent())) {
      return Status::wrong_order;
    }
    if (op.overlaps(scratch.region())) {
      return Status::overlap;
    }
    return bind({{op.logits, op.upstream, {}, op.representation}, op.d_input, op.d_bias},
                scratch, generation, result);
  }

  Status run_host(const Softmax& operation, Buffer scratch, uint64_t generation,
                  Metrics& metrics) const {
    ApplyScores steps;
    Status status = bind(operation, scratch, generation, steps);
    if (status != Status::ok) {
      return status;
    }
    if (topology_ == Topology::warp) {
      return tensor::run_host(WarpSoftmax{operation, lanes_}, workers(), metrics);
    }
    if (topology_ == Topology::split) {
      return split(steps, operation.state, metrics);
    }
    return tensor::run_host(operation, workers(), metrics);
  }

  Status run_host(const SoftmaxBackward& operation, Buffer scratch, uint64_t generation,
                  Metrics& metrics) const {
    ApplyScores steps;
    Status status = bind(operation, scratch, generation, steps);
    if (status != Status::ok) {
      return status;
    }
    if (topology_ == Topology::warp) {
      return tensor::run_host(WarpSoftmaxBackward{operation, lanes_}, workers(), metrics);
    }
    if (topology_ == Topology::split) {
      return split(steps, {}, metrics);
    }
    return tensor::run_host(operation, workers(), metrics);
  }

private:
  Topology topology_ = Topology::automatic;
  uint32_t rows_ = 0;
  uint32_t cols_ = 0;
  uint32_t blocks_ = 0;
  uint32_t lanes_ = 0;
  uint32_t parts_ = 0;
  size_t bytes_ = 0;
  bool backward_ = false;

  static Status choose(const Tensor& shape, bool backward, bool saved, ScoreLimits limits,
                       ScorePlan& result) {
    Status status = limits.check();
    if (status != Status::ok) {
      return status;
    }
    ScorePlan plan;
    plan.rows_ = shape.rows;
    plan.cols_ = shape.cols;
    plan.blocks_ = limits.blocks;
    plan.lanes_ = limits.lanes;
    plan.backward_ = backward;
    plan.topology_ = limits.topology;
    size_t demand = kernels::ceil_div(plan.workers(), shape.rows);
    size_t pieces = kernels::minimum<size_t>(shape.cols, limits.max_parts);
    if (plan.topology_ == Topology::automatic) {
      // A warp reduces one row. Spreading a row over several blocks
      // requires additional launches and an intermediate reduction.
      bool parallel = !saved && demand > 1 && shape.cols >= tensor::chunk_width;
      plan.topology_ = parallel && limits.lanes > 1 ? Topology::warp : Topology::rows;
      size_t useful = shape.cols / limits.columns_per_piece;
      size_t within_budget = kernels::minimum<size_t>(limits.workspace, PTRDIFF_MAX)
                           / sizeof(ScoreShard) / shape.rows;
      size_t available = within_budget ? within_budget - 1 : 0;
      pieces = kernels::minimum(pieces, kernels::minimum(demand, useful));
      pieces = kernels::minimum(pieces, available);
      if (!saved && pieces > (parallel ? limits.lanes : 1u)) {
        plan.topology_ = Topology::split;
      }
    } else {
      pieces = kernels::minimum(pieces, kernels::maximum<size_t>(2, demand));
    }
    if (plan.topology_ == Topology::split) {
      if (saved) {
        return Status::unsupported;
      }
      if (pieces < 2) {
        return Status::invalid_shape;
      }
      size_t intermediate;
      status = ScoreStorage::capacity(shape.rows, shape.cols, pieces, intermediate, plan.bytes_);
      if (status != Status::ok) {
        return status;
      }
      if (plan.bytes_ > limits.workspace) {
        return Status::insufficient_storage;
      }
      plan.parts_ = static_cast<uint32_t>(pieces);
    }
    result = plan;
    return Status::ok;
  }

  Status bind(ApplyScores steps, Buffer scratch, uint64_t generation, ApplyScores& result) const {
    if (topology_ == Topology::automatic || steps.output.rows != rows_ || steps.output.cols != cols_) {
      return Status::wrong_order;
    }
    if (topology_ != Topology::split) {
      if (!scratch.absent() || generation) {
        return Status::invalid_argument;
      }
      result = {};
      return Status::ok;
    }
    Status status = ScoreStorage::bind(scratch, rows_, cols_, parts_, generation, steps.problem.shards);
    if (status == Status::ok) {
      status = steps.check();
    }
    if (status == Status::ok) {
      result = steps;
    }
    return status;
  }

  Status split(const ApplyScores& steps, Buffer state, Metrics& metrics) const {
    MergeScores merge{steps.problem, state};
    Status status = merge.check();
    if (status != Status::ok) {
      return status;
    }
    Metrics temporary;
    status = tensor::run_host(SplitScores{steps.problem}, workers(), temporary);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::run_host(merge, workers(), temporary);
    if (status != Status::ok) {
      return status;
    }
    return tensor::run_host(steps, workers(), metrics);
  }
};

} // namespace aigpu::dnn
