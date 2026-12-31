// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "adjoint.hpp"

namespace aigpu::dnn::objectives {

/// Derivative with respect to the unnormalized target masses. For
/// m_i >= 0, M = sum m_i and costs c_i = -weight_i log p_i, the
/// derivative is proportional to (c_i - sum(m_j c_j)/M) / M.
/// Smoothing contributes a target-independent constant and the
/// partition penalty has no dependence on target masses.
struct alignas(8) MassGradient {
  Logits logits;
  Targets targets;
  Adjoint source;
  Tensor output;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region other) const {
    return logits.overlaps(other) || targets.overlaps(other)
        || source.overlaps(other) || output.overlaps(other);
  }

  Status check() const {
    if (targets.mass.absent()) {
      return Status::invalid_argument;
    }
    return check_derivative(logits, targets, source, output);
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(output.rows, workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    Readers readers;
    status = open(readers);
    if (status != Status::ok) {
      return status;
    }
    RowWriter<1> writer;
    status = writer.open({{&output}});
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = range.begin; row < range.end; ++row) {
      Context context;
      status = prepare(row, readers, context);
      if (status == Status::ok) {
        status = emit(readers, context, writer, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  struct Readers {
    ScoreReader logits;
    TargetReader targets;
    tensor::Reader mass;
    Scale scale;
  };

  struct Context {
    size_t row = 0;
    Selection active;
    Distribution probabilities;
    double multiplier = 0;
    double center = 0;
    double anchor_score = 0;
    double anchor_weight = 0;
  };

  Status open(Readers& readers) const {
    Status status = ScoreReader::open(logits, readers.logits);
    if (status == Status::ok) {
      status = TargetReader::open(targets, output.rows, output.cols, readers.targets);
    }
    if (status == Status::ok) {
      status = tensor::Reader::open(targets.mass, readers.mass);
    }
    if (status == Status::ok) {
      status = Scale::open(source, output.rows, output.cols, readers.scale);
    }
    return status;
  }

  Status weight(size_t col, double& value) const {
    if (targets.class_weights.absent()) {
      value = 1;
      return Status::ok;
    }
    float read = targets.class_weights.as<const float>()[col];
    if (!kernels::finite(read)) {
      return Status::nonfinite;
    }
    if (read < 0) {
      return Status::invalid_argument;
    }
    value = read;
    return Status::ok;
  }

  /// Anchor at the largest target mass. Its cost may round to the
  /// weighted average while small nonzero differences still matter.
  static double gap(const Context& row, double score, double weight) {
    double common = kernels::minimum(weight, row.anchor_weight);
    double heavier = weight > row.anchor_weight ? score : row.anchor_score;
    double excess = weight - row.anchor_weight;
    return common * (row.anchor_score - score)
         + excess * (row.probabilities.state.sum.maximum - heavier);
  }

  /// Keep log mass separate from score gaps. A winning class can have
  /// a tiny log probability and a large weight while the reference
  /// class is far below the maximum and has zero cost.
  static double difference(const Context& row, double score, double weight) {
    return gap(row, score, weight) + (weight - row.anchor_weight) * row.probabilities.log_mass;
  }

  Status prepare(size_t index, const Readers& sources, Context& context) const {
    context.row = index;
    Status status = logits.domain.select(index, output.cols, context.active);
    if (status != Status::ok) {
      return status;
    }
    TargetRow target;
    status = sources.targets.row(index, context.active, target);
    if (status != Status::ok) {
      return status;
    }
    double factor;
    status = sources.scale.value(index, factor);
    if (status != Status::ok) {
      return status;
    }
    context.multiplier = factor * target.weight * target.multiplier;
    auto& probabilities = context.probabilities;
    status = sources.logits.distribution(index, context.active, {}, probabilities);
    if (status != Status::ok) {
      return status;
    }
    const auto& state = probabilities.state;
    Score anchor;
    status = sources.logits.read(index, target.primary, state.scale, anchor);
    if (status != Status::ok) {
      return status;
    }
    context.anchor_score = anchor.value;
    status = weight(target.primary, context.anchor_weight);
    if (status != Status::ok) {
      return status;
    }
    Total total;
    Total log_tail;
    Total weighted_gap;
    Total weight_change;
    for (size_t i = context.active.begin(); i < context.active.end(); ++i) {
      if (!context.active.includes(i)) {
        continue;
      }
      float mass;
      status = sources.mass.read(index, i, mass);
      if (status != Status::ok) {
        return status;
      }
      double class_weight;
      status = weight(i, class_weight);
      if (status != Status::ok) {
        return status;
      }
      Score score;
      status = sources.logits.read(index, i, state.scale, score);
      if (status != Status::ok) {
        return status;
      }
      total.add(mass);
      if (i != state.sum.argmax) {
        log_tail.add(exp(score.value - state.sum.maximum));
      }
      weighted_gap.add(mass * gap(context, score.value, class_weight));
      weight_change.add(mass * (class_weight - context.anchor_weight));
    }
    probabilities.log_mass = log1p(log_tail.value());
    double centered = weighted_gap.value() + weight_change.value() * probabilities.log_mass;
    context.center = centered / total.value();
    return __builtin_isfinite(context.center) && __builtin_isfinite(context.multiplier)
         ? Status::ok : Status::overflow;
  }

  Status emit(const Readers& sources, const Context& row, RowWriter<1>& writer,
              Metrics& metrics) const {
    Status status = writer.start(row.row);
    if (status != Status::ok) {
      return status;
    }
    for (size_t col = 0; col < output.cols; ++col) {
      float value = 0;
      if (row.active.includes(col)) {
        double class_weight;
        status = weight(col, class_weight);
        if (status != Status::ok) {
          return status;
        }
        Score score;
        status = sources.logits.read(row.row, col, row.probabilities.state.scale, score);
        if (status != Status::ok) {
          return status;
        }
        double local = difference(row, score.value, class_weight);
        status = narrow((local - row.center) * row.multiplier, value);
        if (status != Status::ok) {
          return status;
        }
      }
      status = writer.push({value}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return writer.finish();
  }
};

static_assert(sizeof(MassGradient) == 488);

} // namespace aigpu::dnn::objectives
