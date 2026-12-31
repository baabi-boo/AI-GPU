// SPDX-License-Identifier: Apache-2.0
#include "cache.hpp"

namespace aigpu::b2::drm {
namespace impl {

std::uint8_t preference(std::optional<Domain> domain) {
  return domain ? static_cast<std::uint8_t>(resident_domain(*domain)) : 0;
}

void validate_reclaim(Reclaim policy) {
  require(policy.priority <= DRM_AIGPU_PRIORITY_MAX, Code::invalid_argument,
          "invalid DRM pressure ceiling");
}

drm_aigpu_advice encode(Advice advice) {
  require(advice.priority <= DRM_AIGPU_PRIORITY_MAX, Code::invalid_argument,
          "invalid DRM page priority");
  drm_aigpu_advice value{};
  value.preferred = preference(advice.preferred);
  value.priority = advice.priority;
  value.flags = advice.retain ? DRM_AIGPU_RETAIN : 0;
  return value;
}

drm_aigpu_pressure encode(Pressure policy, bool preview) {
  validate_reclaim(policy.select);
  require(policy.limit && policy.limit <= DRM_AIGPU_TRIM_PAGES && policy.minimum <= policy.limit,
          Code::invalid_argument, "invalid DRM trim bounds");
  drm_aigpu_pressure value{};
  value.priority = policy.select.priority;
  value.oldest_through = policy.select.oldest_through;
  value.domain = preference(policy.domain);
  value.minimum = policy.minimum;
  value.limit = policy.limit;
  if (policy.select.clean_only) {
    value.flags |= DRM_AIGPU_TRIM_CLEAN;
  }
  if (preview) {
    value.flags |= DRM_AIGPU_TRIM_DRY_RUN;
  }
  return value;
}

drm_aigpu_service_policy encode(WorkingSet policy, bool preview) {
  drm_aigpu_service_policy value{};
  value.domain = preference(policy.domain);
  if (policy.eviction) {
    validate_reclaim(*policy.eviction);
    value.flags |= DRM_AIGPU_SERVICE_EVICT;
    value.priority = policy.eviction->priority;
    value.oldest_through = policy.eviction->oldest_through;
    if (policy.eviction->clean_only) {
      value.flags |= DRM_AIGPU_SERVICE_CLEAN;
    }
  }
  if (policy.fallback) {
    value.flags |= DRM_AIGPU_SERVICE_FALLBACK;
  }
  if (preview) {
    value.flags |= DRM_AIGPU_SERVICE_DRY_RUN;
  }
  return value;
}

drm_aigpu_cache accounting(const LeaseState& state) {
  drm_aigpu_cache result{};
  check(ag_cache_info(state.api(), state.id(), &result), "read DRM managed cache");
  return result;
}

static drm_aigpu_trim trim(LeaseState& state, Pressure policy, bool preview) {
  auto request = encode(policy, preview);
  drm_aigpu_trim result{};
  Lock lock(state.mutex);
  check(ag_trim(state.api(), state.id(), request, &result), "trim DRM managed pages");
  return result;
}

} // namespace impl

using impl::CacheAccess;
using impl::Lock;
using impl::check;

PageCache::PageCache(Lease lease)
  : PageCache(impl::Access::state(lease)) {
}

PageCache::PageCache(std::shared_ptr<impl::LeaseState> lease)
  : lease_(std::move(lease)) {
}

void PageCache::enable(WorkingSet policy) const {
  auto& state = *CacheAccess::state(*this);
  impl::encode(policy, false);
  Lock lock(state.mutex);
  state.working_set = policy;
  state.policy = FaultPolicy::working_set;
}

WorkingSet PageCache::policy() const {
  auto& state = *CacheAccess::state(*this);
  Lock lock(state.mutex);
  return state.working_set;
}

drm_aigpu_cache PageCache::info() const {
  auto& state = *CacheAccess::state(*this);
  Lock lock(state.mutex);
  return impl::accounting(state);
}

drm_aigpu_trim PageCache::preview(Pressure policy) const {
  return impl::trim(*CacheAccess::state(*this), policy, true);
}

drm_aigpu_trim PageCache::trim(Pressure policy) const {
  return impl::trim(*CacheAccess::state(*this), policy, false);
}

void PageCache::advise(const Region& region, Advice advice, std::uint64_t expected) const {
  auto& state = *CacheAccess::checked(*this, region);
  auto extent = impl::page_extent(region);
  auto range = impl::page_range(region, expected);
  auto value = impl::encode(advice);
  ag_tier_progress progress{};
  Lock lock(state.mutex);
  int status = ag_advise(state.api(), state.id(), range, extent, value, &progress);
  check(status, "set DRM page advice", {progress.range.completed, progress.range.version});
}

ag_tier_progress PageCache::evict(const Region& region, std::uint64_t expected) const {
  auto& state = *CacheAccess::checked(*this, region);
  auto extent = impl::page_extent(region);
  auto range = impl::page_range(region, expected);
  ag_tier_progress progress{};
  Lock lock(state.mutex);
  int status = ag_evict(state.api(), state.id(), range, extent, &progress);
  check(status, "evict DRM managed pages", {progress.range.completed, progress.range.version});
  return progress;
}

} // namespace aigpu::b2::drm
