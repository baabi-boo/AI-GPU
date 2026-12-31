// SPDX-License-Identifier: Apache-2.0
#include "partition.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;
using namespace aigpu::b2::partition;

namespace {

Masks read_masks(aigpuMasks value) {
  return {value.clusters, value.cache_ways, value.channels, value.queues};
}

Budget read_budget(const aigpuBudget& value) {
  return {value.contexts, value.workers, value.memory_bytes, value.staging_bytes,
          value.queue_slots, value.dependencies, value.trace_slots, value.bandwidth_units};
}

Fabric make_fabric(const aigpuFabricOptions& options) {
  check_options(options);
  check_array(options.devices, options.device_count, max_devices);
  check_array(options.tenants, options.tenant_count, max_tenants);
  check_array(options.routes, options.route_count, options.device_count * options.device_count);
  std::vector<Device> devices;
  std::vector<Tenant> tenants;
  std::vector<Route> routes;
  devices.reserve(options.device_count);
  tenants.reserve(options.tenant_count);
  routes.reserve(options.route_count);
  for (std::size_t i = 0; i < options.device_count; ++i) {
    const auto& device = options.devices[i];
    devices.push_back({device.board, device.die, read_masks(device.capacity),
                       device.bytes_per_channel, device.bandwidth_units});
  }
  for (std::size_t i = 0; i < options.tenant_count; ++i) {
    const auto& tenant = options.tenants[i];
    tenants.push_back({tenant.id, read_budget(tenant.limit)});
  }
  for (std::size_t i = 0; i < options.route_count; ++i) {
    const auto& route = options.routes[i];
    routes.push_back({route.source, route.destination, route.packets, route.staging_bytes});
  }
  return Fabric(std::move(devices), std::move(tenants), std::move(routes));
}

Policy read_policy(const aigpuSlicePolicy* settings) {
  if (!settings) {
    return {};
  }
  check_options(*settings);
  return {choice(settings->affinity, Affinity::distinct_boards, "invalid placement affinity"),
          choice(settings->placement, Placement::spread, "invalid placement preference"),
          flag(settings->mutual_peers), settings->search_nodes, settings->expected_revision};
}

std::vector<Request> read_requests(std::size_t count, const aigpuSliceRequest* requests) {
  check_array(requests, count, max_gang);
  std::vector<Request> result;
  result.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    const auto& entry = requests[i];
    const auto units = entry.units;
    result.push_back({entry.device, {units.clusters, units.cache_ways, units.channels, units.queues},
                      read_masks(entry.exact), entry.bandwidth_units, options_from(&entry.execution)});
  }
  return result;
}

} // namespace

aigpuResult aigpuBudgetUnlimited(aigpuBudget* result) {
  return invoke([&] { output(result) = budget(Budget::unlimited()); });
}

aigpuResult aigpuSliceRequestInit(aigpuSliceRequest* request) {
  return invoke([&] {
    const Request defaults;
    const auto units = defaults.units;
    output(request) = {defaults.device, {units.clusters, units.cache_ways, units.channels, units.queues},
                       masks(defaults.exact), defaults.bandwidth_units, context_options(defaults.execution)};
  });
}

aigpuResult aigpuSlicePolicyInit(aigpuSlicePolicy* policy) {
  return invoke([&] {
    const Policy defaults;
    output(policy) = {sizeof(aigpuSlicePolicy), static_cast<aigpuAffinity>(defaults.affinity),
                      static_cast<aigpuSlicePlacement>(defaults.placement), defaults.mutual_peers,
                      defaults.search_nodes, defaults.expected_revision};
  });
}

aigpuResult aigpuFabricCreateHost(const aigpuFabricOptions* options, aigpuFabric* fabric) {
  return create<Fabric>(fabric, [&] { return make_fabric(input(options)); });
}

aigpuResult aigpuFabricPreview(aigpuFabric fabric, uint64_t tenant, size_t count,
                               const aigpuSliceRequest* requests, const aigpuSlicePolicy* policy,
                               aigpuProposal* proposal) {
  return create<Proposal>(proposal, [&] {
    return get<Fabric>(fabric)->preview(tenant, read_requests(count, requests), read_policy(policy));
  });
}

aigpuResult aigpuProposalGetInfo(aigpuProposal proposal, aigpuProposalInfo* info) {
  return invoke([&] {
    const auto plan = get<Proposal>(proposal);
    output(info) = {plan->revision, plan->tenant, plan->searched, plan->assignments.size()};
  });
}

aigpuResult aigpuProposalAssignment(aigpuProposal proposal, size_t index, aigpuAssignment* assignment) {
  return invoke([&] {
    output(assignment) = placement(at(get<Proposal>(proposal)->assignments, index));
  });
}

aigpuResult aigpuFabricProvision(aigpuFabric fabric, uint64_t tenant, size_t count,
                                 const aigpuSliceRequest* requests, const aigpuSlicePolicy* policy,
                                 aigpuSliceGroup* group) {
  return create<SliceGroup>(group, [&] {
    return get<Fabric>(fabric)->provision(tenant, read_requests(count, requests), read_policy(policy));
  });
}

aigpuResult aigpuSliceGroupCount(aigpuSliceGroup group, size_t* count) {
  return invoke([&] { output(count) = get<SliceGroup>(group)->size(); });
}

aigpuResult aigpuSliceGroupGet(aigpuSliceGroup group, size_t index, aigpuSlice* slice) {
  return create<Slice>(slice, [&] { return at(*get<SliceGroup>(group), index); });
}

aigpuResult aigpuSliceGetInfo(aigpuSlice slice, aigpuSliceInfo* info) {
  return invoke([&] { output(info) = slice_info(get<Slice>(slice)->info()); });
}

aigpuResult aigpuSliceContext(aigpuSlice slice, aigpuContext* context) {
  return create<SharedContext>(context, [&] { return get<Slice>(slice)->context(); });
}

aigpuResult aigpuSliceClose(aigpuSlice slice, uint32_t cancel_pending) {
  return invoke([&] { get<Slice>(slice)->close(flag(cancel_pending)); });
}

aigpuResult aigpuFabricQuarantine(aigpuFabric fabric, uint32_t device, const aigpuMasks* resources,
                                  uint32_t reason, aigpuIncident* incident) {
  return create<Incident>(incident, [&] {
    return get<Fabric>(fabric)->quarantine(device, read_masks(input(resources)), reason);
  });
}

aigpuResult aigpuIncidentGetInfo(aigpuIncident incident, aigpuIncidentInfo* info) {
  return invoke([&] {
    const auto event = get<Incident>(incident);
    output(info) = {event->id, event->device, masks(event->masks), event->reason, event->affected.size()};
  });
}

aigpuResult aigpuIncidentContext(aigpuIncident incident, size_t index, uint64_t* context_id) {
  return invoke([&] { output(context_id) = at(get<Incident>(incident)->affected, index); });
}

aigpuResult aigpuFabricRecover(aigpuFabric fabric, uint64_t incident_id) {
  return invoke([&] { get<Fabric>(fabric)->recover(incident_id); });
}
