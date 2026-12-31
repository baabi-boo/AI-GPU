// SPDX-License-Identifier: Apache-2.0
#include "image.hpp"

namespace aigpu::blas::weights {
namespace detail {
namespace {

Status read_header(Span<const uint8_t> storage, Shape& shape, Sizes& sizes) {
  Status status = storage.check(storage.size);
  if (status != Status::ok) {
    return status;
  }
  if (storage.size < header_bytes) {
    return Status::insufficient_storage;
  }
  const uint8_t* p = storage.data;
  for (size_t i = 0; i < sizeof(magic); ++i) {
    if (p[i] != magic[i]) {
      return Status::malformed;
    }
  }
  if (read32(p + 8) != header_bytes || read64(p + 56) != 0) {
    return Status::unsupported;
  }
  shape = {read32(p + 12), read32(p + 16), read32(p + 20), read32(p + 24),
           read32(p + 28), read32(p + 32), read32(p + 36), 0};
  status = requirements(shape, sizes);
  if (status != Status::ok) {
    return status;
  }
  if (read64(p + 40) != sizes.image_bytes || read64(p + 48) != sizes.record_bytes
      || sizes.image_bytes != storage.size) {
    return Status::invalid_layout;
  }
  return Status::ok;
}

Status maps(const uint8_t* data, const Shape& s) {
  if (!ordered(s)) {
    return Status::ok;
  }
  const uint8_t* order = data + header_bytes;
  const uint8_t* inverse = order + size_t(s.cols) * 4;
  for (size_t i = 0; i < s.cols; ++i) {
    size_t index = read32(order + i * 4);
    if (index >= s.cols || read32(inverse + index * 4) != i) {
      return Status::malformed;
    }
  }
  return Status::ok;
}

Status record(const uint8_t* p, const Shape& s, const Sizes& sizes, size_t count) {
  float scale = read_float(p);
  uint32_t zero = read32(p + 4);
  if (!kernels::finite(scale) || scale <= 0) {
    return Status::malformed;
  }
  if (zero > levels(s) || (s.encoding != AIGPU_WEIGHT_AFFINE && zero != canonical_zero(s))) {
    return Status::malformed;
  }
  size_t bits = count * s.bits;
  const uint8_t* codes = p + 8;
  if (bits % 8 && (codes[bits / 8] >> (bits % 8))) {
    return Status::malformed;
  }
  for (size_t i = 8 + kernels::ceil_div(bits, 8); i < sizes.override_offset; ++i) {
    if (p[i]) {
      return Status::malformed;
    }
  }
  uint32_t prior = 0;
  for (size_t i = 0; i < s.outliers; ++i) {
    auto pair = p + sizes.override_offset + 8 * i;
    uint32_t index = read32(pair);
    if (index == UINT32_MAX) {
      if (read32(pair + 4)) {
        return Status::malformed;
      }
    } else if ((i && index <= prior) || index >= count || !kernels::finite(read_float(pair + 4))
               || extract(codes, index, s) != zero) {
      return Status::malformed;
    }
    prior = index;
  }
  for (size_t j = 0; j < count; ++j) {
    uint32_t code = extract(codes, j, s);
    if (!kernels::finite(unit(s.encoding, code, zero) * scale)) {
      return Status::nonfinite;
    }
  }
  return Status::ok;
}

} // namespace
} // namespace detail

Status inspect(Span<const uint8_t> storage, Shape& shape, Sizes& sizes) {
  Shape s;
  Sizes layout;
  Status status = detail::read_header(storage, s, layout);
  if (status == Status::ok) {
    status = detail::maps(storage.data, s);
  }
  if (status != Status::ok) {
    return status;
  }
  for (size_t row = 0; row < s.rows; ++row) {
    for (size_t group = 0; group < layout.groups; ++group) {
      const uint8_t* p = storage.data + detail::offset(layout, row, group);
      status = detail::record(p, s, layout, group_size(s, group));
      if (status != Status::ok) {
        return status;
      }
    }
  }
  auto image = storage.region(storage.size);
  auto metadata = detail::range(&shape, 1);
  auto dimensions = detail::range(&sizes, 1);
  if (image.overlaps(metadata) || image.overlaps(dimensions) || metadata.overlaps(dimensions)) {
    return Status::overlap;
  }
  shape = s;
  sizes = layout;
  return Status::ok;
}

Status unpack(Span<const uint8_t> storage, Span<float> output) {
  Shape s;
  Sizes sizes;
  Status status = inspect(storage, s, sizes);
  if (status != Status::ok) {
    return status;
  }
  size_t count;
  if (!kernels::checked_mul(s.rows, s.cols, count)) {
    return Status::overflow;
  }
  status = detail::exact(output.data, output.size, count);
  if (status != Status::ok) {
    return status;
  }
  if (storage.region(storage.size).overlaps(output.region(count))) {
    return Status::overlap;
  }
  detail::Records records;
  status = records.open(s, storage);
  if (status != Status::ok) {
    return status;
  }
  // Validation covers every decoded value before publication.
  for (size_t row = 0; row < s.rows; ++row) {
    for (size_t col = 0; col < s.cols; ++col) {
      output[row * s.cols + records.logical(col)] = records.value(row, col);
    }
  }
  return Status::ok;
}

} // namespace aigpu::blas::weights
