// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/runtime.hpp>

namespace aigpu::b2 {

using TensorShape = std::vector<std::size_t>;
using TensorStrides = std::vector<std::ptrdiff_t>;

/// An immutable affine byte layout. Negative strides reverse axes and zero strides broadcast.
class TensorView final {
public:
  static constexpr std::size_t max_rank = 8;

  /// Create a row-major view starting at the first byte of the buffer.
  static TensorView contiguous(Buffer storage, std::size_t element_bytes, TensorShape shape);

  /// The origin locates the all-zero coordinate in the supplied byte range.
  static TensorView strided(Buffer storage, std::size_t element_bytes, TensorShape shape,
                            TensorStrides strides, std::size_t origin = 0);

  /// The smallest enclosing byte range, including any holes.
  Buffer storage() const;
  std::size_t rank() const noexcept;
  std::size_t elements() const noexcept;
  std::size_t element_bytes() const noexcept;
  std::size_t packed_bytes() const noexcept;
  const TensorShape& shape() const noexcept;
  const TensorStrides& strides() const noexcept;
  std::size_t extent(std::size_t axis) const;
  std::ptrdiff_t stride(std::size_t axis) const;

  /// Offsets are relative to storage(), including after a view transformation.
  std::size_t origin() const noexcept;
  std::size_t offset(const TensorShape& coordinates) const;
  std::size_t offset(std::size_t row_major_index) const;
  bool contiguous() const noexcept;
  bool dense() const noexcept;
  bool writable() const noexcept;

  TensorView slice(std::size_t axis, std::size_t first, std::size_t count,
                   std::ptrdiff_t step = 1) const;
  TensorView window(const TensorShape& first, TensorShape shape) const;
  TensorView reverse(std::size_t axis) const;

  /// The i-th result axis takes the original axis order[i].
  TensorView permute(const TensorShape& order) const;
  TensorView transpose(std::size_t a, std::size_t b) const;

  /// Align trailing axes, adding leading axes and expanding singleton dimensions.
  TensorView broadcast(TensorShape shape) const;
  TensorView reshape(TensorShape shape) const;

  /// Replace one axis by (window index, lane). Overlapping windows are read-only.
  TensorView windows(std::size_t axis, std::size_t width, std::size_t step = 1,
                     std::size_t dilation = 1) const;

private:
  TensorView(Buffer storage, std::size_t element_bytes, TensorShape shape,
             TensorStrides strides, std::size_t origin);
  void classify();

  Buffer storage_;
  TensorShape shape_;
  TensorStrides strides_;
  std::size_t element_bytes_;
  std::size_t origin_;
  std::size_t elements_;
  bool writable_;
  bool contiguous_;
};

struct TensorCopyInfo {
  std::size_t logical_bytes;
  std::size_t staging_bytes;
  std::size_t blocks;
  std::size_t bytes_per_block;
  bool overlapping_storage;
  bool preserves_padding;
};

/// Tensor transfers read a snapshot of all inputs, including overlapping sources.
TensorCopyInfo describe_copy(const TensorView& destination, const TensorView& source);
Command copy_tensor(const TensorView& destination, const TensorView& source);
Command pack_tensor(Buffer destination, const TensorView& source);
Command unpack_tensor(const TensorView& destination, Buffer source);
Command fill_tensor(const TensorView& destination, std::vector<std::uint8_t> element);

/// Sources or destinations partition the whole axis, in argument order.
Command concatenate(const TensorView& destination, std::size_t axis,
                    const std::vector<TensorView>& sources);
Command split(const std::vector<TensorView>& destinations, std::size_t axis,
              const TensorView& source);

enum class IndexWidth : std::uint8_t { i32, i64 };

/// A packed vector of little-endian signed indices.
struct AxisIndex {
  Buffer storage;
  IndexWidth width = IndexWidth::i32;
  bool allow_negative = false;
};

/// Resolve repeated destinations in increasing order of the input index vector.
enum class DuplicatePolicy : std::uint8_t { reject, keep_first, keep_last };

/// Each destination slice reads the corresponding indexed source slice.
Command gather(const TensorView& destination, const TensorView& source,
               std::size_t axis, AxisIndex indices);

/// Unselected destination slices retain their previous contents.
Command scatter(const TensorView& destination, const TensorView& source,
                std::size_t axis, AxisIndex indices,
                DuplicatePolicy duplicates = DuplicatePolicy::reject);

enum class Padding : std::uint8_t { constant, edge, reflect, symmetric, circular };

/// The trailing padding is inferred from the destination shape.
Command pad_tensor(const TensorView& destination, const TensorView& source,
                   TensorShape before, Padding mode = Padding::constant,
                   std::vector<std::uint8_t> element = {});

} // namespace aigpu::b2
