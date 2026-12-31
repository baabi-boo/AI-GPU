// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../classifier.hpp"

namespace aigpu::dnn::objectives {

/// Emit unrounded per-sample evidence. Save FP32 or encoded losses only
/// for callers requesting unreduced output. Probabilities are optional.
struct alignas(8) Samples {
  Logits logits;
  Targets targets;
  Tensor losses;
  Tensor probabilities;
  Buffer evidence;

  size_t elements() const {
    return probabilities.elements() + losses.elements();
  }

  bool overlaps(Region other) const {
    return logits.overlaps(other) || targets.overlaps(other) || losses.overlaps(other)
        || probabilities.overlaps(other) || evidence.region().overlaps(other);
  }

  Status check() const {
    size_t rows = logits.input.rows;
    size_t cols = logits.input.cols;
    Status status = logits.check();
    if (status == Status::ok) {
      status = targets.check(rows, cols);
    }
    if (status == Status::ok) {
      status = records<LossRecord>(evidence, rows);
    }
    if (status == Status::ok && !losses.absent()) {
      status = require_shape(losses, rows, 1, Access::writable);
    }
    if (status == Status::ok && !probabilities.absent()) {
      status = require_shape(probabilities, rows, cols, Access::writable);
    }
    if (status != Status::ok) {
      return status;
    }
    if (losses.layout != Layout::row_major || probabilities.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    if (losses.elements() > SIZE_MAX - probabilities.elements()) {
      return Status::overflow;
    }
    if (logits.overlaps(losses) || targets.overlaps(losses)
        || logits.overlaps(probabilities) || targets.overlaps(probabilities)
        || logits.overlaps(evidence.region()) || targets.overlaps(evidence.region())
        || losses.overlaps(evidence.region()) || probabilities.overlaps(evidence.region())
        || losses.overlaps(probabilities)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(logits.input.rows, workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    Classifier reader;
    status = Classifier::open(logits, targets, reader);
    tensor::Writer scalar;
    RowWriter<1> vector;
    if (status == Status::ok && !losses.absent()) {
      status = tensor::Writer::open(losses, scalar);
    }
    if (status == Status::ok && !probabilities.absent()) {
      status = vector.open({{&probabilities}});
    }
    if (status != Status::ok) {
      return status;
    }
    auto records = evidence.as<LossRecord>();
    for (size_t row = range.begin; row < range.end; ++row) {
      LossRecord record;
      status = reader.row(row, record);
      if (status == Status::ok && !losses.absent()) {
        float value;
        status = narrow(record.loss(), value);
        if (status == Status::ok) {
          status = scalar.store({row, 0, 1}, {&value, 1}, metrics);
        }
      }
      if (status == Status::ok && !probabilities.absent()) {
        status = probabilities_for(row, reader, vector, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
      records[row] = record;
    }
    return Status::ok;
  }

private:
  Status probabilities_for(size_t row, const Classifier& reader, RowWriter<1>& writer,
                           Metrics& metrics) const {
    Status status = writer.start(row);
    if (status != Status::ok) {
      return status;
    }
    for (size_t col = 0; col < probabilities.cols; ++col) {
      double probability;
      status = reader.read(col, probability);
      if (status == Status::ok) {
        status = writer.push({static_cast<float>(probability)}, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return writer.finish();
  }
};

static_assert(sizeof(Samples) == 480);

} // namespace aigpu::dnn::objectives
