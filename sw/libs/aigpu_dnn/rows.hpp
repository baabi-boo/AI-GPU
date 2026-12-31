// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "epilogue.hpp"
#include "../aigpu_quant/destinations.hpp"

namespace aigpu::dnn {

using kernels::Buffer;
using kernels::Layout;
using kernels::Region;
using kernels::Span;
using tensor::Metrics;

/// Optional array validation for side inputs and saved state. An omitted
/// array must use the all-zero descriptor.
template <typename T>
inline Status records(Buffer storage, size_t count, bool optional = false) {
  if (optional && storage.absent()) {
    return Status::ok;
  }
  size_t bytes;
  if (!count) {
    return Status::invalid_shape;
  }
  if (!kernels::checked_mul(count, sizeof(T), bytes)) {
    return Status::overflow;
  }
  return storage.check(bytes, alignof(T));
}

struct Segment {
  uint32_t first = 0;
  uint32_t count = 0;

  Status check(size_t width) const {
    if (first > width || count > width - first) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// A row intersects a contiguous segment with an optional little-endian
/// bitmap. An empty intersection is valid and has no contributing positions.
class Selection {
public:
  size_t begin() const {
    return first_;
  }

  size_t end() const {
    return stop_;
  }

  bool includes(size_t col) const {
    if (col < first_ || col >= stop_) {
      return false;
    }
    return !bitmap_ || (bitmap_[col / 8] & (1u << (col % 8)));
  }

  Selection intersect(size_t start, size_t finish) const {
    Selection result;
    result.first_ = kernels::maximum(first_, start);
    result.stop_ = kernels::maximum(result.first_, kernels::minimum(stop_, finish));
    result.bitmap_ = bitmap_;
    return result;
  }

  size_t count() const {
    if (!bitmap_) {
      return stop_ - first_;
    }
    size_t total = 0;
    size_t col = first_;
    for (; col < stop_ && col % 8; ++col) {
      total += includes(col);
    }
    for (; stop_ - col >= 8; col += 8) {
      total += __builtin_popcount(static_cast<unsigned>(bitmap_[col / 8]));
    }
    for (; col < stop_; ++col) {
      total += includes(col);
    }
    return total;
  }

private:
  size_t first_ = 0;
  size_t stop_ = 0;
  const uint8_t* bitmap_ = nullptr;
  friend struct Domain;
};

struct alignas(8) Domain {
  Buffer segments;
  Buffer bitmap;
  uint64_t pitch = 0;

  bool absent() const {
    return segments.absent() && bitmap.absent() && !pitch;
  }

  bool overlaps(Region region) const {
    return segments.region().overlaps(region) || bitmap.region().overlaps(region);
  }

  bool overlaps(const Tensor& tensor) const {
    return overlaps(tensor.data.region()) || overlaps(tensor.scales.region());
  }

  Status check(size_t rows, size_t cols) const {
    if (!rows || !cols || rows > UINT32_MAX || cols > UINT32_MAX) {
      return Status::invalid_shape;
    }
    Status status = records<Segment>(segments, rows, true);
    if (status != Status::ok) {
      return status;
    }
    if (bitmap.absent()) {
      return pitch == 0 ? Status::ok : Status::invalid_layout;
    }
    if (pitch > SIZE_MAX) {
      return Status::overflow;
    }
    size_t bytes;
    status = tensor::extent(rows, pitch, kernels::ceil_div(cols, 8), bytes);
    return status == Status::ok ? bitmap.check(bytes) : status;
  }

  /// Read a single row after validating all descriptor extents.
  Status select(size_t row, size_t width, Selection& output) const {
    Selection selection;
    selection.stop_ = width;
    if (!segments.absent()) {
      const Segment& segment = segments.as<const Segment>()[row];
      Status status = segment.check(width);
      if (status != Status::ok) {
        return status;
      }
      selection.first_ = segment.first;
      selection.stop_ = selection.first_ + segment.count;
    }
    if (!bitmap.absent()) {
      selection.bitmap_ = bitmap.as<const uint8_t>().data + row * pitch;
      if (width % 8 && (selection.bitmap_[width / 8] >> (width % 8))) {
        return Status::malformed;
      }
    }
    output = selection;
    return Status::ok;
  }
};

/// Inputs to a row-wise operation can use either physical orientation.
/// A complete output row belongs to one worker. Packed stores remain
/// aligned even when a logical group crosses a physical scale boundary.
template <size_t Channels>
class RowWriter {
public:
  Status open(const tensor::Destinations<Channels>& targets) {
    if (targets.views[0]->layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    Status status = targets.check(targets.views[0]->rows, targets.views[0]->cols);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < Channels; ++i) {
      enabled_[i] = !targets.views[i]->absent();
      if (enabled_[i]) {
        status = tensor::Writer::open(*targets.views[i], writers_[i]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    rows_ = targets.views[0]->rows;
    width_ = targets.views[0]->cols;
    next_ = width_;
    return Status::ok;
  }

  Status start(size_t row) {
    if (row >= rows_) {
      return Status::invalid_argument;
    }
    if (next_ != width_) {
      return Status::incomplete;
    }
    row_ = row;
    next_ = 0;
    return Status::ok;
  }

  Status push(const float (&values)[Channels], Metrics& metrics) {
    if (next_ >= width_) {
      return Status::wrong_order;
    }
    size_t lane = next_ % tensor::chunk_width;
    for (size_t i = 0; i < Channels; ++i) {
      if (enabled_[i]) {
        pending_[i][lane] = values[i];
      }
    }
    ++next_;
    if (lane + 1 == tensor::chunk_width || next_ == width_) {
      size_t count = lane + 1;
      tensor::Chunk part{row_, next_ - count, count};
      return flush(part, metrics);
    }
    return Status::ok;
  }

  /// Assign an independent complete strip between ordered row streams.
  /// Each caller owns the encoding group and all its padding bits.
  template <typename Producer>
  Status emit(tensor::Chunk part, Metrics& metrics, Producer produce) {
    if (next_ != width_) {
      return Status::incomplete;
    }
    if (part.line >= rows_ || part.start >= width_ || part.start % tensor::chunk_width
        || part.count != kernels::minimum(width_ - part.start, tensor::chunk_width)) {
      return Status::invalid_shape;
    }
    for (size_t lane = 0; lane < part.count; ++lane) {
      float values[Channels]{};
      Status status = produce(part.line, part.start + lane, values);
      if (status != Status::ok) {
        return status;
      }
      for (size_t channel = 0; channel < Channels; ++channel) {
        if (enabled_[channel]) {
          pending_[channel][lane] = values[channel];
        }
      }
    }
    return flush(part, metrics);
  }

  Status finish() const {
    return width_ && next_ == width_ ? Status::ok : Status::incomplete;
  }

private:
  Status flush(tensor::Chunk part, Metrics& metrics) {
    for (size_t i = 0; i < Channels; ++i) {
      if (enabled_[i]) {
        Status status = writers_[i].store(part, {pending_[i], part.count}, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  tensor::Writer writers_[Channels];
  bool enabled_[Channels]{};
  float pending_[Channels][tensor::chunk_width];
  size_t rows_ = 0;
  size_t width_ = 0;
  size_t row_ = 0;
  size_t next_ = 0;
};

inline Status narrow(double value, float& output) {
  if (!__builtin_isfinite(value) || __builtin_fabs(value) > 0x1.fffffep127) {
    return Status::overflow;
  }
  output = static_cast<float>(value);
  return Status::ok;
}

static_assert(sizeof(Segment) == 8 && sizeof(Domain) == 40);

} // namespace aigpu::dnn
