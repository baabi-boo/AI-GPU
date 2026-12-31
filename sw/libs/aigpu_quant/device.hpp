// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dispatch.hpp"
#include "quantize.hpp"

namespace aigpu::quant {

/// Shared little-endian argument block for the named RV64 conversion kernels.
struct alignas(8) Conversion {
  kernels::Dispatch dispatch;
  kernels::Buffer dense;
  kernels::Buffer data;
  kernels::Buffer scales;
  uint32_t rows = 0;
  uint32_t cols = 0;
  uint32_t leading = 0;
  float tensor_scale = 1;
  Layout dense_layout = Layout::row_major;
  Layout packed_layout = Layout::row_major;
  Format format = Format::f32;
  Scaling scaling = Scaling::uniform;
  uint32_t reserved = 0;

  Shape shape() const {
    return {rows, cols, packed_layout, {format, scaling, tensor_scale}};
  }

  Matrix<float> matrix() const {
    return {dense.as<float>(), rows, cols, leading, dense_layout};
  }

  Output planes() const {
    return {shape(), data.as<uint8_t>(), scales.as<uint8_t>()};
  }

  /// Host and device both bound the same accesses before scheduling a worker.
  Status check() const {
    if (reserved != 0) {
      return Status::invalid_argument;
    }
    Status status = dispatch.check();
    if (status != Status::ok) {
      return status;
    }
    Capacity capacity;
    status = storage_for(shape(), capacity);
    if (status != Status::ok) {
      return status;
    }
    status = dense.check(sizeof(float), alignof(float));
    if (status != Status::ok) {
      return status;
    }
    status = matrix().check();
    if (status != Status::ok) {
      return status;
    }
    status = data.check(capacity.data_bytes);
    if (status != Status::ok) {
      return status;
    }
    status = scales.check(capacity.scale_bytes);
    if (status != Status::ok) {
      return status;
    }
    Region a = dense.region();
    Region b = data.region();
    Region c = scales.region();
    Region reports = dispatch.reports.region();
    if (a.overlaps(b) || a.overlaps(c) || b.overlaps(c)
        || a.overlaps(reports) || b.overlaps(reports) || c.overlaps(reports)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status encode_lines(size_t worker) const {
    kernels::Interval lines;
    Status status = kernels::partition(shape().lines(), dispatch.workers(), worker, lines);
    if (status != Status::ok) {
      return status;
    }
    return quantize_lines(matrix().read_only(), planes(), lines).status;
  }

  Status decode_lines(size_t worker) const {
    kernels::Interval lines;
    Status status = kernels::partition(shape().lines(), dispatch.workers(), worker, lines);
    if (status != Status::ok || lines.begin == lines.end) {
      return status;
    }
    Capacity capacity;
    status = storage_for(shape(), capacity);
    if (status != Status::ok) {
      return status;
    }
    bool row_major = packed_layout == Layout::row_major;
    size_t count = lines.end - lines.begin;
    Input input = planes().read_only();
    input.shape.rows = row_major ? count : rows;
    input.shape.cols = row_major ? cols : count;
    input.data = input.data.slice(lines.begin * capacity.line_bytes, count * capacity.line_bytes);
    if (capacity.scales_per_line != 0) {
      input.scales = input.scales.slice(lines.begin * capacity.scales_per_line,
                                        count * capacity.scales_per_line);
    }
    Matrix<float> output;
    status = matrix().window(row_major ? lines.begin : 0, row_major ? 0 : lines.begin,
                             input.shape.rows, input.shape.cols, output);
    if (status != Status::ok) {
      return status;
    }
    Reader reader;
    status = Reader::open(input, reader);
    return status == Status::ok ? reader.unpack(output) : status;
  }
};

static_assert(sizeof(Conversion) == 96);
static_assert(offsetof(Conversion, dense) == 24 && offsetof(Conversion, rows) == 72);
static_assert(offsetof(Conversion, dense_layout) == 88 && offsetof(Conversion, reserved) == 92);

} // namespace aigpu::quant
