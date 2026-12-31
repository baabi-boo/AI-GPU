// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"

#include <aigpu/drm_image.h>
#include <aigpu/drm_journal.hpp>

namespace aigpu::b2::capi {

using ArchiveRecord = std::pair<drm::Revision, std::vector<std::uint8_t>>;

template <> inline constexpr auto object_type<drm::Checkpoint> = aigpuObjectType(AIGPU_TYPE_DRM_IMAGE);
template <> inline constexpr auto object_type<drm::Restored> = aigpuObjectType(AIGPU_TYPE_DRM_RESTORED);
template <> inline constexpr auto object_type<drm::Delta> = aigpuObjectType(AIGPU_TYPE_DRM_DELTA);
template <> inline constexpr auto object_type<drm::Journal> = aigpuObjectType(AIGPU_TYPE_DRM_JOURNAL);
template <> inline constexpr auto object_type<drm::History> = aigpuObjectType(AIGPU_TYPE_DRM_LOG);
template <> inline constexpr auto object_type<ArchiveRecord> = aigpuObjectType(AIGPU_TYPE_DRM_RECORD);

namespace driver {

inline drm::ImageLimits limits(const aigpuDrmImageLimits* options) {
  if (!options) {
    return {};
  }
  return {options->storage_bytes, options->encoded_bytes, options->bindings};
}

inline aigpuDrmImageLimits image_limits(drm::ImageLimits options) {
  return {options.storage_bytes, options.encoded_bytes, options.bindings};
}

std::string_view name(const char* text);
std::vector<drm::Binding> bindings(std::size_t count, const aigpuDrmBinding* list);

} // namespace driver
} // namespace aigpu::b2::capi
