// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/tensor.hpp>
#include <aigpu/ccl/tensor.hpp>
#include <optional>

namespace aigpu::b2 {

/// Map collective failure reasons to host command completion codes.
inline Code collective_status(ccl::Code code) {
  switch (code) {
  case ccl::Code::invalid_argument:
  case ccl::Code::invalid_shape:
  case ccl::Code::invalid_rank:
  case ccl::Code::invalid_order:
    return Code::invalid_argument;
  case ccl::Code::overflow:
    return Code::out_of_range;
  case ccl::Code::unsupported:
    return Code::not_supported;
  case ccl::Code::resource_limit:
    return Code::out_of_memory;
  case ccl::Code::non_finite:
  case ccl::Code::corrupt_message:
    return Code::malformed_data;
  case ccl::Code::disconnected:
  case ccl::Code::transport_error:
  case ccl::Code::timeout:
  case ccl::Code::aborted:
    return Code::backend_error;
  case ccl::Code::internal_error:
    return Code::internal_error;
  }
  return Code::internal_error;
}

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
