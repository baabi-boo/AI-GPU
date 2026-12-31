// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/tensor.hpp>
#include <aigpu/ccl/tensor.hpp>
#include <optional>

namespace aigpu::b2 {

/// Empty buffers represent operands with zero bytes, including an unused
/// end of a rooted collective. All allocations belong to one context.
struct RankBuffers {
  Buffer input;
  Buffer output;
};

/// An affine view may have padding, reversed axes or a read-only
/// broadcast. Empty operands require std::nullopt.
struct RankTensors {
  std::optional<TensorView> input;
  std::optional<TensorView> output;
};

/// Optional record written with the rank outputs in the same command.
/// Each field is an unsigned little-endian 64-bit integer, in order.
struct CollectiveStats {
  std::uint64_t transfers;
  std::uint64_t payload_bytes;
  std::uint64_t combined_elements;
  std::uint64_t saturated_elements;

  static constexpr std::size_t bytes = 32;
  static CollectiveStats read(const std::vector<std::uint8_t>& record);
};

/// Enqueue the whole host collective as a single transaction. Commands
/// may read and write overlapping ranges. Writable storage (including
/// padding and the optional record) must be disjoint between arguments.
Command collective(ccl::Plan plan, std::vector<RankBuffers> buffers, Buffer statistics = {});
Command collective(ccl::TensorPlan plan, std::vector<RankBuffers> buffers, Buffer statistics = {});
Command collective_views(ccl::TensorPlan plan, std::vector<RankTensors> tensors,
                         Buffer statistics = {});

} // namespace aigpu::b2
