// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "group.hpp"

#include <vector>

namespace aigpu::blas::wmma {

/// Byte stride zero broadcasts a read-only operand to every member.
struct Strides {
  size_t a = 0;
  size_t b = 0;
  size_t scale_a = 0;
  size_t scale_b = 0;
  size_t selectors = 0;
  size_t result = 0;
  size_t residual = 0;
  size_t bias = 0;
};

/// Buffers in 'base' span all members, including holes between matrices.
struct Strided {
  Group base;
  Strides stride;
  uint32_t count = 0;

  Status member(size_t index, Group& output) const;
};

struct Budget {
  uint32_t warps = 1;
  uint32_t max_height = 1;
  uint32_t max_partitions = 1;
  size_t scratch_bytes = 0;
  size_t reduction_cost = 1;
};

/// Upper-bound model in units of tile K steps. It has no device timing inputs.
struct Estimate {
  Tiling tiling;
  size_t multiply_steps = 0;
  size_t reduction_steps = 0;
  size_t cost = 0;
  size_t scratch_bytes = 0;
};

Status estimate(Problem problem, Tiling tiling, Budget budget, Estimate& result);
Status choose(Problem problem, Budget budget, Estimate& result);

struct Resources {
  size_t table_bytes = 0;
  size_t scratch_bytes = 0;
  size_t report_bytes = 0;
  uint32_t multiply_blocks = 0;
  uint32_t reduce_blocks = 0;
};

struct Launches {
  Invocation multiply;
  Invocation reduce;

  bool needs_reduce() const {
    return multiply.counts.reductions != 0;
  }
};

struct PlanStats {
  size_t tile_steps = 0;
  size_t output_tiles = 0;
  size_t logical_cells = 0;
  size_t sparse_steps = 0;
  size_t scaled_steps = 0;
};

/// Host-owned launch table. Upload the records unchanged and keep all referenced
/// allocations live through both passes. Each group's output is independent.
class Plan {
public:
  static Status build(kernels::Span<const Group> groups, Plan& result);
  static Status batches(kernels::Span<const Strided> batches, Plan& result);

  kernels::Span<const Record> table() const & {
    return {records_.data(), records_.size()};
  }

  Counts counts() const {
    return records_.empty() ? Counts{} : records_.back().end;
  }

  PlanStats stats() const {
    return stats_;
  }

  /// Use the same report allocation for both launches. Clear it before each launch.
  Status resources(uint32_t max_blocks, Resources& result) const;
  Status bind(uint32_t max_blocks, Buffer table, Buffer scratch, Buffer reports,
              Launches& result) const;

private:
  Status append(const Group& group);
  Status finalize() const;

  std::vector<Record> records_;
  PlanStats stats_{};
};

} // namespace aigpu::blas::wmma
