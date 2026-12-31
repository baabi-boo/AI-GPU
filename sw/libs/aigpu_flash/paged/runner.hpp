// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "write.hpp"
#include "packed.hpp"
#include "../runner.hpp"

namespace aigpu::flash::paged {

inline Invocation invocation(const Repack& operation) {
  return {"aigpu_paged_repack", operation.tasks(), Stage::repack};
}

inline Invocation invocation(const Validate& operation) {
  return {"aigpu_paged_validate", operation.tasks(), Stage::validate};
}

inline Invocation invocation(const Apply& operation) {
  return {"aigpu_paged_apply", operation.tasks(), Stage::quantize};
}

inline Invocation invocation(const Gather& operation) {
  return {"aigpu_paged_gather", operation.tasks(), Stage::repack};
}

inline Invocation invocation(const PagedAttention& operation) {
  return {"aigpu_paged_attention", operation.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const PagedPartial& operation) {
  return {"aigpu_paged_partial", operation.tasks(), Stage::multiply};
}

} // namespace aigpu::flash::paged
