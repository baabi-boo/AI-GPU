// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "columns.hpp"
#include "heap.hpp"

namespace aigpu::ccl::owner::abi {

enum class Issue : uint32_t {
  success,
  invalid_state,
  invalid_exclusion,
  invalid_shape,
  invalid_scalar
};

struct Cursor {
  double norm;
  uint32_t first;
  uint32_t stop;
  uint32_t next;
  uint32_t count;
  uint32_t offered;
  uint32_t replacements;
  uint32_t pushes;
  Issue issue;
};

// One launch processes one consecutive block of table rows. All
// query-local data persists across launches, including filter cursors.
struct Job {
  uint64_t queries;
  uint64_t values;
  uint64_t exclusions;
  uint64_t cursors;
  uint64_t output;
  uint32_t schema;
  uint32_t metric;
  uint32_t width;
  uint32_t count;
  uint32_t capacity;
  uint32_t blocked;
  uint32_t padding;
  uint32_t first;
  uint32_t rows;
  uint32_t stop;
  uint32_t iteration;
  uint32_t start;
};

static_assert(sizeof(double) == 8 && sizeof(float) == 4);
static_assert(sizeof(Cursor) == 40);
static_assert(sizeof(Job) == 88);
static_assert(sizeof(aigpuCclOwnerPair) == 16);

inline Issue scan(const Job& job, uint32_t index, Cursor& state) {
  Layout layout;
  if (!layout.read(job.schema)
      || job.first < job.start || job.first >= job.stop || !job.rows
      || job.rows > job.stop - job.first || !job.capacity || job.capacity > 65536
      || !job.width || index >= job.count
      || (job.metric != AIGPU_CCL_OWNER_DOT && job.metric != AIGPU_CCL_OWNER_COSINE)) {
    return Issue::invalid_shape;
  }
  if (state.issue != Issue::success || state.pushes != job.iteration
      || state.first > state.next || state.next > state.stop || state.stop > job.blocked
      || state.count > job.capacity || state.count > state.offered
      || state.replacements > state.offered - state.count) {
    return Issue::invalid_state;
  }
  bool failed = false;
  Row query(job.queries, layout.queries, failed);
  query.advance(uint64_t{index} * job.width);
  Row tile(job.values, layout.table, failed);
  auto denied = reinterpret_cast<const uint32_t*>(job.exclusions);
  auto output = reinterpret_cast<aigpuCclOwnerPair*>(job.output) + uint64_t{index} * job.capacity;
  selection::Heap retained(output, job.capacity, state.count);
  bool cosine = job.metric == AIGPU_CCL_OWNER_COSINE;
  if (cosine && job.iteration == 0) {
    state.norm = arithmetic::length(query, job.width);
    if (failed) {
      return Issue::invalid_scalar;
    }
  }
  for (uint32_t row = job.first; row < job.first + job.rows; ++row, tile.advance(job.width)) {
    if (row == job.padding) {
      continue;
    }
    if (state.next < state.stop) {
      if (denied[state.next] < row) {
        return Issue::invalid_exclusion;
      }
      if (denied[state.next] == row) {
        ++state.next;
        continue;
      }
    }
    double score = cosine ? arithmetic::cosine(query, tile, job.width, state.norm)
                          : arithmetic::dot(query, tile, job.width);
    if (failed) {
      return Issue::invalid_scalar;
    }
    ++state.offered;
    state.replacements += retained.offer({row, score});
  }

  state.count = retained.count();
  ++state.pushes;
  auto next = job.first + job.rows;
  auto padding = uint32_t(job.start <= job.padding && job.padding < next);
  if (state.offered + (state.next - state.first) + padding != next - job.start) {
    return Issue::invalid_state;
  }
  if (next == job.stop) {
    if (state.next != state.stop) {
      return Issue::invalid_exclusion;
    }
    retained.finish();
  }
  return Issue::success;
}

inline void compute(const Job& job, uint32_t index) {
  Cursor& state = reinterpret_cast<Cursor*>(job.cursors)[index];
  state.issue = scan(job, index, state);
}

} // namespace aigpu::ccl::owner::abi
