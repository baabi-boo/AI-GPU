// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tensor_store.hpp"

namespace aigpu::tensor {

/// A set of equally oriented outputs partitioned together. The first channel
/// is required. A default-initialized tensor disables an additional channel.
template <size_t Channels>
struct Destinations {
  static_assert(Channels > 0);
  const Tensor* views[Channels];

  size_t count() const {
    size_t active = 0;
    for (const Tensor* view : views) {
      active += !view->absent();
    }
    return active;
  }

  size_t elements() const {
    return count() * views[0]->elements();
  }

  bool overlaps(Region other) const {
    for (const Tensor* view : views) {
      if (view->overlaps(other)) {
        return true;
      }
    }
    return false;
  }

  bool overlaps(const Tensor& other) const {
    return overlaps(other.data.region()) || overlaps(other.scales.region());
  }

  Status check(size_t rows, size_t cols) const {
    for (size_t i = 0; i < Channels; ++i) {
      const Tensor& view = *views[i];
      if (i && view.absent()) {
        continue;
      }
      if (view.rows != rows || view.cols != cols) {
        return Status::invalid_shape;
      }
      if (view.layout != views[0]->layout) {
        return Status::invalid_layout;
      }
      Status status = view.check(Access::writable);
      if (status != Status::ok) {
        return status;
      }
      for (size_t j = 0; j < i; ++j) {
        if (view.overlaps(*views[j])) {
          return Status::overlap;
        }
      }
    }
    size_t cells;
    return kernels::checked_mul(views[0]->elements(), count(), cells)
             ? Status::ok : Status::overflow;
  }

  /// Invoke producer once per logical coordinate. It must set each enabled
  /// slot in its array before returning success.
  template <typename Producer>
  Status assign(size_t workers, size_t worker, Metrics& metrics, Producer producer) const {
    const auto& first = *views[0];
    kernels::Interval interval;
    Status status = kernels::partition(first.chunks(), workers, worker, interval);
    if (status != Status::ok || interval.begin == interval.end) {
      return status;
    }
    Writer writers[Channels];
    bool present[Channels];
    for (size_t ch = 0; ch < Channels; ++ch) {
      present[ch] = !views[ch]->absent();
      if (present[ch]) {
        status = Writer::open(*views[ch], writers[ch]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    for (size_t index = interval.begin; index < interval.end; ++index) {
      Chunk chunk;
      status = first.chunk(index, chunk);
      if (status != Status::ok) {
        return status;
      }
      float values[Channels][chunk_width];
      for (size_t i = 0; i < chunk.count; ++i) {
        size_t row;
        size_t col;
        first.coordinate(chunk.line, chunk.start + i, row, col);
        float point[Channels];
        status = producer(row, col, point);
        if (status != Status::ok) {
          return status;
        }
        for (size_t ch = 0; ch < Channels; ++ch) {
          if (present[ch]) {
            values[ch][i] = point[ch];
          }
        }
      }
      for (size_t ch = 0; ch < Channels; ++ch) {
        if (present[ch]) {
          status = writers[ch].store(chunk, {values[ch], chunk.count}, metrics);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::tensor
