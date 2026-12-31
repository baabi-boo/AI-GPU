// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

namespace aigpu::ccl {

using Rank = std::uint32_t;
using Bytes = std::vector<std::uint8_t>;
constexpr Rank every_rank = UINT32_MAX;
constexpr Rank max_ranks = 128;

enum class Code : std::uint32_t {
  invalid_argument,
  invalid_rank,
  invalid_shape,
  overflow,
  unsupported,
  resource_limit,
  disconnected,
  non_finite,
  invalid_order,
  corrupt_message,
  transport_error,
  timeout,
  aborted,
  internal_error
};

const char* name(Code code) noexcept;

class Error final : public std::runtime_error {
public:
  Error(Code code, const std::string& message);
  Code code() const noexcept;

private:
  Code code_;
};

/// Multi-byte storage and wire scalars use little endian order. Non-reducing
/// operations are bit-preserving and accept arbitrary element encodings.
enum class Type : std::uint8_t {
  f32,
  f16,
  bf16,
  e4m3fn,
  e5m2,
  i8
};

enum class Reduction : std::uint8_t {
  sum,
  product,
  minimum,
  maximum,
  mean
};

enum class Overflow : std::uint8_t {
  saturate,
  reject
};

enum class Operation : std::uint8_t {
  all_reduce,
  reduce,
  broadcast,
  reduce_scatter,
  all_gather,
  all_to_all,
  scatter,
  gather,
  send_receive
};

enum class Algorithm : std::uint8_t {
  automatic,
  ring,
  double_tree,
  hierarchical,
  pairwise
};

const char* name(Type type) noexcept;
const char* name(Reduction reduction) noexcept;
const char* name(Operation operation) noexcept;
const char* name(Algorithm algorithm) noexcept;
std::size_t element_bytes(Type type);
bool reduces(Operation operation);

/// A count is in elements. For equal partitions it is the per-rank
/// contribution (gather), per-rank result (scatter), or peer-pair extent
/// (all-to-all). Explicit all-to-all counts are source-major, then target.
struct Request {
  Operation operation;
  Type type;
  std::size_t count;
  Reduction reduction = Reduction::sum;
  Overflow overflow = Overflow::saturate;
  Rank root = 0;
  Rank destination = 0;
  std::vector<std::size_t> counts{};

  static Request all_reduce(Type type, std::size_t count, Reduction reduction = Reduction::sum,
                            Overflow overflow = Overflow::saturate);
  static Request reduce(Type type, std::size_t count, Rank root,
                        Reduction reduction = Reduction::sum, Overflow overflow = Overflow::saturate);
  static Request broadcast(Type type, std::size_t count, Rank root);
  static Request reduce_scatter(Type type, std::size_t count, Reduction reduction = Reduction::sum,
                                Overflow overflow = Overflow::saturate);
  static Request reduce_scatter_v(Type type, std::vector<std::size_t> counts,
                                  Reduction reduction = Reduction::sum,
                                  Overflow overflow = Overflow::saturate);
  static Request all_gather(Type type, std::size_t count);
  static Request all_gather_v(Type type, std::vector<std::size_t> counts);
  static Request all_to_all(Type type, std::size_t count);
  static Request all_to_all_v(Type type, std::vector<std::size_t> counts);
  static Request scatter(Type type, std::size_t count, Rank root);
  static Request gather(Type type, std::size_t count, Rank root);
  static Request send_receive(Type type, std::size_t count, Rank source, Rank destination);

  void validate(Rank ranks) const;
};

struct Extent {
  std::size_t input_bytes = 0;
  std::size_t output_bytes = 0;
};

/// A slot is a contiguous part of one input or output. For every_rank the
/// same offsets apply on all ranks. Reduction inputs share a slot and the
/// corresponding result can be replicated or delivered to a single owner.
struct Block {
  Rank source;
  Rank destination;
  std::size_t input_offset;
  std::size_t output_offset;
  std::size_t elements;
};

/// Derived before planning. Exposes the exact placement of variable-size
/// peer groups and the amount of storage required at each endpoint.
class Layout final {
public:
  static Layout make(Request request, Rank ranks);
  Rank ranks() const noexcept;
  const Request& request() const noexcept;
  const std::vector<Extent>& extents() const noexcept;
  const Extent& at(Rank rank) const;
  const std::vector<Block>& blocks() const noexcept;
  std::size_t input_bytes() const noexcept;
  std::size_t output_bytes() const noexcept;

private:
  Layout(Request request, Rank ranks);
  void append(Rank source, Rank destination, std::size_t elements);
  void construct();

  Request request_;
  std::vector<Extent> extents_;
  std::vector<Block> blocks_;
  std::size_t input_bytes_ = 0;
  std::size_t output_bytes_ = 0;
};

/// Loss-aware conversion for users staging weights or activations. The
/// quantizer rounds ties to even. Reduction inputs must be finite.
Bytes encode(Type type, const std::vector<float>& values, Overflow overflow = Overflow::saturate);
std::vector<float> decode(Type type, const void* input, std::size_t bytes);
std::vector<float> decode(Type type, const Bytes& input);

} // namespace aigpu::ccl
