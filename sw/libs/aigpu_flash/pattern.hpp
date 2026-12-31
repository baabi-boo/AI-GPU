// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "mask.hpp"

#include <algorithm>
#include <new>
#include <stdexcept>
#include <utility>
#include <vector>

namespace aigpu::flash {

/// A row indexes one query block in one sharing group. Group order
/// is batch-major then head-major. Shared axes contribute a single slot.
struct Blocking {
  uint32_t rows = 0;
  uint32_t columns = 0;
  BlockScope scope = BlockScope::shared;

  size_t groups(const Geometry& grid) const {
    BlockPattern pattern;
    pattern.scope = scope;
    return pattern.slots(grid);
  }

  size_t rows_per_group(const Geometry& grid) const {
    return rows ? kernels::ceil_div(grid.queries, rows) : 0;
  }

  size_t column_count(const Geometry& grid) const {
    return columns ? kernels::ceil_div(grid.keys, columns) : 0;
  }

  size_t row_count(const Geometry& grid) const {
    return rows_per_group(grid) * groups(grid);
  }

  Status check(const Geometry& grid) const {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    if (!rows || !columns || !groups(grid)) {
      return Status::invalid_argument;
    }
    if (row_count(grid) >= PTRDIFF_MAX / sizeof(uint32_t)) {
      return Status::overflow;
    }
    return Status::ok;
  }

  size_t row(const Geometry& grid, Coordinate query) const {
    size_t group = 0;
    if (scope == BlockScope::batch) {
      group = query.batch;
    } else if (scope == BlockScope::head) {
      group = query.head;
    } else if (scope == BlockScope::batch_head) {
      group = query.batch * grid.heads + query.head;
    }
    return group * rows_per_group(grid) + query.token / rows;
  }

  /// Enumerate exactly the flattened query rows contributing to one
  /// CSR row. The last query block can be short.
  template <typename Visitor>
  Status visit(const Geometry& grid, size_t index, Visitor visitor) const {
    Status status = check(grid);
    if (status != Status::ok) {
      return status;
    }
    if (index >= row_count(grid)) {
      return Status::invalid_argument;
    }
    size_t group = index / rows_per_group(grid);
    size_t first = index % rows_per_group(grid) * rows;
    size_t count = kernels::minimum<size_t>(rows, grid.queries - first);
    size_t batch = scope == BlockScope::batch_head ? group / grid.heads
                 : scope == BlockScope::batch ? group : 0;
    size_t head = scope == BlockScope::batch_head ? group % grid.heads
                : scope == BlockScope::head ? group : 0;
    size_t batches = scope == BlockScope::batch || scope == BlockScope::batch_head
                   ? 1 : grid.batches;
    size_t heads = scope == BlockScope::head || scope == BlockScope::batch_head ? 1 : grid.heads;
    for (size_t b = 0; b < batches; ++b) {
      for (size_t h = 0; h < heads; ++h) {
        for (size_t t = 0; t < count; ++t) {
          status = visitor(grid.query_row({batch + b, first + t, head + h}));
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }
};

struct BlockRun {
  uint32_t row;
  uint32_t first;
  uint32_t count;
};

struct PatternLimits {
  size_t bytes = size_t(64) << 20;
  uint64_t work = uint64_t(1) << 30;
  size_t temporary_bytes = size_t(64) << 20;
};

/// Host owner of canonical block-CSR metadata. Pass the arrays to a
/// device separately and bind their device addresses before launch.
class Pattern {
public:
  /// Overlapping, adjacent and unordered input runs form a union.
  /// The work limit bounds the number of supplied runs.
  static Status build(Geometry grid, Blocking tile, Span<const BlockRun> runs, Pattern& output,
                      PatternLimits limits = {}) {
    Status status = tile.check(grid);
    if (status != Status::ok) {
      return status;
    }
    if (runs.size > limits.work || runs.size > PTRDIFF_MAX / sizeof(BlockRun)
        || runs.size > limits.temporary_bytes / sizeof(BlockRun)) {
      return Status::insufficient_storage;
    }
    if (runs.size) {
      status = runs.check(runs.size);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t i = 0; i < runs.size; ++i) {
      const BlockRun& run = runs[i];
      size_t columns = tile.column_count(grid);
      if (run.row >= tile.row_count(grid) || !run.count || run.first >= columns
          || run.count > columns - run.first) {
        return Status::invalid_shape;
      }
    }
    return construct(grid, tile, output, limits, [&](Pattern& target, size_t capacity) {
      std::vector<BlockRun> sorted;
      if (runs.size) {
        sorted.assign(runs.data, runs.data + runs.size);
      }
      std::sort(sorted.begin(), sorted.end(), [](BlockRun left, BlockRun right) {
        return left.row == right.row ? left.first < right.first : left.row < right.row;
      });
      size_t cursor = 0;
      for (size_t index = 0; index < tile.row_count(grid); ++index) {
        size_t column = 0;
        while (cursor < sorted.size() && sorted[cursor].row == index) {
          const auto& run = sorted[cursor++];
          column = kernels::maximum<size_t>(column, run.first);
          size_t stop = run.first + run.count;
          if (column < stop && stop - column > capacity - target.columns_.size()) {
            return Status::insufficient_storage;
          }
          while (column < stop) {
            target.columns_.push_back(static_cast<uint32_t>(column++));
          }
        }
        target.finish_row();
      }
      return Status::ok;
    });
  }

  /// Drop a block iff every query sharing it masks every column in the
  /// block. Retain the original token mask and lengths for exact results.
  /// The work limit bounds the dense pair count, including padded rows.
  static Status compress(const Batch& batch, const Mask& mask, Blocking tile, Pattern& output,
                         PatternLimits limits = {}) {
    Status status = batch.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& grid = batch.grid;
    status = tile.check(grid);
    if (status != Status::ok) {
      return status;
    }
    status = mask.check(grid);
    if (status != Status::ok || !mask.blocks.absent()) {
      return status != Status::ok ? status : Status::invalid_argument;
    }
    if (static_cast<uint64_t>(grid.query_rows()) * grid.keys > limits.work
        || tile.column_count(grid) > limits.temporary_bytes) {
      return Status::insufficient_storage;
    }
    return construct(grid, tile, output, limits, [&](Pattern& target, size_t capacity) {
      std::vector<uint8_t> keep(tile.column_count(grid));
      for (size_t index = 0; index < tile.row_count(grid); ++index) {
        std::fill(keep.begin(), keep.end(), 0);
        Status step = tile.visit(grid, index, [&](size_t row) {
          Query query;
          Status value = batch.query(row, query);
          if (value != Status::ok) {
            return value;
          }
          Visibility visibility;
          value = mask.select(grid, query, visibility);
          if (value != Status::ok) {
            return value;
          }
          return visibility.visit({0, grid.keys}, [&](size_t key) {
            keep[key / tile.columns] = 1;
            return Status::ok;
          });
        });
        if (step != Status::ok) {
          return step;
        }
        for (size_t column = 0; column < keep.size(); ++column) {
          if (keep[column]) {
            if (target.columns_.size() == capacity) {
              return Status::insufficient_storage;
            }
            target.columns_.push_back(static_cast<uint32_t>(column));
          }
        }
        target.finish_row();
      }
      return Status::ok;
    });
  }

  const std::vector<uint32_t>& offsets() const {
    return offsets_;
  }

  const std::vector<uint32_t>& columns() const {
    return columns_;
  }

  size_t bytes() const {
    return (offsets_.size() + columns_.size()) * sizeof(uint32_t);
  }

  Status bind(Buffer offsets, Buffer columns, BlockPattern& output) const {
    if (offsets_.empty()) {
      return Status::incomplete;
    }
    BlockPattern result = descriptor(offsets, columns);
    Status status = result.check(grid_);
    if (status == Status::ok) {
      output = result;
    }
    return status;
  }

  BlockPattern view() const & {
    if (offsets_.empty()) {
      // An absent descriptor would silently enable all blocks.
      BlockPattern invalid;
      invalid.reserved[0] = 1;
      return invalid;
    }
    return descriptor(address(offsets_), address(columns_));
  }

  BlockPattern view() const && = delete;

private:
  Geometry grid_;
  Blocking tile_;
  std::vector<uint32_t> offsets_;
  std::vector<uint32_t> columns_;

  void finish_row() {
    offsets_.push_back(static_cast<uint32_t>(columns_.size()));
  }

  static Buffer address(const std::vector<uint32_t>& vector) {
    if (vector.empty()) {
      return {};
    }
    return {reinterpret_cast<uintptr_t>(vector.data()), vector.size() * sizeof(uint32_t)};
  }

  BlockPattern descriptor(Buffer offsets, Buffer columns) const {
    return {offsets, columns, tile_.rows, tile_.columns, static_cast<uint32_t>(columns_.size()),
            tile_.scope};
  }

  template <typename Builder>
  static Status construct(const Geometry& grid, Blocking tile, Pattern& output,
                          PatternLimits limits, Builder builder) {
    size_t words = kernels::minimum<size_t>(limits.bytes, PTRDIFF_MAX) / sizeof(uint32_t);
    size_t length = tile.row_count(grid) + 1;
    if (words < length) {
      return Status::insufficient_storage;
    }
    size_t capacity = kernels::minimum<size_t>(words - length, UINT32_MAX);
    Pattern next;
    next.grid_ = grid;
    next.tile_ = tile;
    try {
      next.offsets_.reserve(length);
      next.finish_row();
      Status status = builder(next, capacity);
      if (status != Status::ok) {
        return status;
      }
    } catch (const std::bad_alloc&) {
      return Status::insufficient_storage;
    } catch (const std::length_error&) {
      return Status::insufficient_storage;
    }
    Status status = next.view().validate(grid);
    if (status == Status::ok) {
      output = std::move(next);
    }
    return status;
  }
};

} // namespace aigpu::flash
