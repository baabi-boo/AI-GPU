// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/transport.hpp>

namespace aigpu::ccl::resident {

struct Options {
  /// Upper bound on the number of active lane reports per launch.
  std::uint32_t lanes = 256;
  /// Limit on requested device bytes before page rounding. The caller's
  /// input allocation, command arguments and host staging are separate.
  std::size_t workspace_bytes = 512 * 1024 * 1024;
};

enum class Side {
  input,
  output
};

/// Byte offsets in the row-major tensor and the rank's private arena.
struct Location {
  std::size_t tensor;
  std::size_t arena;
};

/// The output has an independent lifetime. Scratch combines the arena,
/// largest incoming arithmetic packet, mappings, reports and alignment.
struct Workspace {
  std::size_t input = 0;
  std::size_t output = 0;
  std::size_t arena = 0;
  std::size_t incoming = 0;
  std::size_t mappings = 0;
  std::size_t reports = 0;
  std::size_t scratch = 0;
  std::size_t total = 0;
};

struct Work {
  std::size_t pack_elements = 0;
  std::size_t accept_elements = 0;
  std::size_t combine_elements = 0;
  std::size_t publish_elements = 0;
  std::size_t launches = 0;
  std::size_t send_packets = 0;
  std::size_t receive_packets = 0;
  std::size_t download_bytes = 0;
  std::size_t upload_bytes = 0;
};

namespace detail {
struct Projection;
class Execution;
}

/// A reusable lowering for one rank. Compilation and inspection do not
/// require a device. No host execution is substituted by this API.
class RankPlan final {
public:
  static RankPlan compile(transport::Program program, Rank rank, Options options = {});

  Rank rank() const;
  Options options() const;
  // Borrow from retained plans and return owning values for temporaries.
  const transport::Program& program() const &;
  transport::Program program() const &&;
  const Workspace& workspace() const &;
  Workspace workspace() const &&;
  const Work& work() const &;
  Work work() const &&;

  /// Inspect the device address calculation for a packed element index.
  /// An output element may be in a different byte position from its
  /// input counterpart even when both refer to the same arena slot.
  Location locate(Side side, std::size_t index) const;

private:
  friend class detail::Execution;
  explicit RankPlan(std::shared_ptr<const detail::Projection> state);
  const detail::Projection& checked() const;
  std::shared_ptr<const detail::Projection> state_;
};

} // namespace aigpu::ccl::resident
