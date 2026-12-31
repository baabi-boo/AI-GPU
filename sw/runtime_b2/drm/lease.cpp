// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::drm {
namespace impl {

LeaseState::~LeaseState() {
  if (context.handle) {
    file->reclaimed(&Cleanup::leases, ag_release(api(), id()));
  }
}

drm_aigpu_memory LeaseState::memory() const {
  drm_aigpu_memory result{};
  check(ag_memory_info(api(), id(), &result), "read DRM memory accounting");
  return result;
}

std::uint32_t domain_id(Domain domain) {
  switch (domain) {
  case Domain::system:
    return DRM_AIGPU_DOMAIN_SYSTEM;
  case Domain::local:
    return DRM_AIGPU_DOMAIN_LOCAL;
  case Domain::managed:
    return DRM_AIGPU_DOMAIN_MANAGED;
  default:
    throw Error(Code::invalid_argument, "unknown DRM memory domain");
  }
}

std::uint32_t resident_domain(Domain domain) {
  require(domain != Domain::managed, Code::invalid_argument, "expected a resident DRM domain");
  return domain_id(domain);
}

} // namespace impl

using impl::Access;
using impl::Lock;
using impl::check;
using impl::require;

Lease File::reserve(const ag_placement& placement, FaultPolicy policy) const {
  impl::validate_policy(policy);
  auto lease = std::make_shared<impl::LeaseState>();
  lease->file = Access::state(*this);
  lease->policy = policy;
  check(ag_acquire(lease->api(), &placement, &lease->context), "reserve DRM context");
  const auto& result = lease->context;
  auto queues = result.reservation.queues;
  std::uint32_t lanes = 0;
  for (auto bits = queues; bits; bits &= bits - 1) {
    ++lanes;
  }
  if (result.operation != DRM_AIGPU_CONTEXT_CREATE || result.reserved || !result.revision
      || result.slice >= DRM_AIGPU_MAX_SLICES || (placement.revision && placement.revision != result.revision)
      || (placement.slice != AG_ANY_SLICE && placement.slice != result.slice)
      || (placement.minimum_queues & ~queues) || lanes != placement.queue_count
      || result.reservation.local_bytes != placement.local_bytes
      || result.reservation.system_bytes != placement.system_bytes) {
    throw DriverError(-EPROTO, "verify DRM reservation");
  }
  return Lease(std::move(lease));
}

Lease::Lease(std::shared_ptr<impl::LeaseState> state)
  : state_(std::move(state)) {
}

drm_aigpu_context Lease::info() const {
  auto& state = *Access::state(*this);
  Lock lock(state.mutex);
  drm_aigpu_context result{};
  result.operation = DRM_AIGPU_CONTEXT_GET;
  result.handle = state.id();
  impl::request(*state.api(), DRM_IOCTL_AIGPU_CONTEXT, result, "query DRM context");
  const auto& original = state.context;
  if (result.handle != original.handle || result.operation != DRM_AIGPU_CONTEXT_GET
      || result.reserved || result.revision != original.revision || result.slice != original.slice
      || (result.state != DRM_AIGPU_CONTEXT_READY && result.state != DRM_AIGPU_CONTEXT_LOST)
      || std::memcmp(&result.reservation, &original.reservation, sizeof(result.reservation))) {
    throw DriverError(-EPROTO, "verify DRM context");
  }
  return result;
}

drm_aigpu_memory Lease::memory() const {
  auto& state = *Access::state(*this);
  Lock lock(state.mutex);
  return state.memory();
}

ag_vm_snapshot Lease::mappings() const {
  auto& state = *Access::state(*this);
  Lock lock(state.mutex);
  ag_vm_snapshot result{};
  check(ag_vm_read(state.api(), state.id(), &result), "read DRM mappings");
  return result;
}

Statistics Lease::statistics() const {
  auto& state = *Access::state(*this);
  Lock lock(state.mutex);
  return state.stats;
}

Region Lease::allocate(std::size_t bytes, Domain where) const {
  auto& state = *Access::state(*this);
  require(bytes > 0, Code::invalid_argument, "empty DRM allocation");
  const std::size_t mask = DRM_AIGPU_PAGE_BYTES - 1;
  const auto padded = detail::checked_add(bytes, mask) & ~mask;
  auto object = std::make_shared<impl::Object>();
  object->lease = state_;
  object->logical = bytes;
  object->storage = padded;
  object->domain = where;
  {
    Lock lock(state.mutex);
    drm_aigpu_bo result{};
    check(ag_buffer_new(state.api(), state.id(), impl::domain_id(where), padded, &result),
          "allocate DRM buffer");
    object->handle = result.handle;
  }
  return Region(std::move(object), {}, 0, bytes);
}

bool Lease::owns(const Region& region) const noexcept {
  return state_ && region.object_ && region.object_->lease == state_;
}

} // namespace aigpu::b2::drm
