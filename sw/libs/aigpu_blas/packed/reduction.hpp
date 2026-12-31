// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../../aigpu_quant/tensor_store.hpp"

namespace aigpu::blas::packed {

using kernels::Buffer;
using kernels::Region;
using kernels::Span;
using kernels::Status;
using tensor::Metrics;

/// A shared operand has multiple gradient contributors. Keep the sum
/// and its compensation at full precision until the final contribution.
/// The position and batch fields detect exchanged or missing records.
struct alignas(8) Accumulator {
  double sum = 0;
  double correction = 0;
  uint64_t position = 0;
  uint32_t next = 0;
  uint32_t batches = 0;

  Status check(size_t index, uint32_t batch, uint32_t expected) const {
    if (index != position || next != batch || batches != expected || batch >= expected) {
      return Status::wrong_order;
    }
    if (!__builtin_isfinite(sum) || !__builtin_isfinite(correction)) {
      return Status::nonfinite;
    }
    return Status::ok;
  }

  Status add(float term) {
    if (!kernels::finite(term)) {
      return Status::nonfinite;
    }
    if (!batches || next >= batches) {
      return Status::wrong_order;
    }
    double value = term;
    double total = sum + value;
    double error = __builtin_fabs(sum) >= __builtin_fabs(value)
                 ? (sum - total) + value : (value - total) + sum;
    double low = correction + error;
    if (!__builtin_isfinite(total) || !__builtin_isfinite(low)) {
      return Status::overflow;
    }
    sum = total;
    correction = low;
    ++next;
    return Status::ok;
  }

  Status finish(float& result) const {
    if (!batches || next != batches) {
      return Status::incomplete;
    }
    double value = sum + correction;
    if (!__builtin_isfinite(value) || __builtin_fabs(value) > 0x1.fffffep127) {
      return Status::overflow;
    }
    result = static_cast<float>(value);
    return Status::ok;
  }
};

/// All shared gradient planes occupy a single contiguous FP32 span.
/// On the last iteration each owner replaces its contributions with
/// their reduced values, avoiding a second FP32 destination.
struct alignas(8) Reduction {
  Buffer contributions;
  Buffer records;
  uint64_t count = 0;
  uint32_t batch = 0;
  uint32_t batches = 0;

  size_t elements() const {
    return static_cast<size_t>(count);
  }

  size_t tasks() const {
    return kernels::ceil_div(elements(), tensor::chunk_width);
  }

  bool overlaps(Region other) const {
    return records.region().overlaps(other) || contributions.region().overlaps(other);
  }

  Status check() const {
    if (count == 0 || batches < 2 || batch >= batches) {
      return Status::invalid_shape;
    }
    if (count > PTRDIFF_MAX / sizeof(Accumulator)) {
      return Status::overflow;
    }
    Status status = contributions.check(elements() * sizeof(float), alignof(float));
    if (status == Status::ok) {
      status = records.check(elements() * sizeof(Accumulator), alignof(Accumulator));
    }
    if (status != Status::ok) {
      return status;
    }
    return contributions.region().overlaps(records.region()) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    kernels::Interval range;
    status = kernels::partition(elements(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    auto values = contributions.as<float>();
    auto states = records.as<Accumulator>();
    for (size_t i = range.begin; i < range.end; ++i) {
      Accumulator accumulator;
      if (batch) {
        accumulator = states[i];
        status = accumulator.check(i, batch, batches);
        if (status != Status::ok) {
          return status;
        }
      } else {
        accumulator.position = i;
        accumulator.batches = batches;
      }
      status = accumulator.add(values[i]);
      if (status != Status::ok) {
        return status;
      }
      if (batch + 1 == batches) {
        status = accumulator.finish(values[i]);
        if (status != Status::ok) {
          return status;
        }
      }
      states[i] = accumulator;
    }
    Metrics current;
    current.elements = range.end - range.begin;
    return metrics.add(current);
  }
};

static_assert(sizeof(Accumulator) == 32 && sizeof(Reduction) == 48);

} // namespace aigpu::blas::packed
