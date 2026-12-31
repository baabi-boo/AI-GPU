// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "image.hpp"

#include <cstring>
#include <vector>

namespace aigpu::blas::weights::detail {

inline void store32(uint8_t* p, uint32_t word) {
  for (size_t i = 0; i < 4; ++i) {
    p[i] = static_cast<uint8_t>(word >> (8 * i));
  }
}

inline void store64(uint8_t* p, uint64_t word) {
  store32(p, static_cast<uint32_t>(word));
  store32(p + 4, static_cast<uint32_t>(word >> 32));
}

/// A record starts with zero padding. Each packed field is written
/// once, so the low and high halves can share two adjacent bytes.
class Entry {
public:
  Entry(uint8_t* p, const Shape& shape, const Sizes& sizes)
      : p_(p), width_(shape.bits), overrides_(p + sizes.override_offset) {
    for (size_t i = 0; i < shape.outliers; ++i) {
      store32(overrides_ + i * 8, UINT32_MAX);
    }
  }

  void affine(float scale, uint32_t zero) {
    store32(p_, quant::bits_of(scale));
    store32(p_ + 4, zero);
  }

  void code(size_t index, uint32_t raw) {
    size_t bit = index * width_;
    uint8_t* start = p_ + 8 + bit / 8;
    uint32_t field = raw << (bit % 8);
    start[0] |= static_cast<uint8_t>(field);
    if (width_ + bit % 8 > 8) {
      start[1] |= static_cast<uint8_t>(field >> 8);
    }
  }

  void preserve(size_t rank, uint32_t local, float value) {
    uint8_t* pair = overrides_ + rank * 8;
    store32(pair, local);
    store32(pair + 4, quant::bits_of(value));
  }

private:
  uint8_t* p_;
  size_t width_;
  uint8_t* overrides_;
};

/// The packed output stays private until both tables and every
/// record have passed the same checks used by resident image upload.
class Writer {
public:
  Writer(const Shape& shape, const Sizes& sizes)
      : shape_(shape), sizes_(sizes), bytes_(sizes.image_bytes, 0) {
    auto p = bytes_.data();
    std::memcpy(p, magic, sizeof(magic));
    store32(p + 8, header_bytes);
    store32(p + 12, shape.rows);
    store32(p + 16, shape.cols);
    store32(p + 20, shape.group);
    store32(p + 24, shape.bits);
    store32(p + 28, shape.encoding);
    store32(p + 32, shape.outliers);
    store32(p + 36, shape.flags);
    store64(p + 40, sizes.image_bytes);
    store64(p + 48, sizes.record_bytes);
    if (ordered(shape)) {
      std::memset(p + header_bytes, 0xff, sizes.record_offset - header_bytes);
    }
  }

  Entry entry(size_t row, size_t group) {
    return Entry(bytes_.data() + offset(sizes_, row, group), shape_, sizes_);
  }

  Status assign(size_t packed, size_t logical) {
    if (!ordered(shape_) || packed >= shape_.cols || logical >= shape_.cols) {
      return Status::invalid_argument;
    }
    uint8_t* first = bytes_.data() + header_bytes + 4 * packed;
    uint8_t* second = bytes_.data() + header_bytes + 4 * (shape_.cols + logical);
    if (read32(first) != UINT32_MAX || read32(second) != UINT32_MAX) {
      return Status::malformed;
    }
    store32(first, packed_index(logical));
    store32(second, packed_index(packed));
    return Status::ok;
  }

  size_t logical(size_t packed) const {
    return ordered(shape_) ? read32(bytes_.data() + header_bytes + 4 * packed) : packed;
  }

  Status commit(Span<uint8_t> output) const {
    Status status = exact(output.data, output.size, bytes_.size());
    Shape emitted;
    Sizes layout;
    if (status == Status::ok) {
      status = inspect({bytes_.data(), bytes_.size()}, emitted, layout);
    }
    if (status == Status::ok && !matching(emitted, shape_)) {
      return Status::incomplete;
    }
    if (status == Status::ok) {
      std::memcpy(output.data, bytes_.data(), bytes_.size());
    }
    return status;
  }

private:
  Shape shape_;
  Sizes sizes_;
  std::vector<uint8_t> bytes_;

  static uint32_t packed_index(size_t column) {
    return static_cast<uint32_t>(column);
  }
};

} // namespace aigpu::blas::weights::detail
