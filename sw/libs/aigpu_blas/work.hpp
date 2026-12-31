// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "wmma.hpp"

namespace aigpu::blas::wmma {

enum class Algorithm : uint8_t { direct, split_k, stream_k };
enum class Phase : uint8_t { multiply, reduce };

struct Tiling {
  uint32_t group_height = 1;
  uint32_t partitions = 1;
  Algorithm algorithm = Algorithm::direct;
  uint8_t reserved[7]{};

  Status check(const Geometry& geometry) const {
    if (group_height == 0 || group_height > geometry.rows_per_grid || partitions == 0) {
      return Status::invalid_shape;
    }
    for (uint8_t byte : reserved) {
      if (byte != 0) {
        return Status::invalid_argument;
      }
    }
    switch (algorithm) {
    case Algorithm::direct:
      return partitions == 1 ? Status::ok : Status::invalid_argument;
    case Algorithm::split_k:
      return partitions >= 2 && partitions <= geometry.steps ? Status::ok : Status::invalid_shape;
    case Algorithm::stream_k:
      return partitions >= 2 ? Status::ok : Status::invalid_shape;
    }
    return Status::unsupported;
  }
};

constexpr size_t partial_cells = tile_m * tile_n;
constexpr size_t partial_bytes = partial_cells * sizeof(uint32_t);

/// Exclusive endpoints index three distinct arrays of tasks, reductions and tiles.
struct alignas(8) Counts {
  uint64_t tasks = 0;
  uint64_t reductions = 0;
  uint64_t partials = 0;

  uint64_t entries(Phase phase) const {
    return phase == Phase::multiply ? tasks : reductions;
  }

  bool contains(Counts endpoint) const {
    return endpoint.tasks <= tasks && endpoint.reductions <= reductions
        && endpoint.partials <= partials;
  }

  bool equals(Counts endpoint) const {
    return tasks == endpoint.tasks && reductions == endpoint.reductions
        && partials == endpoint.partials;
  }

  Status advance(Counts delta, Counts& result) const {
    if (delta.tasks > UINT64_MAX - tasks || delta.reductions > UINT64_MAX - reductions
        || delta.partials > UINT64_MAX - partials) {
      return Status::overflow;
    }
    result = {tasks + delta.tasks, reductions + delta.reductions, partials + delta.partials};
    return Status::ok;
  }

  Status workspace_bytes(size_t& result) const {
    if (partials > PTRDIFF_MAX / partial_bytes) {
      return Status::overflow;
    }
    result = partials * partial_bytes;
    return Status::ok;
  }
};

/// A task covers one continuous interval of (tile, K step) pairs.
struct Cursor {
  size_t task = 0;
  size_t position = 0;
  size_t limit = 0;

  bool done() const {
    return position == limit;
  }
};

struct Segment {
  size_t tile = 0;
  size_t first_k = 0;
  size_t last_k = 0;
  size_t slot = SIZE_MAX;

  bool partial() const {
    return slot != SIZE_MAX;
  }
};

struct Merge {
  size_t tile = 0;
  size_t first_task = 0;
  size_t last_task = 0;

  bool active() const {
    return first_task < last_task;
  }
};

/// Immutable after creation. Partition boundaries depend only on integer extents.
class Work {
public:
  static Status plan(const Geometry& geometry, Tiling tiling, Work& result) {
    Status status = tiling.check(geometry);
    if (status != Status::ok) {
      return status;
    }
    if (!geometry.tiles || !geometry.steps) {
      return Status::invalid_shape;
    }
    Work work;
    work.algorithm_ = tiling.algorithm;
    work.tiles_ = geometry.tiles;
    work.steps_ = geometry.steps;
    work.parts_ = tiling.partitions;
    if (!kernels::checked_mul(work.tiles_, work.steps_, work.iterations_)) {
      return Status::overflow;
    }
    switch (tiling.algorithm) {
    case Algorithm::direct:
      work.counts_.tasks = work.tiles_;
      break;
    case Algorithm::split_k:
      work.counts_.tasks = work.tiles_ * work.parts_;
      work.counts_.reductions = work.tiles_;
      work.counts_.partials = work.counts_.tasks;
      break;
    case Algorithm::stream_k:
      status = work.stream();
      if (status != Status::ok) {
        return status;
      }
      break;
    }
    result = work;
    return Status::ok;
  }

  Counts counts() const {
    return counts_;
  }

  size_t iterations() const {
    return iterations_;
  }

  Status start(size_t task, Cursor& cursor) const {
    if (task >= counts_.tasks) {
      return Status::invalid_argument;
    }
    kernels::Interval interval;
    switch (algorithm_) {
    case Algorithm::direct:
      cursor = {task, task * steps_, (task + 1) * steps_};
      break;
    case Algorithm::split_k: {
      size_t base = task / parts_ * steps_;
      kernels::partition(steps_, parts_, task % parts_, interval);
      cursor = {task, base + interval.begin, base + interval.end};
      break;
    }
    case Algorithm::stream_k:
      kernels::partition(iterations_, parts_, task, interval);
      cursor = {task, interval.begin, interval.end};
      break;
    }
    return Status::ok;
  }

  /// Advance a cursor returned by start() by one tile intersection.
  Segment next(Cursor& cursor) const {
    size_t tile = cursor.position / steps_;
    size_t base = tile * steps_;
    size_t first = cursor.position - base;
    size_t last = kernels::minimum(steps_, cursor.limit - base);
    cursor.position = base + last;
    size_t slot = SIZE_MAX;
    if (first != 0 || last != steps_) {
      slot = partial_index(tile, cursor.task, first == 0);
    }
    return {tile, first, last, slot};
  }

  /// Return an empty merge for a cut on a tile boundary or a later cut in the same tile.
  Status merge(size_t index, Merge& result) const {
    if (index >= counts_.reductions) {
      return Status::invalid_argument;
    }
    if (algorithm_ == Algorithm::split_k) {
      result = {index, index * parts_, (index + 1) * parts_};
      return Status::ok;
    }
    size_t tile = index;
    if (by_edge_) {
      kernels::Interval interval;
      kernels::partition(iterations_, parts_, index, interval);
      if (interval.end % steps_ == 0) {
        result = {};
        return Status::ok;
      }
      tile = interval.end / steps_;
    }
    size_t first = owner(tile * steps_);
    size_t last = owner((tile + 1) * steps_ - 1);
    if (first == last || (by_edge_ && index != first)) {
      result = {};
    } else {
      result = {tile, first, last + 1};
    }
    return Status::ok;
  }

  /// Valid only for a task in an active merge returned by merge().
  size_t source(const Merge& merge, size_t task) const {
    return partial_index(merge.tile, task, task == merge.first_task);
  }

private:
  Status stream() {
    if (parts_ > iterations_) {
      return Status::invalid_shape;
    }
    counts_.tasks = parts_;
    regular_ = iterations_ / parts_;
    extra_ = iterations_ % parts_;
    if (steps_ == 1 || (extra_ == 0 && regular_ % steps_ == 0)) {
      return Status::ok;
    }
    // A partition touches at most two split edges. When partitions outnumber
    // tiles, indexing by (tile + task) saves scratch and bounds merge work.
    by_edge_ = parts_ - 1 < tiles_;
    if (by_edge_) {
      counts_.reductions = parts_ - 1;
      counts_.partials = 2 * static_cast<uint64_t>(parts_ - 1);
    } else {
      counts_.reductions = tiles_;
      counts_.partials = tiles_ + static_cast<uint64_t>(parts_ - 1);
    }
    return Status::ok;
  }

  size_t owner(size_t iteration) const {
    size_t cutoff = extra_ * (regular_ + 1);
    if (iteration < cutoff) {
      return iteration / (regular_ + 1);
    }
    return extra_ + (iteration - cutoff) / regular_;
  }

  size_t partial_index(size_t tile, size_t task, bool first) const {
    if (algorithm_ == Algorithm::split_k) {
      return task;
    }
    if (by_edge_) {
      // The first task never has a leading edge and the last never has a trailing one.
      return task * 2 - static_cast<size_t>(!first);
    }
    return tile + task;
  }

  Algorithm algorithm_ = Algorithm::direct;
  size_t tiles_ = 0;
  size_t steps_ = 0;
  size_t parts_ = 0;
  size_t iterations_ = 0;
  size_t regular_ = 0;
  size_t extra_ = 0;
  bool by_edge_ = false;
  Counts counts_{};
};

static_assert(sizeof(Tiling) == 16 && sizeof(Counts) == 24);

} // namespace aigpu::blas::wmma
