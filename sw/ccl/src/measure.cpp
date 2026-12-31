// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"
#include <map>

namespace aigpu::ccl::detail {
namespace {

class Congestion final {
public:
  explicit Congestion(const std::vector<Link>& links)
      : links_(links)
      , load_(links.size())
      , shared_(links.size(), SIZE_MAX) {
    std::map<std::uint32_t, std::size_t> mapping;
    for (std::size_t i = 0; i < links.size(); ++i) {
      const auto group = links[i].contention;
      if (group) {
        const auto index = mapping.emplace(group, mapping.size());
        shared_[i] = index.first->second;
      }
    }
    shared_load_.resize(mapping.size());
  }

  std::uint64_t visit(const Route& route, std::size_t bytes, std::vector<LinkStats>& stats) {
    std::uint64_t path = 0;
    for (const auto index : route.links) {
      if (!load_[index]) {
        touched_.push_back(index);
      }
      auto& link = stats[index];
      ++link.transfers;
      link.bytes = add<std::uint64_t>(link.bytes, bytes);
      load_[index] = add<std::uint64_t>(load_[index], bytes);
      path = add(path, links_[index].profile.cost_ns(bytes));
      if (shared_[index] != SIZE_MAX) {
        auto& group = shared_load_[shared_[index]];
        group = add<std::uint64_t>(group, bytes);
      }
    }
    return path;
  }

  std::uint64_t finish(std::vector<LinkStats>& stats) {
    std::uint64_t longest = 0;
    for (const auto index : touched_) {
      const auto& profile = links_[index].profile;
      const auto busy = profile.serialization_ns(load_[index]);
      stats[index].busy_ns = add(stats[index].busy_ns, busy);
      const auto bytes = shared_[index] == SIZE_MAX ? load_[index] : shared_load_[shared_[index]];
      longest = std::max(longest, profile.cost_ns(bytes));
    }
    for (const auto index : touched_) {
      load_[index] = 0;
      if (shared_[index] != SIZE_MAX) {
        shared_load_[shared_[index]] = 0;
      }
    }
    touched_.clear();
    return longest;
  }

private:
  const std::vector<Link>& links_;
  std::vector<std::uint64_t> load_;
  std::vector<std::size_t> shared_;
  std::vector<std::uint64_t> shared_load_;
  std::vector<std::size_t> touched_;
};

} // namespace

void measure(Program& program) {
  const auto& links = program.routes.topology().links();
  program.links.resize(links.size());
  Congestion congestion(links);
  auto& estimate = program.estimate;
  estimate.rounds = program.rounds.size();
  estimate.segments = program.segments.size();
  estimate.transfers = program.transfers.size();
  std::size_t visits = 0;
  for (auto& round : program.rounds) {
    for (std::size_t i = 0; i < round.count; ++i) {
      const auto& transfer = program.transfers[round.first + i];
      const auto& route = program.routes.get(transfer.source, transfer.destination);
      require(route.links.size() <= route_capacity - visits, Code::resource_limit,
              "collective exceeds the routed link budget");
      visits += route.links.size();
      const auto bytes = program.segments[transfer.segment].wire_bytes;
      round.payload_bytes = add<std::uint64_t>(round.payload_bytes, bytes);
      const auto traversed = multiply<std::uint64_t>(bytes, route.links.size());
      estimate.routed_bytes = add(estimate.routed_bytes, traversed);
      const auto path = congestion.visit(route, bytes, program.links);
      round.estimated_ns = std::max(round.estimated_ns, path);
    }
    // The estimate takes the longest individual store-and-forward path
    // or the busiest capacity group, whichever is larger. Computation,
    // driver overheads and additional queueing delays are excluded.
    const auto congested = congestion.finish(program.links);
    round.estimated_ns = std::max(round.estimated_ns, congested);
    estimate.estimated_ns = add(estimate.estimated_ns, round.estimated_ns);
    estimate.payload_bytes = add(estimate.payload_bytes, round.payload_bytes);
  }
}

} // namespace aigpu::ccl::detail
