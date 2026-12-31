// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dispatch.hpp"
#include "quantize.hpp"

namespace aigpu::tensor {

using kernels::Buffer;
using kernels::Layout;
using kernels::Matrix;
using kernels::Region;
using kernels::Span;
using kernels::Status;
using quant::Format;
using quant::Scaling;

enum class Access : uint8_t { input, writable };

constexpr size_t chunk_width = 32;

struct Chunk {
  size_t line = 0;
  size_t start = 0;
  size_t count = 0;
};

inline Status extent(size_t lines, size_t pitch, size_t bytes, size_t& result) {
  if (!lines) {
    return Status::invalid_shape;
  }
  if (bytes == 0) {
    if (pitch != 0) {
      return Status::invalid_layout;
    }
    result = 0;
    return Status::ok;
  }
  if (pitch < bytes) {
    return Status::invalid_layout;
  }
  size_t prefix;
  if (!kernels::checked_mul(lines - 1, pitch, prefix)
      || !kernels::checked_add(prefix, bytes, result) || result > PTRDIFF_MAX) {
    return Status::overflow;
  }
  return Status::ok;
}

/// Packed data and optional per-group scales have independent byte pitches.
/// A transposed descriptor reinterprets the same complete physical lines.
struct alignas(8) Tensor {
  Buffer data;
  Buffer scales;
  uint64_t pitch = 0;
  uint64_t scale_pitch = 0;
  uint32_t rows = 0;
  uint32_t cols = 0;
  float tensor_scale = 1;
  Layout layout = Layout::row_major;
  Format format = Format::f32;
  Scaling scaling = Scaling::uniform;
  Access access = Access::input;

  bool absent() const {
    return data.absent() && scales.absent() && !pitch && !scale_pitch && !rows && !cols
        && tensor_scale == 1 && layout == Layout::row_major && format == Format::f32
        && scaling == Scaling::uniform && access == Access::input;
  }

  quant::Specification spec() const {
    return {format, scaling, tensor_scale};
  }

  quant::Shape shape() const {
    return {rows, cols, layout, spec()};
  }

  size_t lines() const {
    return layout == Layout::row_major ? rows : cols;
  }

  size_t width() const {
    return layout == Layout::row_major ? cols : rows;
  }

  size_t elements() const {
    return static_cast<size_t>(rows) * cols;
  }

  size_t chunks_per_line() const {
    return kernels::ceil_div(width(), chunk_width);
  }

  size_t chunks() const {
    return chunks_per_line() * lines();
  }

  Status chunk(size_t index, Chunk& output) const {
    if (index >= chunks()) {
      return Status::invalid_argument;
    }
    size_t length = chunks_per_line();
    size_t start = index % length * chunk_width;
    output = {index / length, start, kernels::minimum(width() - start, chunk_width)};
    return Status::ok;
  }

  void coordinate(size_t line, size_t lane, size_t& row, size_t& col) const {
    row = layout == Layout::row_major ? line : lane;
    col = layout == Layout::row_major ? lane : line;
  }

  Tensor transpose() const {
    Tensor output = *this;
    output.rows = cols;
    output.cols = rows;
    if (kernels::valid_layout(layout)) {
      output.layout = layout == Layout::row_major ? Layout::column_major : Layout::row_major;
    }
    return output;
  }

  bool overlaps(Region region) const {
    return data.region().overlaps(region) || scales.region().overlaps(region);
  }

  bool overlaps(const Tensor& other) const {
    return overlaps(other.data.region()) || overlaps(other.scales.region());
  }

  Status check(Access needed = Access::input) const {
    if ((access != Access::input && access != Access::writable)
        || (needed != Access::input && needed != Access::writable)
        || (needed == Access::writable && access != needed)) {
      return Status::invalid_argument;
    }
    quant::Capacity capacity;
    if (pitch > SIZE_MAX || scale_pitch > SIZE_MAX) {
      return Status::overflow;
    }
    Status status = quant::storage_for(shape(), capacity);
    if (status != Status::ok) {
      return status;
    }
    size_t bytes;
    status = extent(lines(), pitch, capacity.line_bytes, bytes);
    if (status != Status::ok) {
      return status;
    }
    status = data.check(bytes);
    if (status != Status::ok) {
      return status;
    }
    status = extent(lines(), scale_pitch, capacity.scales_per_line, bytes);
    if (status != Status::ok) {
      return status;
    }
    status = scales.check(bytes);
    if (status != Status::ok) {
      return status;
    }
    if (data.region().overlaps(scales.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  /// A zero pitch requests the tight physical line length.
  static Status bind(quant::Shape shape, Buffer values, Buffer metadata, Access access,
                     Tensor& output, size_t pitch = 0, size_t scale_pitch = 0) {
    if (shape.rows > UINT32_MAX || shape.cols > UINT32_MAX) {
      return Status::overflow;
    }
    quant::Capacity capacity;
    Status status = quant::storage_for(shape, capacity);
    if (status != Status::ok) {
      return status;
    }
    Tensor proposed{values, metadata, pitch ? pitch : capacity.line_bytes,
                    scale_pitch ? scale_pitch : capacity.scales_per_line,
                    static_cast<uint32_t>(shape.rows), static_cast<uint32_t>(shape.cols),
                    shape.spec.tensor_scale, shape.layout, shape.spec.format, shape.spec.scaling, access};
    status = proposed.check();
    if (status == Status::ok) {
      output = proposed;
    }
    return status;
  }

  static Status input(Matrix<const float> matrix, Tensor& output) {
    Status status = matrix.check();
    if (status != Status::ok) {
      return status;
    }
    size_t pitch;
    if (!kernels::checked_mul(matrix.stride, sizeof(float), pitch)) {
      return Status::overflow;
    }
    Region region = matrix.region();
    return bind({matrix.rows, matrix.cols, matrix.layout, {Format::f32}},
                {region.start, region.bytes}, {}, Access::input, output, pitch);
  }

  static Status destination(Matrix<float> matrix, Tensor& output) {
    Status status = input(matrix.read_only(), output);
    if (status == Status::ok) {
      output.access = Access::writable;
    }
    return status;
  }

  static Status input(quant::Input planes, Tensor& output) {
    quant::Capacity capacity;
    Status status = planes.check_storage(capacity);
    if (status != Status::ok) {
      return status;
    }
    Region data = planes.data.region(capacity.data_bytes);
    Region scale = planes.scales.region(capacity.scale_bytes);
    Buffer metadata = scale.bytes ? Buffer{scale.start, scale.bytes} : Buffer{};
    return bind(planes.shape, {data.start, data.bytes}, metadata, Access::input, output);
  }

  static Status destination(quant::Output planes, Tensor& output) {
    Status status = input(planes.read_only(), output);
    if (status == Status::ok) {
      output.access = Access::writable;
    }
    return status;
  }

  /// Preserve both pitches but restrict each allocation to the addressed interval.
  Status lines_view(size_t first, size_t count, Tensor& result) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    if (!count || first >= lines() || count > lines() - first) {
      return Status::invalid_shape;
    }
    Tensor slice = *this;
    if (layout == Layout::row_major) {
      slice.rows = static_cast<uint32_t>(count);
    } else {
      slice.cols = static_cast<uint32_t>(count);
    }
    quant::Capacity capacity;
    status = quant::storage_for(slice.shape(), capacity);
    if (status != Status::ok) {
      return status;
    }
    size_t length = (count - 1) * pitch + capacity.line_bytes;
    status = data.subrange(first * pitch, length, slice.data);
    if (status != Status::ok) {
      return status;
    }
    if (capacity.scales_per_line) {
      length = (count - 1) * scale_pitch + capacity.scales_per_line;
      status = scales.subrange(first * scale_pitch, length, slice.scales);
      if (status != Status::ok) {
        return status;
      }
    }
    result = slice;
    return Status::ok;
  }
};

inline Status same_shape(const Tensor& a, const Tensor& b) {
  return a.rows == b.rows && a.cols == b.cols ? Status::ok : Status::invalid_shape;
}

/// Bind a checked tensor before entering a numerical loop. The caller keeps
/// the descriptor and its storage live and immutable during use.
class Reader {
public:
  static Status open(const Tensor& view, Reader& result) {
    Status status = view.check();
    if (status != Status::ok) {
      return status;
    }
    Reader reader;
    reader.view_ = &view;
    reader.code_ = quant::encoding(view.format);
    reader.group_ = view.spec().group_size();
    if (!kernels::checked_align(view.width(), reader.group_, reader.padded_)) {
      return Status::overflow;
    }
    result = reader;
    return Status::ok;
  }

  static Status open(const Tensor&&, Reader&) = delete;

  Status validate() const {
    if (!view_) {
      return Status::invalid_argument;
    }
    for (size_t line = 0; line < view_->lines(); ++line) {
      for (size_t lane = 0; lane < view_->width(); ++lane) {
        float value;
        Status status = physical(line, lane, value);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  Status read(size_t row, size_t col, float& result) const {
    if (!view_ || row >= view_->rows || col >= view_->cols) {
      return Status::invalid_argument;
    }
    bool by_row = view_->layout == Layout::row_major;
    return physical(by_row ? row : col, by_row ? col : row, result);
  }

  /// Read an in-bounds physical coordinate. Check padding at the last logical lane.
  Status physical(size_t line, size_t lane, float& result) const {
    auto bytes = view_->data.as<const uint8_t>().data + line * view_->pitch;
    if (lane + 1 == view_->width()) {
      Status status = check_padding(bytes);
      if (status != Status::ok) {
        return status;
      }
    }
    uint32_t raw = quant::detail::read_code(bytes, lane, code_.bits);
    Status status = quant::detail::check_code(raw, code_);
    if (status != Status::ok) {
      return status;
    }
    float scale = view_->tensor_scale;
    if (group_ > 1) {
      size_t index = line * view_->scale_pitch + lane / group_;
      uint8_t metadata = view_->scales.as<const uint8_t>()[index];
      status = quant::detail::effective_scale(view_->spec(), metadata, scale);
      if (status != Status::ok) {
        return status;
      }
    }
    float decoded = quant::detail::decode_finite(raw, code_) * scale;
    if (!kernels::finite(decoded)) {
      return Status::overflow;
    }
    result = decoded;
    return Status::ok;
  }

private:
  Status check_padding(const uint8_t* bytes) const {
    for (size_t lane = view_->width(); lane < padded_; ++lane) {
      if (quant::detail::read_code(bytes, lane, code_.bits) != 0) {
        return Status::malformed;
      }
    }
    size_t bits = padded_ * code_.bits;
    if (bits % 8 != 0 && (bytes[bits / 8] >> (bits % 8)) != 0) {
      return Status::malformed;
    }
    return Status::ok;
  }

  const Tensor* view_ = nullptr;
  quant::Encoding code_{};
  size_t group_ = 0;
  size_t padded_ = 0;
};

static_assert(sizeof(Tensor) == 64 && offsetof(Tensor, tensor_scale) == 56);

} // namespace aigpu::tensor
