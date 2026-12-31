// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "targets.hpp"

namespace aigpu::dnn {

/// Per-row loss and accuracy evidence. Entropy and regularization include
/// the sample weight. A zero-weight sample is distinct from an ignored row.
struct alignas(8) LossRecord {
  double entropy = 0;
  double regularization = 0;
  double weight = 0;
  uint32_t row = 0;
  uint32_t count = 0;
  uint32_t label = UINT32_MAX;
  uint32_t prediction = UINT32_MAX;

  bool ignored() const {
    return count == 0;
  }

  double loss() const {
    return entropy + regularization;
  }

  Status check(size_t index, size_t classes) const {
    if (row != index) {
      return Status::wrong_order;
    }
    if (count > classes || !__builtin_isfinite(loss()) || !__builtin_isfinite(weight)
        || entropy < 0 || regularization < 0 || weight < 0 || (!weight && loss() != 0)) {
      return Status::malformed;
    }
    if (ignored()) {
      if (weight || label != UINT32_MAX || prediction != UINT32_MAX) {
        return Status::malformed;
      }
    } else if (label >= classes || prediction >= classes) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// The objective is a weighted sum. Its mean divides by active sample
/// weight, independently of class weighting. Accuracy counts samples.
struct alignas(8) LossSummary {
  uint64_t active = 0;
  uint64_t ignored = 0;
  uint64_t correct = 0;
  Total entropy;
  Total regularization;
  Total weights;

  Status check() const {
    if (correct > active || active > UINT64_MAX - ignored
        || !entropy.valid() || !regularization.valid() || !weights.valid()
        || entropy.value() < 0 || regularization.value() < 0 || weights.value() < 0
        || (!active && weights.value() != 0)
        || (weights.value() == 0 && (entropy.value() != 0 || regularization.value() != 0))
        || !__builtin_isfinite(loss())) {
      return Status::malformed;
    }
    return Status::ok;
  }

  double loss() const {
    return entropy.value() + regularization.value();
  }

  double mean() const {
    return weights.value() > 0 ? loss() / weights.value() : 0;
  }

  double accuracy() const {
    return active ? static_cast<double>(correct) / active : 0;
  }

  Status merge(const LossSummary& other) {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    status = other.check();
    if (status != Status::ok) {
      return status;
    }
    if (other.active + other.ignored > UINT64_MAX - active - ignored) {
      return Status::overflow;
    }
    LossSummary result = *this;
    result.active += other.active;
    result.ignored += other.ignored;
    result.correct += other.correct;
    result.entropy.merge(other.entropy);
    result.regularization.merge(other.regularization);
    result.weights.merge(other.weights);
    if (result.check() != Status::ok) {
      return Status::overflow;
    }
    *this = result;
    return Status::ok;
  }

  static Status reduce(Span<const LossRecord> rows, size_t classes, LossSummary& output) {
    if (rows.empty() || rows.size > UINT32_MAX || !classes || classes > UINT32_MAX) {
      return Status::invalid_shape;
    }
    Status status = rows.check(rows.size);
    if (status != Status::ok) {
      return status;
    }
    LossSummary sum;
    for (size_t i = 0; i < rows.size; ++i) {
      const auto& record = rows[i];
      status = record.check(i, classes);
      if (status != Status::ok) {
        return status;
      }
      if (record.ignored()) {
        ++sum.ignored;
      } else {
        ++sum.active;
        sum.correct += record.label == record.prediction;
        sum.entropy.add(record.entropy);
        sum.regularization.add(record.regularization);
        sum.weights.add(record.weight);
      }
    }
    if (sum.check() != Status::ok) {
      return Status::overflow;
    }
    output = sum;
    return Status::ok;
  }
};

/// Finalize a batch entirely on device. The small record is a side output,
/// so this operation reports zero encoded tensor elements.
struct alignas(8) ReduceLoss {
  Buffer rows;
  Buffer summary;
  uint32_t count = 0;
  uint32_t classes = 0;

  size_t elements() const {
    return 0;
  }

  bool overlaps(Region region) const {
    return rows.region().overlaps(region) || summary.region().overlaps(region);
  }

  Status check() const {
    if (!count || !classes) {
      return Status::invalid_shape;
    }
    Status status = records<LossRecord>(rows, count);
    if (status != Status::ok) {
      return status;
    }
    status = records<LossSummary>(summary, 1);
    if (status != Status::ok) {
      return status;
    }
    return rows.region().overlaps(summary.region()) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    if (worker >= workers) {
      return Status::invalid_argument;
    }
    if (worker) {
      return Status::ok;
    }
    auto source = rows.as<const LossRecord>();
    return LossSummary::reduce({source.data, count}, classes, summary.as<LossSummary>()[0]);
  }
};

/// Apply the same global denominator across any number of microbatches.
/// The caller may supply a merged summary spanning more rows than input.
struct alignas(8) MeanGradient {
  Tensor input;
  Tensor output;
  Buffer summary;
  float multiplier = 1;
  uint32_t reserved = 0;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || output.overlaps(region) || summary.region().overlaps(region);
  }

  Status check() const {
    if (reserved) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(multiplier)) {
      return Status::nonfinite;
    }
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(output, input.rows, input.cols, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    status = records<LossSummary>(summary, 1);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(input) || input.overlaps(summary.region()) || output.overlaps(summary.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    const auto& aggregate = summary.as<const LossSummary>()[0];
    Status status = aggregate.check();
    if (status != Status::ok) {
      return status;
    }
    if (aggregate.active + aggregate.ignored < input.rows) {
      return Status::incomplete;
    }
    double total = aggregate.weights.value();
    double factor = total ? multiplier / total : 0;
    tensor::Reader reader;
    status = tensor::Reader::open(input, reader);
    if (status != Status::ok) {
      return status;
    }
    tensor::Destinations<1> target{{&output}};
    return target.assign(workers, worker, metrics, [&](size_t row, size_t col, float* values) {
      float value;
      Status status = reader.read(row, col, value);
      if (status != Status::ok) {
        return status;
      }
      return narrow(value * factor, values[0]);
    });
  }
};

using LossReduction = tensor::Launch<ReduceLoss>;
using AverageGradient = tensor::Launch<MeanGradient>;

static_assert(sizeof(LossRecord) == 40 && sizeof(LossSummary) == 72);
static_assert(sizeof(LossReduction) == 80 && sizeof(AverageGradient) == 192);

} // namespace aigpu::dnn
