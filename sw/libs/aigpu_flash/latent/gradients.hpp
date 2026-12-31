// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "project.hpp"
#include "reverse_index.hpp"

namespace aigpu::flash::latent {

/// The two projections share a parameter tensor. One half receives
/// d( Wk^T Q ) and the other receives d( Wv H ). Each group reduction
/// includes every query head that shared those parameters.
struct alignas(8) WeightGradient {
  Contract spec;
  Buffer limits;
  Tensor queries;
  Tensor hidden;
  Tensor d_absorbed;
  Tensor upstream;
  Tensor output;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return limits.region().overlaps(region) || queries.overlaps(region)
        || hidden.overlaps(region) || d_absorbed.overlaps(region)
        || upstream.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = spec.weights(output, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    status = records<Sequence>(limits, spec.grid.batches, true);
    if (status != Status::ok) {
      return status;
    }
    status = spec.grid.check_query(queries);
    if (status != Status::ok) {
      return status;
    }
    status = spec.grid.check_output(upstream);
    if (status != Status::ok) {
      return status;
    }
    auto compact = spec.compact();
    status = compact.check_output(hidden);
    if (status != Status::ok) {
      return status;
    }
    status = compact.check_query(d_absorbed);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(limits.region()) || output.overlaps(queries)
        || output.overlaps(hidden) || output.overlaps(d_absorbed) || output.overlaps(upstream)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    tensor::Reader q;
    tensor::Reader h;
    tensor::Reader da;
    tensor::Reader dy;
    Status status = tensor::Reader::open(queries, q);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(hidden, h);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(d_absorbed, da);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(upstream, dy);
    if (status != Status::ok) {
      return status;
    }
    Batch batch{spec.grid, limits};
    tensor::Destinations<1> destination{{&output}};
    return destination.assign(workers, worker, metrics, [&](size_t row, size_t rank, float* cell) {
      size_t first = row / spec.group_rows() * spec.grid.group_size();
      size_t within = row % spec.group_rows();
      bool value = within >= spec.content();
      size_t channel = value ? within - spec.content() : within;
      const auto& expanded = value ? dy : q;
      const auto& compressed = value ? h : da;
      dnn::Total sum;
      for (size_t b = 0; b < spec.grid.batches; ++b) {
        Sequence sequence;
        Status step = batch.get(b, sequence);
        if (step != Status::ok) {
          return step;
        }
        for (size_t token = 0; token < sequence.queries; ++token) {
          for (size_t i = 0; i < spec.grid.group_size(); ++i) {
            size_t query = spec.grid.query_row({b, token, first + i});
            float x;
            step = expanded.read(query, channel, x);
            if (step != Status::ok) {
              return step;
            }
            float y;
            step = compressed.read(query, rank, y);
            if (step != Status::ok) {
              return step;
            }
            sum.add(static_cast<double>(x) * y);
          }
        }
      }
      return narrow(sum.value(), cell[0]);
    });
  }
};

/// Materializing compact attention uses each latent twice. Add both
/// derivatives before reducing references to a shared physical slot.
/// Position gradients come only from the suffix of the compact keys.
struct alignas(8) CacheGradient {
  Contract spec;
  Buffer limits;
  paged::Table table;
  ReverseIndex reverse;
  paged::Pair logical;
  paged::Pair output;

  bool paged() const {
    return table.epoch != 0;
  }

  Batch storage() const {
    return {spec.storage(), limits};
  }

  size_t tasks() const {
    size_t cells = kernels::maximum(output.keys.chunks(), output.values.chunks());
    return paged() ? kernels::maximum<size_t>(cells, table.pool.pages) : cells;
  }

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return limits.region().overlaps(region) || table.overlaps(region) || reverse.overlaps(region)
        || logical.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    Batch batch = storage();
    status = batch.check();
    if (status != Status::ok) {
      return status;
    }
    auto compact = spec.compact();
    status = logical.check(spec.tokens(), compact.width, compact.values, Access::input, false);
    if (status != Status::ok) {
      return status;
    }
    Cache destination{output.keys, output.values, table};
    status = destination.check(batch.grid);
    if (status != Status::ok) {
      return status;
    }
    if (paged()) {
      status = reverse.check(batch, table);
      if (status != Status::ok) {
        return status;
      }
    } else if (!reverse.absent()) {
      return Status::invalid_argument;
    }
    status = output.check(destination.rows(batch.grid), spec.rank, spec.rotary, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(logical) || output.overlaps(limits.region())
        || intersects(table, output.keys) || intersects(table, output.values)
        || intersects(reverse, output.keys) || intersects(reverse, output.values)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Batch batch = storage();
    if (paged()) {
      Status status = reverse.validate(batch, table, workers, worker);
      if (status != Status::ok) {
        return status;
      }
    }
    tensor::Reader keys;
    Status status = tensor::Reader::open(logical.keys, keys);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader values;
    status = tensor::Reader::open(logical.values, values);
    if (status != Status::ok) {
      return status;
    }
    for (size_t kind = 0; kind < 2; ++kind) {
      bool positional = kind != 0;
      tensor::Destinations<1> out{{&output.member(!positional)}};
      status = out.assign(workers, worker, metrics, [&](size_t slot, size_t column, float* cell) {
        dnn::Total sum;
        Status step = visit(batch, slot, [&](size_t row) {
          float part;
          Status read = keys.read(row, positional ? spec.rank + column : column, part);
          if (read != Status::ok) {
            return read;
          }
          sum.add(part);
          if (!positional) {
            read = values.read(row, column, part);
            if (read != Status::ok) {
              return read;
            }
            sum.add(part);
          }
          return Status::ok;
        });
        return step == Status::ok ? narrow(sum.value(), cell[0]) : step;
      });
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  template <typename Visitor>
  Status visit(Batch batch, size_t slot, Visitor visitor) const {
    if (paged()) {
      return reverse.visit_checked(batch, table, slot, visitor);
    }
    Sequence sequence;
    Status status = batch.get(slot / spec.grid.keys, sequence);
    if (status != Status::ok) {
      return status;
    }
    return slot % spec.grid.keys < sequence.keys ? visitor(slot) : Status::ok;
  }
};

using WeightGradientLaunch = tensor::Launch<WeightGradient>;
using CacheGradientLaunch = tensor::Launch<CacheGradient>;

static_assert(sizeof(WeightGradientLaunch) == 416 && sizeof(CacheGradientLaunch) == 480);

} // namespace aigpu::flash::latent
