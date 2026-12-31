// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "classifier.hpp"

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
    Classifier reader;
    status = Classifier::open(logits, targets, reader);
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
      LossRecord record;
      status = reader.row(row, record);
      if (status == Status::ok) {
        status = emit(row, reader, record, writer, scalar, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  bool reads(Region region) const {
    return logits.overlaps(region) || targets.overlaps(region);
  }

  bool reads(const Tensor& view) const {
    return logits.overlaps(view) || targets.overlaps(view);
  }

  Status emit(size_t row, const Classifier& reader, const LossRecord& record,
              RowWriter<2>& writer, const tensor::Writer& scalar, Metrics& metrics) const {
    float loss;
    Status status = narrow(record.loss(), loss);
    if (status != Status::ok) {
      return status;
    }
    status = writer.start(row);
    if (status != Status::ok) {
      return status;
    }
    for (size_t col = 0; col < d_input.cols; ++col) {
      double derivative;
      double probability;
      status = reader.read(col, probability, &derivative);
      if (status != Status::ok) {
        return status;
      }
      float values[2]{0, static_cast<float>(probability)};
      status = narrow(derivative, values[0]);
      if (status != Status::ok) {
        return status;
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
      evidence.as<LossRecord>()[row] = record;
    }
    return status;
  }
};

using Classification = tensor::Launch<CrossEntropy>;
static_assert(sizeof(Classification) == 584);

} // namespace aigpu::dnn
