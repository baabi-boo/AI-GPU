// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

using namespace aigpu::ccl;
using namespace aigpu::ccl::capi;

namespace {

Profile profile(const aigpuCclProfile& value) {
  return {checked(value.fabric, Fabric::network), value.latency_ns, value.bytes_per_us};
}

Endpoint endpoint(const aigpuCclEndpoint& value) {
  return {value.host, value.device, value.die, value.partition};
}

} // namespace

aigpuCclStatus aigpuCclCreateTopology(const aigpuCclEndpoint* endpoints, size_t ranks,
                                     const aigpuCclLink* links, size_t count,
                                     aigpuCclTopology* topology) {
  return protect([&] {
    auto& destination = required(topology);
    require(ranks && ranks <= max_ranks, Code::invalid_rank, "invalid collective rank count");
    require(count <= 65536, Code::resource_limit, "too many topology links");
    array(endpoints, ranks);
    array(links, count);
    std::vector<Endpoint> hosts;
    std::vector<Link> paths;
    hosts.reserve(ranks);
    paths.reserve(count);
    for (size_t i = 0; i < ranks; ++i) {
      hosts.push_back(endpoint(endpoints[i]));
    }
    for (size_t i = 0; i < count; ++i) {
      const auto& link = links[i];
      paths.push_back({link.source, link.destination, profile(link.profile),
                       link.port, link.contention});
    }
    destination = publish(Topology::create(std::move(hosts), std::move(paths)));
  });
}

aigpuCclStatus aigpuCclCreateUniform(uint32_t ranks, const aigpuCclProfile* connection,
                                    aigpuCclTopology* topology) {
  return protect([&] {
    auto& destination = required(topology);
    destination = publish(Topology::uniform(ranks, profile(required(connection))));
  });
}

aigpuCclStatus aigpuCclCreateGrouped(const uint32_t* dies_per_device, size_t devices,
                                    const aigpuCclProfile* intra, const aigpuCclProfile* inter,
                                    aigpuCclTopology* topology) {
  return protect([&] {
    auto& destination = required(topology);
    auto counts = sequence(dies_per_device, devices, max_ranks);
    destination = publish(Topology::grouped(std::move(counts), profile(required(intra)),
                                             profile(required(inter))));
  });
}

aigpuCclStatus aigpuCclSubset(aigpuCclTopology parent, const uint32_t* ranks, size_t count,
                             aigpuCclTopology* topology) {
  return protect([&] {
    auto& destination = required(topology);
    auto selected = sequence(ranks, count, max_ranks);
    destination = publish(lookup<Topology>(parent).subset(selected));
  });
}

aigpuCclStatus aigpuCclGetTopology(aigpuCclTopology topology, aigpuCclTopologyInfo* info) {
  return protect([&] {
    const auto source = lookup<Topology>(topology);
    required(info) = {source.size(), static_cast<uint32_t>(source.links().size()),
                      static_cast<uint32_t>(source.groups().size())};
  });
}

aigpuCclStatus aigpuCclGetEndpoint(aigpuCclTopology topology, uint32_t rank,
                                  aigpuCclEndpoint* result) {
  return protect([&] {
    const auto value = lookup<Topology>(topology).endpoint(rank);
    required(result) = {value.host, value.device, value.die, value.partition};
  });
}

aigpuCclStatus aigpuCclGetRank(aigpuCclTopology topology, const aigpuCclEndpoint* value,
                              uint32_t* rank) {
  return protect([&] {
    required(rank) = lookup<Topology>(topology).rank(endpoint(required(value)));
  });
}

aigpuCclStatus aigpuCclGetLink(aigpuCclTopology topology, size_t index, aigpuCclLink* link) {
  return protect([&] {
    const auto item = at(lookup<Topology>(topology).links(), index);
    aigpuCclProfile profile{static_cast<uint32_t>(item.profile.fabric),
                            item.profile.latency_ns, item.profile.bytes_per_us};
    required(link) = {item.from, item.to, profile, item.port, item.contention};
  });
}
