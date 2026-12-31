// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "project.hpp"

namespace aigpu::flash::latent {

/// Recover dense head vectors in either of two bases. With a projection
/// matrix the output matches ordinary grouped K and V. Without one the
/// output has a single KV head, K = [latent | position] and V = latent.
/// The latter is useful for a compact training tape.
struct alignas(8) Materialize {
  Contract spec;
  Buffer limits;
  Cache source;
  Tensor projection;
  paged::Pair output;

  bool expanded() const {
    return !projection.absent();
  }

  Geometry geometry() const {
    return expanded() ? spec.grid : spec.compact();
  }

  size_t elements() const {
    return output.elements();
  }

  size_t tasks() const {
    return kernels::maximum(output.keys.chunks(), output.values.chunks());
  }

  bool overlaps(Region region) const {
    return source.overlaps(region) || projection.overlaps(region)
        || limits.region().overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    status = records<Sequence>(limits, spec.grid.batches, true);
    if (status != Status::ok) {
      return status;
    }
    status = source.check(spec.storage());
    if (status != Status::ok) {
      return status;
    }
    if (expanded()) {
      status = spec.weights(projection);
      if (status != Status::ok) {
        return status;
      }
    }
    Geometry target = geometry();
    status = output.check(target.kv_rows(), target.width, target.values, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(limits.region()) || intersects(output, projection)
        || intersects(source, output.keys) || intersects(source, output.values)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    ProjectionReader weights;
    if (expanded()) {
      Status status = ProjectionReader::open(spec, projection, weights);
      if (status != Status::ok) {
        return status;
      }
    }
    tensor::Reader latent;
    Status status = tensor::Reader::open(source.latent, latent);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader positional;
    status = tensor::Reader::open(source.positions, positional);
    if (status != Status::ok) {
      return status;
    }
    Batch batch{geometry(), limits};
    size_t suffix = expanded() ? spec.content() : spec.rank;
    for (size_t kind = 0; kind < 2; ++kind) {
      bool value = kind != 0;
      tensor::Destinations<1> out{{&output.member(!value)}};
      size_t previous = SIZE_MAX;
      size_t physical = SIZE_MAX;
      Coordinate index{};
      status = out.assign(workers, worker, metrics, [&](size_t row, size_t column, float* cell) {
        if (row != previous) {
          index = batch.grid.kv(row);
          Sequence sequence;
          Status step = batch.get(index.batch, sequence);
          if (step != Status::ok) {
            return step;
          }
          physical = SIZE_MAX;
          if (index.token < sequence.keys) {
            step = source.resolve(batch.grid, index.batch, sequence.keys, index.token, physical);
            if (step != Status::ok) {
              return step;
            }
          }
          previous = row;
        }
        if (physical == SIZE_MAX) {
          cell[0] = 0;
          return Status::ok;
        }
        if (!value && column >= suffix) {
          return positional.read(physical, column - suffix, cell[0]);
        }
        if (!expanded()) {
          return latent.read(physical, column, cell[0]);
        }
        return weights.expand(index.head, value, latent, physical, column, cell[0]);
      });
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using MaterializeLaunch = tensor::Launch<Materialize>;

static_assert(sizeof(MaterializeLaunch) == 496);

} // namespace aigpu::flash::latent
