// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <ATen/MemoryOverlap.h>
#include <ATen/core/Tensor.h>

#include <algorithm>
#include <cstdint>
#include <limits>
#include <utility>
#include <vector>

namespace aigpu::framework {

// TensorIterator's ordinary assertion allows MemOverlap::TooHard.
// A second visit to one such address could, for example, unscale a
// gradient twice. Prove separation of the nested stride intervals
// before any write. A layout we cannot prove is rejected.
inline void check_distinct_elements(const at::Tensor& tensor) {
  if (tensor.numel() < 2 || at::has_internal_overlap(tensor) == at::MemOverlap::No) {
    return;
  }
  std::vector<std::pair<uint64_t, uint64_t>> dimensions;
  for (int64_t i = 0; i < tensor.dim(); ++i) {
    if (tensor.size(i) > 1) {
      TORCH_CHECK(tensor.stride(i) > 0, "cannot write an overlapping tensor");
      dimensions.emplace_back(tensor.stride(i), tensor.size(i));
    }
  }
  std::sort(dimensions.begin(), dimensions.end());
  uint64_t extent = 1;
  for (const auto& [step, size] : dimensions) {
    TORCH_CHECK(step >= extent, "cannot establish non-overlapping tensor elements");
    TORCH_CHECK((size - 1) <= (std::numeric_limits<uint64_t>::max() - extent) / step,
                "stride extent overflow");
    extent += step * (size - 1);
  }
}

} // namespace aigpu::framework
