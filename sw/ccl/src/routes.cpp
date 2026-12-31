// SPDX-License-Identifier: Apache-2.0
#include "network.hpp"

#include <tuple>

namespace aigpu::ccl {
namespace detail {

Routing::Routing(Topology topology, std::uint64_t bytes)
    : topology(std::move(topology))
    , bytes(bytes)
    , matrix(this->topology.size() * this->topology.size()) {}

const Route& Routing::at(Rank source, Rank destination) const {
  const auto ranks = topology.size();
  check_rank(source, ranks);
  check_rank(destination, ranks);
  return matrix[source * ranks + destination];
}

void Routing::compute(Rank source, const Network& net) {
  const auto ranks = topology.size();
  std::vector<std::uint64_t> distance(ranks, UINT64_MAX);
  std::vector<Rank> hops(ranks, UINT32_MAX);
  std::vector<std::size_t> previous(ranks, SIZE_MAX);
  std::vector<bool> settled(ranks);
  distance[source] = 0;
  hops[source] = 0;
  for (Rank step = 0; step < ranks; ++step) {
    Rank best = every_rank;
    for (Rank next = 0; next < ranks; ++next) {
      if (!settled[next] && (best == every_rank
          || std::tie(distance[next], hops[next]) < std::tie(distance[best], hops[best]))) {
        best = next;
      }
    }
    invariant(best < ranks && distance[best] != UINT64_MAX, "unreachable validated rank");
    settled[best] = true;
    for (const auto index : net.outgoing[best]) {
      const auto& edge = net.links[index];
      const auto peer = edge.to;
      if (settled[peer]) {
        continue;
      }
      const auto cost = add(distance[best], edge.profile.cost_ns(bytes));
      const auto length = hops[best] + 1;
      if (std::tie(cost, length, index) < std::tie(distance[peer], hops[peer], previous[peer])) {
        distance[peer] = cost;
        hops[peer] = length;
        previous[peer] = index;
      }
    }
  }

  for (Rank destination = 0; destination < ranks; ++destination) {
    auto& route = matrix[source * ranks + destination];
    route.estimated_ns = distance[destination];
    route.links.reserve(hops[destination]);
    Rank vertex = destination;
    while (vertex != source) {
      const auto index = previous[vertex];
      invariant(index < net.links.size() && route.links.size() < ranks, "broken route predecessor");
      const auto& link = net.links[index];
      route.links.push_back(index);
      route.latency_ns += link.profile.latency_ns;
      const auto rate = link.profile.bytes_per_us;
      if (!route.bottleneck_bytes_per_us || rate < route.bottleneck_bytes_per_us) {
        route.bottleneck_bytes_per_us = rate;
      }
      vertex = link.from;
    }
    std::reverse(route.links.begin(), route.links.end());
  }
}

} // namespace detail

Routes Topology::route(std::uint64_t bytes) const {
  detail::require(bytes > 0 && bytes <= UINT32_MAX, Code::invalid_argument,
                  "route sample must fit a nonempty 32-bit message");
  auto paths = std::make_shared<detail::Routing>(*this, bytes);
  for (Rank source = 0; source < size(); ++source) {
    paths->compute(source, checked());
  }
  return Routes(std::move(paths));
}

Routes::Routes(std::shared_ptr<const detail::Routing> routing)
    : routing_(std::move(routing)) {}

const detail::Routing& Routes::checked() const {
  detail::require(routing_ != nullptr, Code::invalid_argument, "empty routes");
  return *routing_;
}

const Topology& Routes::topology() const {
  return checked().topology;
}

std::uint64_t Routes::sample_bytes() const {
  return checked().bytes;
}

const Route& Routes::get(Rank source, Rank destination) const {
  return checked().at(source, destination);
}

std::vector<Rank> Routes::path(Rank source, Rank destination) const {
  const auto& route = get(source, destination);
  const auto& links = topology().links();
  std::vector<Rank> vertices{source};
  for (auto index : route.links) {
    vertices.push_back(links[index].to);
  }
  return vertices;
}

std::uint64_t Routes::cycle_cost(const std::vector<Rank>& order) const {
  const auto ranks = topology().size();
  detail::require(order.size() == ranks, Code::invalid_shape, "ring length differs from rank count");
  std::vector<bool> seen(ranks);
  std::uint64_t cost = 0;
  Rank previous = order.back();
  for (const auto rank : order) {
    detail::check_rank(rank, ranks);
    detail::require(!seen[rank], Code::invalid_rank, "repeated rank in ring");
    seen[rank] = true;
    cost = detail::add(cost, get(previous, rank).estimated_ns);
    previous = rank;
  }
  return cost;
}

namespace {

// Include every reversed interior edge. The two-boundary formula used
// for symmetric distances would misprice directional links.
bool improve_cycle(const Routes& routes, std::vector<Rank>& order) {
  const auto size = order.size();
  if (size < 3) {
    return false;
  }
  auto edge = [&](std::size_t first, std::size_t second) {
    return routes.get(order[first % size], order[second % size]).estimated_ns;
  };
  std::vector<std::uint64_t> forward(size);
  std::vector<std::uint64_t> backward(size);
  for (std::size_t i = 1; i < size; ++i) {
    forward[i] = detail::add(forward[i - 1], edge(i - 1, i));
    backward[i] = detail::add(backward[i - 1], edge(i, i - 1));
  }
  std::uint64_t best = 0;
  std::size_t start = 0;
  std::size_t stop = 0;
  for (std::size_t left = 1; left < size; ++left) {
    for (std::size_t right = left + 1; right < size; ++right) {
      const auto before = detail::add(forward[right] - forward[left - 1], edge(right, right + 1));
      const auto boundary = detail::add(edge(left - 1, right), edge(left, right + 1));
      const auto after = detail::add(boundary, backward[right] - backward[left]);
      if (after < before && before - after > best) {
        best = before - after;
        start = left;
        stop = right + 1;
      }
    }
  }
  if (!best) {
    return false;
  }
  std::reverse(order.begin() + start, order.begin() + stop);
  return true;
}

} // namespace

std::vector<Rank> Routes::ring(Rank first) const {
  const auto ranks = topology().size();
  detail::check_rank(first, ranks);
  std::vector<bool> used(ranks);
  std::vector<Rank> order;
  order.reserve(ranks);
  order.push_back(first);
  used[first] = true;
  while (order.size() != ranks) {
    Rank nearest = every_rank;
    std::uint64_t best = UINT64_MAX;
    for (Rank candidate = 0; candidate < ranks; ++candidate) {
      if (used[candidate]) {
        continue;
      }
      const auto cost = get(order.back(), candidate).estimated_ns;
      if (cost < best) {
        best = cost;
        nearest = candidate;
      }
    }
    detail::invariant(nearest != every_rank, "cannot extend connected ring");
    used[nearest] = true;
    order.push_back(nearest);
  }
  for (Rank pass = 0; pass < ranks; ++pass) {
    if (!improve_cycle(*this, order)) {
      break;
    }
  }
  return order;
}

} // namespace aigpu::ccl
