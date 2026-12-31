// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/transport.hpp>
#include <aigpu_dnn/ffn/native.h>

#include <array>

namespace aigpu::ccl::mlp {

using Floats = std::vector<float>;
using Config = aigpu_ffn_shape;

/// The 11 FFN operands are indexed by the AIGPU_FFN_* constants.
/// Masks use bytes 0 and 1. Omitted fields are empty. All arrays
/// are owned, contiguous and row-major.
struct Inputs {
  std::array<Floats, AIGPU_FFN_COUNT> operands;
  Floats upstream;
  Bytes hidden_keep;
  Bytes output_keep;
  Bytes enabled;
};

struct Outputs {
  Floats result;
  std::array<Floats, AIGPU_FFN_COUNT> gradients;
};

constexpr std::size_t upstream = AIGPU_FFN_COUNT;
constexpr std::size_t hidden_keep = upstream + 1;
constexpr std::size_t output_keep = upstream + 2;
constexpr std::size_t enabled = upstream + 3;
constexpr std::size_t source_count = enabled + 1;
constexpr std::size_t result = AIGPU_FFN_COUNT;
constexpr std::size_t destination_count = result + 1;

enum class Placement {
  absent,
  replicated,
  owner,
  rows,
  columns
};

/// The rectangle in a full array assigned to this rank. Vector
/// operands have one logical column. bytes() returns the packed
/// length on this rank, excluding gaps between source rows.
struct Field {
  Placement placement;
  std::size_t rows;
  std::size_t columns;
  std::size_t row;
  std::size_t column;
  std::size_t local_rows;
  std::size_t local_columns;
  std::size_t element_bytes;

  std::size_t global_elements() const;
  std::size_t elements() const;
  std::size_t bytes() const;
  std::size_t global_index(std::size_t local_index) const;
};

struct Strategy {
  /// Consecutive hidden widths. Empty chooses a balanced split.
  /// Each rank must own at least one hidden channel.
  Shape widths{};
  /// Only this rank includes the down bias and residual connection.
  /// Their requested gradients are also returned only to the owner.
  Rank owner = 0;
  Options collective{};
  /// Checked per local FFN frame including all inputs and outputs.
  /// Collective workspaces, lane reports and host replicas are separate.
  std::size_t frame_bytes = 256 * 1024 * 1024;
  /// Max bytes per exact replica comparison. Must fit the transport's
  /// per-record and aggregate metadata limits.
  std::size_t comparison_bytes = 16384;
};

struct Share {
  std::size_t begin;
  std::size_t width;
  std::size_t input_bytes;
  std::size_t output_bytes;
  std::size_t workspace_bytes;
  std::size_t frame_bytes;
  std::size_t passes;
};

/// A contiguous range in the single FP32 all-reduce, in elements.
/// A destination is the result or an FFN operand gradient.
struct Segment {
  std::size_t destination;
  std::size_t first;
  std::size_t elements;
};

struct Agreement {
  std::size_t manifest_bytes = 0;
  std::size_t replicated_bytes = 0;
  std::size_t rounds = 0;
  transport::Traffic traffic{};
};

struct Report {
  Agreement agreement;
  transport::Report reduction;
  Statistics global;
  std::uint64_t elapsed_ns;
};

struct HostResult {
  Outputs tensors;
  Report report;
};

namespace detail {
struct Schedule;
struct Access;
}

/// Reusable hidden-channel tensor parallelism over the checked FFN
/// contract. Exact replica comparison precedes local work. Sharded
/// projections remain local. The final result and requested gradients
/// of shared inputs travel together in a single sum all-reduce.
class Model final {
public:
  static Model compile(Topology topology, Config full, Strategy strategy = {});

  Rank ranks() const;
  Strategy strategy() const;
  Config config() const;
  Config config(Rank rank) const;
  Share share(Rank rank) const;
  Field source(Rank rank, std::size_t operand) const;
  Field destination(Rank rank, std::size_t operand) const;
  std::vector<Segment> segments() const;
  std::size_t replicated_bytes() const;
  std::size_t reduction_elements() const;
  transport::Program program() const;

  /// Validate and split the full input, or recover it from shards.
  /// Replicated fields must match byte-for-byte when assembling.
  Inputs split(const Inputs& full, Rank rank) const;
  std::vector<Inputs> split(const Inputs& full) const;
  Inputs assemble(const std::vector<Inputs>& shards) const;

  /// Reassemble disjoint parameter gradients and verify every replicated
  /// output. This is an offline utility, outside the collective.
  Outputs combine(const std::vector<Outputs>& shards) const;

  /// Explicit single-host reference without partition rounding. Check
  /// the full frame against a caller budget before allocating scratch.
  Outputs reference(const Inputs& full, std::size_t frame_bytes = 256 * 1024 * 1024,
                    std::uint32_t workers = 1) const;

  /// All ranks call in the same order on one session. Local kernels
  /// run on the host. Failure aborts the session. A timeout does not
  /// interrupt an active local arithmetic pass.
  HostResult host(const transport::Communicator& comm, const Inputs& local,
                  transport::Call call = {}, std::uint32_t workers = 1) const;

private:
  friend struct detail::Access;
  explicit Model(std::shared_ptr<const detail::Schedule> schedule);
  const detail::Schedule& checked() const;
  std::shared_ptr<const detail::Schedule> schedule_;
};

} // namespace aigpu::ccl::mlp
