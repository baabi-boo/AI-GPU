// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../capi/internal.hpp"

#include <aigpu/drm_client.h>
#include <aigpu/drm_program.hpp>

namespace aigpu::b2::capi {

template <> inline constexpr auto object_type<drm::MockDevice> = aigpuObjectType(AIGPU_TYPE_DRM_BOARD);
template <> inline constexpr auto object_type<drm::File> = aigpuObjectType(AIGPU_TYPE_DRM_FILE);
template <> inline constexpr auto object_type<drm::Lease> = aigpuObjectType(AIGPU_TYPE_DRM_LEASE);
template <> inline constexpr auto object_type<drm::Region> = aigpuObjectType(AIGPU_TYPE_DRM_REGION);
template <> inline constexpr auto object_type<drm::Bridge> = aigpuObjectType(AIGPU_TYPE_DRM_BRIDGE);

namespace driver {

extern thread_local aigpuDrmFailure failure;

// Keep errno and the confirmed prefix separate from the generic runtime
// error. Asynchronous driver exceptions terminate the corresponding ticket.
template <typename Function>
aigpuResult call(Function function) noexcept {
  failure = {};
  return invoke([&] {
    try {
      function();
    } catch (const drm::DriverError& error) {
      auto progress = error.progress();
      failure = {error.status(), progress.completed, progress.guard};
      throw;
    }
  });
}

// Reserve the registry entry or validate the caller's output location
// before any work that can modify the lease, queues or page contents.
template <typename T, typename Function>
aigpuResult object(aigpuHandle* destination, Function function) noexcept {
  return call([&] {
    Output<T> result(destination);
    result.commit(function());
  });
}

template <typename T, typename Function>
aigpuResult query(T* destination, Function function) noexcept {
  return call([&] {
    auto& result = output(destination);
    result = function();
  });
}

inline drm::FaultPolicy policy(std::uint32_t value) {
  return choice(value, drm::FaultPolicy::working_set, "unknown fault policy");
}

inline drm::Domain domain(std::uint32_t value) {
  switch (value) {
  case DRM_AIGPU_DOMAIN_SYSTEM:
    return drm::Domain::system;
  case DRM_AIGPU_DOMAIN_LOCAL:
    return drm::Domain::local;
  case DRM_AIGPU_DOMAIN_MANAGED:
    return drm::Domain::managed;
  default:
    throw Error(Code::invalid_argument, "unknown memory domain");
  }
}

inline drm::Placement placement(const aigpuDrmWindow& window) {
  return {window.begin, window.end, window.alignment, window.before, window.after, flag(window.high)};
}

} // namespace driver
} // namespace aigpu::b2::capi
