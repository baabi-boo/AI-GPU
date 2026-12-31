// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <array>
#include <numeric>

namespace aigpu::b2::partition::impl {
namespace {

void check_dimension(std::uint32_t requested, std::uint32_t fixed) {
  require(requested && requested <= 64, Code::invalid_argument,
          "partition unit counts must be between one and 64");
  require(!fixed || requested == fixed, Code::invalid_argument,
          "fixed mask and requested unit count differ");
}

Budget validate(const Request& request, const Inventory& inventory) {
  detail::validate_options(request.execution);
  const auto units = request.units;
  const auto exact = Units::count(request.exact);
  check_dimension(units.clusters, exact.clusters);
  check_dimension(units.cache_ways, exact.cache_ways);
  check_dimension(units.channels, exact.channels);
  check_dimension(units.queues, exact.queues);
  require(request.execution.workers <= units.queues, Code::invalid_argument,
          "a partition needs at least one queue per worker");
  require(request.bandwidth_units != 0, Code::invalid_argument, "zero bandwidth reservation");
  if (request.device != any_device) {
    require(request.device < inventory.devices.size(), Code::out_of_range, "unknown device");
    const auto& device = inventory.devices[request.device].device;
    require(device.capacity.contains(request.exact), Code::invalid_argument,
            "fixed resources outside device inventory");
  } else {
    require(request.exact.empty(), Code::invalid_argument, "fixed masks require a device");
  }
  return Assignment{request.device, request.exact, request.bandwidth_units, request.execution}.charge();
}

void validate(const Inventory& inventory, std::uint64_t tenant,
              const std::vector<Request>& requests, const Policy& policy) {
  require(!requests.empty() && requests.size() <= max_gang, Code::invalid_argument,
          "invalid partition group size");
  require(policy.affinity <= Affinity::distinct_boards && policy.placement <= Placement::spread,
          Code::invalid_argument, "unsupported placement policy");
  require(policy.search_nodes && policy.search_nodes <= max_search, Code::out_of_range,
          "invalid placement search limit");
  require(!policy.expected_revision || policy.expected_revision == inventory.revision,
          Code::busy, "placement inventory has changed");
  const auto& tenants = inventory.tenants;
  const auto entry = std::find_if(tenants.begin(), tenants.end(), [&](const TenantStatus& item) {
    return item.tenant.id == tenant;
  });
  require(entry != tenants.end(), Code::access_denied, "unregistered tenant");
  auto charge = entry->used;
  for (const auto& request : requests) {
    charge = add(charge, validate(request, inventory));
  }
  require(entry->tenant.limit.allows(charge), Code::access_denied, "tenant quota exceeded");
}

std::uint64_t lowest(std::uint64_t available, std::uint32_t count, std::uint64_t fixed) {
  if (fixed) {
    return fixed;
  }
  std::uint64_t chosen = 0;
  while (count--) {
    require(available != 0, Code::internal_error, "placement count and mask disagree");
    chosen |= available & (0 - available);
    available &= available - 1;
  }
  return chosen;
}

Masks select(Masks free, const Request& request) {
  const auto exact = request.exact;
  const auto units = request.units;
  return {lowest(free.clusters, units.clusters, exact.clusters),
          lowest(free.cache_ways, units.cache_ways, exact.cache_ways),
          lowest(free.channels, units.channels, exact.channels),
          lowest(free.queues, units.queues, exact.queues)};
}

bool fits(const DeviceStatus& state, const Request& request) {
  const auto available = Units::count(state.free);
  const auto pinned = request.exact;
  const auto units = request.units;
  if ((!pinned.clusters && units.clusters > available.clusters)
      || (!pinned.cache_ways && units.cache_ways > available.cache_ways)
      || (!pinned.channels && units.channels > available.channels)
      || (!pinned.queues && units.queues > available.queues)) {
    return false;
  }
  // Capacity times bytes per channel was checked at device registration.
  return request.bandwidth_units <= state.available_bandwidth
      && request.execution.memory_limit <= state.device.bytes_per_channel * units.channels;
}

struct Candidate {
  std::uint32_t device;
  std::uint32_t free_clusters;
  std::size_t free_bandwidth;
};

class Search {
public:
  Search(const Inventory& inventory, std::uint64_t tenant, const std::vector<Request>& requests,
         const Policy& policy)
      : requests_(requests)
      , policy_(policy)
      , devices_(inventory.devices)
      , order_(requests.size()) {
    solution_.tenant = tenant;
    solution_.revision = inventory.revision;
    solution_.assignments.resize(requests_.size());
    for (const auto& entry : inventory.routes) {
      outgoing_[entry.route.source] |= UINT64_C(1) << entry.route.destination;
    }
    reserve_fixed();
    order_requests();
  }

  Proposal solve() {
    require(visit(0), Code::out_of_memory, "no feasible placement in current inventory");
    return std::move(solution_);
  }

private:
  void reserve_fixed() {
    // Reserve exact dimensions first, even on requests the search will
    // visit later. Remaining units in each resource class are fungible.
    for (const auto& request : requests_) {
      if (!request.exact.empty()) {
        auto& state = devices_[request.device];
        require(state.free.contains(request.exact), Code::busy, "fixed resource is unavailable");
        state.free = state.free.without(request.exact);
      }
    }
  }

  void order_requests() {
    std::iota(order_.begin(), order_.end(), 0);
    std::array<std::size_t, max_gang> choices{};
    for (std::size_t i = 0; i < requests_.size(); ++i) {
      const auto& request = requests_[i];
      for (std::uint32_t ordinal = 0; ordinal < devices_.size(); ++ordinal) {
        if ((request.device == any_device || request.device == ordinal)
            && fits(devices_[ordinal], request)) {
          ++choices[i];
        }
      }
    }
    std::stable_sort(order_.begin(), order_.end(), [&](std::size_t left, std::size_t right) {
      if (choices[left] != choices[right]) {
        return choices[left] < choices[right];
      }
      return requests_[left].execution.memory_limit > requests_[right].execution.memory_limit;
    });
  }

  bool connected(std::uint32_t source, std::uint32_t destination) const noexcept {
    return outgoing_[source] & (UINT64_C(1) << destination);
  }

  bool compatible(std::uint32_t device, std::size_t depth) const noexcept {
    for (std::size_t i = 0; i < depth; ++i) {
      const auto prior = solution_.assignments[order_[i]].device;
      const bool same_board = devices_[device].device.board == devices_[prior].device.board;
      switch (policy_.affinity) {
      case Affinity::unrestricted:
        break;
      case Affinity::same_device:
        if (device != prior) {
          return false;
        }
        break;
      case Affinity::same_board:
        if (!same_board) {
          return false;
        }
        break;
      case Affinity::distinct_devices:
        if (device == prior) {
          return false;
        }
        break;
      case Affinity::distinct_boards:
        if (same_board) {
          return false;
        }
        break;
      }
      if (policy_.mutual_peers && (!connected(device, prior) || !connected(prior, device))) {
        return false;
      }
    }
    return true;
  }

  std::vector<Candidate> candidates(std::size_t depth) const {
    std::vector<Candidate> result;
    const auto& request = requests_[order_[depth]];
    for (std::uint32_t ordinal = 0; ordinal < devices_.size(); ++ordinal) {
      if (request.device != any_device && request.device != ordinal) {
        continue;
      }
      const auto& state = devices_[ordinal];
      if (fits(state, request) && compatible(ordinal, depth)) {
        result.push_back({ordinal, Units::count(state.free).clusters, state.available_bandwidth});
      }
    }
    const bool compact = policy_.placement == Placement::compact;
    std::sort(result.begin(), result.end(), [compact](Candidate a, Candidate b) {
      if (a.free_clusters != b.free_clusters) {
        return compact ? a.free_clusters < b.free_clusters : a.free_clusters > b.free_clusters;
      }
      if (a.free_bandwidth != b.free_bandwidth) {
        return compact ? a.free_bandwidth < b.free_bandwidth : a.free_bandwidth > b.free_bandwidth;
      }
      return a.device < b.device;
    });
    return result;
  }

  bool visit(std::size_t depth) {
    if (depth == requests_.size()) {
      return true;
    }
    const auto index = order_[depth];
    const auto& request = requests_[index];
    for (const auto& option : candidates(depth)) {
      require(solution_.searched < policy_.search_nodes, Code::out_of_range,
              "placement search node budget exhausted");
      ++solution_.searched;
      auto& state = devices_[option.device];
      const auto original = state;
      const auto selected = select(state.free, request);
      state.free = state.free.without(selected);
      state.available_bandwidth -= request.bandwidth_units;
      solution_.assignments[index] = {option.device, selected, request.bandwidth_units,
                                      request.execution};
      if (visit(depth + 1)) {
        return true;
      }
      state = original;
    }
    return false;
  }

  const std::vector<Request>& requests_;
  const Policy& policy_;
  std::vector<DeviceStatus> devices_;
  std::vector<std::size_t> order_;
  std::array<std::uint64_t, max_devices> outgoing_{};
  Proposal solution_;
};

} // namespace

Proposal solve(const Inventory& inventory, std::uint64_t tenant,
               const std::vector<Request>& requests, const Policy& policy) {
  validate(inventory, tenant, requests, policy);
  return Search(inventory, tenant, requests, policy).solve();
}

} // namespace aigpu::b2::partition::impl
