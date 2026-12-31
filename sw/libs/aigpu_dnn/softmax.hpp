// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "score_gradient.hpp"

namespace aigpu::dnn {

/// Masked entries have a defined zero placeholder in either representation.
/// A log-probability consumer must keep the same mask.
struct alignas(8) Softmax {
  Logits logits;
  Tensor output;
  Buffer state;
  Representation representation = Representation::probability;
  uint8_t reserved[7]{};

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return logits.overlaps(region) || output.overlaps(region) || state.region().overlaps(region);
  }

  Status check() const {
    Status status = logits.check();
    if (status != Status::ok) {
      return status;
    }
    status = require_representation(representation, reserved);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(output, logits.input.rows, logits.input.cols, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (output.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    status = records<SoftmaxRecord>(state, output.rows, true);
    if (status != Status::ok) {
      return status;
    }
    if (logits.overlaps(output) || logits.overlaps(state.region()) || output.overlaps(state.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval rows;
    Status status = kernels::partition(output.rows, workers, worker, rows);
    if (status != Status::ok || rows.begin == rows.end) {
      return status;
    }
    ScoreReader reader;
    status = ScoreReader::open(logits, reader);
    if (status != Status::ok) {
      return status;
    }
    RowWriter<1> writer;
    status = writer.open({{&output}});
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = rows.begin; row < rows.end; ++row) {
      Selection selected;
      status = logits.domain.select(row, output.cols, selected);
      if (status != Status::ok) {
        return status;
      }
      Distribution distribution;
      status = reader.distribution(row, selected, {}, distribution);
      if (status != Status::ok) {
        return status;
      }
      status = emit(reader, selected, distribution, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
      if (!state.absent()) {
        state.as<SoftmaxRecord>()[row] = distribution.state;
      }
    }
    return Status::ok;
  }

  Status emit(const ScoreReader& reader, const Selection& selected,
              const Distribution& distribution, RowWriter<1>& writer, Metrics& metrics) const {
    size_t row = distribution.state.row;
    Status status = writer.start(row);
    if (status != Status::ok) {
      return status;
    }
    for (size_t col = 0; col < output.cols; ++col) {
      float values[1]{};
      if (selected.includes(col)) {
        Score score;
        status = reader.read(row, col, distribution.state.scale, score);
        if (status != Status::ok) {
          return status;
        }
        double value = representation == Representation::probability
                     ? distribution.probability(score.value) : distribution.log_probability(score.value);
        status = narrow(value, values[0]);
        if (status != Status::ok) {
          return status;
        }
      }
      status = writer.push(values, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return writer.finish();
  }
};

/// Reconstruct probabilities from the original logits, avoiding the extra
/// rounding of a low-precision forward output. The bias derivative is for
/// an element-wise bias. A column bias uses a reduction of the same terms.
struct alignas(8) SoftmaxBackward {
  Logits logits;
  Tensor upstream;
  Tensor d_input;
  Tensor d_bias;
  Buffer state;
  Representation representation = Representation::probability;
  uint8_t reserved[7]{};

  tensor::Destinations<2> targets() const {
    return {{&d_input, &d_bias}};
  }

  size_t elements() const {
    return targets().elements();
  }

  bool overlaps(Region region) const {
    return logits.overlaps(region) || upstream.overlaps(region)
        || targets().overlaps(region) || state.region().overlaps(region);
  }

  Status check() const {
    Status status = logits.check();
    if (status != Status::ok) {
      return status;
    }
    status = require_representation(representation, reserved);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(upstream, logits.input.rows, logits.input.cols);
    if (status != Status::ok) {
      return status;
    }
    status = records<SoftmaxRecord>(state, upstream.rows, true);
    if (status != Status::ok) {
      return status;
    }
    if (d_input.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    if (!d_bias.absent() && logits.bias.absent() && logits.column_bias.absent()) {
      return Status::invalid_argument;
    }
    auto outputs = targets();
    status = outputs.check(upstream.rows, upstream.cols);
    if (status != Status::ok) {
      return status;
    }
    if (outputs.overlaps(upstream) || outputs.overlaps(state.region()) || logits.overlaps(d_input)
        || logits.overlaps(d_bias) || logits.overlaps(state.region()) || upstream.overlaps(state.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval lines;
    Status status = kernels::partition(upstream.rows, workers, worker, lines);
    if (status != Status::ok || lines.begin == lines.end) {
      return status;
    }
    ScoreReader reader;
    status = ScoreReader::open(logits, reader);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader dy;
    status = tensor::Reader::open(upstream, dy);
    if (status != Status::ok) {
      return status;
    }
    RowWriter<2> writer;
    status = writer.open(targets());
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = lines.begin; row < lines.end; ++row) {
      status = emit(row, reader, dy, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status emit(size_t row, const ScoreReader& reader, const tensor::Reader& dy,
              RowWriter<2>& writer, Metrics& metrics) const {
    Selection selected;
    Status status = logits.domain.select(row, upstream.cols, selected);
    if (status != Status::ok) {
      return status;
    }
    SoftmaxRecord record;
    status = reader.prepare(row, selected, state, record);
    if (status != Status::ok) {
      return status;
    }
    ScoreGradient gradient;
    status = ScoreGradient::accumulate(reader, dy, record, selected, representation,
                                       !state.absent(), gradient);
    if (status != Status::ok) {
      return status;
    }
    if (state.absent()) {
      record.sum = gradient.sum;
    }
    Distribution distribution;
    distribution.set(record);
    status = writer.start(row);
    if (status != Status::ok) {
      return status;
    }
    for (size_t col = 0; col < upstream.cols; ++col) {
      float values[2]{};
      if (selected.includes(col)) {
        status = differentiate_score(reader, dy, distribution, gradient.adjoint,
                                     representation, col, values[0], d_bias.absent() ? nullptr : &values[1]);
        if (status != Status::ok) {
          return status;
        }
      }
      status = writer.push(values, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return writer.finish();
  }
};

using SoftmaxForward = tensor::Launch<Softmax>;
using DifferentiateSoftmax = tensor::Launch<SoftmaxBackward>;

static_assert(sizeof(SoftmaxForward) == 336 && sizeof(DifferentiateSoftmax) == 464);

} // namespace aigpu::dnn
