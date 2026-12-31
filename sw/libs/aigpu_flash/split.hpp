// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "forward.hpp"

namespace aigpu::flash {

/// Parallelize one query over contiguous ranges of keys. Each task
/// writes an unnormalized FP64 numerator strip and a local normalizer.
/// The final output can therefore use any supported low precision
/// without round-tripping partials through that precision.
struct alignas(8) Partitions {
  Buffer records;
  Buffer numerators;
  uint32_t parts = 0;
  uint32_t reserved = 0;

  struct Size {
    size_t records;
    size_t numerators;
    size_t total;
  };

  static Status capacity(const Geometry& grid, uint32_t pieces, Size& output) {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    if (!pieces || pieces > grid.keys) {
      return Status::invalid_shape;
    }
    Size size;
    size_t count;
    size_t cells;
    if (!kernels::checked_mul(grid.query_rows(), pieces, count)
        || !kernels::checked_mul(count, sizeof(Record), size.records)
        || !kernels::checked_mul(count, grid.values, cells)
        || !kernels::checked_mul(cells, sizeof(double), size.numerators)
        || !kernels::checked_add(size.records, size.numerators, size.total)
        || size.total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    output = size;
    return Status::ok;
  }

  static Status bind(Buffer allocation, Geometry grid, uint32_t pieces, Partitions& result) {
    Size size;
    Status status = capacity(grid, pieces, size);
    if (status != Status::ok) {
      return status;
    }
    status = allocation.check(size.total, alignof(Record));
    if (status != Status::ok) {
      return status;
    }
    Partitions next;
    next.parts = pieces;
    status = allocation.subrange(0, size.records, next.records);
    if (status != Status::ok) {
      return status;
    }
    status = allocation.subrange(size.records, size.numerators, next.numerators);
    if (status == Status::ok) {
      result = next;
    }
    return status;
  }

  Status check(const Geometry& grid) const {
    if (reserved) {
      return Status::invalid_argument;
    }
    Size size;
    Status status = capacity(grid, parts, size);
    if (status != Status::ok) {
      return status;
    }
    status = records.check(size.records, alignof(Record));
    if (status != Status::ok) {
      return status;
    }
    status = numerators.check(size.numerators, alignof(double));
    if (status != Status::ok) {
      return status;
    }
    return records.region().overlaps(numerators.region()) ? Status::overlap : Status::ok;
  }

  bool overlaps(Region region) const {
    return records.region().overlaps(region) || numerators.region().overlaps(region);
  }

  size_t index(size_t row, size_t piece) const {
    return row * parts + piece;
  }

  size_t offset(const Geometry& grid, size_t row, size_t piece, size_t channel) const {
    return index(row, piece) * grid.values + channel;
  }

  Status range(const Geometry& grid, size_t part, Interval& result) const {
    return kernels::partition(grid.keys, parts, part, result);
  }
};

template <typename Source>
struct alignas(8) PartialForward {
  Source input;
  Partitions partition;

  size_t elements() const {
    return 0;
  }

  size_t strips() const {
    return kernels::ceil_div(input.rules.grid().values, tensor::chunk_width);
  }

  size_t tasks() const {
    return input.rules.grid().query_rows() * partition.parts * strips();
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || partition.overlaps(region);
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = partition.check(input.rules.grid());
    if (status != Status::ok) {
      return status;
    }
    if (input.overlaps(partition.records.region()) || input.overlaps(partition.numerators.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    Interval work;
    Status status = kernels::partition(tasks(), workers, worker, work);
    if (status != Status::ok || work.begin == work.end) {
      return status;
    }
    typename Source::Reader source;
    status = Source::Reader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    size_t loaded = SIZE_MAX;
    Row row;
    for (size_t task = work.begin; task < work.end; ++task) {
      size_t pair = task / strips();
      size_t index = pair / partition.parts;
      size_t first = task % strips() * tensor::chunk_width;
      if (index != loaded) {
        status = input.rules.select(index, row);
        if (status != Status::ok) {
          return status;
        }
        loaded = index;
      }
      status = evaluate(source, row, pair % partition.parts, first);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status evaluate(const typename Source::Reader& source, const Row& row, size_t part,
                  size_t first) const {
    const auto& grid = input.rules.grid();
    Interval keys;
    Status status = partition.range(grid, part, keys);
    if (status != Status::ok) {
      return status;
    }
    size_t count = kernels::minimum(tensor::chunk_width, grid.values - first);
    Accumulator accumulator;
    status = accumulator.accumulate(source, row, keys, {first, count});
    if (status != Status::ok) {
      return status;
    }
    size_t offset = partition.offset(grid, row.query.row, part, first);
    auto output = partition.numerators.as<double>();
    for (size_t lane = 0; lane < count; ++lane) {
      output[offset + lane] = accumulator.numerator(lane);
    }
    if (first == 0) {
      Record record = Record::begin(input.rules, row, keys);
      record.weights = accumulator.weights();
      size_t index = partition.index(row.query.row, part);
      partition.records.as<Record>()[index] = record;
    }
    return Status::ok;
  }
};

/// Partial records and numerators must remain immutable until the merge
/// completes. Processing pieces in increasing order gives a stable
/// reduction for a fixed partition count regardless of worker scheduling.
struct alignas(8) Combine {
  Rules rules;
  Partitions partition;
  Tensor output;
  Buffer state;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return rules.overlaps(region) || partition.overlaps(region)
        || output.overlaps(region) || state.region().overlaps(region);
  }

  Status check() const {
    Status status = rules.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& grid = rules.grid();
    status = partition.check(grid);
    if (status != Status::ok) {
      return status;
    }
    status = row_output(output, grid.query_rows(), grid.values);
    if (status != Status::ok) {
      return status;
    }
    status = records<Record>(state, grid.query_rows(), true);
    if (status != Status::ok) {
      return status;
    }
    if (rules.overlaps(partition.records.region()) || rules.overlaps(partition.numerators.region())
        || rules.overlaps(state.region()) || intersects(rules, output)
        || intersects(partition, output) || partition.overlaps(state.region())
        || output.overlaps(state.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval work;
    Status status = kernels::partition(output.chunks(), workers, worker, work);
    if (status != Status::ok || work.begin == work.end) {
      return status;
    }
    tensor::Writer writer;
    status = tensor::Writer::open(output, writer);
    if (status != Status::ok) {
      return status;
    }
    size_t loaded = SIZE_MAX;
    Row row;
    for (size_t task = work.begin; task < work.end; ++task) {
      Chunk chunk;
      status = output.chunk(task, chunk);
      if (status != Status::ok) {
        return status;
      }
      if (chunk.line != loaded) {
        status = rules.select(chunk.line, row);
        if (status != Status::ok) {
          return status;
        }
        loaded = chunk.line;
      }
      status = merge(row, chunk, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status merge(const Row& row, Chunk chunk, const tensor::Writer& writer, Metrics& metrics) const {
    auto numerators = partition.numerators.as<const double>();
    auto states = partition.records.as<const Record>();
    const auto& grid = rules.grid();
    Accumulator accumulator;
    for (size_t part = 0; part < partition.parts; ++part) {
      const auto& record = states[partition.index(chunk.line, part)];
      Interval keys;
      Status status = partition.range(grid, part, keys);
      if (status != Status::ok) {
        return status;
      }
      status = record.check(rules, row, keys);
      if (status != Status::ok) {
        return status;
      }
      size_t offset = partition.offset(grid, chunk.line, part, chunk.start);
      status = accumulator.merge(record.weights, numerators.slice(offset, chunk.count));
      if (status != Status::ok) {
        return status;
      }
    }
    float values[tensor::chunk_width];
    Status status = accumulator.normalize(chunk.count, values);
    if (status != Status::ok) {
      return status;
    }
    status = writer.store(chunk, {values, chunk.count}, metrics);
    if (status == Status::ok && !state.absent() && !chunk.start) {
      Record result = Record::begin(rules, row, {0, grid.keys});
      result.weights = accumulator.weights();
      state.as<Record>()[chunk.line] = result;
    }
    return status;
  }
};

template <typename Source>
inline Status decompose(const Forward<Source>& operation, Partitions scratch,
                        PartialForward<Source>& first, Combine& second) {
  Status status = operation.check();
  if (status != Status::ok) {
    return status;
  }
  PartialForward<Source> partial{operation.input, scratch};
  status = partial.check();
  if (status != Status::ok) {
    return status;
  }
  Combine merge{operation.input.rules, scratch, operation.output, operation.state};
  status = merge.check();
  if (status == Status::ok) {
    first = partial;
    second = merge;
  }
  return status;
}

using DensePartial = PartialForward<Dense>;
using PartialLaunch = tensor::Launch<DensePartial>;
using CombineLaunch = tensor::Launch<Combine>;

static_assert(sizeof(Partitions) == 40 && sizeof(PartialLaunch) == 632 && sizeof(CombineLaunch) == 520);

} // namespace aigpu::flash
