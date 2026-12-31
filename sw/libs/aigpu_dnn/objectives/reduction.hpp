// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../loss.hpp"

namespace aigpu::dnn::objectives {

/// Class weighting changes the target distribution's total mass. A
/// hard-label mean uses only the unmodified hard-label class weight for
/// its denominator, independently of any smoothing applied to the loss.
enum class Reduction : uint32_t {
  rows,
  sum,
  mean,
  sample_mean,
  label_mean
};

inline bool valid(Reduction kind) {
  return kind >= Reduction::rows && kind <= Reduction::label_mean;
}

struct alignas(8) Statistics {
  LossSummary summary;
  double denominator = 0;
  double objective = 0;
  Reduction kind = Reduction::rows;
  uint32_t classes = 0;

  Status check(size_t rows, size_t expected_classes, Reduction expected) const {
    if (classes != expected_classes || !classes || kind != expected || !valid(kind)) {
      return Status::wrong_order;
    }
    Status status = summary.check();
    if (status != Status::ok) {
      return status;
    }
    if (summary.active + summary.ignored != rows) {
      return Status::wrong_order;
    }
    if (!__builtin_isfinite(denominator) || denominator < 0 || !__builtin_isfinite(objective)) {
      return Status::malformed;
    }
    if (((kind == Reduction::rows || kind == Reduction::sum) && denominator != 1)
        || (kind == Reduction::mean && denominator != summary.active)
        || (kind == Reduction::sample_mean && denominator != summary.weights.value())
        || (kind == Reduction::label_mean && !summary.active && denominator)) {
      return Status::malformed;
    }
    double expected_value = denominator ? summary.loss() / denominator : 0;
    return objective == expected_value ? Status::ok : Status::malformed;
  }
};

/// Determine the normalization in FP64 from the original evidence.
inline Status aggregate(Span<const LossRecord> rows, size_t classes, Reduction kind,
                        Buffer class_weights, Statistics& result) {
  if (!valid(kind)) {
    return Status::unsupported;
  }
  Statistics next;
  Status status = LossSummary::reduce(rows, classes, next.summary);
  if (status != Status::ok) {
    return status;
  }
  status = records<float>(class_weights, classes, true);
  if (status != Status::ok) {
    return status;
  }
  next.classes = static_cast<uint32_t>(classes);
  next.kind = kind;
  switch (kind) {
  case Reduction::rows:
  case Reduction::sum:
    next.denominator = 1;
    break;
  case Reduction::mean:
    next.denominator = static_cast<double>(next.summary.active);
    break;
  case Reduction::sample_mean:
    next.denominator = next.summary.weights.value();
    break;
  case Reduction::label_mean:
    if (class_weights.absent()) {
      next.denominator = next.summary.weights.value();
    } else {
      auto weights = class_weights.as<const float>();
      Total total;
      for (size_t i = 0; i < rows.size; ++i) {
        const auto& row = rows[i];
        if (row.ignored()) {
          continue;
        }
        float weight = weights[row.label];
        if (!kernels::finite(weight)) {
          return Status::nonfinite;
        }
        if (weight < 0) {
          return Status::invalid_argument;
        }
        total.add(row.weight * weight);
      }
      if (!total.valid()) {
        return Status::overflow;
      }
      next.denominator = total.value();
    }
    break;
  }
  next.objective = next.denominator ? next.summary.loss() / next.denominator : 0;
  if (!__builtin_isfinite(next.objective)) {
    return Status::overflow;
  }
  result = next;
  return Status::ok;
}

/// The row operation already emitted per-example float losses. A scalar
/// reduction consumes unrounded records instead of adding those floats.
struct alignas(8) Finalize {
  Buffer evidence;
  Buffer class_weights;
  Buffer statistics;
  Tensor scalar;
  uint32_t rows = 0;
  uint32_t classes = 0;
  Reduction reduction = Reduction::rows;
  uint32_t reserved = 0;

  size_t elements() const {
    return scalar.elements();
  }

  bool overlaps(Region other) const {
    return evidence.region().overlaps(other) || class_weights.region().overlaps(other)
        || statistics.region().overlaps(other) || scalar.overlaps(other);
  }

  Status check() const {
    if (!classes || !rows) {
      return Status::invalid_shape;
    }
    if (!valid(reduction) || reserved || scalar.absent() != (reduction == Reduction::rows)) {
      return Status::invalid_argument;
    }
    Status status = records<LossRecord>(evidence, rows);
    if (status == Status::ok) {
      status = records<Statistics>(statistics, 1);
    }
    if (status == Status::ok) {
      status = records<float>(class_weights, classes, true);
    }
    if (status == Status::ok && !scalar.absent()) {
      status = require_shape(scalar, 1, 1, Access::writable);
    }
    if (status != Status::ok) {
      return status;
    }
    if (statistics.region().overlaps(evidence.region())
        || statistics.region().overlaps(class_weights.region())
        || scalar.overlaps(evidence.region()) || scalar.overlaps(class_weights.region())
        || scalar.overlaps(statistics.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    if (worker >= workers) {
      return Status::invalid_argument;
    }
    if (worker) {
      return Status::ok;
    }
    Statistics aggregate_stats;
    auto evidence_rows = evidence.as<const LossRecord>();
    Status status = aggregate({evidence_rows.data, rows}, classes, reduction,
                              class_weights, aggregate_stats);
    if (status != Status::ok) {
      return status;
    }
    if (!scalar.absent()) {
      float value;
      status = narrow(aggregate_stats.objective, value);
      if (status != Status::ok) {
        return status;
      }
      tensor::Writer writer;
      status = tensor::Writer::open(scalar, writer);
      if (status == Status::ok) {
        status = writer.store({0, 0, 1}, {&value, 1}, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    statistics.as<Statistics>()[0] = aggregate_stats;
    return Status::ok;
  }
};

static_assert(sizeof(Statistics) == 96 && sizeof(Finalize) == 128);

} // namespace aigpu::dnn::objectives
