// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../arena.hpp"

namespace aigpu::blas::ports {

using kernels::Matrix;
using kernels::Region;
using kernels::Span;
using kernels::Status;

enum class Role : uint8_t {
  absent,
  input,
  output,
  temporary
};

/// A source can be shared by any number of read-only operands. All
/// output arrays must be disjoint. Temporary arrays have no external
/// address and are never published.
struct Array {
  const float* source = nullptr;
  float* target = nullptr;

  static Array read(const float* values) {
    return {values, nullptr};
  }

  static Array write(float* values) {
    return {nullptr, values};
  }

  bool matches(Role role) const {
    return bool(source) == (role == Role::input) && bool(target) == (role == Role::output);
  }
};

/// Compact storage is assigned in declaration order, independently
/// of the logical slot numbers. Device offsets use the same alignment
/// rules as the tensor arena, including optional planes.
template <size_t Count>
class Layout {
public:
  static_assert(Count > 0);

  Status add(size_t slot, Role role, size_t rows, size_t cols) {
    if (slot >= Count || role == Role::absent || role > Role::temporary) {
      return Status::invalid_argument;
    }
    if (has(slot) || ready()) {
      return Status::wrong_order;
    }
    if (!rows || !cols || rows > UINT32_MAX || cols > UINT32_MAX) {
      return Status::invalid_shape;
    }
    size_t elements;
    if (!kernels::checked_mul(rows, cols, elements) || elements > PTRDIFF_MAX / sizeof(float)) {
      return Status::overflow;
    }
    entries_[slot] = {count_, elements, role};
    shapes_[count_++] = {rows, cols, kernels::Layout::row_major, {}};
    return Status::ok;
  }

  Status seal() {
    if (!count_ || ready()) {
      return Status::wrong_order;
    }
    size_t bytes;
    Status status = device::Arena::required({shapes_, count_}, bytes);
    if (status == Status::ok) {
      bytes_ = bytes;
    }
    return status;
  }

  bool ready() const {
    return bytes_ != 0;
  }

  bool has(size_t slot) const {
    return slot < Count && entries_[slot].role != Role::absent;
  }

  Role role(size_t slot) const {
    return has(slot) ? entries_[slot].role : Role::absent;
  }

  size_t index(size_t slot) const {
    return has(slot) ? entries_[slot].index : SIZE_MAX;
  }

  size_t elements(size_t slot) const {
    return has(slot) ? entries_[slot].elements : 0;
  }

  size_t bytes() const {
    return bytes_;
  }

  Span<const quant::Shape> shapes() const & {
    return {shapes_, count_};
  }

  Span<const quant::Shape> shapes() const && = delete;

  template <typename T>
  Matrix<T> matrix(size_t slot, T* data) const {
    if (!has(slot)) {
      return {};
    }
    const auto& shape = shapes_[index(slot)];
    return kernels::contiguous<T>({data, elements(slot)}, shape.rows, shape.cols);
  }

  /// The optional side arrays contain non-tensor records, such as
  /// class labels and an aggregate summary. Their owner checks sizes
  /// and alignment before supplying the corresponding byte regions.
  Status check(const Array (&arrays)[Count], Span<const Region> reads = {},
               Span<const Region> writes = {}) const {
    if (!ready()) {
      return Status::wrong_order;
    }
    Status status = check_side_arrays(reads, writes);
    if (status != Status::ok) {
      return status;
    }
    Region buffers[Count]{};
    for (size_t i = 0; i < Count; ++i) {
      auto access = role(i);
      if (!arrays[i].matches(access)) {
        return Status::invalid_argument;
      }
      if (access == Role::absent || access == Role::temporary) {
        continue;
      }
      const auto* pointer = access == Role::input ? arrays[i].source : arrays[i].target;
      auto view = matrix(i, pointer);
      status = view.check();
      if (status != Status::ok) {
        return status;
      }
      auto region = buffers[i] = view.region();
      if (aliases(region, writes) || (access == Role::output && aliases(region, reads))) {
        return Status::overlap;
      }
      for (size_t j = 0; j < i; ++j) {
        if ((access == Role::output || role(j) == Role::output) && region.overlaps(buffers[j])) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }

private:
  struct Entry {
    size_t index = SIZE_MAX;
    size_t elements = 0;
    Role role = Role::absent;
  };

  Entry entries_[Count]{};
  quant::Shape shapes_[Count]{};
  size_t count_ = 0;
  size_t bytes_ = 0;

  static bool aliases(Region region, Span<const Region> side) {
    for (size_t i = 0; i < side.size; ++i) {
      if (region.overlaps(side[i])) {
        return true;
      }
    }
    return false;
  }

  static Status check_side_arrays(Span<const Region> reads, Span<const Region> writes) {
    Status status = reads.check(reads.size);
    if (status == Status::ok) {
      status = writes.check(writes.size);
    }
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < writes.size; ++i) {
      if (aliases(writes[i], reads) || aliases(writes[i], {writes.data, i})) {
        return Status::overlap;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::blas::ports
