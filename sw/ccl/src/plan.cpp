// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

#include <tuple>

namespace aigpu::ccl {
namespace {

std::uint64_t representative(const Layout& layout, const Options& options) {
  std::size_t longest = 0;
  for (const auto& block : layout.blocks()) {
    longest = std::max(longest, block.elements);
  }
  const auto width = detail::wire_width(layout.request());
  const auto count = std::min(longest, options.packet_bytes / width);
  return std::max<std::size_t>(1, count * width);
}

auto score(const Estimate& estimate) {
  return std::tie(estimate.estimated_ns, estimate.routed_bytes,
                  estimate.workspace_bytes, estimate.transfers, estimate.rounds);
}

std::vector<Algorithm> algorithms(Algorithm preferred) {
  if (preferred == Algorithm::automatic) {
    return {Algorithm::ring, Algorithm::double_tree, Algorithm::hierarchical, Algorithm::pairwise};
  }
  return {preferred};
}

} // namespace

void Options::validate() const {
  detail::require(algorithm <= Algorithm::pairwise, Code::invalid_argument,
                  "unsupported algorithm preference");
  detail::require(packet_bytes && packet_bytes <= UINT32_MAX, Code::invalid_argument,
                  "packet size must fit a positive 32-bit count");
  detail::require(segment_limit <= detail::segment_capacity
                  && transfer_limit <= detail::transfer_capacity, Code::invalid_argument,
                  "planner limits exceed supported metadata bounds");
}

const Slot& LocalPlan::slot(std::size_t segment) const {
  auto position = std::lower_bound(slots.begin(), slots.end(), segment,
                                   [](const Slot& item, std::size_t key) {
                                     return item.segment < key;
                                   });
  detail::require(position != slots.end() && position->segment == segment,
                  Code::invalid_argument, "no local storage for this segment");
  return *position;
}

Plan::Plan(std::shared_ptr<const detail::Program> program)
    : program_(std::move(program)) {}

Plan Plan::compile(const Topology& topology, Request request, Options options) {
  options.validate();
  const auto layout = Layout::make(std::move(request), topology.size());
  const auto routes = topology.route(representative(layout, options));
  const auto order = routes.ring();
  std::shared_ptr<detail::Program> best;
  std::vector<Candidate> candidates;
  for (const auto algorithm : algorithms(options.algorithm)) {
    auto trial = std::make_shared<detail::Program>(algorithm, options, layout, routes, order);
    try {
      detail::Builder(*trial).build();
    } catch (const Error& error) {
      if (options.algorithm != Algorithm::automatic
          || (error.code() != Code::resource_limit && error.code() != Code::overflow)) {
        throw;
      }
      candidates.push_back({algorithm, {}, error.what()});
      continue;
    }
    candidates.push_back({algorithm, trial->estimate, {}});
    if (!best || score(trial->estimate) < score(best->estimate)) {
      best = std::move(trial);
    }
  }
  if (!best) {
    std::string diagnostic = "no feasible collective plan";
    for (const auto& candidate : candidates) {
      diagnostic += std::string(", ") + name(candidate.algorithm) + " " + candidate.rejection;
    }
    throw Error(Code::resource_limit, diagnostic);
  }
  best->candidates = std::move(candidates);
  return Plan(std::move(best));
}

const detail::Program& Plan::checked() const {
  detail::require(program_ != nullptr, Code::invalid_argument, "empty collective plan");
  return *program_;
}

Algorithm Plan::algorithm() const {
  return checked().algorithm;
}

const Options& Plan::options() const {
  return checked().options;
}

const Layout& Plan::layout() const {
  return checked().layout;
}

const Routes& Plan::routes() const {
  return checked().routes;
}

const std::vector<Rank>& Plan::order() const {
  return checked().order;
}

const std::vector<Segment>& Plan::segments() const {
  return checked().segments;
}

const std::vector<Transfer>& Plan::transfers() const {
  return checked().transfers;
}

const std::vector<Round>& Plan::rounds() const {
  return checked().rounds;
}

const std::vector<LinkStats>& Plan::links() const {
  return checked().links;
}

const LocalPlan& Plan::local(Rank rank) const {
  detail::check_rank(rank, layout().ranks());
  return checked().local[rank];
}

const Estimate& Plan::estimate() const {
  return checked().estimate;
}

const std::vector<Candidate>& Plan::candidates() const {
  return checked().candidates;
}

void Plan::verify() const {
  detail::audit(checked());
}

} // namespace aigpu::ccl
