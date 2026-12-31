// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "table.hpp"
#include "../split.hpp"

namespace aigpu::flash::paged {

/// Paired tensors with independent encodings and widths, addressed by
/// the same head row index. A cache is always row-major so copying one
/// row preserves every block exponent and packed tail bit.
struct alignas(8) Pair {
  Tensor keys;
  Tensor values;

  bool absent() const {
    return keys.absent() && values.absent();
  }

  Status check(size_t rows, size_t width, size_t channels, Access access,
               bool contiguous = true) const {
    if (contiguous && (keys.layout != Layout::row_major || values.layout != Layout::row_major)) {
      return Status::invalid_layout;
    }
    Status status = require_shape(keys, rows, width, access);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(values, rows, channels, access);
    if (status != Status::ok) {
      return status;
    }
    if (access == Access::writable && keys.overlaps(values)) {
      return Status::overlap;
    }
    size_t elements;
    if (!kernels::checked_add(keys.elements(), values.elements(), elements)) {
      return Status::overflow;
    }
    return Status::ok;
  }

  Status check(const Geometry& grid, Pool pool, Access access = Access::input) const {
    Status status = pool.check(grid);
    if (status != Status::ok) {
      return status;
    }
    return check(pool.rows(), grid.width, grid.values, access);
  }

  size_t elements() const {
    return keys.elements() + values.elements();
  }

  bool overlaps(Region region) const {
    return keys.overlaps(region) || values.overlaps(region);
  }

  bool overlaps(const Pair& other) const {
    return intersects(*this, other.keys) || intersects(*this, other.values);
  }

  const Tensor& member(bool key) const {
    return key ? keys : values;
  }

  Pair input() const {
    Pair result = *this;
    result.keys.access = result.values.access = Access::input;
    return result;
  }
};

/// A read-only pool view. The lengths and positions are in the rules,
/// while the table governs the physical layout of the retained KV data.
struct alignas(8) Source {
  Rules rules;
  Table table;
  Tensor queries;
  Pair cache;

  Status check() const {
    Status status = rules.check();
    if (status != Status::ok) {
      return status;
    }
    status = table.check(rules.grid());
    if (status != Status::ok) {
      return status;
    }
    status = rules.grid().check_query(queries);
    if (status != Status::ok) {
      return status;
    }
    return cache.check(rules.grid(), table.pool);
  }

  bool overlaps(Region region) const {
    return rules.overlaps(region) || table.overlaps(region)
        || queries.overlaps(region) || cache.overlaps(region);
  }

  class Reader {
  public:
    static Status open(const Source& spec, Reader& result) {
      Status status = spec.check();
      if (status != Status::ok) {
        return status;
      }
      Reader reader;
      reader.table_ = &spec.table;
      status = Features::open(spec.rules, spec.queries, spec.cache.keys, spec.cache.values,
                              reader.features_);
      if (status == Status::ok) {
        result = reader;
      }
      return status;
    }

    static Status open(const Source&&, Reader&) = delete;

    Status score(const Row& row, size_t key, Score& output) const {
      size_t physical;
      Status status = resolve(row.query, key, physical);
      if (status != Status::ok) {
        return status;
      }
      return features_.score(row, key, physical, output);
    }

    Status value(const Query& query, size_t key, size_t channel, double& output) const {
      size_t physical;
      Status status = resolve(query, key, physical);
      return status == Status::ok ? features_.value(physical, channel, output) : status;
    }

  private:
    const Table* table_ = nullptr;
    Features features_;

    Status resolve(const Query& query, size_t key, size_t& result) const {
      return table_ ? table_->row(query, key, result) : Status::invalid_argument;
    }
  };
};

/// Resolve a logical row once per strip, including for head-major batches.
/// Padding has zero output and never reads a physical cache slot.
struct alignas(8) Gather {
  Batch batch;
  Table table;
  Pair cache;
  Pair output;

  Status check() const {
    Status status = Validate{batch, table}.check();
    if (status != Status::ok) {
      return status;
    }
    const Geometry& grid = batch.grid;
    status = cache.check(grid, table.pool);
    if (status != Status::ok) {
      return status;
    }
    status = output.check(grid.kv_rows(), grid.width, grid.values, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(cache) || output.overlaps(batch.limits.region())
        || intersects(table, output.keys) || intersects(table, output.values)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  size_t elements() const {
    return output.elements();
  }

  size_t tasks() const {
    return output.keys.chunks() + output.values.chunks();
  }

  bool overlaps(Region region) const {
    return batch.overlaps(region) || table.overlaps(region)
        || cache.overlaps(region) || output.overlaps(region);
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval tasks_for_worker;
    Status status = kernels::partition(tasks(), workers, worker, tasks_for_worker);
    if (status != Status::ok || tasks_for_worker.begin == tasks_for_worker.end) {
      return status;
    }
    size_t boundary = output.keys.chunks();
    if (tasks_for_worker.begin < boundary) {
      Interval keys{tasks_for_worker.begin, kernels::minimum(tasks_for_worker.end, boundary)};
      status = copy(cache.keys, output.keys, keys, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    if (tasks_for_worker.end > boundary) {
      Interval values{kernels::maximum(tasks_for_worker.begin, boundary) - boundary,
                      tasks_for_worker.end - boundary};
      return copy(cache.values, output.values, values, metrics);
    }
    return Status::ok;
  }

private:
  Status copy(const Tensor& input, const Tensor& destination, Interval strips, Metrics& metrics) const {
    tensor::Reader reader;
    Status status = tensor::Reader::open(input, reader);
    if (status != Status::ok) {
      return status;
    }
    tensor::Writer writer;
    status = tensor::Writer::open(destination, writer);
    if (status != Status::ok) {
      return status;
    }
    size_t previous = SIZE_MAX;
    size_t physical = SIZE_MAX;
    for (size_t index = strips.begin; index < strips.end; ++index) {
      Chunk chunk;
      status = destination.chunk(index, chunk);
      if (status != Status::ok) {
        return status;
      }
      if (previous != chunk.line) {
        status = resolve(chunk.line, physical);
        if (status != Status::ok) {
          return status;
        }
        previous = chunk.line;
      }
      float data[tensor::chunk_width]{};
      if (physical != SIZE_MAX) {
        for (size_t i = 0; i < chunk.count; ++i) {
          status = reader.read(physical, chunk.start + i, data[i]);
          if (status != Status::ok) {
            return status;
          }
        }
      }
      status = writer.store(chunk, {data, chunk.count}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status resolve(size_t row, size_t& result) const {
    Coordinate coordinate = batch.grid.kv(row);
    Sequence sequence;
    Status status = batch.get(coordinate.batch, sequence);
    if (status != Status::ok) {
      return status;
    }
    if (coordinate.token >= sequence.keys) {
      result = SIZE_MAX;
      return Status::ok;
    }
    Mapping mapping;
    status = table.select(coordinate.batch, sequence.keys, mapping);
    if (status != Status::ok) {
      return status;
    }
    return mapping.row(coordinate.token, coordinate.head, result);
  }
};

using PagedAttention = Forward<Source>;
using PagedPartial = PartialForward<Source>;
using AttentionLaunch = tensor::Launch<PagedAttention>;
using PartialLaunch = tensor::Launch<PagedPartial>;
using GatherLaunch = tensor::Launch<Gather>;

static_assert(sizeof(Pair) == 128);
static_assert(sizeof(AttentionLaunch) == 752 && sizeof(PartialLaunch) == 712);
static_assert(sizeof(GatherLaunch) == 424);

} // namespace aigpu::flash::paged
