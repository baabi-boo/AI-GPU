// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::flash::latent {

enum class Map : uint8_t { absorb, restore, absorb_adjoint, restore_adjoint };

/// The first content rows of each projection group are Wk and the
/// remaining value rows are Wv. In the forward direction Wk is applied
/// transposed to each query, while Wv expands the attended latent.
class ProjectionReader {
public:
  static Status open(const Contract& spec, const Tensor& matrix, ProjectionReader& output) {
    Status status = spec.weights(matrix);
    if (status != Status::ok) {
      return status;
    }
    ProjectionReader next;
    next.spec_ = spec;
    status = tensor::Reader::open(matrix, next.weights_);
    if (status == Status::ok) {
      output = next;
    }
    return status;
  }

  static Status open(const Contract&, const Tensor&&, ProjectionReader&) = delete;

  Status expand(size_t group, bool value, const tensor::Reader& source, size_t row,
                size_t channel, float& result) const {
    if (group >= spec_.grid.kv_heads || channel >= (value ? spec_.grid.values : spec_.content())) {
      return Status::invalid_argument;
    }
    size_t index = spec_.projection_row(group, value, channel);
    dnn::Total sum;
    for (size_t i = 0; i < spec_.rank; ++i) {
      float coefficient;
      Status status = weights_.read(index, i, coefficient);
      if (status != Status::ok) {
        return status;
      }
      float operand;
      status = source.read(row, i, operand);
      if (status != Status::ok) {
        return status;
      }
      sum.add(static_cast<double>(operand) * coefficient);
    }
    return narrow(sum.value(), result);
  }

  Status reduce(size_t group, bool value, const tensor::Reader& source, size_t row,
                size_t rank, float& result) const {
    if (group >= spec_.grid.kv_heads || rank >= spec_.rank) {
      return Status::invalid_argument;
    }
    size_t first = spec_.projection_row(group, value, 0);
    size_t terms = value ? spec_.grid.values : spec_.content();
    dnn::Total sum;
    for (size_t i = 0; i < terms; ++i) {
      float coefficient;
      Status status = weights_.read(first + i, rank, coefficient);
      if (status != Status::ok) {
        return status;
      }
      float operand;
      status = source.read(row, i, operand);
      if (status != Status::ok) {
        return status;
      }
      sum.add(static_cast<double>(operand) * coefficient);
    }
    return narrow(sum.value(), result);
  }

private:
  Contract spec_;
  tensor::Reader weights_;
};

struct alignas(8) Project {
  Contract spec;
  Buffer limits;
  Tensor projection;
  Tensor input;
  Tensor output;
  Map direction = Map::absorb;
  uint8_t reserved[7]{};

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return limits.region().overlaps(region) || projection.overlaps(region)
        || input.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = spec.weights(projection);
    if (status != Status::ok) {
      return status;
    }
    for (uint8_t item : reserved) {
      if (item) {
        return Status::invalid_argument;
      }
    }
    status = records<Sequence>(limits, spec.grid.batches, true);
    if (status != Status::ok) {
      return status;
    }
    if (input.overlaps(output) || output.overlaps(projection) || output.overlaps(limits.region())) {
      return Status::overlap;
    }
    const auto& grid = spec.grid;
    auto compact = spec.compact();
    switch (direction) {
    case Map::absorb:
      status = grid.check_query(input);
      return status == Status::ok ? compact.check_query(output, Access::writable) : status;
    case Map::restore:
      status = compact.check_output(input);
      return status == Status::ok ? grid.check_output(output, Access::writable) : status;
    case Map::absorb_adjoint:
      status = compact.check_query(input);
      return status == Status::ok ? grid.check_query(output, Access::writable) : status;
    case Map::restore_adjoint:
      status = grid.check_output(input);
      return status == Status::ok ? compact.check_output(output, Access::writable) : status;
    default:
      return Status::unsupported;
    }
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    ProjectionReader weights;
    Status status = ProjectionReader::open(spec, projection, weights);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader source;
    status = tensor::Reader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    Batch batch{spec.grid, limits};
    tensor::Destinations<1> destination{{&output}};
    return destination.assign(workers, worker, metrics, [&](size_t row, size_t channel, float* out) {
      Query query;
      Status result = batch.query(row, query);
      if (result != Status::ok) {
        return result;
      }
      if (!query.active()) {
        out[0] = 0;
        return Status::ok;
      }
      switch (direction) {
      case Map::absorb:
        if (channel >= spec.rank) {
          return source.read(row, spec.content() + (channel - spec.rank), out[0]);
        }
        return weights.reduce(query.kv_head, false, source, row, channel, out[0]);
      case Map::restore:
        return weights.expand(query.kv_head, true, source, row, channel, out[0]);
      case Map::absorb_adjoint:
        if (channel >= spec.content()) {
          return source.read(row, spec.rank + (channel - spec.content()), out[0]);
        }
        return weights.expand(query.kv_head, false, source, row, channel, out[0]);
      case Map::restore_adjoint:
        return weights.reduce(query.kv_head, true, source, row, channel, out[0]);
      default:
        return Status::unsupported;
      }
    });
  }
};

using ProjectLaunch = tensor::Launch<Project>;

static_assert(sizeof(ProjectLaunch) == 296);

} // namespace aigpu::flash::latent
