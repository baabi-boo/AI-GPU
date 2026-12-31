// SPDX-License-Identifier: Apache-2.0
#include "network.hpp"

#include <tuple>

namespace aigpu::ccl {
namespace {

auto identity(const Endpoint& point) {
  return std::tie(point.host, point.device, point.die, point.partition);
}

auto address(const Link& link) {
  return std::tie(link.from, link.to, link.port);
}

} // namespace

bool Endpoint::operator==(const Endpoint& other) const noexcept {
  return identity(*this) == identity(other);
}

bool Endpoint::operator<(const Endpoint& other) const noexcept {
  return identity(*this) < identity(other);
}

const char* name(Fabric fabric) noexcept {
  switch (fabric) {
  case Fabric::local:
    return "local";
  case Fabric::d2d:
    return "d2d";
  case Fabric::pcie:
    return "pcie";
  case Fabric::network:
    return "network";
  }
  return "unknown";
}

void Profile::validate() const {
  detail::require(fabric <= Fabric::network, Code::invalid_argument, "invalid link fabric");
  detail::require(bytes_per_us != 0, Code::invalid_argument, "zero link bandwidth");
}

std::uint64_t Profile::serialization_ns(std::uint64_t bytes) const {
  validate();
  const auto whole = bytes / bytes_per_us;
  const auto remainder = bytes % bytes_per_us;
  constexpr std::uint64_t unit = 1000;
  // Bound the intermediate numerator even for a 64-bit aggregate byte count.
  const auto fraction = detail::divide_up<std::uint64_t>(remainder * unit, bytes_per_us);
  return detail::add(detail::multiply(whole, unit), fraction);
}

std::uint64_t Profile::cost_ns(std::uint64_t bytes) const {
  return detail::add<std::uint64_t>(serialization_ns(bytes), latency_ns);
}

namespace detail {

void Network::index() {
  using Key = std::pair<std::uint32_t, std::uint32_t>;
  std::map<Key, std::size_t> numbers;
  for (Rank rank = 0; rank < endpoints.size(); ++rank) {
    const auto& endpoint = endpoints[rank];
    require(ranks.emplace(endpoint, rank).second,
            Code::invalid_argument, "duplicate endpoint identity");
    const auto result = numbers.emplace(Key{endpoint.host, endpoint.device}, groups.size());
    if (result.second) {
      groups.push_back({endpoint.host, endpoint.device, {}});
    }
    group.push_back(result.first->second);
    groups[group.back()].members.push_back(rank);
  }
}

void Network::validate_links() {
  std::sort(links.begin(), links.end(), [](const Link& left, const Link& right) {
    return address(left) < address(right);
  });
  outgoing.resize(endpoints.size());
  std::map<std::uint32_t, std::uint32_t> shared;
  for (std::size_t i = 0; i < links.size(); ++i) {
    const auto& link = links[i];
    link.profile.validate();
    require(link.from < endpoints.size() && link.to < endpoints.size(),
            Code::invalid_rank, "link refers to missing endpoint");
    require(link.from != link.to, Code::invalid_argument, "self link");
    require(i == 0 || address(link) != address(links[i - 1]),
            Code::invalid_argument, "duplicate directed link port");
    if (link.contention != 0) {
      const auto entry = shared.emplace(link.contention, link.profile.bytes_per_us);
      require(entry.first->second == link.profile.bytes_per_us,
              Code::invalid_argument, "shared bandwidth budgets disagree");
    }
    outgoing[link.from].push_back(i);
  }
}

void Network::check_reachability() const {
  // A single traversal of each orientation suffices for strong connectivity.
  std::vector<std::vector<Rank>> forward(endpoints.size());
  std::vector<std::vector<Rank>> reverse(endpoints.size());
  for (const auto& link : links) {
    forward[link.from].push_back(link.to);
    reverse[link.to].push_back(link.from);
  }
  for (const auto* adjacency : {&forward, &reverse}) {
    std::vector<Rank> queue{0};
    std::vector<bool> visited(endpoints.size());
    visited[0] = true;
    for (std::size_t next = 0; next < queue.size(); ++next) {
      for (const auto peer : (*adjacency)[queue[next]]) {
        if (!visited[peer]) {
          visited[peer] = true;
          queue.push_back(peer);
        }
      }
    }
    require(queue.size() == endpoints.size(), Code::disconnected,
            "collective topology must be strongly connected");
  }
}

} // namespace detail

Topology::Topology(std::shared_ptr<const detail::Network> network)
    : network_(std::move(network)) {}

Topology Topology::create(std::vector<Endpoint> endpoints, std::vector<Link> links) {
  detail::require(!endpoints.empty() && endpoints.size() <= max_ranks, Code::invalid_rank,
                  "communicator requires one to 128 endpoints");
  detail::require(links.size() <= 65536, Code::resource_limit, "too many directed links");
  auto network = std::make_shared<detail::Network>();
  network->endpoints = std::move(endpoints);
  network->links = std::move(links);
  network->index();
  network->validate_links();
  network->check_reachability();
  return Topology(std::move(network));
}

Topology Topology::uniform(Rank ranks, Profile connection) {
  detail::rank_count(ranks);
  connection.validate();
  std::vector<Endpoint> endpoints;
  std::vector<Link> links;
  for (Rank rank = 0; rank < ranks; ++rank) {
    endpoints.push_back({0, rank, 0});
    for (Rank peer = 0; peer < ranks; ++peer) {
      if (rank != peer) {
        links.push_back({rank, peer, connection});
      }
    }
  }
  return create(std::move(endpoints), std::move(links));
}

Topology Topology::grouped(std::vector<Rank> dies_per_device, Profile intra, Profile inter) {
  intra.validate();
  inter.validate();
  std::vector<Endpoint> endpoints;
  std::vector<Link> links;
  for (Rank device = 0; device < dies_per_device.size(); ++device) {
    const auto count = dies_per_device[device];
    detail::require(count && count <= max_ranks - endpoints.size(),
                    Code::invalid_rank, "invalid device group size");
    for (Rank die = 0; die < count; ++die) {
      endpoints.push_back({0, device, die});
    }
  }
  for (Rank source = 0; source < endpoints.size(); ++source) {
    for (Rank destination = 0; destination < endpoints.size(); ++destination) {
      if (source != destination) {
        const auto local = endpoints[source].device == endpoints[destination].device;
        links.push_back({source, destination, local ? intra : inter});
      }
    }
  }
  return create(std::move(endpoints), std::move(links));
}

const detail::Network& Topology::checked() const {
  detail::require(network_ != nullptr, Code::invalid_argument, "empty topology");
  return *network_;
}

Rank Topology::size() const {
  return static_cast<Rank>(checked().endpoints.size());
}

const Endpoint& Topology::endpoint(Rank rank) const {
  detail::check_rank(rank, size());
  return checked().endpoints[rank];
}

Rank Topology::rank(const Endpoint& endpoint) const {
  const auto& table = checked().ranks;
  const auto position = table.find(endpoint);
  detail::require(position != table.end(), Code::invalid_rank, "unknown endpoint identity");
  return position->second;
}

const std::vector<Endpoint>& Topology::endpoints() const {
  return checked().endpoints;
}

const std::vector<Link>& Topology::links() const {
  return checked().links;
}

const std::vector<Group>& Topology::groups() const {
  return checked().groups;
}

std::size_t Topology::group(Rank rank) const {
  detail::check_rank(rank, size());
  return checked().group[rank];
}

Topology Topology::subset(const std::vector<Rank>& ranks) const {
  detail::require(!ranks.empty() && ranks.size() <= size(), Code::invalid_rank,
                  "invalid subgroup size");
  std::vector<Rank> mapping(size(), every_rank);
  std::vector<Endpoint> points;
  for (Rank next = 0; next < ranks.size(); ++next) {
    const auto rank = ranks[next];
    points.push_back(endpoint(rank));
    detail::require(mapping[rank] == every_rank, Code::invalid_rank, "duplicate subgroup member");
    mapping[rank] = next;
  }
  std::vector<Link> selected;
  for (auto link : links()) {
    link.from = mapping[link.from];
    link.to = mapping[link.to];
    if (link.from != every_rank && link.to != every_rank) {
      selected.push_back(link);
    }
  }
  return create(std::move(points), std::move(selected));
}

} // namespace aigpu::ccl
