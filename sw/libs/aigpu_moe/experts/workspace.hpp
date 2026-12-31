// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "forward.hpp"

#include <memory>
#include <new>
#include <utility>

namespace aigpu::moe::experts {

enum class Mode : uint8_t {
  fused,
  packed,
  training
};

struct Encoding {
  quant::Specification product;
  quant::Specification packed;
  quant::Specification preactivation;
};

struct ReverseStorage {
  Tensor down;
  Tensor gate;
  Tensor up;
  Tensor coefficients;

  bool overlaps(Region region) const {
    return down.overlaps(region) || gate.overlaps(region)
        || up.overlaps(region) || coefficients.overlaps(region);
  }
};

struct Memory {
  Activations forward;
  ReverseStorage reverse;
};

enum class Slot : uint8_t {
  product,
  packed,
  gate,
  up,
  down_gradient,
  gate_gradient,
  up_gradient,
  coefficient_gradient,
  count
};

struct Allocation {
  quant::Shape shape;
  size_t begin = 0;
  size_t values = 0;
  size_t scales = 0;

  bool present() const {
    return values != 0;
  }

  Status bind(Buffer region, Tensor& result) const {
    if (!present()) {
      result = {};
      return Status::ok;
    }
    Buffer data;
    Status status = region.subrange(begin, values, data);
    if (status != Status::ok) {
      return status;
    }
    Buffer metadata;
    if (scales) {
      size_t offset;
      if (!kernels::checked_add(begin, values, offset)) {
        return Status::overflow;
      }
      status = region.subrange(offset, scales, metadata);
      if (status != Status::ok) {
        return status;
      }
    }
    return Tensor::bind(shape, data, metadata, Access::writable, result);
  }
};

/// Plan only the expert activations and reverse scratch. Routing,
/// external tensors, parameter gradients and any residual remain separate.
class Plan {
public:
  static Status build(const Spec& spec, Geometry geometry, Mode mode, Encoding encodings,
                      size_t budget, Plan& output) {
    Status status = geometry.check(spec);
    if (status != Status::ok) {
      return status;
    }
    if (mode != Mode::fused && mode != Mode::packed && mode != Mode::training) {
      return Status::invalid_argument;
    }
    Plan next;
    next.rows_ = spec.rows();
    next.tokens_ = spec.tokens;
    next.top_ = spec.top;
    next.geometry_ = geometry;
    next.mode_ = mode;
    status = next.arrange(encodings);
    if (status != Status::ok) {
      return status;
    }
    if (next.bytes_ > budget) {
      return Status::insufficient_storage;
    }
    output = next;
    return Status::ok;
  }

  size_t bytes() const {
    return bytes_;
  }

  size_t forward_bytes() const {
    return forward_;
  }

  Mode mode() const {
    return mode_;
  }

  bool ready() const {
    return bytes_ != 0;
  }

  Status slot(Slot id, Allocation& result) const {
    size_t index = static_cast<size_t>(id);
    if (!ready() || index >= count) {
      return Status::invalid_argument;
    }
    result = offsets_[index];
    return Status::ok;
  }

  Status bind(Buffer region, Memory& result) const {
    if (!ready()) {
      return Status::invalid_argument;
    }
    Status status = region.check(bytes_);
    if (status != Status::ok) {
      return status;
    }
    Memory next;
    Tensor* slots[] = {&next.forward.hidden.product, &next.forward.packed,
                       &next.forward.hidden.gate, &next.forward.hidden.up,
                       &next.reverse.down, &next.reverse.gate, &next.reverse.up,
                       &next.reverse.coefficients};
    static_assert(sizeof(slots) / sizeof(Tensor*) == count);
    for (size_t i = 0; i < count; ++i) {
      status = offsets_[i].bind(region, *slots[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    result = next;
    return Status::ok;
  }

private:
  static constexpr size_t count = static_cast<size_t>(Slot::count);
  Allocation offsets_[count];
  Geometry geometry_;
  Mode mode_ = Mode::fused;
  uint32_t rows_ = 0;
  uint32_t tokens_ = 0;
  uint32_t top_ = 0;
  size_t bytes_ = 0;
  size_t forward_ = 0;

  Status add(Slot id, size_t height, size_t width, quant::Specification spec) {
    auto& slot = offsets_[static_cast<size_t>(id)];
    slot.shape = {height, width, Layout::row_major, spec};
    quant::Capacity extent;
    Status status = quant::storage_for(slot.shape, extent);
    if (status != Status::ok) {
      return status;
    }
    slot.begin = bytes_;
    slot.values = extent.data_bytes;
    slot.scales = extent.scale_bytes;
    if (!kernels::checked_add(bytes_, slot.values, bytes_)
        || !kernels::checked_add(bytes_, slot.scales, bytes_) || bytes_ > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }

  Status arrange(Encoding encoding) {
    auto widths = geometry_.widths;
    Status status = add(Slot::product, rows_, widths.hidden, encoding.product);
    if (status == Status::ok && mode_ != Mode::fused) {
      status = add(Slot::packed, rows_, widths.output, encoding.packed);
    }
    if (status == Status::ok && mode_ == Mode::training) {
      status = add(Slot::gate, rows_, widths.hidden, encoding.preactivation);
      if (status == Status::ok) {
        status = add(Slot::up, rows_, widths.hidden, encoding.preactivation);
      }
    }
    forward_ = bytes_;
    if (status != Status::ok || mode_ != Mode::training) {
      return status;
    }
    status = add(Slot::down_gradient, rows_, widths.output, {});
    if (status == Status::ok) {
      status = add(Slot::gate_gradient, rows_, widths.hidden, {});
    }
    if (status == Status::ok) {
      status = add(Slot::up_gradient, rows_, widths.hidden, {});
    }
    if (status == Status::ok) {
      status = add(Slot::coefficient_gradient, tokens_, top_, {});
    }
    return status;
  }
};

class HostMemory {
public:
  HostMemory() = default;
  HostMemory(HostMemory&&) noexcept = default;
  HostMemory& operator=(HostMemory&&) noexcept = default;

  Status allocate(const Plan& plan) {
    if (!plan.ready()) {
      return Status::invalid_argument;
    }
    HostMemory next;
    next.bytes_ = plan.bytes();
    next.storage_.reset(new (std::nothrow) uint8_t[next.bytes_]);
    if (!next.storage_) {
      return Status::insufficient_storage;
    }
    Buffer region{reinterpret_cast<uintptr_t>(next.storage_.get()), next.bytes_};
    Status status = plan.bind(region, next.memory_);
    if (status == Status::ok) {
      *this = std::move(next);
    }
    return status;
  }

  size_t bytes() const {
    return storage_ ? bytes_ : 0;
  }

  Memory views() const & {
    return storage_ ? memory_ : Memory{};
  }

  Memory views() const && = delete;

private:
  size_t bytes_ = 0;
  std::unique_ptr<uint8_t[]> storage_;
  Memory memory_;
};

} // namespace aigpu::moe::experts
