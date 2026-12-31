// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/types.hpp>
#include <memory>

namespace aigpu::ccl {

/// A rank's location in an application-supplied topology. A device is
/// local to one host. Dies and partitions are local to a device.
struct Endpoint {
  std::uint32_t host;
  std::uint32_t device;
  std::uint32_t die;
  std::uint32_t partition = 0;

  bool operator==(const Endpoint& other) const noexcept;
  bool operator<(const Endpoint& other) const noexcept;
};

enum class Fabric : std::uint8_t {
  local,
  d2d,
  pcie,
  network
};

const char* name(Fabric fabric) noexcept;

struct Profile {
  Fabric fabric;
  std::uint32_t latency_ns;
  std::uint32_t bytes_per_us;

  void validate() const;
  std::uint64_t serialization_ns(std::uint64_t bytes) const;
  std::uint64_t cost_ns(std::uint64_t bytes) const;
};

/// Directed links model independent capacity. Distinct ports permit
/// parallel paths. Contention IDs allow several links to share one
/// additional bandwidth budget. Zero means no shared bottleneck.
struct Link {
  Rank from;
  Rank to;
  Profile profile;
  std::uint32_t port = 0;
  std::uint32_t contention = 0;
};

struct Route {
  std::uint64_t latency_ns = 0;
  std::uint64_t estimated_ns = 0;
  std::uint32_t bottleneck_bytes_per_us = 0;
  std::vector<std::size_t> links;
};

struct Group {
  std::uint32_t host;
  std::uint32_t device;
  std::vector<Rank> members;
};

namespace detail {
struct Network;
struct Routing;
}

class Routes;

class Topology final {
public:
  static Topology create(std::vector<Endpoint> endpoints, std::vector<Link> links);
  static Topology uniform(Rank ranks, Profile connection);
  static Topology grouped(std::vector<Rank> dies_per_device, Profile intra, Profile inter);

  Rank size() const;
  const Endpoint& endpoint(Rank rank) const;
  Rank rank(const Endpoint& endpoint) const;
  const std::vector<Endpoint>& endpoints() const;
  const std::vector<Link>& links() const;
  const std::vector<Group>& groups() const;
  std::size_t group(Rank rank) const;

  /// Compute shortest directed paths for a representative message. Equal
  /// paths favor fewer hops, then a deterministic edge ordering.
  Routes route(std::uint64_t bytes) const;

  /// Keep the requested rank order and only links between these ranks.
  /// A disconnected induced subgraph is rejected.
  Topology subset(const std::vector<Rank>& ranks) const;

private:
  explicit Topology(std::shared_ptr<const detail::Network> network);
  const detail::Network& checked() const;
  std::shared_ptr<const detail::Network> network_;
};

class Routes final {
public:
  const Topology& topology() const;
  std::uint64_t sample_bytes() const;
  const Route& get(Rank source, Rank destination) const;
  std::vector<Rank> path(Rank source, Rank destination) const;

  /// Greedy directed cycle with bounded segment reversal improvements.
  /// The first rank is retained at index zero.
  std::vector<Rank> ring(Rank first = 0) const;
  std::uint64_t cycle_cost(const std::vector<Rank>& order) const;

private:
  friend class Topology;
  explicit Routes(std::shared_ptr<const detail::Routing> routing);
  const detail::Routing& checked() const;
  std::shared_ptr<const detail::Routing> routing_;
};

} // namespace aigpu::ccl
