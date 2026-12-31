// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/tensor.hpp>
#include "internal.hpp"

#include <array>

namespace aigpu::b2::detail {

inline std::size_t magnitude(std::ptrdiff_t value) noexcept {
  return value < 0 ? std::size_t(-(value + 1)) + 1 : static_cast<std::size_t>(value);
}

/// The layout constructor checked both ends of every reachable coordinate.
inline std::size_t advance(std::size_t origin, std::ptrdiff_t stride,
                           std::size_t count) noexcept {
  const auto delta = magnitude(stride) * count;
  return stride < 0 ? origin - delta : origin + delta;
}

inline void check_readable(const TensorView& view) {
  require(Access::owner(view.storage()) != nullptr, Code::invalid_handle, "empty tensor storage");
  require(view.storage().active(), Code::retired, "retired tensor storage");
}

inline Use output_use(const TensorView& view, bool preserve = false) {
  check_readable(view);
  require(view.writable(), Code::invalid_argument, "tensor destination can overlap itself");
  return {view.storage(), preserve || !view.dense() ? Mode::read_write : Mode::write};
}

struct CopyAxis {
  std::size_t extent;
  std::ptrdiff_t output;
  std::ptrdiff_t input;
};

/// A collapsed rectangular traversal. One axis may be addressed by a runtime index.
class CopyLayout final {
public:
  CopyLayout(const TensorView& destination, const TensorView& source,
             std::size_t indexed_axis = TensorView::max_rank);

  void run(std::uint8_t* destination, const std::uint8_t* source,
           std::size_t output_index = 0, std::size_t input_index = 0) const noexcept;

  std::size_t blocks() const noexcept;
  std::size_t bytes_per_block() const noexcept;

private:
  std::size_t output_;
  std::size_t input_;
  std::ptrdiff_t output_step_ = 0;
  std::ptrdiff_t input_step_ = 0;
  std::size_t blocks_ = 1;
  std::size_t bytes_per_block_;
  std::vector<CopyAxis> axes_;
};

} // namespace aigpu::b2::detail
