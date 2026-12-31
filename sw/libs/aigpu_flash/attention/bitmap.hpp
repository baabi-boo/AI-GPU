// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "broadcast.hpp"

namespace aigpu::flash::attention {

/// External masks are byte-per-boolean arrays. The row kernels consume
/// little-endian bitmaps. Pack each distinct source row once and copy its
/// short packed representation to the rows sharing that projection.
class Bitmap {
public:
  static Status plan(const Geometry& grid, Broadcast axes, Bitmap& output) {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    if (!axes.valid()) {
      return Status::invalid_argument;
    }
    Bitmap result;
    result.grid_ = grid;
    result.axes_ = axes;
    result.pitch_ = kernels::ceil_div(grid.keys, 8);
    if (!kernels::checked_mul(grid.query_rows(), result.pitch_, result.bytes_)
        || !kernels::checked_mul(axes.rows(grid), grid.keys, result.elements_)
        || result.bytes_ > PTRDIFF_MAX || result.elements_ > PTRDIFF_MAX) {
      return Status::overflow;
    }
    output = result;
    return Status::ok;
  }

  size_t pitch() const {
    return pitch_;
  }

  size_t elements() const {
    return elements_;
  }

  size_t bytes() const {
    return bytes_;
  }

  Status pack(Span<const uint8_t> source, Span<uint8_t> packed) const {
    if (!bytes_) {
      return Status::wrong_order;
    }
    Status status = source.check(elements_);
    if (status == Status::ok) {
      status = packed.check(bytes_);
    }
    if (status != Status::ok) {
      return status;
    }
    if (source.region(elements_).overlaps(packed.region(bytes_))) {
      return Status::overlap;
    }
    for (size_t i = 0; i < elements_; ++i) {
      if (source[i] > 1) {
        return Status::malformed;
      }
    }
    size_t rows = axes_.rows(grid_);
    for (size_t row = 0; row < rows; ++row) {
      const auto* values = source.data + row * grid_.keys;
      uint8_t* origin = nullptr;
      status = axes_.visit(grid_, row, [&](size_t index) {
        uint8_t* target = packed.data + index * pitch_;
        if (!origin) {
          encode(values, target);
          origin = target;
        } else {
          for (size_t i = 0; i < pitch_; ++i) {
            target[i] = origin[i];
          }
        }
        return Status::ok;
      });
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Geometry grid_;
  Broadcast axes_;
  size_t elements_ = 0;
  size_t pitch_ = 0;
  size_t bytes_ = 0;

  void encode(const uint8_t* values, uint8_t* target) const {
    size_t key = 0;
    for (size_t byte = 0; byte < pitch_; ++byte) {
      uint8_t bits = 0;
      for (unsigned shift = 0; shift < 8 && key < grid_.keys; ++shift) {
        bits |= static_cast<uint8_t>(values[key++] << shift);
      }
      target[byte] = bits;
    }
  }
};

} // namespace aigpu::flash::attention
