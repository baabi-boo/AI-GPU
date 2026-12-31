// SPDX-License-Identifier: Apache-2.0
#include "tensor.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

AxisIndex index_vector(const aigpuAxisIndex* indices) {
  auto& index = input(indices);
  const auto width = choice(index.width, IndexWidth::i64, "invalid tensor index width");
  return {*get<Buffer>(index.storage), width, flag(index.allow_negative)};
}

std::vector<std::uint8_t> pattern(const TensorView& destination, const void* data, size_t bytes) {
  require(bytes == destination.element_bytes(), Code::invalid_argument,
          "pattern size differs from element size");
  auto first = static_cast<const std::uint8_t*>(data);
  check_array(first, bytes, PTRDIFF_MAX);
  return std::vector<std::uint8_t>(first, first + bytes);
}

} // namespace

aigpuResult aigpuCommandTensorCopy(aigpuTensor destination, aigpuTensor source,
                                   aigpuCommand* result) {
  return command(result, [&] {
    return copy_tensor(*get<TensorView>(destination), *get<TensorView>(source));
  });
}

aigpuResult aigpuCommandTensorPack(aigpuBuffer destination, aigpuTensor source,
                                   aigpuCommand* result) {
  return command(result, [&] {
    return pack_tensor(*get<Buffer>(destination), *get<TensorView>(source));
  });
}

aigpuResult aigpuCommandTensorUnpack(aigpuTensor destination, aigpuBuffer source,
                                     aigpuCommand* result) {
  return command(result, [&] {
    return unpack_tensor(*get<TensorView>(destination), *get<Buffer>(source));
  });
}

aigpuResult aigpuCommandTensorFill(aigpuTensor destination, const void* element, size_t bytes,
                                   aigpuCommand* result) {
  return command(result, [&] {
    const auto view = get<TensorView>(destination);
    return fill_tensor(*view, pattern(*view, element, bytes));
  });
}

aigpuResult aigpuCommandTensorConcat(aigpuTensor destination, size_t axis,
                                     size_t count, const aigpuTensor* sources,
                                     aigpuCommand* result) {
  return command(result, [&] {
    auto parts = objects<TensorView>(count, sources, 1023);
    return concatenate(*get<TensorView>(destination), axis, parts);
  });
}

aigpuResult aigpuCommandTensorSplit(size_t count, const aigpuTensor* destinations,
                                    size_t axis, aigpuTensor source, aigpuCommand* result) {
  return command(result, [&] {
    auto parts = objects<TensorView>(count, destinations, 1023);
    return split(parts, axis, *get<TensorView>(source));
  });
}

aigpuResult aigpuCommandTensorGather(aigpuTensor destination, aigpuTensor source, size_t axis,
                                     const aigpuAxisIndex* indices, aigpuCommand* result) {
  return command(result, [&] {
    auto selected = index_vector(indices);
    return gather(*get<TensorView>(destination), *get<TensorView>(source), axis, selected);
  });
}

aigpuResult aigpuCommandTensorScatter(aigpuTensor destination, aigpuTensor source, size_t axis,
                                      const aigpuAxisIndex* indices, aigpuDuplicatePolicy policy,
                                      aigpuCommand* result) {
  return command(result, [&] {
    auto selected = index_vector(indices);
    auto duplicates = choice(policy, DuplicatePolicy::keep_last, "invalid duplicate policy");
    return scatter(*get<TensorView>(destination), *get<TensorView>(source), axis,
                   selected, duplicates);
  });
}

aigpuResult aigpuCommandTensorPad(aigpuTensor destination, aigpuTensor source,
                                  size_t rank, const size_t* before, aigpuPadding mode,
                                  const void* element, size_t bytes, aigpuCommand* result) {
  return command(result, [&] {
    const auto target = get<TensorView>(destination);
    const auto padding = choice(mode, Padding::circular, "invalid padding mode");
    std::vector<std::uint8_t> fill;
    if (element || bytes) {
      fill = pattern(*target, element, bytes);
    }
    return pad_tensor(*target, *get<TensorView>(source), axes(rank, before), padding,
                      std::move(fill));
  });
}
