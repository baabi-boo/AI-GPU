// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "fold.hpp"

namespace aigpu::flash::latent {

/// Pull a pair of folded-matrix derivatives back to the original three
/// parameter matrices. This operation is independent of the lifetime of
/// a query batch and can consume accumulated gradients from several uses.
struct alignas(8) UnfoldGradient {
  Basis basis;
  Projections original;
  Folded upstream;
  Projections output;

  size_t elements() const {
    return output.elements();
  }

  size_t tasks() const {
    return output.tasks();
  }

  bool overlaps(Region region) const {
    return original.overlaps(region) || upstream.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = original.check(basis, Access::input);
    if (status != Status::ok) {
      return status;
    }
    status = upstream.check(basis);
    if (status != Status::ok) {
      return status;
    }
    status = output.check(basis, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    const Tensor* targets[] = {&output.query, &output.kv, &output.output};
    for (const Tensor* tensor : targets) {
      if (intersects(original, *tensor) || intersects(upstream, *tensor)) {
        return Status::overlap;
      }
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Readers values;
    Status status = values.open(original, upstream);
    if (status != Status::ok) {
      return status;
    }
    status = query_gradient(values, workers, worker, metrics);
    if (status != Status::ok) {
      return status;
    }
    status = output_gradient(values, workers, worker, metrics);
    if (status != Status::ok) {
      return status;
    }
    return shared_gradient(values, workers, worker, metrics);
  }

private:
  struct Readers {
    tensor::Reader query;
    tensor::Reader kv;
    tensor::Reader output;
    tensor::Reader left;
    tensor::Reader right;

    Status open(const Projections& original, const Folded& upstream) {
      Status status = tensor::Reader::open(original.query, query);
      if (status == Status::ok) {
        status = tensor::Reader::open(original.kv, kv);
      }
      if (status == Status::ok) {
        status = tensor::Reader::open(original.output, output);
      }
      if (status == Status::ok) {
        status = tensor::Reader::open(upstream.query, left);
      }
      if (status == Status::ok) {
        status = tensor::Reader::open(upstream.output, right);
      }
      return status;
    }
  };

  Status query_gradient(const Readers& inputs, size_t workers, size_t worker, Metrics& stats) const {
    const auto& spec = basis.spec;
    const auto& grid = spec.grid;
    tensor::Destinations<1> target{{&output.query}};
    return target.assign(workers, worker, stats, [&](size_t row, size_t column, float* cell) {
      size_t head = row / grid.width;
      size_t channel = row % grid.width;
      size_t offset = head * spec.compact().width;
      if (channel >= spec.content()) {
        return inputs.left.read(offset + spec.rank + (channel - spec.content()), column, cell[0]);
      }
      size_t key = spec.projection_row(grid.kv_head(head), false, channel);
      return Line::across(inputs.kv, key).dot(Line::down(inputs.left, offset, column),
                                               spec.rank, cell[0]);
    });
  }

  Status output_gradient(const Readers& inputs, size_t workers, size_t worker, Metrics& stats) const {
    const auto& spec = basis.spec;
    const auto& grid = spec.grid;
    tensor::Destinations<1> target{{&output.output}};
    return target.assign(workers, worker, stats, [&](size_t row, size_t column, float* cell) {
      size_t head = column / grid.values;
      size_t channel = column % grid.values;
      size_t value = spec.projection_row(grid.kv_head(head), true, channel);
      return Line::across(inputs.kv, value).dot(Line::across(inputs.right, row, head * spec.rank),
                                                 spec.rank, cell[0]);
    });
  }

  Status shared_gradient(const Readers& inputs, size_t workers, size_t worker, Metrics& stats) const {
    const auto& spec = basis.spec;
    const auto& grid = spec.grid;
    tensor::Destinations<1> target{{&output.kv}};
    return target.assign(workers, worker, stats, [&](size_t row, size_t rank, float* cell) {
      size_t group = row / spec.group_rows();
      size_t local = row % spec.group_rows();
      dnn::Total sum;
      for (size_t i = 0; i < grid.group_size(); ++i) {
        size_t head = group * grid.group_size() + i;
        Status status;
        if (local < spec.content()) {
          size_t original_row = head * grid.width + local;
          size_t folded_row = head * spec.compact().width + rank;
          status = Line::across(inputs.query, original_row).accumulate(
              Line::across(inputs.left, folded_row), basis.query_width, sum);
        } else {
          size_t original_col = head * grid.values + (local - spec.content());
          size_t folded_col = head * spec.rank + rank;
          status = Line::down(inputs.output, 0, original_col).accumulate(
              Line::down(inputs.right, 0, folded_col), basis.output_width, sum);
        }
        if (status != Status::ok) {
          return status;
        }
      }
      return narrow(sum.value(), cell[0]);
    });
  }
};

using UnfoldGradientLaunch = tensor::Launch<UnfoldGradient>;

static_assert(sizeof(UnfoldGradientLaunch) == 600);

} // namespace aigpu::flash::latent
