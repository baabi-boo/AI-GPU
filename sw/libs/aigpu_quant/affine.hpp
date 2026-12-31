// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tensor_store.hpp"

namespace aigpu::tensor {

/// Optional FP32 vectors. The bias is added after multiplication.
struct alignas(8) Affine {
  Buffer gains;
  Buffer bias;

  bool absent() const {
    return gains.absent() && bias.absent();
  }

  bool overlaps(Region other) const {
    return gains.region().overlaps(other) || bias.region().overlaps(other);
  }

  bool overlaps(const Tensor& other) const {
    return overlaps(other.data.region()) || overlaps(other.scales.region());
  }

  Status check(size_t length) const {
    if (!length) {
      return Status::invalid_shape;
    }
    size_t bytes;
    if (!kernels::checked_mul(length, sizeof(float), bytes)) {
      return Status::overflow;
    }
    if (!gains.absent()) {
      Status status = gains.check(bytes, alignof(float));
      if (status != Status::ok) {
        return status;
      }
    }
    return bias.absent() ? Status::ok : bias.check(bytes, alignof(float));
  }

  Status apply(size_t index, float& value) const {
    if (!gains.absent()) {
      float gain = gains.as<const float>()[index];
      if (!kernels::finite(gain)) {
        return Status::nonfinite;
      }
      value *= gain;
    }
    if (!bias.absent()) {
      float offset = bias.as<const float>()[index];
      if (!kernels::finite(offset)) {
        return Status::nonfinite;
      }
      value += offset;
    }
    return kernels::finite(value) ? Status::ok : Status::overflow;
  }
};

/// Reorder lines, apply row then column transforms, and choose fresh output scales.
struct alignas(8) Convert {
  Tensor input;
  Tensor output;
  Affine rows;
  Affine columns;

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = output.check(Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (same_shape(input, output) != Status::ok) {
      return Status::invalid_shape;
    }
    status = rows.check(input.rows);
    if (status != Status::ok) {
      return status;
    }
    status = columns.check(input.cols);
    if (status != Status::ok) {
      return status;
    }
    if (input.overlaps(output) || rows.overlaps(output) || columns.overlaps(output)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || output.overlaps(region)
        || rows.overlaps(region) || columns.overlaps(region);
  }

  size_t elements() const {
    return static_cast<size_t>(output.rows) * output.cols;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval work;
    Status status = kernels::partition(output.chunks(), workers, worker, work);
    if (status != Status::ok || work.begin == work.end) {
      return status;
    }
    Reader source;
    Writer target;
    status = Reader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    status = Writer::open(output, target);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = work.begin; i < work.end; ++i) {
      Chunk part;
      status = output.chunk(i, part);
      if (status != Status::ok) {
        return status;
      }
      float values[chunk_width];
      for (size_t lane = 0; lane < part.count; ++lane) {
        size_t row;
        size_t col;
        output.coordinate(part.line, part.start + lane, row, col);
        float value;
        status = source.read(row, col, value);
        if (status != Status::ok) {
          return status;
        }
        status = rows.apply(row, value);
        if (status != Status::ok) {
          return status;
        }
        status = columns.apply(col, value);
        if (status != Status::ok) {
          return status;
        }
        values[lane] = value;
      }
      status = target.store(part, {values, part.count}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using Conversion = Launch<Convert>;
static_assert(sizeof(Conversion) == 232);

} // namespace aigpu::tensor
