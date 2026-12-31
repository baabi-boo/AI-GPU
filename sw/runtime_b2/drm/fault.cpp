// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::drm {
namespace impl {

void validate_policy(FaultPolicy policy) {
  switch (policy) {
  case FaultPolicy::manual:
  case FaultPolicy::system:
  case FaultPolicy::local:
  case FaultPolicy::prefer_system:
  case FaultPolicy::prefer_local:
  case FaultPolicy::working_set:
    return;
  default:
    throw Error(Code::invalid_argument, "unknown DRM fault policy");
  }
}

std::optional<drm_aigpu_fault> LeaseState::fault() const {
  drm_aigpu_fault result{};
  int status = ag_pending_fault(api(), id(), &result);
  if (status == -ENOENT) {
    return {};
  }
  check(status, "query DRM fault");
  return result;
}

int LeaseState::resolve(const drm_aigpu_fault& fault, std::uint32_t domain) {
  int status = ag_resolve(api(), &fault, domain);
  if (!status) {
    accumulate(domain == DRM_AIGPU_DOMAIN_SYSTEM ? stats.resolved_system : stats.resolved_local);
  }
  return status;
}

int LeaseState::service() {
  if (policy == FaultPolicy::manual) {
    return -EAGAIN;
  }
  drm_aigpu_fault pending{};
  int status = ag_pending_fault(api(), id(), &pending);
  if (status) {
    return status;
  }
  if (policy == FaultPolicy::working_set) {
    drm_aigpu_service receipt{};
    return commit_service(*this, pending, true, receipt);
  }
  bool local = policy == FaultPolicy::local || policy == FaultPolicy::prefer_local;
  status = resolve(pending, local ? DRM_AIGPU_DOMAIN_LOCAL : DRM_AIGPU_DOMAIN_SYSTEM);
  if (status == -EDQUOT && (policy == FaultPolicy::prefer_system || policy == FaultPolicy::prefer_local)) {
    status = resolve(pending, local ? DRM_AIGPU_DOMAIN_SYSTEM : DRM_AIGPU_DOMAIN_LOCAL);
    if (!status) {
      accumulate(stats.fallbacks);
    }
  }
  return status;
}

void validate_ticket(const LeaseState& state, const drm_aigpu_fault& fault) {
  impl::require(fault.context == state.id(), Code::wrong_context, "foreign DRM fault");
  impl::require(fault.ticket != 0, Code::invalid_argument, "missing DRM fault ticket");
  auto current = state.fault();
  if (!current || current->ticket != fault.ticket || current->object != fault.object
      || current->page_offset != fault.page_offset || current->address != fault.address
      || current->revision != fault.revision || current->access != fault.access) {
    throw DriverError(-ESTALE, "verify DRM fault ticket");
  }
}

} // namespace impl

using impl::Access;
using impl::Lock;

FaultPolicy Lease::policy() const {
  auto& state = *Access::state(*this);
  Lock lock(state.mutex);
  return state.policy;
}

void Lease::set_policy(FaultPolicy policy) const {
  auto& state = *Access::state(*this);
  impl::validate_policy(policy);
  Lock lock(state.mutex);
  state.policy = policy;
}

std::optional<drm_aigpu_fault> Lease::fault() const {
  auto& state = *Access::state(*this);
  Lock lock(state.mutex);
  return state.fault();
}

void Lease::resolve(const drm_aigpu_fault& fault, Domain where) const {
  auto& state = *Access::state(*this);
  auto domain = impl::resident_domain(where);
  Lock lock(state.mutex);
  impl::validate_ticket(state, fault);
  impl::check(state.resolve(fault, domain), "resolve DRM fault");
}

void Lease::cancel(const drm_aigpu_fault& fault) const {
  auto& state = *Access::state(*this);
  Lock lock(state.mutex);
  impl::validate_ticket(state, fault);
  impl::check(ag_cancel_fault(state.api(), &fault), "cancel DRM fault");
}

} // namespace aigpu::b2::drm
