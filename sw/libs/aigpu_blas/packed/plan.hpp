// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "configuration.hpp"
#include "reduction.hpp"

namespace aigpu::blas::packed {

/// A single allocation is reused by successive batches. The first
/// region contains reduction records. All writable planes are FP32,
/// with folded derivatives contiguous at the front. Aligned FP32
/// inputs precede byte-packed inputs so no intermediate gaps are needed.
class Plan {
public:
  static Status build(const Configuration& config, Plan& output) {
    Status status = packed::check(config);
    if (status != Status::ok) {
      return status;
    }
    op::Plan logical;
    status = op::Plan::build(config.op, logical);
    if (status != Status::ok) {
      return status;
    }
    Plan plan;
    plan.config_ = config;
    status = plan.describe(logical);
    if (status == Status::ok) {
      status = plan.assign();
    }
    if (status == Status::ok) {
      output = plan;
    }
    return status;
  }

  bool ready() const {
    return sizes_.device_bytes != 0;
  }

  Sizes sizes() const {
    return sizes_;
  }

  uint32_t batches() const {
    return config_.batches;
  }

  op::Contract contract() const {
    return {config_.op};
  }

  bool shared(size_t slot) const {
    return broadcast(config_, slot);
  }

  bool reduced(size_t slot) const {
    return folded(config_, slot) && has(slot);
  }

  bool has(size_t slot) const {
    return slot < op::plane_count && planes_[slot].exists();
  }

  Plane plane(size_t slot) const {
    return has(slot) ? planes_[slot] : Plane{};
  }

  size_t offset(size_t slot) const {
    return has(slot) ? offsets_[slot] : SIZE_MAX;
  }

  size_t reduction_count() const {
    return sizes_.reduction_bytes / sizeof(Accumulator);
  }

  size_t writable_elements() const {
    return writable_elements_;
  }

  /// Find a destination in the batched host staging array. Shared
  /// gradients only have a complete value at the final iteration.
  Status target(Span<float> staging, size_t slot, size_t batch, Span<float>& result) const {
    if (!op::destination(slot) || !has(slot) || batch >= batches()) {
      return Status::invalid_argument;
    }
    if (reduced(slot) && batch + 1 != batches()) {
      return Status::incomplete;
    }
    Status status = staging.check(sizes_.staging_bytes / sizeof(float));
    if (status != Status::ok) {
      return status;
    }
    const auto& plane = planes_[slot];
    size_t start = publication_[slot - op::result] + plane.slice(batch) * plane.elements();
    result = staging.slice(start, plane.elements());
    return Status::ok;
  }

  /// Writable views use the same relative offsets on the host and
  /// device. The host can supply a vector of floats and a separate
  /// array of accumulator records to maintain their C++ lifetimes.
  Status writable_offset(size_t slot, size_t& result) const {
    if (!has(slot) || op::source(slot)) {
      return Status::invalid_argument;
    }
    result = offsets_[slot] - sizes_.reduction_bytes;
    return Status::ok;
  }

  Status device_sections(Buffer allocation, Buffer& records, Buffer& writable) const {
    if (!ready()) {
      return Status::wrong_order;
    }
    if (&records == &writable) {
      return Status::overlap;
    }
    Status status = allocation.check(sizes_.device_bytes, alignof(Accumulator));
    Buffer prefix;
    Buffer results;
    if (status == Status::ok && reduction_count()) {
      status = allocation.subrange(0, sizes_.reduction_bytes, prefix);
    }
    if (status == Status::ok) {
      status = allocation.subrange(sizes_.reduction_bytes, writable_elements_ * sizeof(float), results);
    }
    if (status == Status::ok) {
      records = prefix;
      writable = results;
    }
    return status;
  }

  /// Only addresses change during transfer. The tensor's multiplier
  /// follows the individual encoded slice.
  Status input_view(Buffer allocation, size_t slot, float multiplier, Tensor& result) const {
    if (!has(slot) || !op::source(slot)) {
      return Status::invalid_argument;
    }
    const auto& plane = planes_[slot];
    if (!plane.packed() && multiplier != 1) {
      return Status::invalid_argument;
    }
    Status status = allocation.check(sizes_.device_bytes, alignof(Accumulator));
    size_t start = offsets_[slot];
    Buffer payload;
    Buffer scales;
    if (status == Status::ok) {
      status = allocation.subrange(start, plane.data(), payload);
    }
    if (status == Status::ok && plane.scales()) {
      status = allocation.subrange(start + plane.data(), plane.scales(), scales);
    }
    if (status != Status::ok) {
      return status;
    }
    auto shape = plane.shape();
    shape.spec.tensor_scale = multiplier;
    return Tensor::bind(shape, payload, scales, Access::input, result);
  }

private:
  Configuration config_{};
  Sizes sizes_{};
  Plane planes_[op::plane_count];
  size_t offsets_[op::plane_count]{};
  size_t publication_[op::saved - op::result]{};
  size_t writable_elements_ = 0;

  Status describe(const op::Plan& logical) {
    size_t staging = 0;
    size_t records = 0;
    size_t scratch = 0;
    for (size_t slot = 0; slot < op::plane_count; ++slot) {
      if (!logical.has(slot)) {
        continue;
      }
      Plane& plane = planes_[slot];
      Status status = Plane::build(config_, logical, slot, plane);
      if (status != Status::ok) {
        return status;
      }
      if (op::source(slot)) {
        sizes_.data_bytes[slot] = plane.slices() * plane.data();
        sizes_.scale_bytes[slot] = plane.slices() * plane.scales();
        sizes_.multipliers[slot] = plane.multipliers();
      } else if (op::destination(slot)) {
        publication_[slot - op::result] = staging / sizeof(float);
        size_t elements = plane.slices() * plane.elements();
        if (slot == op::result) {
          sizes_.result = elements;
        } else {
          sizes_.derivatives[slot - op::derivatives] = elements;
        }
        if (!kernels::checked_add(staging, plane.slices() * plane.data(), staging)
            || staging > PTRDIFF_MAX) {
          return Status::overflow;
        }
        if (reduced(slot) && !kernels::checked_add(records, plane.elements(), records)) {
          return Status::overflow;
        }
      } else if (!kernels::checked_add(scratch, plane.data(), scratch)) {
        return Status::overflow;
      }
    }
    size_t bytes;
    if (!kernels::checked_mul(records, sizeof(Accumulator), bytes) || bytes > PTRDIFF_MAX) {
      return Status::overflow;
    }
    sizes_.staging_bytes = staging;
    sizes_.scratch_bytes = scratch;
    sizes_.reduction_bytes = bytes;
    return Status::ok;
  }

  Status assign() {
    size_t used = sizes_.reduction_bytes;
    auto reserve = [&](size_t slot) {
      const auto& plane = planes_[slot];
      offsets_[slot] = used;
      return kernels::checked_add(used, plane.data(), used)
          && kernels::checked_add(used, plane.scales(), used) && used <= PTRDIFF_MAX;
    };
    for (bool first : {true, false}) {
      for (size_t i = op::result; i < op::plane_count; ++i) {
        if (has(i) && reduced(i) == first && !reserve(i)) {
          return Status::overflow;
        }
      }
    }
    writable_elements_ = (used - sizes_.reduction_bytes) / sizeof(float);
    for (bool packed : {false, true}) {
      for (size_t i = 0; i < AIGPU_MM_INPUTS; ++i) {
        if (has(i) && planes_[i].packed() == packed && !reserve(i)) {
          return Status::overflow;
        }
      }
    }
    sizes_.device_bytes = used;
    return Status::ok;
  }
};

} // namespace aigpu::blas::packed
