// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"

#include <aigpu/drm_program.h>
#include <aigpu/drm_page_move.hpp>

namespace aigpu::b2::capi {

template <> inline constexpr auto object_type<drm::Program> = aigpuObjectType(AIGPU_TYPE_DRM_PROGRAM);
template <> inline constexpr auto object_type<drm::Report> = aigpuObjectType(AIGPU_TYPE_DRM_REPORT);
template <> inline constexpr auto object_type<drm::PageMove> = aigpuObjectType(AIGPU_TYPE_DRM_MOVE);
template <> inline constexpr auto object_type<drm::PageBatches> = aigpuObjectType(AIGPU_TYPE_DRM_BATCHES);
template <> inline constexpr auto object_type<drm::BatchReport> = aigpuObjectType(AIGPU_TYPE_DRM_BATCH_REPORT);

namespace driver {

inline drm::Budget budget(const aigpuDrmBudget* options) {
  return options ? drm::Budget{options->sweeps, options->faults, options->cookie} : drm::Budget{};
}

inline aigpuDrmCost cost(const drm::Cost& c) {
  return {c.read_bytes, c.written_bytes, c.wire_bytes, c.padded_bytes, c.commands, c.submissions, c.lanes};
}

struct Operands {
  drm::Region destination;
  drm::Region source;
};

Operands operands(const aigpuDrmInstruction& instruction);

} // namespace driver
} // namespace aigpu::b2::capi
