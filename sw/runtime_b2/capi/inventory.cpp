// SPDX-License-Identifier: Apache-2.0
#include "partition.hpp"

namespace aigpu::b2::capi {

aigpuMasks masks(partition::Masks value) {
  return {value.clusters, value.cache_ways, value.channels, value.queues};
}

aigpuBudget budget(const partition::Budget& value) {
  return {value.contexts, value.workers, value.memory_bytes, value.staging_bytes,
          value.queue_slots, value.dependencies, value.trace_slots, value.bandwidth_units};
}

aigpuSliceInfo slice_info(const partition::SliceInfo& value) {
  return {value.context, value.tenant, placement(value.assignment),
          static_cast<aigpuSlicePhase>(value.phase), static_cast<aigpuSliceStop>(value.reason),
          value.incident, pool_stats(value.pool)};
}

aigpuAssignment placement(const partition::Assignment& value) {
  return {value.device, masks(value.masks), value.bandwidth_units,
          context_options(value.execution), budget(value.charge())};
}

aigpuRouteStatus route_status(const partition::RouteStatus& value) {
  const auto& route = value.route;
  return {{route.source, route.destination, route.packets, route.staging_bytes},
          value.in_flight, value.staged_bytes, value.peak_in_flight, value.peak_staged_bytes,
          value.submitted, value.delivered, value.discarded, value.delivered_bytes,
          value.counter_saturated};
}

} // namespace aigpu::b2::capi

using namespace aigpu::b2::capi;
using namespace aigpu::b2::partition;

aigpuResult aigpuFabricInventory(aigpuFabric fabric, aigpuInventory* inventory) {
  return create<Inventory>(inventory, [&] { return get<Fabric>(fabric)->inventory(); });
}

aigpuResult aigpuInventoryGetInfo(aigpuInventory inventory, aigpuInventoryInfo* info) {
  return invoke([&] {
    const auto snapshot = get<Inventory>(inventory);
    output(info) = {snapshot->revision, snapshot->devices.size(), snapshot->tenants.size(),
                    snapshot->routes.size(), snapshot->slices.size(), snapshot->incidents.size()};
  });
}

aigpuResult aigpuInventoryDevice(aigpuInventory inventory, size_t index, aigpuDeviceStatus* status) {
  return invoke([&] {
    const auto snapshot = get<Inventory>(inventory);
    const auto& value = at(snapshot->devices, index);
    const auto& device = value.device;
    output(status) = {{device.board, device.die, masks(device.capacity),
                       device.bytes_per_channel, device.bandwidth_units},
                      masks(value.free), masks(value.quarantined), value.available_bandwidth};
  });
}

aigpuResult aigpuInventoryTenant(aigpuInventory inventory, size_t index, aigpuTenantStatus* status) {
  return invoke([&] {
    const auto snapshot = get<Inventory>(inventory);
    const auto& value = at(snapshot->tenants, index);
    output(status) = {{value.tenant.id, budget(value.tenant.limit)}, budget(value.used)};
  });
}

aigpuResult aigpuInventoryRoute(aigpuInventory inventory, size_t index, aigpuRouteStatus* status) {
  return invoke([&] {
    output(status) = route_status(at(get<Inventory>(inventory)->routes, index));
  });
}

aigpuResult aigpuInventorySlice(aigpuInventory inventory, size_t index, aigpuSliceInfo* info) {
  return invoke([&] {
    output(info) = slice_info(at(get<Inventory>(inventory)->slices, index));
  });
}

aigpuResult aigpuInventoryIncident(aigpuInventory inventory, size_t index, aigpuIncident* incident) {
  return create<Incident>(incident, [&] { return at(get<Inventory>(inventory)->incidents, index); });
}
