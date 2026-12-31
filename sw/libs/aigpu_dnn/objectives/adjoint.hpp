// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reduction.hpp"
#include "samples.hpp"

namespace aigpu::dnn::objectives {

/// Upstream is a scalar for a reduction and a vector otherwise. Read
/// through the same checked tensor codec on host and device.
struct alignas(8) Adjoint {
  Tensor upstream;
  Buffer statistics;
  Reduction reduction = Reduction::rows;
  uint32_t reserved = 0;

  bool overlaps(Region other) const {
    return upstream.overlaps(other) || statistics.region().overlaps(other);
  }

  bool overlaps(const Tensor& other) const {
    return overlaps(other.data.region()) || overlaps(other.scales.region());
  }

  Status check(size_t rows) const {
    if (!valid(reduction) || reserved) {
      return Status::invalid_argument;
    }
    Status status = records<Statistics>(statistics, 1);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(upstream, reduction == Reduction::rows ? rows : 1, 1);
    if (status != Status::ok) {
      return status;
    }
    return upstream.overlaps(statistics.region()) ? Status::overlap : Status::ok;
  }
};

class Scale {
public:
  static Status open(const Adjoint& source, size_t rows, size_t classes, Scale& output) {
    Status status = source.check(rows);
    if (status != Status::ok) {
      return status;
    }
    const auto& stats = source.statistics.as<const Statistics>()[0];
    status = stats.check(rows, classes, source.reduction);
    if (status != Status::ok) {
      return status;
    }
    Scale scale;
    status = tensor::Reader::open(source.upstream, scale.reader_);
    if (status == Status::ok) {
      scale.rows_ = rows;
      scale.batched_ = source.reduction == Reduction::rows;
      scale.denominator_ = stats.denominator;
      output = scale;
    }
    return status;
  }

  static Status open(const Adjoint&&, size_t, size_t, Scale&) = delete;

  Status value(size_t row, double& multiplier) const {
    if (row >= rows_) {
      return Status::invalid_argument;
    }
    float upstream;
    Status status = reader_.read(batched_ ? row : 0, 0, upstream);
    if (status != Status::ok) {
      return status;
    }
    multiplier = denominator_ ? static_cast<double>(upstream) / denominator_ : 0;
    return __builtin_isfinite(multiplier) ? Status::ok : Status::overflow;
  }

private:
  tensor::Reader reader_;
  size_t rows_ = 0;
  bool batched_ = false;
  double denominator_ = 0;
};

inline Status check_derivative(const Logits& logits, const Targets& targets,
                               const Adjoint& source, const Tensor& output) {
  if (!targets.mass.absent() && source.reduction == Reduction::label_mean) {
    return Status::invalid_argument;
  }
  if (output.layout != Layout::row_major) {
    return Status::invalid_layout;
  }
  auto rows = logits.input.rows;
  auto cols = logits.input.cols;
  Status status = logits.check();
  if (status == Status::ok) {
    status = targets.check(rows, cols);
  }
  if (status == Status::ok) {
    status = source.check(rows);
  }
  if (status == Status::ok) {
    status = require_shape(output, rows, cols, Access::writable);
  }
  if (status != Status::ok) {
    return status;
  }
  if (logits.overlaps(output) || targets.overlaps(output) || source.overlaps(output)
      || logits.overlaps(source.statistics.region()) || targets.overlaps(source.statistics.region())) {
    return Status::overlap;
  }
  return Status::ok;
}

/// Apply the denominator and upstream before converting any derivative
/// to FP32. This matters when a very small or large weight cancels
/// between the numerator and denominator of a mean.
struct alignas(8) LogitGradient {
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
    return check_derivative(logits, targets, source, output);
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(output.rows, workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    Classifier reader;
    Scale scale;
    RowWriter<1> writer;
    status = Classifier::open(logits, targets, reader);
    if (status == Status::ok) {
      status = Scale::open(source, output.rows, output.cols, scale);
    }
    if (status == Status::ok) {
      status = writer.open({{&output}});
    }
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = range.begin; row < range.end; ++row) {
      LossRecord record;
      double multiplier;
      status = reader.row(row, record);
      if (status == Status::ok) {
        status = scale.value(row, multiplier);
      }
      if (status == Status::ok) {
        status = emit(row, reader, multiplier, writer, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status emit(size_t row, const Classifier& reader, double multiplier,
              RowWriter<1>& writer, Metrics& metrics) const {
    Status status = writer.start(row);
    if (status != Status::ok) {
      return status;
    }
    for (size_t col = 0; col < output.cols; ++col) {
      double derivative;
      double probability;
      status = reader.read(col, probability, &derivative);
      if (status != Status::ok) {
        return status;
      }
      float value;
      status = narrow(multiplier * derivative, value);
      if (status == Status::ok) {
        status = writer.push({value}, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return writer.finish();
  }
};

static_assert(sizeof(Adjoint) == 88 && sizeof(LogitGradient) == 488);

} // namespace aigpu::dnn::objectives
