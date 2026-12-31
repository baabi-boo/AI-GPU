// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "plan.hpp"

namespace aigpu::blas::packed {

/// Validate the complete caller address ranges before applying any
/// batch offsets. Host reads may be shared by multiple input slots.
class Regions {
public:
  Status read(const void* pointer, size_t bytes, size_t alignment) {
    if (writing_) {
      return Status::wrong_order;
    }
    return append(pointer, bytes, alignment);
  }

  Status write(float* pointer, size_t elements) {
    if (elements > PTRDIFF_MAX / sizeof(float)) {
      return Status::overflow;
    }
    writing_ = true;
    return append(pointer, elements * sizeof(float), alignof(float));
  }

private:
  static constexpr size_t limit = 3 * AIGPU_MM_INPUTS + AIGPU_ARG_COUNT + 1;
  Region regions_[limit];
  size_t used_ = 0;
  bool writing_ = false;

  Status append(const void* pointer, size_t bytes, size_t alignment) {
    Buffer buffer{reinterpret_cast<uintptr_t>(pointer), bytes};
    Status status = buffer.check(bytes, alignment);
    if (status != Status::ok || !bytes) {
      return status;
    }
    if (used_ >= limit) {
      return Status::overflow;
    }
    Region region = buffer.region();
    if (writing_) {
      for (size_t i = 0; i < used_; ++i) {
        if (region.overlaps(regions_[i])) {
          return Status::overlap;
        }
      }
    }
    regions_[used_++] = region;
    return Status::ok;
  }
};

/// Own the descriptor and the plan together so a caller cannot resize
/// an array between validation and a later batch. The caller owns the
/// storage itself and keeps all payloads immutable during execution.
class Binding {
public:
  static Status connect(const Plan& plan, const Arrays& arrays, Binding& output) {
    if (!plan.ready()) {
      return Status::wrong_order;
    }
    Sizes sizes = plan.sizes();
    Regions regions;
    for (size_t i = 0; i < AIGPU_MM_INPUTS; ++i) {
      size_t alignment = plan.plane(i).packed() ? 1 : alignof(float);
      Status status = regions.read(arrays.data[i], sizes.data_bytes[i], alignment);
      if (status == Status::ok) {
        status = regions.read(arrays.scales[i], sizes.scale_bytes[i], 1);
      }
      if (status == Status::ok) {
        status = regions.read(arrays.multipliers[i], sizes.multipliers[i] * sizeof(float),
                              alignof(float));
      }
      if (status != Status::ok) {
        return status;
      }
    }
    Status status = regions.write(arrays.result, sizes.result);
    for (size_t i = 0; i < AIGPU_ARG_COUNT && status == Status::ok; ++i) {
      status = regions.write(arrays.derivatives[i], sizes.derivatives[i]);
    }
    if (status == Status::ok) {
      output.plan_ = plan;
      output.arrays_ = arrays;
    }
    return status;
  }

  const Plan& plan() const & {
    return plan_;
  }

  const Plan& plan() const && = delete;

  /// A single packed slice has independent line padding, block codes
  /// and scale. Reject malformed tails, infinities and invalid scales
  /// even when the corresponding row would not affect the loss.
  Status source(size_t slot, size_t batch, Tensor& result) const {
    if (!op::source(slot) || !plan_.has(slot) || batch >= plan_.batches()) {
      return Status::invalid_argument;
    }
    const auto plane = plan_.plane(slot);
    size_t index = plane.slice(batch);
    auto shape = plane.shape();
    if (plane.packed()) {
      float scale = arrays_.multipliers[slot][index];
      if (!kernels::finite(scale)) {
        return Status::nonfinite;
      }
      if (!quant::delayed::safe_bounds(shape.spec).contains(scale)) {
        return Status::invalid_argument;
      }
      shape.spec.tensor_scale = scale;
    }
    const auto* data = static_cast<const uint8_t*>(arrays_.data[slot]);
    Span<const uint8_t> payload{data + index * plane.data(), plane.data()};
    Span<const uint8_t> metadata;
    if (plane.scales()) {
      metadata = {arrays_.scales[slot] + index * plane.scales(), plane.scales()};
    }
    quant::Input slice{shape, payload, metadata};
    quant::Reader reader;
    Status status = quant::Reader::open(slice, reader);
    return status == Status::ok ? Tensor::input(slice, result) : status;
  }

  /// Used only for disjoint, fully populated destination copies.
  Status publish(Span<const float> values) const {
    if (!plan_.ready()) {
      return Status::wrong_order;
    }
    Sizes sizes = plan_.sizes();
    size_t total = sizes.staging_bytes / sizeof(float);
    Status status = values.check(total);
    if (status != Status::ok) {
      return status;
    }
    auto overlaps = [&](float* pointer, size_t count) {
      return values.region(total).overlaps({reinterpret_cast<uintptr_t>(pointer), count * sizeof(float)});
    };
    if (overlaps(arrays_.result, sizes.result)) {
      return Status::overlap;
    }
    for (size_t i = 0; i < AIGPU_ARG_COUNT; ++i) {
      if (overlaps(arrays_.derivatives[i], sizes.derivatives[i])) {
        return Status::overlap;
      }
    }
    for (size_t i = 0; i < total; ++i) {
      if (!kernels::finite(values[i])) {
        return Status::nonfinite;
      }
    }
    // Snapshot all destinations before touching caller-controlled memory.
    Arrays output = arrays_;
    __builtin_memcpy(output.result, values.data, sizes.result * sizeof(float));
    size_t offset = sizes.result;
    for (size_t i = 0; i < AIGPU_ARG_COUNT; ++i) {
      size_t count = sizes.derivatives[i];
      if (count) {
        __builtin_memcpy(output.derivatives[i], values.data + offset, count * sizeof(float));
        offset += count;
      }
    }
    return Status::ok;
  }

private:
  Plan plan_;
  Arrays arrays_{};
};

} // namespace aigpu::blas::packed
