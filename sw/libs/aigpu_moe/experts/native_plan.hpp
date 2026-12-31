// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "workspace.hpp"
#include "../storage.hpp"
#include "../../aigpu_blas/arena.hpp"

namespace aigpu::moe::experts::native {

using blas::device::Arena;

static_assert(sizeof(aigpu_moe_shape) == 72 && offsetof(aigpu_moe_shape, scale) == 64);
static_assert(sizeof(aigpu_moe_sizes) == 144 && offsetof(aigpu_moe_sizes, device_bytes) == 136);
static_assert(sizeof(aigpu_moe_arrays) == 15 * sizeof(void*));

/// A fixed index identifies each external tensor. Optional inputs
/// consume no arena slot and must have a null host pointer.
enum Plane : size_t {
  input,
  logits,
  correction,
  gate,
  up,
  down,
  gate_bias,
  up_bias,
  down_bias,
  residual,
  output,
  plane_count
};

struct Views {
  Tensor values[plane_count];
  Buffer enabled;

  Inputs routing() const {
    return {values[logits], values[correction], enabled};
  }

  Forward experts(Map map, Geometry geometry, Activations activations) const {
    Parameters weights{{values[gate], values[gate_bias]},
                       {values[up], values[up_bias]},
                       {values[down], values[down_bias]}};
    Network network{map, geometry, weights, values[input]};
    float beta = values[residual].absent() ? 0 : 1;
    return {network, {values[output], values[residual], 1, beta}, activations};
  }
};

class Request {
public:
  aigpu_moe_sizes dimensions() const {
    return sizes;
  }

  static Status build(const aigpu_moe_shape& shape, Request& result, Mode mode = Mode::fused) {
    Request next;
    Status status = next.parse(shape);
    if (status == Status::ok) {
      status = moe::Plan::build(next.spec, SIZE_MAX, next.routing);
    }
    if (status == Status::ok) {
      status = experts::Plan::build(next.spec, next.geometry, mode, {}, SIZE_MAX, next.memory);
    }
    if (status == Status::ok) {
      status = next.arrange(shape.flags);
    }
    if (status == Status::ok) {
      result = next;
    }
    return status;
  }

  Span<const quant::Shape> shapes() const & {
    return {planes_, count_};
  }

  Span<const quant::Shape> shapes() const && = delete;

  bool present(size_t plane) const {
    return plane < plane_count && elements_[plane] != 0;
  }

  size_t slot(size_t plane) const {
    return present(plane) ? indices_[plane] : SIZE_MAX;
  }

  kernels::Matrix<const float> source(const aigpu_moe_arrays& arrays, size_t plane) const {
    if (plane >= output || !present(plane)) {
      return {};
    }
    const float* data[] = {arrays.input, arrays.logits, arrays.correction,
                           arrays.gate, arrays.up, arrays.down, arrays.gate_bias,
                           arrays.up_bias, arrays.down_bias, arrays.residual};
    const auto& shape = planes_[slot(plane)];
    return kernels::contiguous<const float>({data[plane], elements_[plane]}, shape.rows, shape.cols);
  }

  kernels::Matrix<float> destination(float* values) const {
    return kernels::contiguous<float>({values, elements_[output]}, spec.tokens, geometry.widths.output);
  }

  Status check(const aigpu_moe_arrays& arrays, Region (*destinations)[4] = nullptr) const {
    if (!routing.ready() || !memory.ready()) {
      return Status::invalid_argument;
    }
    Region writes[4];
    Status status = writable(arrays, writes);
    if (status != Status::ok) {
      return status;
    }
    Span<const uint8_t> enabled{arrays.enabled, static_cast<size_t>(sizes.enabled_bytes)};
    if ((!enabled.size) != (arrays.enabled == nullptr)) {
      return Status::invalid_argument;
    }
    status = enabled.check(enabled.size);
    if (status != Status::ok) {
      return status;
    }
    for (Region region : writes) {
      if (region.overlaps(enabled.region(enabled.size))) {
        return Status::overlap;
      }
    }
    const float* optional[] = {arrays.correction, arrays.gate_bias, arrays.up_bias,
                               arrays.down_bias, arrays.residual};
    const size_t names[] = {correction, gate_bias, up_bias, down_bias, residual};
    for (size_t i = 0; i < sizeof(names) / sizeof(size_t); ++i) {
      if (present(names[i]) != (optional[i] != nullptr)) {
        return Status::invalid_argument;
      }
    }
    for (size_t i = 0; i < output; ++i) {
      if (!present(i)) {
        continue;
      }
      auto matrix = source(arrays, i);
      status = matrix.check();
      if (status != Status::ok) {
        return status;
      }
      for (Region region : writes) {
        if (region.overlaps(matrix.region())) {
          return Status::overlap;
        }
      }
    }
    if (destinations) {
      for (size_t i = 0; i < 4; ++i) {
        (*destinations)[i] = writes[i];
      }
    }
    return Status::ok;
  }

private:
  friend class Execution;
  friend class HostExecution;

  Spec spec;
  Geometry geometry;
  moe::Plan routing;
  experts::Plan memory;
  aigpu_moe_sizes sizes{};
  size_t indices_[plane_count]{};
  size_t elements_[plane_count]{};
  quant::Shape planes_[plane_count]{};
  size_t count_ = 0;

  Status parse(const aigpu_moe_shape& shape) {
    if (shape.scoring > AIGPU_MOE_SIGMOID || shape.grouping > AIGPU_MOE_CORRECTED_PAIR
        || shape.normalize > AIGPU_MOE_ACCEPTED || shape.priority > AIGPU_MOE_CHOICE_FIRST
        || shape.activation > AIGPU_MOE_RELU
        || (shape.flags & ~(AIGPU_MOE_BIASES | AIGPU_MOE_RESIDUAL | AIGPU_MOE_MASK))) {
      return Status::unsupported;
    }
    spec = {shape.tokens, shape.experts, shape.top, shape.groups, shape.selected_groups,
            shape.capacity, shape.alignment, shape.scale, static_cast<Scoring>(shape.scoring),
            static_cast<Grouping>(shape.grouping), static_cast<Normalize>(shape.normalize),
            static_cast<Priority>(shape.priority)};
    geometry.widths = {shape.input_width, shape.hidden_width, shape.output_width};
    constexpr dnn::Activation functions[] = {dnn::Activation::silu, dnn::Activation::gelu,
                                             dnn::Activation::gelu_tanh, dnn::Activation::relu};
    geometry.activation.function.kind = functions[shape.activation];
    geometry.activation.clip = shape.clip;
    return geometry.check(spec);
  }

  bool add(Plane plane, size_t rows, size_t width) {
    if (!kernels::checked_mul(rows, width, elements_[plane])) {
      return false;
    }
    indices_[plane] = count_;
    planes_[count_++] = {rows, width, Layout::row_major, {}};
    return true;
  }

  Status arrange(uint32_t flags) {
    size_t t = spec.tokens;
    size_t e = spec.experts;
    auto widths = geometry.widths;
    if (!add(input, t, widths.input) || !add(logits, t, e)
        || (spec.grouping == Grouping::corrected_pair && !add(correction, 1, e))
        || !add(gate, e * widths.hidden, widths.input)
        || !add(up, e * widths.hidden, widths.input)
        || !add(down, e * widths.output, widths.hidden)) {
      return Status::overflow;
    }
    if (flags & AIGPU_MOE_BIASES) {
      if (!add(gate_bias, e, widths.hidden) || !add(up_bias, e, widths.hidden)
          || !add(down_bias, e, widths.output)) {
        return Status::overflow;
      }
    }
    if ((flags & AIGPU_MOE_RESIDUAL) && !add(residual, t, widths.output)) {
      return Status::overflow;
    }
    if (!add(output, t, widths.output)) {
      return Status::overflow;
    }
    size_t arena;
    Status status = Arena::required(shapes(), arena);
    if (status != Status::ok) {
      return status;
    }
    size_t enabled = flags & AIGPU_MOE_MASK ? t : 0;
    size_t total;
    if (!kernels::checked_add(routing.size().total, memory.bytes(), total)
        || !kernels::checked_add(total, enabled, total)
        || !kernels::checked_add(total, arena, total) || total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    sizes = {elements_[input], elements_[logits], elements_[correction], elements_[gate],
             elements_[up], elements_[down], elements_[gate_bias], elements_[up_bias],
             elements_[down_bias], elements_[residual], enabled, elements_[output],
             spec.assignments(), spec.rows(), arena, routing.size().total, memory.bytes(), total};
    return Status::ok;
  }

  template <typename Item>
  static Status optional(Item* data, size_t count, Region& result) {
    if (!data) {
      result = {};
      return Status::ok;
    }
    Span<Item> view{data, count};
    Status status = view.check(count);
    if (status == Status::ok) {
      result = view.region(count);
    }
    return status;
  }

  Status writable(const aigpu_moe_arrays& arrays, Region (&regions)[4]) const {
    auto y = destination(arrays.y);
    Status status = y.check();
    if (status != Status::ok) {
      return status;
    }
    regions[0] = y.region();
    status = optional(arrays.indices, spec.assignments(), regions[1]);
    if (status == Status::ok) {
      status = optional(arrays.weights, spec.assignments(), regions[2]);
    }
    if (status == Status::ok) {
      status = optional(arrays.counts, spec.experts, regions[3]);
    }
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < 4; ++i) {
      for (size_t j = 0; j < i; ++j) {
        if (regions[i].overlaps(regions[j])) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::moe::experts::native
