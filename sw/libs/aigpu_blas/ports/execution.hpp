// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "layout.hpp"
#include "../engine.hpp"

#include <algorithm>
#include <vector>

namespace aigpu::blas::ports {

using device::Arena;
using device::Engine;
using device::Outcome;
using device::Stage;
using tensor::Access;
using tensor::Tensor;

/// Keep an independent copy of the matrix pointers throughout publication.
/// Non-tensor operands are bound by the callback. Side arrays describe
/// their memory footprints for the cross-operand alias checks.
template <size_t Count>
struct Bindings {
  Array arrays[Count];
  Span<const Region> reads;
  Span<const Region> writes;
};

template <size_t Count>
class Views {
public:
  Tensor at(size_t slot) const {
    return slot < Count ? tensors_[slot] : Tensor{};
  }

  Status bind_host(const Layout<Count>& layout, const Bindings<Count>& bound,
                   std::vector<float> (&storage)[Count]) {
    for (size_t i = 0; i < Count; ++i) {
      auto& view = tensors_[i];
      if (!layout.has(i)) {
        view = {};
        continue;
      }
      Status status;
      if (layout.role(i) == Role::input) {
        auto matrix = layout.matrix(i, bound.arrays[i].source);
        status = Tensor::input(matrix, view);
        if (status == Status::ok) {
          // Device encoding inspects every element, including ignored rows.
          for (size_t j = 0; j < matrix.storage.size; ++j) {
            if (!kernels::finite(matrix.storage[j])) {
              return Status::nonfinite;
            }
          }
        }
      } else {
        storage[i].resize(layout.elements(i));
        status = Tensor::destination(layout.matrix(i, storage[i].data()), view);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Outcome bind_device(const Engine& engine, const Layout<Count>& layout,
                      const Bindings<Count>& bound, Arena& arena) {
    auto context = engine.context();
    for (size_t i = 0; i < Count; ++i) {
      auto& view = tensors_[i];
      if (!layout.has(i)) {
        view = {};
        continue;
      }
      bool input = layout.role(i) == Role::input;
      size_t slot = layout.index(i);
      auto access = input ? Access::input : Access::writable;
      Status status = arena.view(slot, view, access);
      if (status != Status::ok) {
        return {status, Stage::address};
      }
      if (input) {
        auto matrix = layout.matrix(i, bound.arrays[i].source);
        Outcome outcome = arena.encode(context, slot, matrix);
        if (!outcome.success()) {
          return outcome;
        }
      }
    }
    return {};
  }

private:
  Tensor tensors_[Count];
};

/// The callback must complete synchronously. Writable tensors are private
/// until every step succeeds, including any record readback in the callback.
template <size_t Count, typename Compute>
Outcome host(const Layout<Count>& layout, Bindings<Count> bound, Compute compute) {
  Status status = layout.check(bound.arrays, bound.reads, bound.writes);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Views<Count> views;
  std::vector<float> storage[Count];
  status = views.bind_host(layout, bound, storage);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Outcome outcome = compute(views);
  if (!outcome.success()) {
    return outcome;
  }
  for (size_t i = 0; i < Count; ++i) {
    if (layout.role(i) == Role::output) {
      const auto& values = storage[i];
      std::copy(values.begin(), values.end(), bound.arrays[i].target);
    }
  }
  return {};
}

template <size_t Count, typename Compute>
Outcome run(const Engine& engine, uint64_t tensor_budget, const Layout<Count>& layout,
            Bindings<Count> bound, Compute compute) {
  Status status = layout.check(bound.arrays, bound.reads, bound.writes);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  if (layout.bytes() > tensor_budget) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  Arena arena;
  Outcome outcome = Arena::allocate(engine.context(), layout.shapes(), arena);
  if (!outcome.success()) {
    return outcome;
  }
  if (arena.bytes() != layout.bytes()) {
    return {Status::incomplete, Stage::allocate};
  }
  Views<Count> views;
  outcome = views.bind_device(engine, layout, bound, arena);
  if (!outcome.success()) {
    return outcome;
  }
  outcome = compute(views);
  if (!outcome.success()) {
    return outcome;
  }
  Arena::Readback pending[Count];
  size_t outputs = 0;
  for (size_t i = 0; i < Count; ++i) {
    if (layout.role(i) == Role::output) {
      pending[outputs++] = {layout.index(i), layout.matrix(i, bound.arrays[i].target)};
    }
  }
  return outputs ? arena.publish(engine.context(), {pending, outputs}) : Outcome{};
}

} // namespace aigpu::blas::ports
