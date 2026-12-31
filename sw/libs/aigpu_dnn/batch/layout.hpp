// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../summary.hpp"

namespace aigpu::dnn::batch {

/// A sequence of kernels can share private FP64 state, a contiguous
/// FP32 output region, read-only FP32 sources and compact boolean masks.
/// A model defines the number of elements in each slot. Zero counts
/// represent omitted slots and consume no address space.
template <size_t Workspace, size_t Destinations, size_t Sources, size_t Masks>
struct Schema {
  static_assert(Workspace && Destinations && Sources && Masks);
  static constexpr size_t outputs = Workspace;
  static constexpr size_t inputs = outputs + Destinations;
  static constexpr size_t controls = inputs + Sources;
  static constexpr size_t slots = controls + Masks;

  static constexpr size_t width(size_t index) {
    return index < outputs ? sizeof(double) : (index < controls ? sizeof(float) : sizeof(uint8_t));
  }
};

struct Section {
  size_t offset = 0;
  size_t bytes = 0;
};

/// Keep arithmetic checks identical on host and device. The model
/// must validate all element-count products before returning success.
template <typename Model>
class Layout {
public:
  static Status describe(const Model& model, Layout& output) {
    Status status = model.check();
    if (status != Status::ok) {
      return status;
    }
    Layout result;
    result.model_ = model;
    size_t next = 0;
    for (size_t i = 0; i < Model::slots; ++i) {
      size_t bytes;
      if (!kernels::checked_mul(model.count(i), Model::width(i), bytes)) {
        return Status::overflow;
      }
      result.parts_[i] = {next, bytes};
      if (!kernels::checked_add(next, bytes, next) || next > PTRDIFF_MAX) {
        return Status::overflow;
      }
    }
    if (!result.staging()) {
      return Status::invalid_shape;
    }
    result.capacity_ = next;
    output = result;
    return Status::ok;
  }

  bool ready() const {
    return capacity_ != 0;
  }

  Model model() const {
    return model_;
  }

  size_t capacity() const {
    return capacity_;
  }

  size_t workspace() const {
    return parts_[Model::outputs].offset;
  }

  size_t staging() const {
    return parts_[Model::inputs].offset - workspace();
  }

  Section section(size_t index) const {
    return index < Model::slots ? parts_[index] : Section{};
  }

  /// A contiguous device allocation or a typed host sub-allocation
  /// can supply a range of adjacent slots starting at base.
  Status locate(Buffer allocation, size_t base, size_t slot, Buffer& result) const {
    if (!ready()) {
      return Status::wrong_order;
    }
    if (slot < base || slot >= Model::slots) {
      return Status::invalid_argument;
    }
    Section part = parts_[slot];
    if (!part.bytes) {
      result = {};
      return Status::ok;
    }
    Buffer slice;
    Status status = allocation.subrange(part.offset - parts_[base].offset, part.bytes, slice);
    if (status == Status::ok) {
      status = slice.check(part.bytes, Model::width(slot));
    }
    if (status == Status::ok) {
      result = slice;
    }
    return status;
  }

private:
  Model model_{};
  Section parts_[Model::slots]{};
  size_t capacity_ = 0;
};

} // namespace aigpu::dnn::batch
