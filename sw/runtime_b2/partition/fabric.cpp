// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <set>

namespace aigpu::b2::partition::impl {
namespace {

void validate_devices(const std::vector<Device>& devices) {
  require(!devices.empty() && devices.size() <= max_devices, Code::invalid_argument,
          "invalid device count");
  std::set<std::pair<std::uint32_t, std::uint32_t>> identities;
  for (const auto& item : devices) {
    require(identities.emplace(item.board, item.die).second, Code::invalid_argument,
            "duplicate board and die identity");
    const auto mask = item.capacity;
    require(mask.clusters && mask.cache_ways && mask.channels && mask.queues,
            Code::invalid_argument, "device is missing a required resource");
    require(item.bandwidth_units && item.bytes_per_channel, Code::invalid_argument,
            "device requires positive bandwidth and memory capacity");
    checked_multiply(item.bytes_per_channel, Units::count(mask).channels);
  }
}

void validate_tenants(std::vector<Tenant>& tenants) {
  require(!tenants.empty() && tenants.size() <= max_tenants, Code::invalid_argument,
          "invalid tenant count");
  std::sort(tenants.begin(), tenants.end(), [](const Tenant& a, const Tenant& b) {
    return a.id < b.id;
  });
  std::uint64_t previous = 0;
  for (const auto& tenant : tenants) {
    require(tenant.id && tenant.id != previous, Code::invalid_argument,
            "tenant identities must be unique and nonzero");
    previous = tenant.id;
  }
}

void charge(Inventory& result, const SliceInfo& info) {
  auto& device = result.devices[info.assignment.device];
  device.free = device.free.without(info.assignment.masks);
  require(device.available_bandwidth >= info.assignment.bandwidth_units,
          Code::internal_error, "invalid partition bandwidth accounting");
  device.available_bandwidth -= info.assignment.bandwidth_units;
  const auto found = std::lower_bound(result.tenants.begin(), result.tenants.end(), info.tenant,
                                      [](const TenantStatus& status, std::uint64_t tenant) {
                                        return status.tenant.id < tenant;
                                      });
  require(found != result.tenants.end() && found->tenant.id == info.tenant,
          Code::internal_error, "missing partition owner");
  found->used = add(found->used, info.assignment.charge());
}

} // namespace

Control::Control(std::vector<Device> inventory, std::vector<Tenant> accounts,
                 std::vector<Route> routes)
    : devices(std::move(inventory))
    , tenants(std::move(accounts)) {
  validate_devices(devices);
  validate_tenants(tenants);
  const auto count = devices.size();
  require(routes.size() <= count * count, Code::invalid_argument, "too many peer routes");
  links.resize(count * count);
  for (const auto& row : routes) {
    require(row.source < count && row.destination < count, Code::out_of_range,
            "peer route names an unknown device");
    require(row.packets && row.staging_bytes, Code::invalid_argument, "invalid peer route limits");
    auto& link = links[row.source * count + row.destination];
    require(!link, Code::invalid_argument, "duplicate directed peer route");
    link = std::make_shared<Link>(row);
  }
}

void Control::require_revision() const {
  require(revision != UINT64_MAX, Code::out_of_range, "placement revision exhausted");
}

void Control::advance() noexcept {
  if (revision != UINT64_MAX) {
    ++revision;
  }
}

void Control::refresh() {
  for (const auto& item : records) {
    auto& info = item->info;
    const auto pool = item->pool.lock();
    // Sealing happens after the last worker exits its command loop.
    // Once sealed, reserved storage can only decrease.
    const bool sealed = !pool || pool->sealed();
    info.pool = pool ? pool->stats() : PoolStats{};
    if (sealed) {
      const auto next = info.pool.reserved_bytes ? Phase::retained : Phase::released;
      if (info.phase != next) {
        info.phase = next;
        if (info.reason == Stop::none) {
          info.reason = Stop::drain;
        }
        advance();
      }
    }
  }
  records.erase(std::remove_if(records.begin(), records.end(), [](const auto& item) {
    return item->info.phase == Phase::released;
  }), records.end());
}

Inventory Control::inventory() {
  refresh();
  Inventory result;
  result.revision = revision;
  result.incidents = incidents;
  for (const auto& device : devices) {
    result.devices.push_back({device, device.capacity, {}, device.bandwidth_units});
  }
  for (const auto& tenant : tenants) {
    result.tenants.push_back({tenant, {}});
  }
  for (const auto& link : links) {
    if (link) {
      result.routes.push_back(link->status());
    }
  }
  for (const auto& incident : incidents) {
    auto& state = result.devices[incident.device];
    state.quarantined = state.quarantined.united(incident.masks);
    state.free = state.free.without(incident.masks);
  }
  for (const auto& entry : records) {
    charge(result, entry->info);
    result.slices.push_back(entry->info);
  }
  return result;
}

std::shared_ptr<Link> Control::route(std::uint32_t source, std::uint32_t destination) const {
  const auto& link = links.at(source * devices.size() + destination);
  require(link != nullptr, Code::access_denied, "no peer route between selected devices");
  return link;
}

Lease::Lease(std::shared_ptr<Control> control, std::shared_ptr<Record> record,
             std::shared_ptr<Context> context)
    : control(std::move(control))
    , record(std::move(record))
    , context(std::move(context)) {}

} // namespace aigpu::b2::partition::impl

namespace aigpu::b2::partition {

using detail::require;

Slice::Slice(std::shared_ptr<impl::Lease> lease)
    : lease_(std::move(lease)) {}

impl::Lease& Slice::checked() const {
  require(lease_ != nullptr, Code::invalid_handle, "empty partition");
  return *lease_;
}

std::uint64_t Slice::id() const noexcept {
  return lease_ ? lease_->context->id() : 0;
}

SliceInfo Slice::info() const {
  const auto& lease = checked();
  std::lock_guard<std::mutex> lock(lease.control->mutex);
  lease.control->refresh();
  return lease.record->info;
}

std::shared_ptr<Context> Slice::context() const {
  const auto& lease = checked();
  std::lock_guard<std::mutex> lock(lease.control->mutex);
  lease.control->refresh();
  require(lease.record->info.phase == Phase::active, Code::closed, "partition is stopping");
  return lease.context;
}

void Slice::close(bool cancel) const {
  const auto& lease = checked();
  detail::require_controller();
  const auto& control = lease.control;
  {
    std::lock_guard<std::mutex> lock(control->mutex);
    control->refresh();
    auto& info = lease.record->info;
    if (info.phase == Phase::active || info.phase == Phase::draining) {
      const auto requested = cancel ? Stop::cancel : Stop::drain;
      if (requested > info.reason) {
        info.reason = requested;
        info.phase = Phase::draining;
        control->advance();
      }
      detail::Access::halt(lease.record->controller, cancel);
    }
  }
  lease.context->close();
  std::lock_guard<std::mutex> lock(control->mutex);
  control->refresh();
}

Fabric::Fabric(std::vector<Device> devices, std::vector<Tenant> tenants, std::vector<Route> routes)
    : control_(std::make_shared<impl::Control>(std::move(devices), std::move(tenants),
                                               std::move(routes))) {}

impl::Control& Fabric::checked() const {
  require(control_ != nullptr, Code::invalid_handle, "empty partition fabric");
  return *control_;
}

Inventory Fabric::inventory() const {
  auto& state = checked();
  std::lock_guard<std::mutex> lock(state.mutex);
  return state.inventory();
}

Proposal Fabric::preview(std::uint64_t tenant, const std::vector<Request>& requests,
                         const Policy& policy) const {
  return impl::solve(inventory(), tenant, requests, policy);
}

std::vector<Slice> Fabric::provision(std::uint64_t tenant, const std::vector<Request>& requests,
                                     const Policy& policy) const {
  detail::require_controller();
  auto& state = checked();
  std::vector<Slice> slices;
  std::lock_guard<std::mutex> lock(state.mutex);
  const auto planned = impl::solve(state.inventory(), tenant, requests, policy);
  state.require_revision();
  slices.reserve(requests.size());
  state.records.reserve(detail::checked_add(state.records.size(), requests.size()));
  for (const auto& assignment : planned.assignments) {
    auto record = std::make_shared<impl::Record>();
    auto context = std::make_shared<Context>(assignment.execution);
    record->context = context;
    record->pool = detail::Access::partition(*context, record->controller);
    record->info.context = context->id();
    record->info.tenant = tenant;
    record->info.assignment = assignment;
    auto lease = std::make_shared<impl::Lease>(control_, std::move(record), std::move(context));
    slices.emplace_back(Slice(std::move(lease)));
  }
  // No allocations remain between the first placement and publication.
  for (const auto& slice : slices) {
    state.records.emplace_back(slice.lease_->record);
  }
  state.advance();
  return slices;
}

Peer Fabric::connect(const Slice& source, const Slice& destination) const {
  auto& state = checked();
  const auto& first = source.checked();
  const auto& second = destination.checked();
  require(first.control == control_ && second.control == control_,
          Code::wrong_context, "partition belongs to another fabric");
  require(first.record != second.record, Code::invalid_argument, "a peer needs two contexts");
  std::lock_guard<std::mutex> lock(state.mutex);
  state.refresh();
  const auto& a = first.record->info;
  const auto& b = second.record->info;
  require(a.phase == Phase::active && b.phase == Phase::active, Code::closed, "inactive peer");
  require(a.tenant == b.tenant, Code::access_denied, "cross-tenant peer access denied");
  auto link = state.route(a.assignment.device, b.assignment.device);
  return Peer(std::make_shared<impl::Permit>(std::move(link), source.lease_, destination.lease_));
}

} // namespace aigpu::b2::partition
