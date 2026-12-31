// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "fold.hpp"
#include "project.hpp"

namespace aigpu::flash::latent {

/// Convert between a [batch × query time, channel] matrix and
/// per-head attention rows. Grid order affects only the latter. The
/// transpose paths support upstream propagation without unfolding
/// either weight matrix.
struct alignas(8) FoldedMap {
  Basis basis;
  Buffer limits;
  Tensor weights;
  Tensor input;
  Tensor output;
  Map direction = Map::absorb;
  uint8_t reserved[7]{};

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return limits.region().overlaps(region) || weights.overlaps(region)
        || input.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = basis.check();
    if (status != Status::ok) {
      return status;
    }
    for (uint8_t item : reserved) {
      if (item) {
        return Status::invalid_argument;
      }
    }
    status = records<Sequence>(limits, basis.spec.grid.batches, true);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(input) || output.overlaps(weights) || output.overlaps(limits.region())) {
      return Status::overlap;
    }
    bool query;
    bool split;
    switch (direction) {
    case Map::absorb:
      query = true;
      split = true;
      break;
    case Map::restore:
      query = false;
      split = false;
      break;
    case Map::absorb_adjoint:
      query = true;
      split = false;
      break;
    case Map::restore_adjoint:
      query = false;
      split = true;
      break;
    default:
      return Status::unsupported;
    }
    status = query ? basis.query(weights, true, Access::input)
                   : basis.output(weights, true, Access::input);
    if (status != Status::ok) {
      return status;
    }
    const auto& matrix = split ? input : output;
    const auto& vectors = split ? output : input;
    status = require_shape(matrix, basis.tokens(), query ? basis.query_width : basis.output_width,
                           split ? Access::input : Access::writable);
    if (status != Status::ok) {
      return status;
    }
    auto grid = basis.spec.compact();
    Access access = split ? Access::writable : Access::input;
    return query ? grid.check_query(vectors, access) : grid.check_output(vectors, access);
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    tensor::Reader matrix;
    Status status = tensor::Reader::open(weights, matrix);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader source;
    status = tensor::Reader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    tensor::Destinations<1> target{{&output}};
    Batch batch{basis.spec.compact(), limits};
    bool split = direction == Map::absorb || direction == Map::restore_adjoint;
    return target.assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      if (split) {
        return separate(batch, row, col, matrix, source, cell[0]);
      }
      return combine(batch, row, col, matrix, source, cell[0]);
    });
  }

private:
  Status separate(Batch batch, size_t row, size_t column, const tensor::Reader& matrix,
                  const tensor::Reader& source, float& result) const {
    Query query;
    Status status = batch.query(row, query);
    if (status != Status::ok) {
      return status;
    }
    if (!query.active()) {
      result = 0;
      return Status::ok;
    }
    size_t token = query.index.batch * batch.grid.queries + query.index.token;
    Line vector = Line::across(source, token);
    if (direction == Map::absorb) {
      size_t index = query.index.head * batch.grid.width + column;
      return vector.dot(Line::across(matrix, index), basis.query_width, result);
    }
    size_t index = query.index.head * batch.grid.values + column;
    return vector.dot(Line::down(matrix, 0, index), basis.output_width, result);
  }

  Status combine(Batch batch, size_t row, size_t column, const tensor::Reader& matrix,
                 const tensor::Reader& source, float& result) const {
    size_t slot = row / batch.grid.queries;
    size_t token = row % batch.grid.queries;
    Sequence sequence;
    Status status = batch.get(slot, sequence);
    if (status != Status::ok) {
      return status;
    }
    if (token >= sequence.queries) {
      result = 0;
      return Status::ok;
    }
    bool forward = direction == Map::restore;
    size_t channels = forward ? batch.grid.values : batch.grid.width;
    dnn::Total sum;
    for (size_t h = 0; h < batch.grid.heads; ++h) {
      size_t index = batch.grid.query_row({slot, token, h});
      size_t first = h * channels;
      Line projection = forward ? Line::across(matrix, column, first)
                                : Line::down(matrix, first, column);
      status = Line::across(source, index).accumulate(projection, channels, sum);
      if (status != Status::ok) {
        return status;
      }
    }
    return narrow(sum.value(), result);
  }
};

/// Sum token contributions to the two compact matrices. UnfoldGradient
/// can then restore the parameter derivatives in checkpoint order.
struct alignas(8) FoldedGradient {
  Basis basis;
  Buffer limits;
  Tensor queries;
  Tensor hidden;
  Tensor d_absorbed;
  Tensor upstream;
  Folded output;

  size_t elements() const {
    return output.elements();
  }

  size_t tasks() const {
    return output.tasks();
  }

  bool overlaps(Region region) const {
    return limits.region().overlaps(region) || queries.overlaps(region)
        || hidden.overlaps(region) || d_absorbed.overlaps(region)
        || upstream.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = output.check(basis, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    status = records<Sequence>(limits, basis.spec.grid.batches, true);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(queries, basis.tokens(), basis.query_width);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(upstream, basis.tokens(), basis.output_width);
    if (status != Status::ok) {
      return status;
    }
    auto grid = basis.spec.compact();
    status = grid.check_query(d_absorbed);
    if (status != Status::ok) {
      return status;
    }
    status = grid.check_output(hidden);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(limits.region()) || intersects(output, queries) || intersects(output, hidden)
        || intersects(output, d_absorbed) || intersects(output, upstream)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Status status = reduce(true, workers, worker, metrics);
    return status == Status::ok ? reduce(false, workers, worker, metrics) : status;
  }

private:
  Status reduce(bool query, size_t workers, size_t worker, Metrics& metrics) const {
    tensor::Reader uniform;
    Status status = tensor::Reader::open(query ? queries : upstream, uniform);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader vectors;
    status = tensor::Reader::open(query ? d_absorbed : hidden, vectors);
    if (status != Status::ok) {
      return status;
    }
    Batch batch{basis.spec.compact(), limits};
    size_t width = query ? batch.grid.width : batch.grid.values;
    tensor::Destinations<1> target{{query ? &output.query : &output.output}};
    return target.assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      size_t head = (query ? row : col) / width;
      size_t channel = (query ? row : col) % width;
      dnn::Total sum;
      for (size_t b = 0; b < batch.grid.batches; ++b) {
        Sequence sequence;
        Status step = batch.get(b, sequence);
        if (step != Status::ok) {
          return step;
        }
        for (size_t t = 0; t < sequence.queries; ++t) {
          float x;
          step = uniform.read(b * batch.grid.queries + t, query ? col : row, x);
          if (step != Status::ok) {
            return step;
          }
          size_t index = batch.grid.query_row({b, t, head});
          float y;
          step = vectors.read(index, channel, y);
          if (step != Status::ok) {
            return step;
          }
          sum.add(static_cast<double>(x) * y);
        }
      }
      return narrow(sum.value(), cell[0]);
    });
  }
};

using FoldedMapLaunch = tensor::Launch<FoldedMap>;
using FoldedGradientLaunch = tensor::Launch<FoldedGradient>;

static_assert(sizeof(FoldedMapLaunch) == 304 && sizeof(FoldedGradientLaunch) == 488);

} // namespace aigpu::flash::latent
