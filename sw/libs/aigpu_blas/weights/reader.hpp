// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "layout.hpp"

namespace aigpu::blas::weights::detail {

/// The cache accepts only validated immutable images. A lane can
/// reopen their checked geometry without scanning all the records.
class Records {
public:
  Status open(const Shape& shape, Span<const uint8_t> storage) {
    Sizes sizes;
    Status status = requirements(shape, sizes);
    if (status != Status::ok) {
      return status;
    }
    status = storage.check(sizes.image_bytes);
    if (status != Status::ok) {
      return status;
    }
    if (storage.size != sizes.image_bytes) {
      return Status::invalid_layout;
    }
    shape_ = shape;
    sizes_ = sizes;
    image_ = storage.data;
    return Status::ok;
  }

  size_t groups() const {
    return sizes_.groups;
  }

  // These accesses are called only with in-range logical positions.
  size_t logical(size_t packed) const {
    return ordered(shape_) ? read32(image_ + header_bytes + 4 * packed) : packed;
  }

  size_t packed(size_t logical) const {
    return ordered(shape_) ? read32(image_ + header_bytes + 4 * (shape_.cols + logical))
                           : logical;
  }

  /// Override search is bounded independently of group width. On
  /// the common no-outlier path there is no override table read.
  float value(size_t row, size_t column) const {
    size_t group = column / shape_.group;
    size_t local = column % shape_.group;
    const uint8_t* entry = image_ + offset(sizes_, row, group);
    for (size_t i = 0; i < shape_.outliers; ++i) {
      const uint8_t* pair = entry + sizes_.override_offset + 8 * i;
      uint32_t index = read32(pair);
      if (index == local) {
        return read_float(pair + 4);
      }
      if (index > local) {
        break;
      }
    }
    uint32_t code = extract(entry + 8, local, shape_);
    return read_float(entry) * unit(shape_.encoding, code, read32(entry + 4));
  }

private:
  Shape shape_{};
  Sizes sizes_{};
  const uint8_t* image_ = nullptr;
};

} // namespace aigpu::blas::weights::detail
