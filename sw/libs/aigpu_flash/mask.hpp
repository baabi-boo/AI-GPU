// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "geometry.hpp"

namespace aigpu::flash {

/// A sink prefix and a disjoint sliding interval in sequence-local
/// coordinates. Both are clipped to the right boundary and key length.
struct Windows {
  size_t sinks = 0;
  Interval local{};

  bool contains(size_t key) const {
    return key < sinks || (key >= local.begin && key < local.end);
  }
};

struct Window {
  uint32_t left = UINT32_MAX;
  uint32_t right = UINT32_MAX;
  uint32_t sinks = 0;
  uint32_t reserved = 0;

  static Window causal(uint32_t history = UINT32_MAX, uint32_t sinks = 0) {
    return {history, 0, sinks};
  }

  Status check(const Geometry& grid) const {
    return !reserved && sinks <= grid.keys ? Status::ok : Status::invalid_argument;
  }

  Windows ranges(const Query& query) const {
    if (!query.active()) {
      return {};
    }
    uint64_t q = query.position;
    uint64_t origin = query.sequence.key_origin;
    uint64_t lo = q > left ? q - left : 0;
    uint64_t hi = q + right + 1;
    size_t stop = hi <= origin ? 0 : static_cast<size_t>(
        kernels::minimum<uint64_t>(query.sequence.keys, hi - origin));
    size_t first = lo <= origin ? 0 : static_cast<size_t>(lo - origin);
    size_t prefix = kernels::minimum<size_t>(sinks, stop);
    first = kernels::maximum(first, prefix);
    return {prefix, {kernels::minimum(first, stop), stop}};
  }
};

enum class BlockScope : uint8_t { shared, batch, head, batch_head };

/// A single verified row of a block-CSR mask. Column indices are sorted,
/// without duplicates, and refer to logical key blocks before paging.
class SparseRow {
public:
  bool contains(size_t key) const {
    if (!width_) {
      return true;
    }
    size_t target = key / width_;
    size_t first = lower_bound(target);
    return first < columns_.size && columns_[first] == target;
  }

  template <typename Visitor>
  Status visit(Interval range, Visitor visitor) const {
    if (range.begin >= range.end) {
      return Status::ok;
    }
    if (!width_) {
      return visitor(range);
    }
    size_t end = kernels::ceil_div(range.end, width_);
    size_t index = lower_bound(range.begin / width_);
    while (index < columns_.size && columns_[index] < end) {
      size_t first = columns_[index] * width_;
      ++index;
      // Contiguous blocks form one run even across a sparse boundary.
      while (index < columns_.size && columns_[index] < end
             && columns_[index] == columns_[index - 1] + 1) {
        ++index;
      }
      size_t block = columns_[index - 1];
      size_t stop = block + 1 == end ? range.end : (block + 1) * width_;
      Status status = visitor(Interval{kernels::maximum(first, range.begin), stop});
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Span<const uint32_t> columns_;
  size_t width_ = 0;

  size_t lower_bound(size_t target) const {
    size_t lo = 0;
    size_t hi = columns_.size;
    while (lo < hi) {
      size_t probe = lo + (hi - lo) / 2;
      if (columns_[probe] < target) {
        lo = probe + 1;
      } else {
        hi = probe;
      }
    }
    return lo;
  }

  friend struct BlockPattern;
};

struct alignas(8) BlockPattern {
  Buffer offsets;
  Buffer columns;
  uint32_t query_block = 0;
  uint32_t key_block = 0;
  uint32_t entries = 0;
  BlockScope scope = BlockScope::shared;
  uint8_t reserved[3]{};

  bool absent() const {
    return offsets.absent() && columns.absent() && !query_block && !key_block
        && !entries && scope == BlockScope::shared && !reserved[0] && !reserved[1] && !reserved[2];
  }

  bool overlaps(Region region) const {
    return offsets.region().overlaps(region) || columns.region().overlaps(region);
  }

  size_t slots(const Geometry& grid) const {
    switch (scope) {
    case BlockScope::shared:
      return 1;
    case BlockScope::batch:
      return grid.batches;
    case BlockScope::head:
      return grid.heads;
    case BlockScope::batch_head:
      return static_cast<size_t>(grid.batches) * grid.heads;
    default:
      return 0;
    }
  }

  size_t table_rows(const Geometry& grid) const {
    return query_block ? slots(grid) * kernels::ceil_div(grid.queries, query_block) : 0;
  }

  Status check(const Geometry& grid) const {
    if (absent()) {
      return Status::ok;
    }
    if (reserved[0] || reserved[1] || reserved[2] || !key_block || !query_block || !slots(grid)) {
      return Status::invalid_argument;
    }
    size_t length;
    if (!kernels::checked_add(table_rows(grid), 1, length)) {
      return Status::overflow;
    }
    Status status = records<uint32_t>(offsets, length);
    if (status != Status::ok) {
      return status;
    }
    if (!entries) {
      return columns.absent() ? Status::ok : Status::invalid_argument;
    }
    status = records<uint32_t>(columns, entries);
    if (status != Status::ok) {
      return status;
    }
    return columns.region().overlaps(offsets.region()) ? Status::overlap : Status::ok;
  }

  Status select(const Geometry& grid, Coordinate query, SparseRow& result) const {
    if (absent()) {
      result = {};
      return Status::ok;
    }
    if (query.batch >= grid.batches || query.head >= grid.heads || query.token >= grid.queries) {
      return Status::invalid_argument;
    }
    size_t slot;
    switch (scope) {
    case BlockScope::shared:
      slot = 0;
      break;
    case BlockScope::batch:
      slot = query.batch;
      break;
    case BlockScope::head:
      slot = query.head;
      break;
    case BlockScope::batch_head:
      slot = query.batch * grid.heads + query.head;
      break;
    default:
      return Status::unsupported;
    }
    size_t index = slot * kernels::ceil_div(grid.queries, query_block) + query.token / query_block;
    return row(grid, index, result);
  }

  Status validate(const Geometry& grid) const {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    status = check(grid);
    if (status != Status::ok || absent()) {
      return status;
    }
    size_t count = table_rows(grid);
    for (size_t index = 0; index < count; ++index) {
      SparseRow selected;
      status = row(grid, index, selected);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status row(const Geometry& grid, size_t index, SparseRow& result) const {
    auto rows = offsets.as<const uint32_t>();
    size_t first = rows[index];
    size_t stop = rows[index + 1];
    if (first > stop || stop > entries || (!index && first)
        || (index + 1 == table_rows(grid) && stop != entries)) {
      return Status::malformed;
    }
    SparseRow row;
    row.width_ = key_block;
    if (first != stop) {
      row.columns_ = columns.as<const uint32_t>().slice(first, stop - first);
      size_t limit = kernels::ceil_div(grid.keys, key_block);
      for (size_t i = 0; i < row.columns_.size; ++i) {
        if (row.columns_[i] >= limit || (i && row.columns_[i] <= row.columns_[i - 1])) {
          return Status::malformed;
        }
      }
    }
    result = row;
    return Status::ok;
  }
};

class Visibility {
public:
  bool includes(size_t key) const {
    return windows_.contains(key) && selected_.includes(key) && blocks_.contains(key);
  }

  template <typename Visitor>
  Status visit(Interval keys, Visitor visitor) const {
    Interval allowed{kernels::maximum(keys.begin, selected_.begin()),
                     kernels::minimum(keys.end, selected_.end())};
    if (allowed.begin >= allowed.end) {
      return Status::ok;
    }
    auto run = [&](Interval interval) {
      for (size_t i = interval.begin; i < interval.end; ++i) {
        if (selected_.includes(i)) {
          Status status = visitor(i);
          if (status != Status::ok) {
            return status;
          }
        }
      }
      return Status::ok;
    };
    Status status = blocks_.visit(
        {allowed.begin, kernels::minimum(allowed.end, windows_.sinks)}, run);
    if (status != Status::ok) {
      return status;
    }
    return blocks_.visit(
        {kernels::maximum(allowed.begin, windows_.local.begin),
         kernels::minimum(allowed.end, windows_.local.end)}, run);
  }

private:
  Windows windows_;
  SparseRow blocks_;
  dnn::Selection selected_;
  friend struct Mask;
};

/// Intersect every constraint. A sink bypasses the left distance only.
/// A bitmap bit always addresses a logical key in the current batch slot.
struct alignas(8) Mask {
  Window window;
  BlockPattern blocks;
  dnn::Domain columns;

  Status check(const Geometry& grid) const {
    Status status = window.check(grid);
    if (status != Status::ok) {
      return status;
    }
    status = blocks.check(grid);
    return status == Status::ok ? columns.check(grid.query_rows(), grid.keys) : status;
  }

  bool overlaps(Region region) const {
    return blocks.overlaps(region) || columns.overlaps(region);
  }

  Status select(const Geometry& grid, const Query& query, Visibility& result) const {
    Visibility selection;
    selection.windows_ = window.ranges(query);
    Status status = blocks.select(grid, query.index, selection.blocks_);
    if (status != Status::ok) {
      return status;
    }
    status = columns.select(query.row, grid.keys, selection.selected_);
    if (status == Status::ok) {
      result = selection;
    }
    return status;
  }
};

/// Inverted dropout is applied to probabilities after normalizing over
/// all visible keys. Replay the same keep decisions during differentiation.
struct alignas(8) Dropout {
  dnn::Domain keep;
  float multiplier = 1;
  uint32_t reserved = 0;

  Status check(const Geometry& grid) const {
    if (!kernels::finite(multiplier)) {
      return Status::nonfinite;
    }
    if (reserved || multiplier < 1 || (keep.absent() && multiplier != 1)) {
      return Status::invalid_argument;
    }
    return keep.check(grid.query_rows(), grid.keys);
  }
};

static_assert(sizeof(Window) == 16 && sizeof(BlockPattern) == 48);
static_assert(sizeof(Mask) == 104 && sizeof(Dropout) == 48);

} // namespace aigpu::flash
