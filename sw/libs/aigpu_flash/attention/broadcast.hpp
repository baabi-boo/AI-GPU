// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../geometry.hpp"

namespace aigpu::flash {

/// Physical score-row projections. Each selected axis preserves its
/// extent and relative order. An omitted axis broadcasts one value.
/// Keys always vary, independently of the chosen row projection.
struct Broadcast {
  static constexpr uint32_t query = 1;
  static constexpr uint32_t head = 2;
  static constexpr uint32_t batch = 4;
  static constexpr uint32_t all = query | head | batch;

  uint32_t axes = 0;

  bool valid() const {
    return axes <= all;
  }

  size_t rows(const Geometry& grid) const {
    if (!valid()) {
      return 0;
    }
    size_t slots = axes & batch ? grid.batches : 1;
    size_t queries = axes & query ? grid.queries : 1;
    size_t channels = axes & head ? grid.heads : 1;
    return slots * queries * channels;
  }

  /// Use with checked geometry and in-range coordinates.
  size_t row(const Geometry& grid, Coordinate index) const {
    size_t offset = axes & batch ? index.batch : 0;
    if (grid.order == Order::token_major) {
      if (axes & query) {
        offset = offset * grid.queries + index.token;
      }
      if (axes & head) {
        offset = offset * grid.heads + index.head;
      }
    } else {
      if (axes & head) {
        offset = offset * grid.heads + index.head;
      }
      if (axes & query) {
        offset = offset * grid.queries + index.token;
      }
    }
    return offset;
  }

  struct Group {
    Interval batches;
    Interval queries;
    Interval heads;

    size_t size() const {
      return (batches.end - batches.begin) * (queries.end - queries.begin) * (heads.end - heads.begin);
    }
  };

  /// Invert the row projection into a rectangular region of contributing
  /// queries. The work to reduce a broadcast gradient remains linear in
  /// the full score volume even with mixed singleton axes.
  Status group(const Geometry& grid, size_t index, Group& result) const {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    if (index >= rows(grid)) {
      return Status::invalid_argument;
    }
    Group group;
    if (grid.order == Order::token_major) {
      group.heads = take(index, head, grid.heads);
      group.queries = take(index, query, grid.queries);
    } else {
      group.queries = take(index, query, grid.queries);
      group.heads = take(index, head, grid.heads);
    }
    group.batches = take(index, batch, grid.batches);
    result = group;
    return Status::ok;
  }

  template <typename Visitor>
  Status visit(const Geometry& grid, size_t index, Visitor visitor) const {
    Group block;
    Status status = group(grid, index, block);
    if (status != Status::ok) {
      return status;
    }
    for (size_t b = block.batches.begin; b < block.batches.end; ++b) {
      for (size_t t = block.queries.begin; t < block.queries.end; ++t) {
        for (size_t h = block.heads.begin; h < block.heads.end; ++h) {
          status = visitor(grid.query_row({b, t, h}));
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }

private:
  Interval take(size_t& index, uint32_t axis, size_t count) const {
    if (!(axes & axis)) {
      return {0, count};
    }
    size_t selected = index % count;
    index /= count;
    return {selected, selected + 1};
  }
};

enum class BiasScope : uint8_t {
  entry,
  head,
  shared,
  query,
  batch,
  head_query,
  batch_query,
  batch_head
};

inline Broadcast projection(BiasScope scope) {
  switch (scope) {
  case BiasScope::entry:
    return {Broadcast::all};
  case BiasScope::head:
    return {Broadcast::head};
  case BiasScope::shared:
    return {};
  case BiasScope::query:
    return {Broadcast::query};
  case BiasScope::batch:
    return {Broadcast::batch};
  case BiasScope::head_query:
    return {Broadcast::head | Broadcast::query};
  case BiasScope::batch_query:
    return {Broadcast::batch | Broadcast::query};
  case BiasScope::batch_head:
    return {Broadcast::batch | Broadcast::head};
  default:
    return {UINT32_MAX};
  }
}

inline Status bias_scope(Broadcast axes, BiasScope& result) {
  if (!axes.valid()) {
    return Status::invalid_argument;
  }
  constexpr BiasScope lookup[] = {
      BiasScope::shared, BiasScope::query, BiasScope::head, BiasScope::head_query,
      BiasScope::batch, BiasScope::batch_query, BiasScope::batch_head, BiasScope::entry};
  result = lookup[axes.axes];
  return Status::ok;
}

} // namespace aigpu::flash
