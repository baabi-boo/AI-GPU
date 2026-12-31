// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/topology.hpp>
#include "common.hpp"

#include <map>

namespace aigpu::ccl::detail {

struct Network {
  std::vector<Endpoint> endpoints;
  std::vector<Link> links;
  std::map<Endpoint, Rank> ranks;
  std::vector<Group> groups;
  std::vector<std::size_t> group;
  std::vector<std::vector<std::size_t>> outgoing;

  void index();
  void validate_links();
  void check_reachability() const;
};

struct Routing {
  Routing(Topology topology, std::uint64_t bytes);

  const Route& at(Rank source, Rank destination) const;
  void compute(Rank source, const Network& net);

  Topology topology;
  std::uint64_t bytes;
  std::vector<Route> matrix;
};

} // namespace aigpu::ccl::detail
