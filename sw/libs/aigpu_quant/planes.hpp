// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "formats.hpp"

namespace aigpu::quant {

using kernels::Layout;
using kernels::Matrix;
using kernels::Region;
using kernels::Span;

enum class Scaling : uint8_t { uniform, mx, nvfp4 };

struct Specification {
  Format format = Format::f32;
  Scaling scaling = Scaling::uniform;
  float tensor_scale = 1.0f;

  size_t group_size() const {
    switch (scaling) {
    case Scaling::uniform:
      return 1;
    case Scaling::mx:
      return 32;
    case Scaling::nvfp4:
      return 16;
    }
    return 0;
  }

  Status check() const {
    if (!kernels::finite(tensor_scale) || tensor_scale <= 0) {
      return Status::invalid_argument;
    }
    Encoding code = encoding(format);
    if (!code.supported() || group_size() == 0) {
      return Status::unsupported;
    }
    if (scaling == Scaling::mx && (code.bits > 8 || code.integer())) {
      return Status::unsupported;
    }
    if (scaling == Scaling::nvfp4 && format != Format::e2m1) {
      return Status::unsupported;
    }
    return Status::ok;
  }
};

struct Shape {
  size_t rows = 0;
  size_t cols = 0;
  Layout layout = Layout::row_major;
  Specification spec;

  size_t lines() const {
    return layout == Layout::row_major ? rows : cols;
  }

  size_t width() const {
    return layout == Layout::row_major ? cols : rows;
  }
};

struct Capacity {
  size_t data_bytes = 0;
  size_t scale_bytes = 0;
  size_t line_bytes = 0;
  size_t scales_per_line = 0;
  size_t padded_width = 0;
};

/// Bit strings restart at each line. Scaled lines occupy whole groups.
inline Status storage_for(Shape shape, Capacity& output) {
  Status status = shape.spec.check();
  if (status != Status::ok) {
    return status;
  }
  if (shape.rows == 0 || shape.cols == 0) {
    return Status::invalid_shape;
  }
  if (!kernels::valid_layout(shape.layout)) {
    return Status::invalid_layout;
  }
  Capacity capacity;
  size_t group_size = shape.spec.group_size();
  size_t bits;
  if (!kernels::checked_align(shape.width(), group_size, capacity.padded_width)
      || !kernels::checked_mul(capacity.padded_width, encoding(shape.spec.format).bits, bits)) {
    return Status::overflow;
  }
  capacity.line_bytes = kernels::ceil_div(bits, 8);
  if (group_size != 1) {
    capacity.scales_per_line = capacity.padded_width / group_size;
  }
  size_t count;
  if (!kernels::checked_mul(capacity.line_bytes, shape.lines(), capacity.data_bytes)
      || !kernels::checked_mul(capacity.scales_per_line, shape.lines(), capacity.scale_bytes)
      || !kernels::checked_mul(capacity.padded_width, shape.lines(), count)) {
    return Status::overflow;
  }
  output = capacity;
  return Status::ok;
}

namespace detail {

inline uint32_t read_code(const uint8_t* line, size_t index, uint8_t bits) {
  if (bits >= 8) {
    size_t bytes = bits / 8;
    size_t offset = index * bytes;
    uint32_t raw = line[offset];
    for (size_t i = 1; i < bytes; ++i) {
      raw |= static_cast<uint32_t>(line[offset + i]) << (8 * i);
    }
    return raw;
  }
  size_t first_bit = index * bits;
  size_t offset = first_bit / 8;
  unsigned shift = static_cast<unsigned>(first_bit % 8);
  uint32_t word = line[offset];
  if (shift + bits > 8) {
    word |= static_cast<uint32_t>(line[offset + 1]) << 8;
  }
  return (word >> shift) & ((1u << bits) - 1);
}

inline void write_code(uint8_t* line, size_t index, uint8_t bits, uint32_t raw) {
  if (bits >= 8) {
    size_t bytes = bits / 8;
    for (size_t i = 0; i < bytes; ++i) {
      line[index * bytes + i] = static_cast<uint8_t>(raw >> (8 * i));
    }
    return;
  }
  size_t first_bit = index * bits;
  size_t offset = first_bit / 8;
  unsigned shift = static_cast<unsigned>(first_bit % 8);
  uint32_t mask = ((1u << bits) - 1) << shift;
  uint32_t word = raw << shift;
  line[offset] = static_cast<uint8_t>((line[offset] & ~mask) | word);
  if (shift + bits > 8) {
    line[offset + 1] = static_cast<uint8_t>((line[offset + 1] & ~(mask >> 8)) | (word >> 8));
  }
}

inline Status effective_scale(Specification spec, uint8_t raw, float& scale) {
  float unit = 1.0f;
  Status status = Status::ok;
  if (spec.scaling == Scaling::mx) {
    status = decode_scale(raw, unit);
  } else if (spec.scaling == Scaling::nvfp4) {
    status = decode(raw, Format::e4m3fn, unit);
    if (status == Status::ok && unit <= 0) {
      return Status::malformed;
    }
  }
  if (status != Status::ok) {
    return status;
  }
  scale = unit * spec.tensor_scale;
  return kernels::finite(scale) && scale > 0 ? Status::ok : Status::overflow;
}

} // namespace detail

/// Read-only or writable quantized planes, with caller-owned byte storage.
template <typename Byte>
struct Planes {
  Shape shape;
  Span<Byte> data;
  Span<Byte> scales;

  Planes<const uint8_t> read_only() const {
    return {shape, data.read_only(), scales.read_only()};
  }

  Status check_storage(Capacity& capacity) const {
    Capacity required;
    Status status = storage_for(shape, required);
    if (status != Status::ok) {
      return status;
    }
    status = data.check(required.data_bytes);
    if (status != Status::ok) {
      return status;
    }
    status = scales.check(required.scale_bytes);
    if (status != Status::ok) {
      return status;
    }
    if (data.region(required.data_bytes).overlaps(scales.region(required.scale_bytes))) {
      return Status::overlap;
    }
    capacity = required;
    return Status::ok;
  }

  bool overlaps(Region region, Capacity capacity) const {
    return region.overlaps(data.region(capacity.data_bytes))
        || region.overlaps(scales.region(capacity.scale_bytes));
  }
};

using Input = Planes<const uint8_t>;
using Output = Planes<uint8_t>;

/// A decoded view retains no temporary copy of the operand.
class Reader {
public:
  /// Validate scales, finite payloads and the canonical zero tail before use.
  static Status open(Input input, Reader& result) {
    Reader reader;
    reader.input_ = input;
    reader.code_ = encoding(input.shape.spec.format);
    Status status = input.check_storage(reader.capacity_);
    if (status != Status::ok) {
      return status;
    }
    for (size_t line = 0; line < input.shape.lines(); ++line) {
      status = reader.check_line(line);
      if (status != Status::ok) {
        return status;
      }
    }
    result = reader;
    return Status::ok;
  }

  Shape shape() const {
    return input_.shape;
  }

  Capacity capacity() const {
    return capacity_;
  }

  bool overlaps(Region region) const {
    return input_.overlaps(region, capacity_);
  }

  /// Read an in-bounds coordinate. Input planes must remain immutable after open.
  float operator()(size_t row, size_t column) const {
    bool by_row = input_.shape.layout == Layout::row_major;
    size_t line = by_row ? row : column;
    size_t lane = by_row ? column : row;
    uint32_t raw = at(line, lane);
    float scale = input_.shape.spec.tensor_scale;
    if (capacity_.scales_per_line != 0) {
      size_t index = line * capacity_.scales_per_line + lane / input_.shape.spec.group_size();
      detail::effective_scale(input_.shape.spec, input_.scales[index], scale);
    }
    return detail::decode_finite(raw, code_) * scale;
  }

  /// Return an unscaled lane code, useful for transposition and repacking.
  uint32_t raw(size_t row, size_t column) const {
    return input_.shape.layout == Layout::row_major ? at(row, column) : at(column, row);
  }

  Status unpack(Matrix<float> output) const {
    Status status = output.check();
    if (status != Status::ok) {
      return status;
    }
    if (output.rows != shape().rows || output.cols != shape().cols) {
      return Status::invalid_shape;
    }
    if (overlaps(output.region())) {
      return Status::overlap;
    }
    for (size_t row = 0; row < output.rows; ++row) {
      for (size_t col = 0; col < output.cols; ++col) {
        output(row, col) = (*this)(row, col);
      }
    }
    return Status::ok;
  }

private:
  Status check_line(size_t line) const {
    const auto& shape = input_.shape;
    size_t group_size = shape.spec.group_size();
    float scale = shape.spec.tensor_scale;
    for (size_t i = 0; i < shape.width(); ++i) {
      if (capacity_.scales_per_line != 0 && i % group_size == 0) {
        size_t index = line * capacity_.scales_per_line + i / group_size;
        Status status = detail::effective_scale(shape.spec, input_.scales[index], scale);
        if (status != Status::ok) {
          return status;
        }
      }
      uint32_t code = at(line, i);
      Status status = detail::check_code(code, code_);
      if (status != Status::ok) {
        return status;
      }
      if (!kernels::finite(detail::decode_finite(code, code_) * scale)) {
        return Status::overflow;
      }
    }
    for (size_t i = shape.width(); i < capacity_.padded_width; ++i) {
      if (at(line, i) != 0) {
        return Status::malformed;
      }
    }
    unsigned occupied = static_cast<unsigned>(capacity_.padded_width * code_.bits % 8);
    if (occupied != 0) {
      uint8_t last = input_.data[(line + 1) * capacity_.line_bytes - 1];
      if ((last >> occupied) != 0) {
        return Status::malformed;
      }
    }
    return Status::ok;
  }

  uint32_t at(size_t line, size_t position) const {
    return detail::read_code(input_.data.data + line * capacity_.line_bytes, position, code_.bits);
  }

  Input input_{};
  Capacity capacity_{};
  Encoding code_{};
};

} // namespace aigpu::quant
