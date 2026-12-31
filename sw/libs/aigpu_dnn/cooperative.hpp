// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cooperative_gradient.hpp"

namespace aigpu::dnn {

namespace detail {

/// A cooperative normalization pass handles one statistical group per
/// row. Every lane accumulates its own interval, then emits complete
/// encoding chunks using the same reduced moments.
class NormTeam {
public:
  using Operation = Normalize;
  using Partial = Moments;

  static Tensor target(const Operation& operation) {
    return operation.output;
  }

  static Status check(const Normalize& operation) {
    if (operation.norm.groups != 1) {
      return Status::unsupported;
    }
    return operation.check();
  }

  Status open(const Normalize& operation) {
    Status status = NormReader::open(operation.norm, reader_);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Writer::open(operation.output, output_);
    if (status != Status::ok) {
      return status;
    }
    if (!operation.pre_norm.absent()) {
      status = tensor::Writer::open(operation.pre_norm, pre_norm_);
      if (status != Status::ok) {
        return status;
      }
    }
    op_ = &operation;
    return Status::ok;
  }

  Status open(const Normalize&&) = delete;

  Status select(size_t row) {
    return op_->norm.domain.select(row, op_->output.cols, selected_);
  }

  Status accumulate(size_t row, kernels::Interval part, Partial& partial) const {
    Moments moments;
    for (size_t col = part.begin; col < part.end; ++col) {
      if (!selected_.includes(col)) {
        continue;
      }
      float value;
      Status status = reader_.read(row, col, value);
      if (status != Status::ok) {
        return status;
      }
      moments.add(value);
    }
    partial = moments;
    return Status::ok;
  }

  Status finalize(size_t row, const Partial& aggregate, size_t lane) {
    Status status = reader_.parameters(row, {0, op_->output.cols}, aggregate, state_);
    if (status != Status::ok) {
      return status;
    }
    if (!lane && !op_->state.absent()) {
      op_->state.as<NormRecord>()[row] = state_;
    }
    return Status::ok;
  }

  Status emit(tensor::Chunk chunk, Metrics& metrics) const {
    float result[tensor::chunk_width]{};
    float raw[tensor::chunk_width]{};
    for (size_t lane = 0; lane < chunk.count; ++lane) {
      size_t col = chunk.start + lane;
      if (selected_.includes(col)) {
        Status status = reader_.activate(chunk.line, col, state_, raw[lane], result[lane]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    if (!op_->pre_norm.absent()) {
      Status status = pre_norm_.store(chunk, {raw, chunk.count}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return output_.store(chunk, {result, chunk.count}, metrics);
  }

private:
  const Normalize* op_ = nullptr;
  NormReader reader_;
  Selection selected_;
  NormRecord state_;
  tensor::Writer output_;
  tensor::Writer pre_norm_;
};

class SoftmaxTeam {
public:
  using Operation = Softmax;
  using Partial = ExponentialSum;

  static Tensor target(const Operation& operation) {
    return operation.output;
  }

  static Status check(const Softmax& operation) {
    return operation.check();
  }

  Status open(const Softmax& operation) {
    Status status = ScoreReader::open(operation.logits, reader_);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Writer::open(operation.output, writer_);
    if (status == Status::ok) {
      op_ = &operation;
    }
    return status;
  }

  Status open(const Softmax&&) = delete;

  Status select(size_t row) {
    Status status = op_->logits.domain.select(row, op_->output.cols, selected_);
    if (status != Status::ok) {
      return status;
    }
    return reader_.scale(row, scale_);
  }

  Status accumulate(size_t row, kernels::Interval part, Partial& partial) const {
    Selection interval = selected_.intersect(part.begin, part.end);
    return reader_.accumulate(row, scale_, interval, partial);
  }

  Status finalize(size_t row, const Partial& aggregate, size_t lane) {
    SoftmaxRecord record{aggregate, scale_, static_cast<uint32_t>(row), op_->logits.cap};
    Status status = aggregate.check();
    if (status != Status::ok) {
      return status;
    }
    distribution_.set(record);
    if (!lane && !op_->state.absent()) {
      op_->state.as<SoftmaxRecord>()[row] = record;
    }
    return Status::ok;
  }

  Status emit(tensor::Chunk chunk, Metrics& metrics) const {
    float values[tensor::chunk_width]{};
    for (size_t i = 0; i < chunk.count; ++i) {
      size_t col = chunk.start + i;
      if (!selected_.includes(col)) {
        continue;
      }
      Score score;
      Status status = reader_.read(chunk.line, col, scale_, score);
      if (status != Status::ok) {
        return status;
      }
      double value = op_->representation == Representation::probability
                   ? distribution_.probability(score.value)
                   : distribution_.log_probability(score.value);
      status = narrow(value, values[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    return writer_.store(chunk, {values, chunk.count}, metrics);
  }

private:
  const Softmax* op_ = nullptr;
  ScoreReader reader_;
  Selection selected_;
  double scale_ = 0;
  Distribution distribution_;
  tensor::Writer writer_;
};

} // namespace detail

/// A one-warp block owns a sequence of rows. Within each row contiguous
/// input ranges are reduced by halving the exchange distance. The second
/// pass stripes whole packed chunks across the lanes.
template <typename Team>
struct alignas(8) Cooperative {
  static constexpr uint32_t maximum_width = 32;
  typename Team::Operation operation;
  uint32_t width = 0;
  uint32_t reserved = 0;

  Tensor target() const {
    return Team::target(operation);
  }

  size_t elements() const {
    return operation.elements();
  }

  bool overlaps(Region region) const {
    return operation.overlaps(region);
  }

  Status check() const {
    if (reserved || !width || width > maximum_width || (width & (width - 1))) {
      return Status::invalid_argument;
    }
    return Team::check(operation);
  }

  /// Host execution preserves the topology of the device reduction. The
  /// first worker of a block evaluates all lanes of that block.
  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    if (worker >= workers || !width || width > maximum_width || workers % width) {
      return Status::invalid_shape;
    }
    if (worker % width) {
      return Status::ok;
    }
    kernels::Interval rows;
    Status status = kernels::partition(target().rows, workers / width, worker / width, rows);
    if (status != Status::ok || rows.begin == rows.end) {
      return status;
    }
    Team team;
    status = team.open(operation);
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = rows.begin; row < rows.end; ++row) {
      status = simulate(team, row, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status accumulate(const Team& team, size_t row, size_t lane, typename Team::Partial& result) const {
    kernels::Interval columns;
    Status status = kernels::partition(target().cols, width, lane, columns);
    return status == Status::ok ? team.accumulate(row, columns, result) : status;
  }

  Status write(Team& team, size_t row, size_t lane, Metrics& metrics) const {
    const auto output = target();
    size_t strips = output.chunks_per_line();
    for (size_t strip = lane; strip < strips; strip += width) {
      tensor::Chunk chunk;
      Status status = output.chunk(row * strips + strip, chunk);
      if (status != Status::ok) {
        return status;
      }
      status = team.emit(chunk, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status simulate(Team& team, size_t row, Metrics& metrics) const {
    Status status = team.select(row);
    if (status != Status::ok) {
      return status;
    }
    typename Team::Partial lanes[maximum_width];
    for (size_t i = 0; i < width; ++i) {
      status = accumulate(team, row, i, lanes[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    for (uint32_t distance = width / 2; distance; distance >>= 1) {
      for (uint32_t lane = 0; lane < distance; ++lane) {
        status = lanes[lane].merge(lanes[lane + distance]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    status = team.finalize(row, lanes[0], 0);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < width; ++i) {
      status = write(team, row, i, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using WarpNormalize = Cooperative<detail::NormTeam>;
using WarpSoftmax = Cooperative<detail::SoftmaxTeam>;
using WarpNormalizeBackward = Cooperative<detail::NormGradientTeam>;
using WarpSoftmaxBackward = Cooperative<detail::SoftmaxGradientTeam>;
using WarpNormLaunch = tensor::Launch<WarpNormalize>;
using WarpSoftmaxLaunch = tensor::Launch<WarpSoftmax>;
using WarpNormGradient = tensor::Launch<WarpNormalizeBackward>;
using WarpScoreGradient = tensor::Launch<WarpSoftmaxBackward>;

static_assert(sizeof(WarpScoreGradient) == 472);
static_assert(sizeof(WarpNormGradient) == sizeof(tensor::Launch<NormalizeBackward>) + 8);

static_assert(sizeof(WarpNormLaunch) == 496 && sizeof(WarpSoftmaxLaunch) == 344);

} // namespace aigpu::dnn
