// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "loss.hpp"

namespace aigpu::dnn {

/// Derivative of the weighted sum with respect to the original input.
/// Probabilities and per-sample reduction records are optional. Ignore
/// labels produce zeros in all three tensor outputs.
struct alignas(8) CrossEntropy {
  Logits logits;
  Targets targets;
  Tensor losses;
  Tensor d_input;
  Tensor probabilities;
  Buffer evidence;

  tensor::Destinations<2> matrices() const {
    return {{&d_input, &probabilities}};
  }

  size_t elements() const {
    return matrices().elements() + losses.elements();
  }

  bool overlaps(Region region) const {
    return reads(region) || matrices().overlaps(region)
        || losses.overlaps(region) || evidence.region().overlaps(region);
  }

  Status check() const {
    Status status = logits.check();
    if (status != Status::ok) {
      return status;
    }
    size_t rows = logits.input.rows;
    size_t cols = logits.input.cols;
    status = targets.check(rows, cols);
    if (status != Status::ok) {
      return status;
    }
    if (losses.layout != Layout::row_major || d_input.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    status = require_shape(losses, rows, 1, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    status = records<LossRecord>(evidence, rows, true);
    if (status != Status::ok) {
      return status;
    }
    status = matrices().check(rows, cols);
    if (status != Status::ok) {
      return status;
    }
    if (matrices().elements() > SIZE_MAX - losses.elements()) {
      return Status::overflow;
    }
    if (matrices().overlaps(losses) || matrices().overlaps(evidence.region())
        || losses.overlaps(evidence.region()) || reads(evidence.region())
        || reads(losses) || reads(d_input) || reads(probabilities)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(losses.rows, workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    Sources sources;
    status = ScoreReader::open(logits, sources.logits);
    if (status != Status::ok) {
      return status;
    }
    status = TargetReader::open(targets, logits.input.rows, logits.input.cols, sources.targets);
    if (status != Status::ok) {
      return status;
    }
    RowWriter<2> writer;
    status = writer.open(matrices());
    if (status != Status::ok) {
      return status;
    }
    tensor::Writer scalar;
    status = tensor::Writer::open(losses, scalar);
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = range.begin; row < range.end; ++row) {
      Context context;
      status = prepare(row, sources, context);
      if (status != Status::ok) {
        return status;
      }
      status = emit(row, sources, context, writer, scalar, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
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

  bool reads(Region region) const {
    return logits.overlaps(region) || targets.overlaps(region);
  }

  bool reads(const Tensor& view) const {
    return logits.overlaps(view) || targets.overlaps(view);
  }

  Status prepare(size_t row, const Sources& sources, Context& context) const {
    context.record.row = static_cast<uint32_t>(row);
    Status status = logits.domain.select(row, logits.input.cols, context.selected);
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
    double penalty = targets.z_loss * partition;
    double weighted = other_targets.value() + peak_target;
    context.probability_coefficient = weighted + 2 * penalty;
    context.peak_coefficient = (other_targets.value() - peak_target * rest) + 2 * penalty;
    record.entropy = (gap.value() + weighted * distribution.log_mass) * record.weight;
    record.regularization = penalty * partition * record.weight;
    if (!__builtin_isfinite(context.probability_coefficient)
        || !__builtin_isfinite(record.loss())) {
      return Status::overflow;
    }
    return record.check(row, logits.input.cols);
  }

  Status emit(size_t row, const Sources& sources, const Context& context,
              RowWriter<2>& writer, const tensor::Writer& scalar, Metrics& metrics) const {
    float loss;
    Status status = narrow(context.record.loss(), loss);
    if (status != Status::ok) {
      return status;
    }
    status = writer.start(row);
    if (status != Status::ok) {
      return status;
    }
    const auto& distribution = context.distribution;
    for (size_t col = 0; col < d_input.cols; ++col) {
      float values[2]{};
      if (!context.target.ignored && context.selected.includes(col)) {
        double target;
        status = sources.targets.value(context.target, col, target);
        if (status != Status::ok) {
          return status;
        }
        Score score;
        status = sources.logits.read(row, col, distribution.state.scale, score);
        if (status != Status::ok) {
          return status;
        }
        double probability = distribution.probability(score.value);
        double derivative = col == context.record.prediction
                          ? probability * context.peak_coefficient
                          : probability * context.probability_coefficient - target;
        double chain = distribution.state.scale * score.derivative * context.target.weight;
        status = narrow(derivative * chain, values[0]);
        if (status != Status::ok) {
          return status;
        }
        values[1] = static_cast<float>(probability);
      }
      status = writer.push(values, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    status = writer.finish();
    if (status != Status::ok) {
      return status;
    }
    status = scalar.store({row, 0, 1}, {&loss, 1}, metrics);
    if (status == Status::ok && !evidence.absent()) {
      evidence.as<LossRecord>()[row] = context.record;
    }
    return status;
  }
};

using Classification = tensor::Launch<CrossEntropy>;
static_assert(sizeof(Classification) == 584);

} // namespace aigpu::dnn
