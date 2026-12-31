// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "forward.hpp"

namespace aigpu::flash {

/// Softmax pullback centered at the peak logit. Writing S_j for the
/// derivative with respect to probability j, the correction is
/// sum_j P_j * (S_j - S_peak). Separating this from S_peak preserves
/// the winning gradient when almost all mass is in one position.
struct alignas(8) Correction {
  double peak = 0;
  double centered = 0;
  double partition = 0;
  double entropy = 0;
  uint64_t generation = 0;
  uint64_t pass = 0;
  uint32_t row = 0;
  uint32_t count = 0;

  Status check(const Record& record, uint64_t expected) const {
    if (!generation || !pass) {
      return Status::incomplete;
    }
    if (generation != record.generation || pass != expected || row != record.row
        || count != record.weights.count) {
      return Status::wrong_order;
    }
    if (!__builtin_isfinite(peak) || !__builtin_isfinite(centered)
        || !__builtin_isfinite(partition) || !__builtin_isfinite(entropy)
        || (!count && (peak || centered || partition || entropy))) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// A backward pass consumes one completed tape and its original inputs.
/// Optional upstream derivatives of the log partition and entropy refer to
/// the unmasked, pre-dropout distribution on visible keys only.
struct alignas(8) Reverse {
  Dense input;
  Tensor upstream;
  Buffer state;
  Tensor d_log_partition;
  Tensor d_entropy;
  uint64_t pass = 1;

  const Geometry& grid() const {
    return input.rules.grid();
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || upstream.overlaps(region) || state.region().overlaps(region)
        || d_log_partition.overlaps(region) || d_entropy.overlaps(region);
  }

  Status check() const {
    if (!pass) {
      return Status::invalid_argument;
    }
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = grid().check_output(upstream);
    if (status != Status::ok) {
      return status;
    }
    status = records<Record>(state, grid().query_rows());
    if (status != Status::ok) {
      return status;
    }
    if (!d_log_partition.absent()) {
      status = require_shape(d_log_partition, grid().query_rows(), 1);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!d_entropy.absent()) {
      status = require_shape(d_entropy, grid().query_rows(), 1);
      if (status != Status::ok) {
        return status;
      }
    }
    if (input.overlaps(state.region()) || upstream.overlaps(state.region())
        || d_log_partition.overlaps(state.region()) || d_entropy.overlaps(state.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }
};

struct Pullback {
  Row row;
  Record record;
  Correction correction;
};

struct Derivative {
  double probability = 0;
  double d_raw = 0;
  double d_dot = 0;
  double d_value = 0;
  double dot = 0;
  double d_score = 0;
  double raw = 0;
};

class ReverseReader {
public:
  static Status open(const Reverse& operation, ReverseReader& output) {
    Status status = operation.check();
    if (status != Status::ok) {
      return status;
    }
    ReverseReader reader;
    reader.spec_ = &operation;
    status = Dense::Reader::open(operation.input, reader.source_);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(operation.upstream, reader.dy_);
    if (status != Status::ok) {
      return status;
    }
    if (!operation.d_log_partition.absent()) {
      status = tensor::Reader::open(operation.d_log_partition, reader.dz_);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!operation.d_entropy.absent()) {
      status = tensor::Reader::open(operation.d_entropy, reader.dh_);
      if (status != Status::ok) {
        return status;
      }
    }
    output = reader;
    return Status::ok;
  }

  static Status open(const Reverse&&, ReverseReader&) = delete;

  const Dense::Reader& source() const {
    return source_;
  }

  Status upstream(size_t row, size_t channel, double& result) const {
    float coefficient;
    Status status = dy_.read(row, channel, coefficient);
    if (status == Status::ok) {
      result = coefficient;
    }
    return status;
  }

  Status prepare(size_t index, Correction& result) const {
    Pullback data;
    Status status = load(index, data);
    if (status != Status::ok) {
      return status;
    }
    auto& correction = data.correction;
    const auto& weights = data.record.weights;
    correction.generation = data.record.generation;
    correction.row = data.record.row;
    correction.pass = spec_->pass;
    if (weights.count) {
      status = score_sensitivity(data.row, weights.argmax, correction.peak);
      if (status != Status::ok) {
        return status;
      }
      status = extra(index, correction);
      if (status != Status::ok) {
        return status;
      }
    }
    dnn::Total centered;
    dnn::Total tail;
    status = data.row.visible.visit({0, spec_->grid().keys}, [&](size_t key) {
      ++correction.count;
      Score score;
      Status step = source_.score(data.row, key, score);
      if (step != Status::ok) {
        return step;
      }
      if (key == weights.argmax) {
        return score.value == weights.maximum ? Status::ok : Status::wrong_order;
      }
      if (score.value > weights.maximum || (score.value == weights.maximum && key < weights.argmax)) {
        return Status::wrong_order;
      }
      double coefficient;
      step = score_sensitivity(data.row, key, coefficient);
      if (step != Status::ok) {
        return step;
      }
      double relative = exp(score.value - weights.maximum);
      tail.add(relative);
      centered.add(relative * (coefficient - correction.peak));
      return Status::ok;
    });
    if (status != Status::ok) {
      return status;
    }
    if (correction.count != weights.count || !tail.valid()) {
      return Status::wrong_order;
    }
    // The forward maximum can change between keys. Compare its rescaled
    // tail to a single-shift replay with a forward summation error bound.
    double tolerance = 16 * 0x1p-52 * weights.count * kernels::maximum(1.0, weights.tail);
    if (__builtin_fabs(tail.value() - weights.tail) > tolerance) {
      return Status::wrong_order;
    }
    if (weights.count) {
      correction.centered = centered.value() / weights.mass();
    }
    status = correction.check(data.record, spec_->pass);
    if (status == Status::ok) {
      result = correction;
    }
    return status;
  }

  Status select(size_t index, Span<const Correction> saved, Pullback& output) const {
    if (index >= saved.size || !saved.data) {
      return Status::insufficient_storage;
    }
    Pullback data;
    Status status = load(index, data);
    if (status != Status::ok) {
      return status;
    }
    data.correction = saved[index];
    status = data.correction.check(data.record, spec_->pass);
    if (status == Status::ok) {
      output = data;
    }
    return status;
  }

  Status evaluate(const Pullback& data, size_t key, Derivative& result) const {
    result = {};
    if (!data.row.visible.includes(key)) {
      return Status::ok;
    }
    Score score;
    Status status = source_.score(data.row, key, score);
    if (status != Status::ok) {
      return status;
    }
    const auto& weights = data.record.weights;
    if (!weights.count || score.value > weights.maximum) {
      return Status::wrong_order;
    }
    double sensitivity;
    status = score_sensitivity(data.row, key, sensitivity);
    if (status != Status::ok) {
      return status;
    }
    const auto& adjoint = data.correction;
    double local = (sensitivity - adjoint.peak) - adjoint.centered;
    double gap = weights.maximum - score.value;
    local += adjoint.partition + adjoint.entropy * (gap - weights.gap / weights.mass());
    double p = weights.probability(score.value);
    double d_raw = p * local * score.derivative;
    double d_dot = d_raw * data.row.scale;
    if (!__builtin_isfinite(d_raw) || !__builtin_isfinite(d_dot)) {
      return Status::overflow;
    }
    result = {p, d_raw, d_dot, p * data.row.factor(key), score.dot, p * local, score.raw};
    return Status::ok;
  }

private:
  const Reverse* spec_ = nullptr;
  Dense::Reader source_;
  tensor::Reader dy_;
  tensor::Reader dz_;
  tensor::Reader dh_;

  Status load(size_t index, Pullback& data) const {
    if (!spec_) {
      return Status::invalid_argument;
    }
    const Rules& rules = spec_->input.rules;
    Status status = rules.select(index, data.row);
    if (status != Status::ok) {
      return status;
    }
    data.record = spec_->state.as<const Record>()[index];
    return data.record.check(rules, data.row, {0, rules.grid().keys});
  }

  Status extra(size_t index, Correction& result) const {
    float value;
    if (!spec_->d_log_partition.absent()) {
      Status status = dz_.read(index, 0, value);
      if (status != Status::ok) {
        return status;
      }
      result.partition = value;
    }
    if (!spec_->d_entropy.absent()) {
      Status status = dh_.read(index, 0, value);
      if (status != Status::ok) {
        return status;
      }
      result.entropy = value;
    }
    return Status::ok;
  }

  Status score_sensitivity(const Row& row, size_t key, double& result) const {
    double multiplier = row.factor(key);
    if (!multiplier) {
      result = 0;
      return Status::ok;
    }
    dnn::Total sum;
    for (size_t feature = 0; feature < spec_->grid().values; ++feature) {
      float dy;
      Status status = dy_.read(row.query.row, feature, dy);
      if (status != Status::ok) {
        return status;
      }
      double value;
      status = source_.value(row.query, key, feature, value);
      if (status != Status::ok) {
        return status;
      }
      sum.add(value * dy);
    }
    result = sum.value() * multiplier;
    return __builtin_isfinite(result) ? Status::ok : Status::overflow;
  }
};

/// Populate one correction per query vector. The same descriptor is the
/// input to the independent query, key/value and scoring gradients.
struct alignas(8) Prepare {
  Reverse source;
  Buffer corrections;

  size_t elements() const {
    return 0;
  }

  bool overlaps(Region region) const {
    return source.overlaps(region) || corrections.region().overlaps(region);
  }

  Span<const Correction> saved() const {
    return corrections.as<const Correction>();
  }

  Status check() const {
    Status status = source.check();
    if (status != Status::ok) {
      return status;
    }
    status = records<Correction>(corrections, source.grid().query_rows());
    if (status != Status::ok) {
      return status;
    }
    return source.overlaps(corrections.region()) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    Interval rows;
    Status status = kernels::partition(source.grid().query_rows(), workers, worker, rows);
    if (status != Status::ok || rows.begin == rows.end) {
      return status;
    }
    ReverseReader reader;
    status = ReverseReader::open(source, reader);
    if (status != Status::ok) {
      return status;
    }
    auto out = corrections.as<Correction>();
    for (size_t index = rows.begin; index < rows.end; ++index) {
      status = reader.prepare(index, out[index]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using PrepareLaunch = tensor::Launch<Prepare>;

static_assert(sizeof(Correction) == 56 && sizeof(Reverse) == 768 && sizeof(PrepareLaunch) == 824);

} // namespace aigpu::flash
