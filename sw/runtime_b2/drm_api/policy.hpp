// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"
#include "../drm/cache.hpp"

#include <aigpu/drm_policy.h>

namespace aigpu::b2::capi {

template <> inline constexpr auto object_type<drm::ServiceHistory> = aigpuObjectType(AIGPU_TYPE_DRM_HISTORY);
template <> inline constexpr auto object_type<drm::PageSurvey> = aigpuObjectType(AIGPU_TYPE_DRM_SURVEY);

namespace driver {

inline drm::PageCache cache(aigpuDrmLease lease) {
  return drm::PageCache(*get<drm::Lease>(lease));
}

std::optional<drm::Domain> preference(std::uint32_t domain);
drm::Advice advice(const drm_aigpu_advice& value);
drm::Pressure pressure(const drm_aigpu_pressure& value, bool allow_preview);

} // namespace driver
} // namespace aigpu::b2::capi
