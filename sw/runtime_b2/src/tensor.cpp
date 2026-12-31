// SPDX-License-Identifier: Apache-2.0
#include "tensor_internal.hpp"

#include <numeric>

namespace aigpu::b2 {

namespace {

using detail::checked_add;
using detail::checked_multiply;
using detail::magnitude;
using detail::require;

std::size_t volume(const TensorShape& shape) {
  require(!shape.empty() && shape.size() <= TensorView::max_rank,
          Code::invalid_argument, "tensor rank must be in [1, 8]");
  std::size_t count = 1;
  for (auto extent : shape) {
    require(extent > 0, Code::invalid_argument, "empty tensor axis");
    count = checked_multiply(count, extent);
  }
  return count;
}

std::ptrdiff_t signed_stride(std::size_t bytes, bool negative) {
  require(bytes <= static_cast<std::size_t>(std::numeric_limits<std::ptrdiff_t>::max()),
          Code::out_of_range, "tensor stride exceeds addressable range");
  const auto stride = static_cast<std::ptrdiff_t>(bytes);
  return negative ? -stride : stride;
}

std::ptrdiff_t scaled_stride(std::ptrdiff_t stride, std::size_t step,
                             std::size_t count, bool reverse = false) {
  if (count == 1) {
    return 0;
  }
  return signed_stride(checked_multiply(magnitude(stride), step), (stride < 0) != reverse);
}

} // namespace

TensorView TensorView::contiguous(Buffer storage, std::size_t element_bytes, TensorShape shape) {
  require(element_bytes > 0, Code::invalid_argument, "empty tensor elements");
  require(detail::Access::owner(storage) != nullptr, Code::invalid_handle, "empty tensor storage");
  const auto total = checked_multiply(volume(shape), element_bytes);
  require(total <= storage.size(), Code::out_of_range, "tensor exceeds storage");
  TensorStrides strides(shape.size());
  std::size_t stride = element_bytes;
  for (std::size_t i = shape.size(); i > 0;) {
    --i;
    strides[i] = signed_stride(stride, false);
    stride *= shape[i];
  }
  return TensorView(std::move(storage), element_bytes, std::move(shape), std::move(strides), 0);
}

TensorView TensorView::strided(Buffer storage, std::size_t element_bytes, TensorShape shape,
                               TensorStrides strides, std::size_t origin) {
  return TensorView(std::move(storage), element_bytes, std::move(shape), std::move(strides), origin);
}

TensorView::TensorView(Buffer storage, std::size_t element_bytes, TensorShape shape,
                       TensorStrides strides, std::size_t origin)
    : shape_(std::move(shape))
    , strides_(std::move(strides))
    , element_bytes_(element_bytes)
    , origin_(origin)
    , elements_(volume(shape_)) {
  require(detail::Access::owner(storage) != nullptr, Code::invalid_handle, "empty tensor storage");
  require(storage.active(), Code::retired, "retired tensor storage");
  require(element_bytes > 0, Code::invalid_argument, "empty tensor elements");
  require(rank() == strides_.size(), Code::invalid_argument, "tensor shape and stride rank differ");
  checked_multiply(elements_, element_bytes);
  std::size_t lower = 0;
  std::size_t upper = element_bytes;
  for (std::size_t i = 0; i < rank(); ++i) {
    require(shape_[i] == 1 || strides_[i] != std::numeric_limits<std::ptrdiff_t>::min(),
            Code::out_of_range, "tensor stride exceeds addressable range");
    const auto span = checked_multiply(shape_[i] - 1, magnitude(strides_[i]));
    if (strides_[i] < 0) {
      lower = checked_add(lower, span);
    } else {
      upper = checked_add(upper, span);
    }
  }
  require(lower <= origin, Code::out_of_range, "tensor reaches before storage");
  require(origin <= storage.size() && upper <= storage.size() - origin,
          Code::out_of_range, "tensor reaches past storage");
  storage_ = storage.slice(origin - lower, lower + upper);
  origin_ = lower;
  classify();
}

void TensorView::classify() {
  contiguous_ = true;
  std::size_t bytes = element_bytes_;
  TensorShape axes;
  axes.reserve(rank());
  for (std::size_t i = rank(); i > 0;) {
    --i;
    if (shape_[i] > 1) {
      axes.push_back(i);
      contiguous_ &= strides_[i] > 0 && magnitude(strides_[i]) == bytes;
      bytes *= shape_[i];
    }
  }
  // Non-overlap follows by induction over the physical strides, starting at one element.
  std::sort(axes.begin(), axes.end(), [&](std::size_t a, std::size_t b) {
    return magnitude(strides_[a]) < magnitude(strides_[b]);
  });
  writable_ = true;
  std::size_t covered = element_bytes_;
  for (auto axis : axes) {
    const auto stride = magnitude(strides_[axis]);
    if (stride < covered) {
      writable_ = false;
      break;
    }
    covered += stride * (shape_[axis] - 1);
  }
}

Buffer TensorView::storage() const {
  return storage_;
}

std::size_t TensorView::rank() const noexcept {
  return shape_.size();
}

std::size_t TensorView::elements() const noexcept {
  return elements_;
}

std::size_t TensorView::element_bytes() const noexcept {
  return element_bytes_;
}

std::size_t TensorView::packed_bytes() const noexcept {
  return elements_ * element_bytes_;
}

const TensorShape& TensorView::shape() const noexcept {
  return shape_;
}

const TensorStrides& TensorView::strides() const noexcept {
  return strides_;
}

std::size_t TensorView::extent(std::size_t axis) const {
  require(axis < rank(), Code::out_of_range, "tensor axis");
  return shape_[axis];
}

std::ptrdiff_t TensorView::stride(std::size_t axis) const {
  require(axis < rank(), Code::out_of_range, "tensor stride axis");
  return strides_[axis];
}

std::size_t TensorView::origin() const noexcept {
  return origin_;
}

std::size_t TensorView::offset(const TensorShape& coordinates) const {
  require(coordinates.size() == rank(), Code::invalid_argument, "tensor index rank");
  std::size_t position = origin_;
  for (std::size_t i = 0; i < rank(); ++i) {
    require(coordinates[i] < shape_[i], Code::out_of_range, "tensor index");
    position = detail::advance(position, strides_[i], coordinates[i]);
  }
  return position;
}

std::size_t TensorView::offset(std::size_t index) const {
  require(index < elements_, Code::out_of_range, "linear tensor index");
  if (contiguous_) {
    return index * element_bytes_;
  }
  std::size_t position = origin_;
  for (std::size_t i = rank(); i > 0 && index > 0;) {
    --i;
    position = detail::advance(position, strides_[i], index % shape_[i]);
    index /= shape_[i];
  }
  return position;
}

bool TensorView::contiguous() const noexcept {
  return contiguous_;
}

bool TensorView::dense() const noexcept {
  return writable_ && storage_.size() == packed_bytes();
}

bool TensorView::writable() const noexcept {
  return writable_;
}

TensorView TensorView::slice(std::size_t axis, std::size_t first, std::size_t count,
                             std::ptrdiff_t step) const {
  const auto width = extent(axis);
  require(count > 0 && step != 0, Code::invalid_argument, "empty slice or zero step");
  require(first < width, Code::out_of_range, "slice origin");
  const auto available = step < 0 ? first : width - first - 1;
  require(count - 1 <= available / magnitude(step), Code::out_of_range, "slice exceeds axis");
  const auto begin = detail::advance(origin_, strides_[axis], first);
  auto shape = shape_;
  auto strides = strides_;
  shape[axis] = count;
  strides[axis] = scaled_stride(strides_[axis], magnitude(step), count, step < 0);
  return strided(storage_, element_bytes_, std::move(shape), std::move(strides), begin);
}

TensorView TensorView::window(const TensorShape& first, TensorShape shape) const {
  const auto begin = offset(first);
  require(shape.size() == rank(), Code::invalid_argument, "window rank");
  for (std::size_t i = 0; i < rank(); ++i) {
    require(shape[i] <= shape_[i] - first[i], Code::out_of_range, "window exceeds tensor");
  }
  return strided(storage_, element_bytes_, std::move(shape), strides_, begin);
}

TensorView TensorView::reverse(std::size_t axis) const {
  const auto width = extent(axis);
  return slice(axis, width - 1, width, -1);
}

TensorView TensorView::permute(const TensorShape& order) const {
  require(order.size() == rank(), Code::invalid_argument, "permutation rank");
  TensorShape shape(rank());
  TensorStrides strides(rank());
  std::array<bool, max_rank> used{};
  for (std::size_t i = 0; i < rank(); ++i) {
    const auto axis = order[i];
    require(axis < rank() && !used[axis], Code::invalid_argument, "invalid permutation");
    used[axis] = true;
    shape[i] = shape_[axis];
    strides[i] = strides_[axis];
  }
  return strided(storage_, element_bytes_, std::move(shape), std::move(strides), origin_);
}

TensorView TensorView::transpose(std::size_t a, std::size_t b) const {
  require(a < rank() && b < rank(), Code::out_of_range, "transpose axis");
  TensorShape order(rank());
  std::iota(order.begin(), order.end(), std::size_t{0});
  std::swap(order[a], order[b]);
  return permute(order);
}

TensorView TensorView::broadcast(TensorShape shape) const {
  require(shape.size() >= rank() && shape.size() <= max_rank,
          Code::invalid_argument, "broadcast rank");
  TensorStrides strides(shape.size(), 0);
  const auto skip = shape.size() - rank();
  for (std::size_t i = 0; i < rank(); ++i) {
    require(shape_[i] == 1 || shape_[i] == shape[skip + i],
            Code::invalid_argument, "broadcast requires a singleton axis");
    if (shape_[i] > 1) {
      strides[skip + i] = strides_[i];
    }
  }
  return strided(storage_, element_bytes_, std::move(shape), std::move(strides), origin_);
}

TensorView TensorView::reshape(TensorShape shape) const {
  require(contiguous_, Code::invalid_argument, "reshape requires a contiguous tensor");
  require(volume(shape) == elements_, Code::invalid_argument, "reshape changes element count");
  return contiguous(storage_, element_bytes_, std::move(shape));
}

TensorView TensorView::windows(std::size_t axis, std::size_t width, std::size_t step,
                               std::size_t dilation) const {
  const auto size = extent(axis);
  require(rank() < max_rank, Code::out_of_range, "windows exceed tensor rank limit");
  require(width > 0 && step > 0 && dilation > 0, Code::invalid_argument, "invalid window geometry");
  const auto span = checked_add(1, checked_multiply(width - 1, dilation));
  require(span <= size, Code::out_of_range, "window exceeds axis");
  const auto count = 1 + (size - span) / step;
  auto shape = shape_;
  auto strides = strides_;
  shape[axis] = count;
  strides[axis] = scaled_stride(strides_[axis], step, count);
  shape.insert(shape.begin() + axis + 1, width);
  strides.insert(strides.begin() + axis + 1, scaled_stride(strides_[axis], dilation, width));
  return strided(storage_, element_bytes_, std::move(shape), std::move(strides), origin_);
}

} // namespace aigpu::b2
