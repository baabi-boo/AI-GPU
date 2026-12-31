// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/scalars.hpp>

namespace aigpu::ccl::resident::abi {

constexpr uint32_t version = 0x43434c01u;

enum class Phase : uint8_t {
  pack,
  accept,
  combine,
  publish
};

/// A mapping starts at element 'first' in the rank-major packed tensor.
/// The wire interval is contiguous. The tensor interval can start in the
/// middle of a row and span an arbitrary number of pitched rows.
struct Mapping {
  uint64_t first;
  uint64_t arena;
  uint64_t origin;
  uint64_t column;
  uint64_t row;
  uint64_t stride;
};

enum class Issue : uint32_t {
  none,
  bad_geometry,
  bad_shape,
  bad_mapping,
  non_finite,
  corrupt_accumulator,
  overflow
};

/// One writer per active lane. The launch stamp detects stale reports.
/// On error index names the first offending packed element in this lane.
struct Report {
  uint64_t elements;
  uint64_t saturated;
  uint64_t index;
  uint32_t stamp;
  Issue issue;
};

struct Dispatch {
  uint64_t source;
  uint64_t destination;
  uint64_t mapping;
  uint64_t reports;
  uint64_t source_bytes;
  uint64_t destination_bytes;
  uint64_t elements;
  uint32_t entries;
  uint32_t lanes;
  uint32_t stamp;
  uint32_t schema;
  Rank ranks;
  Type type;
  Reduction reduction;
  Overflow overflow;
  Phase phase;
  uint32_t arithmetic;
  uint32_t reserved;
};

static_assert(sizeof(Mapping) == 48);
static_assert(sizeof(Report) == 32);
static_assert(sizeof(Dispatch) == 88);

} // namespace aigpu::ccl::resident::abi
