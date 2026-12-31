// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"

#include <aigpu/tensor.h>
#include <aigpu/tensor.hpp>

namespace aigpu::b2::capi {

static_assert(TensorView::max_rank == AIGPU_MAX_RANK);
template <> inline constexpr auto object_type<TensorView> = aigpuObjectType(AIGPU_TYPE_TENSOR);

template <typename T>
std::vector<T> axes(std::size_t rank, const T* values) {
  require(rank != 0, Code::invalid_argument, "missing tensor axes");
  check_array(values, rank, TensorView::max_rank);
  return std::vector<T>(values, values + rank);
}

} // namespace aigpu::b2::capi
