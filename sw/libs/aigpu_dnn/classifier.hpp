// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "loss.hpp"

namespace aigpu::dnn {

/// Streaming row reader for classification losses and pullbacks. Only
/// the distribution and target totals for the current row are retained.
/// Consumers can reduce rows before narrowing any individual derivatives.
class Classifier {
public:
  static Status open(const Logits& logits, const Targets& targets, Classifier& output) {
    Classifier next;
    Status status = ScoreReader::open(logits, next.sources_.logits);
    if (status == Status::ok) {
      status = TargetReader::open(targets, logits.input.rows, logits.input.cols, next.sources_.targets);
    }
    if (status == Status::ok) {
      next.logits_ = &logits;
      next.z_loss_ = targets.z_loss;
      output = next;
    }
    return status;
  }

  static Status open(const Logits&&, const Targets&, Classifier&) = delete;
  static Status open(const Logits&, const Targets&&, Classifier&) = delete;

  Status row(size_t index, LossRecord& output) {
    ready_ = false;
    if (!logits_ || index >= logits_->input.rows) {
      return Status::invalid_argument;
    }
    context_ = {};
    Status status = prepare(index, sources_, context_);
    if (status == Status::ok) {
      output = context_.record;
      ready_ = true;
    }
    return status;
  }

  /// Return the probability and, when requested, d(weighted loss)/dx.
  /// Ignored samples and masked classes have zero for both values.
  Status read(size_t col, double& probability, double* gradient = nullptr) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    if (col >= logits_->input.cols) {
      return Status::invalid_argument;
    }
    if (context_.target.ignored || !context_.selected.includes(col)) {
      probability = 0;
      if (gradient) {
        *gradient = 0;
      }
      return Status::ok;
    }
    const auto& distribution = context_.distribution;
    Score score;
    Status status = sources_.logits.read(context_.record.row, col, distribution.state.scale, score);
    if (status != Status::ok) {
      return status;
    }
    double value = distribution.probability(score.value);
    if (gradient) {
      double target;
      status = sources_.targets.value(context_.target, col, target);
      if (status != Status::ok) {
        return status;
      }
      double derivative = col == context_.record.prediction
                        ? value * context_.peak_coefficient
                        : value * context_.probability_coefficient - target;
      double chain = distribution.state.scale * score.derivative * context_.target.weight;
      *gradient = derivative * chain;
    }
    probability = value;
    return Status::ok;
  }

private:
  struct Sources {
    ScoreReader logits;
    TargetReader targets;
  };

  struct Context {
    TargetRow target;
    Selection selected;
    Distribution distribution;
    LossRecord record;
    double probability_coefficient = 0;
    double peak_coefficient = 0;
  };

  const Logits* logits_ = nullptr;
  Sources sources_;
  Context context_;
  float z_loss_ = 0;
  bool ready_ = false;

  Status prepare(size_t row, const Sources& sources, Context& context) const {
    context.record.row = static_cast<uint32_t>(row);
    Status status = logits_->domain.select(row, logits_->input.cols, context.selected);
    if (status != Status::ok) {
      return status;
    }
    status = sources.targets.row(row, context.selected, context.target);
    if (status != Status::ok || context.target.ignored) {
      return status;
    }
    status = sources.logits.distribution(row, context.selected, {}, context.distribution);
    if (status != Status::ok) {
      return status;
    }
    auto& distribution = context.distribution;
    auto& record = context.record;
    record.count = distribution.state.sum.count;
    record.weight = context.target.weight;
    record.prediction = distribution.state.sum.argmax;
    record.label = context.target.primary;
    // Keep the maximum separate. When every other score is far below
    // it, rounding the partition to one erases the entire winning-class
    // loss and gradient before a possibly large sample weight is applied.
    Total tail;
    Total other_targets;
    Total gap;
    double peak_target = 0;
    for (size_t col = context.selected.begin(); col < context.selected.end(); ++col) {
      if (!context.selected.includes(col)) {
        continue;
      }
      double target;
      status = sources.targets.value(context.target, col, target);
      if (status != Status::ok) {
        return status;
      }
      if (col == record.prediction) {
        peak_target = target;
        continue;
      }
      Score score;
      status = sources.logits.read(row, col, distribution.state.scale, score);
      if (status != Status::ok) {
        return status;
      }
      double distance = distribution.state.sum.maximum - score.value;
      tail.add(exp(-distance));
      other_targets.add(target);
      gap.add(target * distance);
    }
    double rest = tail.value();
    distribution.log_mass = log1p(rest);
    distribution.inverse = 1 / (1 + rest);
    double partition = distribution.log_partition();
    double penalty = z_loss_ * partition;
    double weighted = other_targets.value() + peak_target;
    context.probability_coefficient = weighted + 2 * penalty;
    context.peak_coefficient = (other_targets.value() - peak_target * rest) + 2 * penalty;
    record.entropy = (gap.value() + weighted * distribution.log_mass) * record.weight;
    record.regularization = penalty * partition * record.weight;
    if (!__builtin_isfinite(context.probability_coefficient)
        || !__builtin_isfinite(record.loss())) {
      return Status::overflow;
    }
    return record.check(row, logits_->input.cols);
  }
};

} // namespace aigpu::dnn
