// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "work.hpp"

namespace aigpu::blas::wmma {

struct alignas(8) Group {
  Problem problem;
  Operands inputs;
  Destination output;
  Tiling tiling;

  Status check(Geometry& geometry, Work& work) const {
    Status status = validate_product(problem, inputs, output, geometry);
    if (status != Status::ok) {
      return status;
    }
    return Work::plan(geometry, tiling, work);
  }

  bool overlaps(kernels::Region other) const {
    return inputs.overlaps(other) || output.overlaps(other);
  }
};

struct alignas(8) Record {
  Group group;
  Counts end;
};

struct Assignment {
  const Group* group = nullptr;
  size_t index = 0;
  size_t base = 0;
  Geometry geometry;
  Work work;
};

struct alignas(8) Invocation {
  Dispatch dispatch;
  Buffer table;
  Buffer scratch;
  Counts counts;
  uint32_t records = 0;
  Phase phase = Phase::multiply;
  uint8_t reserved[3]{};

  Status check() const {
    Status status = dispatch.check();
    if (status != Status::ok) {
      return status;
    }
    if (reserved[0] || reserved[1] || reserved[2] || dispatch.lanes != warp_size
        || (phase != Phase::multiply && phase != Phase::reduce)) {
      return Status::invalid_argument;
    }
    if (records == 0 || records > counts.tasks || counts.reductions > counts.partials
        || ((counts.partials == 0) != (counts.reductions == 0))
        || dispatch.blocks > counts.entries(phase)) {
      return Status::invalid_shape;
    }
    size_t bytes;
    if (!kernels::checked_mul(records, sizeof(Record), bytes)) {
      return Status::overflow;
    }
    status = table.check(bytes, alignof(Record));
    if (status != Status::ok) {
      return status;
    }
    status = counts.workspace_bytes(bytes);
    if (status != Status::ok) {
      return status;
    }
    status = scratch.check(bytes, alignof(uint32_t));
    if (status != Status::ok) {
      return status;
    }
    if (scratch.region().overlaps(table.region())
        || scratch.region().overlaps(dispatch.reports.region())
        || table.region().overlaps(dispatch.reports.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  bool overlaps(const Group& group) const {
    return group.overlaps(table.region()) || group.overlaps(scratch.region())
        || group.overlaps(dispatch.reports.region());
  }

  /// Use a checked invocation with an immutable table validated by Plan.
  /// Only the selected record and adjacent offsets are rechecked on device.
  Status lookup(kernels::Span<const Record> view, size_t item, Assignment& result) const {
    if (item >= counts.entries(phase)) {
      return Status::invalid_argument;
    }
    Status status = view.check(records);
    if (status != Status::ok) {
      return status;
    }
    if (records == 0 || !counts.equals(view[records - 1].end)) {
      return Status::malformed;
    }
    size_t first = 0;
    size_t last = records;
    while (first < last) {
      size_t mid = first + (last - first) / 2;
      if (view[mid].end.entries(phase) <= item) {
        first = mid + 1;
      } else {
        last = mid;
      }
    }
    if (first >= records) {
      return Status::malformed;
    }
    const Record& record = view[first];
    Counts prior = first ? view[first - 1].end : Counts{};
    if (!counts.contains(record.end) || item < prior.entries(phase)
        || item >= record.end.entries(phase)) {
      return Status::malformed;
    }
    status = record.group.check(result.geometry, result.work);
    if (status != Status::ok) {
      return status;
    }
    if (overlaps(record.group)) {
      return Status::overlap;
    }
    Counts expected;
    status = prior.advance(result.work.counts(), expected);
    if (status != Status::ok || !expected.equals(record.end)) {
      return Status::malformed;
    }
    result.group = &record.group;
    result.index = item - prior.entries(phase);
    result.base = prior.partials;
    return Status::ok;
  }
};

/// Partials are raw accumulator words in [slot][row][column] order.
struct Partials {
  kernels::Span<uint32_t> words;

  Status tile(size_t slot, kernels::Span<uint32_t>& output) const {
    if (slot >= words.size / partial_cells) {
      return Status::insufficient_storage;
    }
    size_t offset = slot * partial_cells;
    Status status = words.check(offset + partial_cells);
    if (status == Status::ok) {
      output = words.slice(offset, partial_cells);
    }
    return status;
  }

  /// Reduce after all multiply workers have completed successfully.
  Status reduce(const Assignment& assignment, const Merge& range, size_t row, size_t col) const {
    const Group& group = *assignment.group;
    if (!range.active() || row >= group.problem.rows || col >= group.problem.cols) {
      return Status::invalid_argument;
    }
    size_t cell = (row % tile_m) * tile_n + col % tile_n;
    bool integer = group.problem.integer();
    int64_t sum = 0;
    float total = 0;
    for (size_t task = range.first_task; task < range.last_task; ++task) {
      size_t slot = assignment.base + assignment.work.source(range, task);
      if (slot >= words.size / partial_cells) {
        return Status::insufficient_storage;
      }
      uint32_t word = words[slot * partial_cells + cell];
      if (integer) {
        int32_t value;
        __builtin_memcpy(&value, &word, sizeof(value));
        sum += value;
      } else {
        float value;
        __builtin_memcpy(&value, &word, sizeof(value));
        if (!kernels::finite(value)) {
          return Status::nonfinite;
        }
        total += value;
      }
    }
    if (integer) {
      if (sum < INT32_MIN || sum > INT32_MAX) {
        return Status::overflow;
      }
      size_t index = row * group.output.leading + col;
      group.output.result.as<int32_t>()[index] = static_cast<int32_t>(sum);
      return Status::ok;
    }
    if (!kernels::finite(total)) {
      return Status::overflow;
    }
    return group.output.store(row, col, total);
  }
};

static_assert(offsetof(Group, inputs) == 16 && offsetof(Group, output) == 96);
static_assert(sizeof(Group) == 192 && sizeof(Record) == 216);
static_assert(offsetof(Invocation, counts) == 56 && sizeof(Invocation) == 88);

} // namespace aigpu::blas::wmma
