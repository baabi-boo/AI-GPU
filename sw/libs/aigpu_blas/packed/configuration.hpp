// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../operators/plan.hpp"
#include "../../aigpu_quant/delayed/recipe.hpp"

namespace aigpu::blas::packed {

using kernels::Buffer;
using kernels::Layout;
using kernels::Region;
using kernels::Span;
using kernels::Status;
using tensor::Access;
using tensor::Tensor;
using Configuration = aigpu_mm_shape;
using Sizes = aigpu_mm_sizes;
using Arrays = aigpu_mm_arrays;

namespace op = operators;

static_assert(AIGPU_MM_UPSTREAM == static_cast<int>(op::upstream));
static_assert(AIGPU_MM_INPUTS == static_cast<int>(op::result));
static_assert(sizeof(Configuration) == 184 && offsetof(Configuration, types) == 88);
static_assert(sizeof(Sizes) == 416 && sizeof(Arrays) == 48 * sizeof(void*));

constexpr uint32_t mask(size_t slot) {
  return slot < AIGPU_MM_INPUTS ? uint32_t{1} << slot : 0;
}

constexpr uint32_t packable = mask(AIGPU_ARG_X) | mask(AIGPU_ARG_WEIGHT)
                            | op::mixture | op::adapters | mask(AIGPU_MM_UPSTREAM);

inline bool encoded(const Configuration& config, size_t slot) {
  return slot < AIGPU_MM_INPUTS && (config.types[slot].flags & AIGPU_MM_PACKED);
}

inline bool broadcast(const Configuration& config, size_t slot) {
  return (config.shared & mask(slot)) != 0;
}

inline bool folded(const Configuration& config, size_t slot) {
  return config.batches > 1 && slot >= op::derivatives && slot < op::saved
      && broadcast(config, slot - op::derivatives);
}

/// Resolve packed types against a known operand set before allocating
/// storage. Type zero is also a valid E4M3FN selector under PACKED.
inline Status check(const Configuration& config) {
  if (!config.batches) {
    return Status::invalid_shape;
  }
  op::Contract contract{config.op};
  if (!contract.linear_map()) {
    return Status::unsupported;
  }
  Status status = contract.check();
  if (status != Status::ok) {
    return status;
  }
  uint32_t live = contract.required() | config.op.optional;
  if (contract.reverse()) {
    live |= mask(AIGPU_MM_UPSTREAM);
  }
  if (config.shared & ~live) {
    return Status::invalid_argument;
  }
  for (size_t i = 0; i < AIGPU_MM_INPUTS; ++i) {
    auto type = config.types[i];
    if (!encoded(config, i)) {
      if (type.flags || type.format) {
        return Status::invalid_argument;
      }
      continue;
    }
    if ((type.flags & ~(AIGPU_MM_PACKED | AIGPU_MM_COLUMNS))
        || !(live & packable & mask(i))) {
      return Status::unsupported;
    }
    quant::Specification spec;
    status = quant::delayed::describe(type.format, spec);
    if (status != Status::ok) {
      return status;
    }
  }
  return Status::ok;
}

/// Logical and physical geometry of one batch slice. Multipliers
/// belong to the data binding and can differ between batches.
class Plane {
public:
  static Status build(const Configuration& config, const op::Plan& logical,
                      size_t slot, Plane& output) {
    if (!logical.has(slot)) {
      return Status::invalid_argument;
    }
    Plane plane;
    plane.slot_ = slot;
    plane.shape_ = logical.shapes()[logical.slot(slot)];
    plane.elements_ = logical.elements(slot);
    if (encoded(config, slot)) {
      auto type = config.types[slot];
      Status status = quant::delayed::describe(type.format, plane.shape_.spec);
      if (status != Status::ok) {
        return status;
      }
      plane.shape_.layout = type.flags & AIGPU_MM_COLUMNS ? Layout::column_major : Layout::row_major;
    }
    Status status = quant::storage_for(plane.shape_, plane.capacity_);
    if (status != Status::ok) {
      return status;
    }
    if (op::source(slot)) {
      plane.slices_ = broadcast(config, slot) ? 1 : config.batches;
    } else if (op::destination(slot)) {
      plane.slices_ = folded(config, slot) ? 1 : config.batches;
    }
    if (!plane.slices_ || !plane.elements_
        || plane.capacity_.data_bytes > PTRDIFF_MAX / plane.slices_
        || plane.capacity_.scale_bytes > PTRDIFF_MAX / plane.slices_
        || (plane.packed() && plane.slices_ > PTRDIFF_MAX / sizeof(float))) {
      return Status::overflow;
    }
    output = plane;
    return Status::ok;
  }

  bool exists() const {
    return elements_ != 0;
  }

  bool packed() const {
    return shape_.spec.format != quant::Format::f32;
  }

  quant::Shape shape() const {
    return shape_;
  }

  size_t slot() const {
    return slot_;
  }

  size_t elements() const {
    return elements_;
  }

  size_t slices() const {
    return slices_;
  }

  size_t data() const {
    return capacity_.data_bytes;
  }

  size_t scales() const {
    return capacity_.scale_bytes;
  }

  size_t multipliers() const {
    return packed() ? slices_ : 0;
  }

  size_t slice(size_t batch) const {
    return slices_ == 1 ? 0 : batch;
  }

private:
  quant::Shape shape_{};
  quant::Capacity capacity_{};
  size_t slot_ = SIZE_MAX;
  size_t elements_ = 0;
  size_t slices_ = 1;
};

} // namespace aigpu::blas::packed
