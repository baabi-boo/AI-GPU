// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reader.hpp"

namespace aigpu::blas::weights {

using Pack = aigpu_weight_pack_args;
using Statistics = aigpu_weight_statistics;
using Gptq = aigpu_gptq_arrays;

Status inspect(Span<const uint8_t> storage, Shape& shape, Sizes& sizes);
Status unpack(Span<const uint8_t> storage, Span<float> output);
Status pack(const Shape& shape, const Pack& args, Span<uint8_t> image, Statistics* statistics);
Status import_gptq(const Shape& shape, const Gptq& args, Span<uint8_t> image);

namespace detail {

inline constexpr uint8_t magic[] = {'A', 'I', 'G', 'P', 'U', 'W', '0', '1'};

/// Validate an exact-sized mandatory span or require a null pointer
/// when the associated count is zero.
template <typename T>
Status exact(T* data, uint64_t size, size_t expected) {
  if (size != expected) {
    return Status::invalid_layout;
  }
  if (!size && data) {
    return Status::invalid_argument;
  }
  return Span<T>{data, expected}.check(expected);
}

template <typename T>
kernels::Region range(T* data, size_t size) {
  return Span<T>{data, size}.region(size);
}

} // namespace detail
} // namespace aigpu::blas::weights
