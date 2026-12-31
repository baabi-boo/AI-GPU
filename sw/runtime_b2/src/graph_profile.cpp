// SPDX-License-Identifier: Apache-2.0
#include "graph_internal.hpp"

namespace aigpu::b2 {

GraphProfile GraphRun::profile() const {
  const auto finished = completion().query();
  detail::require(finished.status != Code::pending, Code::busy, "graph still executing");
  std::vector<Profile> profiles;
  profiles.reserve(tickets_.size());
  for (const auto& ticket : tickets_) {
    profiles.push_back(ticket.profile());
  }
  Timeline timeline(std::move(profiles));
  GraphProfile result{};
  result.generation = map_->generation;
  result.total = timeline.total();
  const auto count = map_->positions.size();
  std::vector<Node> ordered(count);
  for (std::size_t i = 0; i < count; ++i) {
    ordered[map_->positions[i]] = detail::NodeAccess::node(map_->identity, i);
  }

  // All internal edges are real wait dependencies. A path's total work therefore
  // fits in the elapsed time even when independent branches overlap in the trace.
  std::vector<std::size_t> previous(count, count);
  auto last = count;
  result.nodes.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    const auto& profile = timeline.records()[i];
    const auto start = profile.start_ns ? profile.start_ns : profile.finish_ns;
    const auto duration = profile.finish_ns - start;
    auto ready = profile.queued_ns;
    std::uint64_t prefix = 0;
    for (auto parent : map_->parents[i]) {
      const auto& before = result.nodes[parent];
      ready = std::max(ready, before.profile.finish_ns);
      if (previous[i] == count || before.path_to_finish_ns > prefix) {
        previous[i] = parent;
        prefix = before.path_to_finish_ns;
      }
    }
    detail::require(ready <= start, Code::internal_error, "node preceded its dependencies");
    const auto path = prefix + duration;
    result.nodes.push_back({ordered[i], profile, duration, ready - profile.queued_ns,
                            start - ready, path, 0});
    if (path > result.critical_work_ns) {
      result.critical_work_ns = path;
      last = i;
    }
  }

  // The suffix excludes the node's own duration, already included in the prefix.
  std::vector<std::uint64_t> suffix(count);
  for (std::size_t i = count; i > 0;) {
    --i;
    auto& node = result.nodes[i];
    node.slack_ns = result.critical_work_ns - node.path_to_finish_ns - suffix[i];
    for (auto parent : map_->parents[i]) {
      suffix[parent] = std::max(suffix[parent], node.duration_ns + suffix[i]);
    }
  }
  while (last != count) {
    result.critical_path.push_back(ordered[last]);
    last = previous[last];
  }
  std::reverse(result.critical_path.begin(), result.critical_path.end());
  return result;
}

} // namespace aigpu::b2
