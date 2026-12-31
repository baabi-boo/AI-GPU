// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "state.hpp"

namespace aigpu::b2::drm::impl {

struct SurveyState {
  std::weak_ptr<LeaseState> owner;
  std::uint64_t stamp = 0;
  std::vector<PageRecord> pages;
};

struct CacheAccess {
  static PageCache cache(const BridgeState& bridge) {
    return PageCache(bridge.lease);
  }

  static const std::shared_ptr<LeaseState>& state(const PageCache& cache) {
    return valid(cache.lease_, "empty DRM page cache");
  }

  static const std::shared_ptr<LeaseState>& checked(const PageCache& cache, const Region& region) {
    const auto& owner = state(cache);
    require(Access::object(region)->lease == owner, Code::wrong_context, "foreign DRM cache region");
    return owner;
  }
};

Location location(const drm_aigpu_page& page);
Advice decode(drm_aigpu_advice advice);
drm_aigpu_advice encode(Advice advice);
drm_aigpu_pressure encode(Pressure policy, bool preview);
drm_aigpu_service_policy encode(WorkingSet policy, bool preview);
std::uint8_t preference(std::optional<Domain> domain);
void validate_reclaim(Reclaim policy);
drm_aigpu_cache accounting(const LeaseState& state);

} // namespace aigpu::b2::drm::impl
