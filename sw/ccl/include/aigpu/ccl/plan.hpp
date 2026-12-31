// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/topology.hpp>

namespace aigpu::ccl {

struct Options {
  Algorithm algorithm = Algorithm::automatic;
  /// Maximum payload per directed transfer, including widened reductions.
  std::size_t packet_bytes = 1024 * 1024;
  std::size_t segment_limit = 65536;
  std::size_t transfer_limit = 1048576;
  /// Limit on payload and result staging for any single rank.
  std::size_t rank_bytes = std::size_t(512) * 1024 * 1024;
  /// Limit on the sum of all staging across ranks.
  std::size_t total_bytes = std::size_t(1) << 30;

  void validate() const;
};

enum class Action : std::uint8_t {
  combine,
  copy
};

/// Segments are nonempty subdivisions of logical blocks. Wire bytes count
/// widened accumulators when the collective performs arithmetic.
struct Segment {
  Block extent;
  std::size_t block;
  std::size_t stripe;
  std::size_t wire_bytes;
};

/// Transfers in one round have no read-after-write dependencies. Multiple
/// reductions at a receiver are applied in the published transfer order.
struct Transfer {
  std::size_t round;
  std::size_t segment;
  Rank source;
  Rank destination;
  Action action;
};

struct Round {
  std::size_t first;
  std::size_t count;
  std::uint64_t payload_bytes;
  std::uint64_t estimated_ns;
};

struct RankStats {
  std::size_t workspace_bytes = 0;
  std::size_t sends = 0;
  std::size_t receives = 0;
  std::size_t combines = 0;
  std::uint64_t sent_bytes = 0;
  std::uint64_t received_bytes = 0;
};

struct LinkStats {
  std::size_t transfers = 0;
  std::uint64_t bytes = 0;
  std::uint64_t busy_ns = 0;
};

struct Estimate {
  std::size_t rounds = 0;
  std::size_t transfers = 0;
  std::size_t segments = 0;
  std::size_t workspace_bytes = 0;
  std::size_t largest_workspace_bytes = 0;
  std::uint64_t payload_bytes = 0;
  std::uint64_t routed_bytes = 0;
  std::uint64_t estimated_ns = 0;
};

struct Candidate {
  Algorithm algorithm;
  Estimate estimate;
  std::string rejection;

  bool feasible() const noexcept {
    return rejection.empty();
  }
};

struct Slot {
  std::size_t segment;
  std::size_t offset;
};

/// A compact projection of the global schedule. Each incident transfer
/// appears exactly once in events, in execution order. Slots are sorted
/// by segment and use byte offsets into the rank's private arena.
struct LocalPlan {
  Rank rank;
  RankStats stats;
  std::vector<Slot> slots;
  std::vector<std::size_t> events;

  const Slot& slot(std::size_t segment) const;
};

namespace detail {
struct Program;
}

/// Plans are immutable and can be shared between simultaneous runs.
class Plan final {
public:
  static Plan compile(const Topology& topology, Request request, Options options = {});
  Algorithm algorithm() const;
  const Options& options() const;
  const Layout& layout() const;
  const Routes& routes() const;
  const std::vector<Rank>& order() const;
  const std::vector<Segment>& segments() const;
  const std::vector<Transfer>& transfers() const;
  const std::vector<Round>& rounds() const;
  const std::vector<LinkStats>& links() const;
  const LocalPlan& local(Rank rank) const;
  const Estimate& estimate() const;
  const std::vector<Candidate>& candidates() const;

  /// Audit input/output coverage and symbolic contribution flow. This
  /// validates a schedule without reading any user memory.
  void verify() const;

private:
  explicit Plan(std::shared_ptr<const detail::Program> program);
  const detail::Program& checked() const;
  std::shared_ptr<const detail::Program> program_;
};

} // namespace aigpu::ccl
