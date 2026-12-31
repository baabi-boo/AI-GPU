// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "runner.hpp"
#include "score_plan.hpp"

#include <utility>

namespace aigpu::dnn {

/// A reusable device allocation scoped to a particular plan. Keep the
/// device alive and calls serialized for the lifetime of this object.
class ScoreRunner {
public:
  using Engine = blas::device::Engine;
  using Outcome = blas::device::Outcome;

  ScoreRunner() = default;
  ScoreRunner(ScoreRunner&&) noexcept = default;
  ScoreRunner& operator=(ScoreRunner&&) noexcept = default;

  static Outcome create(const Engine& engine, const ScorePlan& plan, ScoreRunner& result) {
    if (!engine.context().device || plan.topology() == Topology::automatic ||
        plan.lanes() != blas::wmma::warp_size ||
        plan.workers() / plan.lanes() != engine.max_blocks()) {
      return {Status::invalid_argument, Stage::validate};
    }
    ScoreRunner runner;
    runner.plan_ = plan;
    runner.device_ = engine.context().device;
    if (plan.bytes()) {
      auto allocation = std::make_unique<blas::wmma::detail::Allocation>();
      Outcome outcome = allocation->allocate(engine.context(), plan.bytes());
      if (!outcome.success()) {
        return outcome;
      }
      runner.storage_ = std::move(allocation);
    }
    result = std::move(runner);
    return {};
  }

  Outcome run(Engine& engine, const Softmax& op, Metrics* metrics = nullptr) {
    ApplyScores steps;
    Outcome outcome = bind(engine, op, metrics, steps);
    if (!outcome.success()) {
      return outcome;
    }
    if (plan_.topology() == Topology::warp) {
      return engine.run(WarpSoftmax{op, plan_.lanes()}, metrics);
    }
    if (plan_.topology() == Topology::split) {
      return split(engine, steps, op.state, metrics);
    }
    return engine.run(op, metrics);
  }

  Outcome run(Engine& engine, const SoftmaxBackward& op, Metrics* metrics = nullptr) {
    ApplyScores steps;
    Outcome outcome = bind(engine, op, metrics, steps);
    if (!outcome.success()) {
      return outcome;
    }
    if (plan_.topology() == Topology::warp) {
      return engine.run(WarpSoftmaxBackward{op, plan_.lanes()}, metrics);
    }
    if (plan_.topology() == Topology::split) {
      return split(engine, steps, {}, metrics);
    }
    return engine.run(op, metrics);
  }

private:
  ScorePlan plan_;
  vx_device_h device_ = nullptr;
  std::unique_ptr<blas::wmma::detail::Allocation> storage_;
  uint64_t generation_ = 0;

  template <typename Operation>
  Outcome bind(Engine& engine, const Operation& op, Metrics* metrics, ApplyScores& steps) {
    if (!device_ || engine.context().device != device_ || (metrics && !engine.collecting())
        || plan_.lanes() != blas::wmma::warp_size
        || plan_.workers() / plan_.lanes() != engine.max_blocks()) {
      return {Status::invalid_argument, Stage::validate};
    }
    Buffer scratch;
    if (plan_.bytes()) {
      if (!storage_) {
        return {Status::insufficient_storage, Stage::validate};
      }
      if (generation_ == UINT64_MAX) {
        return {Status::overflow, Stage::validate};
      }
      scratch = storage_->buffer();
      ++generation_;
    }
    Status status = plan_.bind(op, scratch, generation_, steps);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    return {};
  }

  static Outcome split(Engine& engine, const ApplyScores& steps, Buffer state, Metrics* metrics) {
    MergeScores merge{steps.problem, state};
    Status status = merge.check();
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Outcome outcome = engine.run(SplitScores{steps.problem});
    if (!outcome.success()) {
      return outcome;
    }
    outcome = engine.run(merge);
    return outcome.success() ? engine.run(steps, metrics) : outcome;
  }
};

} // namespace aigpu::dnn
