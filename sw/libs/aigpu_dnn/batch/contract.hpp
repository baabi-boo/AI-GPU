// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "frame.hpp"

namespace aigpu::dnn::batch {

/// A family of dense FP32 operands can select optional inputs and an
/// arbitrary subset of derivatives by index. The primary outputs and
/// their upstreams are listed before and after those operands respectively.
template <typename Shape, size_t Count, uint32_t Required, size_t Workspace,
          size_t Results, size_t Upstreams, size_t Masks>
struct alignas(8) Contract : Schema<Workspace, Results + Count, Count + Upstreams, Masks> {
  static_assert(Count > 0 && Count < 32 && Required < (1U << Count));
  using Base = Schema<Workspace, Results + Count, Count + Upstreams, Masks>;
  static constexpr uint32_t required = Required;
  static constexpr uint32_t valid = (1U << Count) - 1;
  static constexpr size_t operands = Count;
  static constexpr size_t destinations = Results;
  static constexpr size_t upstreams = Upstreams;
  Shape config{};

  static constexpr uint32_t bit(size_t operand) {
    return operand < Count ? 1U << operand : 0;
  }

  static constexpr size_t source(size_t operand) {
    return Base::inputs + operand;
  }

  static constexpr size_t derivative(size_t operand) {
    return Base::outputs + Results + operand;
  }

  bool has(size_t operand) const {
    return bit(operand) & (required | config.optional);
  }

  bool wants(size_t operand) const {
    return bit(operand) & config.gradients;
  }

  bool flag(uint32_t value) const {
    return (config.controls & value) != 0;
  }

  Status flags(uint32_t allowed) const {
    if ((config.optional & ~valid) || (config.gradients & ~valid)
        || (config.controls & ~allowed)) {
      return Status::unsupported;
    }
    if ((config.optional & required) || (config.gradients & ~(required | config.optional))) {
      return Status::invalid_argument;
    }
    return Status::ok;
  }

  template <typename Model>
  static size_t extent(const Model& m, size_t plane) {
    if (plane >= source(0) && plane < source(Count)) {
      size_t index = plane - source(0);
      return m.has(index) ? m.operand_count(index) : 0;
    }
    if (plane >= derivative(0) && plane < derivative(Count)) {
      size_t index = plane - derivative(0);
      return m.wants(index) ? m.operand_count(index) : 0;
    }
    return 0;
  }
};

/// Use a fixed slot convention for a sequence, one optional final
/// state, the two upstreams, an enable mask and a segment reset mask.
template <typename Shape, size_t Count, uint32_t Required, size_t Workspace>
struct Sequence : Contract<Shape, Count, Required, Workspace, 2, 2, 2> {
  using Base = Contract<Shape, Count, Required, Workspace, 2, 2, 2>;
  static constexpr size_t Result = Base::outputs;
  static constexpr size_t Final = Result + 1;
  static constexpr size_t Upstream = Base::inputs + Count;
  static constexpr size_t FinalUpstream = Upstream + 1;
  static constexpr size_t Enabled = Base::controls;
  static constexpr size_t Reset = Enabled + 1;

  size_t rows() const {
    return size_t(this->config.batches) * this->config.tokens;
  }
};

} // namespace aigpu::dnn::batch
