// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "shape.hpp"

namespace aigpu::dnn::lm {

/// Compute x*y with the leading rounding error preserved in the
/// compensated sum, including when the next contribution cancels it.
inline void product(Total& sum, double x, double y) {
  double a = x * y;
  sum.add(a);
  sum.add(fma(x, y, -a));
}

/// Relative to one distinguished maximum, save the exponential mass of
/// the remaining classes, their weighted targets, and the target-weighted
/// gaps from the maximum. These sufficient statistics avoid retaining a
/// projected row, even with label smoothing and class weights.
struct alignas(8) Partial {
  Total tail;
  Total other_targets;
  Total gaps;
  double maximum = 0;
  double slope = 1;
  double winner_target = 0;
  double label_score = 0;
  uint32_t row = 0;
  uint32_t first = 0;
  uint32_t count = 0;
  uint32_t winner = UINT32_MAX;
  uint32_t label = UINT32_MAX;
  uint32_t reserved = 0;

  Status check(size_t index, Slice slice, uint32_t primary) const {
    if (row != index || first != slice.first || slice.end <= slice.first
        || slice.end > UINT32_MAX || count != slice.count()) {
      return Status::wrong_order;
    }
    if (reserved || winner < first || winner >= slice.end || !__builtin_isfinite(maximum)
        || !__builtin_isfinite(slope) || slope < 0 || slope > 1 + 1e-14
        || !__builtin_isfinite(winner_target) || winner_target < 0) {
      return Status::malformed;
    }
    if (!tail.valid() || !other_targets.valid() || !gaps.valid() || tail.value() < 0
        || tail.value() > (count - 1) * (1 + 1e-12) || other_targets.value() < 0 || gaps.value() < 0) {
      return Status::malformed;
    }
    if (primary >= first && primary < slice.end) {
      if (label != primary || !__builtin_isfinite(label_score) || label_score > maximum
          || (winner == primary && label_score != maximum)) {
        return Status::malformed;
      }
    } else if (label != UINT32_MAX || label_score != 0) {
      return Status::wrong_order;
    }
    return Status::ok;
  }

  Status push(size_t column, Score score, double target, bool primary) {
    if (column >= UINT32_MAX || column != uint64_t(first) + count || (primary && label != UINT32_MAX)) {
      return Status::wrong_order;
    }
    if (!__builtin_isfinite(score.value) || !__builtin_isfinite(score.derivative)
        || !__builtin_isfinite(target)) {
      return Status::nonfinite;
    }
    if (target < 0 || score.derivative < 0 || score.derivative > 1 + 1e-14) {
      return Status::invalid_argument;
    }
    if (!count || score.value > maximum) {
      if (count) {
        double distance = score.value - maximum;
        double factor = exp(-distance);
        other_targets.add(winner_target);
        add_product(gaps, distance, other_targets);
        Total shifted;
        shifted.add(factor);
        add_product(shifted, factor, tail);
        tail = shifted;
      }
      maximum = score.value;
      slope = score.derivative;
      winner = column;
      winner_target = target;
    } else {
      double distance = maximum - score.value;
      tail.add(exp(-distance));
      other_targets.add(target);
      gaps.add(target * distance);
    }
    if (primary) {
      label = column;
      label_score = score.value;
    }
    ++count;
    return Status::ok;
  }

  /// Combine adjacent checked segments. A tie keeps the earlier class,
  /// regardless of the subdivision of the projection.
  Status append(const Partial& next, uint32_t primary) {
    uint64_t end = uint64_t(first) + count;
    if (row != next.row || end != next.first || next.count > UINT32_MAX - end || !next.count) {
      return Status::wrong_order;
    }
    Status status = next.check(row, {next.first, size_t(next.first) + next.count}, primary);
    if (status != Status::ok) {
      return status;
    }
    if (!count) {
      *this = next;
      return Status::ok;
    }
    status = check(row, {first, static_cast<size_t>(end)}, primary);
    if (status != Status::ok) {
      return status;
    }
    Partial combined;
    if (next.maximum > maximum) {
      combined = next;
      combined.include_lower(*this);
    } else {
      combined = *this;
      combined.include_lower(next);
    }
    combined.first = first;
    combined.count = count + next.count;
    if (label != UINT32_MAX) {
      combined.label = label;
      combined.label_score = label_score;
    } else {
      combined.label = next.label;
      combined.label_score = next.label_score;
    }
    status = combined.check(row, {first, static_cast<size_t>(end + next.count)}, primary);
    if (status == Status::ok) {
      *this = combined;
    }
    return status;
  }

private:
  static void add_product(Total& sum, double scale, const Total& term) {
    sum.add(scale * term.high);
    sum.add(scale * term.low);
  }

  void include_lower(const Partial& part) {
    double distance = maximum - part.maximum;
    double factor = exp(-distance);
    tail.add(factor);
    add_product(tail, factor, part.tail);
    gaps.merge(part.gaps);
    gaps.add(distance * part.winner_target);
    add_product(gaps, distance, part.other_targets);
    other_targets.merge(part.other_targets);
    other_targets.add(part.winner_target);
  }
};

/// Finalized row. Retain the hard-target likelihood independently of
/// training weights and the squared log-partition penalty. A masked label
/// suppresses the objective but still has a prediction and partition.
struct alignas(8) Row {
  double maximum = 0;
  double slope = 0;
  double inverse = 0;
  double log_mass = 0;
  double hard_nll = 0;
  double penalty_gradient = 0;
  double winner_target = 0;
  Total others;
  Total tail;
  uint32_t winner = UINT32_MAX;
  uint32_t index = UINT32_MAX;

  double partition() const {
    return maximum + log_mass;
  }

  Status check(const Shape& shape, size_t expected) const {
    if (index != expected || expected >= shape.config.rows || winner >= shape.config.classes) {
      return Status::wrong_order;
    }
    if (!__builtin_isfinite(partition()) || !__builtin_isfinite(log_mass) || log_mass < 0
        || !__builtin_isfinite(slope) || slope < 0 || slope > 1 + 1e-14
        || !__builtin_isfinite(inverse) || inverse <= 0 || inverse > 1
        || !__builtin_isfinite(hard_nll) || hard_nll < 0 || !__builtin_isfinite(penalty_gradient)
        || !__builtin_isfinite(winner_target) || winner_target < 0) {
      return Status::malformed;
    }
    if (!others.valid() || !tail.valid() || others.value() < 0 || tail.value() < 0
        || __builtin_fabs((1 + tail.value()) * inverse - 1) > 1e-13
        || tail.value() > (shape.config.classes - 1) * (1 + 1e-12)) {
      return Status::malformed;
    }
    return Status::ok;
  }

  static Status finalize(const Shape& shape, size_t index, const TargetRow& target,
                         const Partial& partial, Row& result, LossRecord& evidence) {
    Status status = partial.check(index, {0, shape.config.classes}, target.primary);
    if (status != Status::ok || target.row != index) {
      return status == Status::ok ? Status::wrong_order : status;
    }
    Row row;
    row.index = partial.row;
    row.winner = partial.winner;
    row.slope = partial.slope;
    row.maximum = partial.maximum;
    row.inverse = 1 / (1 + partial.tail.value());
    row.log_mass = log1p(partial.tail.value());
    row.winner_target = partial.winner_target;
    row.others = partial.other_targets;
    row.tail = partial.tail;
    LossRecord record;
    record.row = row.index;
    if (!target.ignored) {
      row.hard_nll = (row.maximum - partial.label_score) + row.log_mass;
      row.penalty_gradient = 2.0 * shape.config.z_loss * row.partition();
      double weight = row.winner_target + row.others.value();
      record.label = target.primary;
      record.prediction = row.winner;
      record.count = partial.count;
      record.weight = target.weight;
      record.entropy = (partial.gaps.value() + weight * row.log_mass) * target.weight;
      record.regularization = 0.5 * row.penalty_gradient * row.partition() * target.weight;
    }
    status = row.check(shape, index);
    if (status == Status::ok) {
      status = record.check(index, shape.config.classes);
    }
    if (status == Status::ok) {
      result = row;
      evidence = record;
    }
    return status;
  }

  /// Before the sample weight and the derivative of soft capping,
  /// dL/ds_i = p_i*(sum_j t_j + 2*z*logZ) - t_i. The dominant class
  /// needs a separate complement to retain a sub-ULP exponential tail.
  double derivative(size_t column, double score, double target) const {
    Total numerator;
    if (column == winner) {
      numerator = others;
      product(numerator, -winner_target, tail.high);
      product(numerator, -winner_target, tail.low);
      numerator.add(penalty_gradient);
    } else {
      double factor = exp(score - maximum);
      product(numerator, factor, winner_target);
      product(numerator, factor, others.high);
      product(numerator, factor, others.low);
      numerator.add(-target);
      product(numerator, -target, tail.high);
      product(numerator, -target, tail.low);
      product(numerator, factor, penalty_gradient);
    }
    return numerator.value() * inverse;
  }
};

static_assert(sizeof(Partial) == 104 && sizeof(Row) == 96);

} // namespace aigpu::dnn::lm
