// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../experts/backward.hpp"
#include "../experts/native_plan.hpp"

namespace aigpu::moe::training {

namespace forward_api = experts::native;
using blas::device::Arena;
using kernels::Matrix;

static_assert(sizeof(aigpu_moe_training) == 16);
static_assert(sizeof(aigpu_moe_training_sizes) == 160);
static_assert(sizeof(aigpu_moe_derivatives) == 10 * sizeof(void*));

/// Derivative slots are in the same order as the user-facing bitset.
/// The mandatory upstream tensor follows the requested destinations.
enum Slot : size_t {
  input,
  logits,
  gate,
  up,
  down,
  gate_bias,
  up_bias,
  down_bias,
  residual,
  incoming,
  slot_count
};

constexpr uint32_t bit(Slot slot) {
  return slot < slot_count ? uint32_t{1} << slot : 0;
}

static_assert(bit(input) == AIGPU_MOE_D_INPUT && bit(logits) == AIGPU_MOE_D_LOGITS);
static_assert(bit(gate) == AIGPU_MOE_D_GATE && bit(up) == AIGPU_MOE_D_UP);
static_assert(bit(down) == AIGPU_MOE_D_DOWN && bit(gate_bias) == AIGPU_MOE_D_GATE_BIAS);
static_assert(bit(up_bias) == AIGPU_MOE_D_UP_BIAS && bit(down_bias) == AIGPU_MOE_D_DOWN_BIAS);
static_assert(bit(residual) == AIGPU_MOE_D_RESIDUAL);

/// Store copies of all pointers before any output can be published.
/// Aliasing between read operands is legal, including a shared upstream.
struct Bindings {
  aigpu_moe_arrays primal;
  const float* upstream;
  float* gradients[incoming];

  Bindings(const aigpu_moe_arrays& arrays, const aigpu_moe_derivatives& derivatives)
      : primal(arrays)
      , upstream(derivatives.upstream)
      , gradients{derivatives.d_input, derivatives.d_logits, derivatives.d_gate,
                  derivatives.d_up, derivatives.d_down, derivatives.d_gate_bias,
                  derivatives.d_up_bias, derivatives.d_down_bias, derivatives.d_residual} {}
};

/// Configure the reusable FP32 inference contract with training scratch
/// and a separately budgeted arena for the upstream and selected leaves.
class Plan {
public:
  static Status build(const aigpu_moe_shape& shape, const aigpu_moe_training& training,
                      Plan& result) {
    Plan plan;
    Status status = forward_api::Request::build(shape, plan.primal_, experts::Mode::training);
    if (status != Status::ok) {
      return status;
    }
    status = plan.select(training, shape);
    if (status != Status::ok) {
      return status;
    }
    status = plan.reserve();
    if (status != Status::ok) {
      return status;
    }
    result = plan;
    return Status::ok;
  }

  const forward_api::Request& primal() const & {
    return primal_;
  }

  const forward_api::Request& primal() const && = delete;

  aigpu_moe_training_sizes sizes() const {
    return {primal_.dimensions(), bytes_, total_};
  }

  Regularization penalty() const {
    return penalty_;
  }

  bool tied() const {
    return tied_;
  }

  Span<const quant::Shape> shapes() const & {
    return {shapes_, count_};
  }

  Span<const quant::Shape> shapes() const && = delete;

  bool enabled(size_t slot) const {
    return slot < slot_count && elements_[slot] != 0;
  }

  size_t elements(size_t slot) const {
    return enabled(slot) ? elements_[slot] : 0;
  }

  size_t index(size_t slot) const {
    return enabled(slot) ? indices_[slot] : SIZE_MAX;
  }

  Matrix<const float> source(const Bindings& bound) const {
    if (!enabled(incoming)) {
      return {};
    }
    const auto& shape = shapes_[index(incoming)];
    return kernels::contiguous<const float>({bound.upstream, elements(incoming)},
                                            shape.rows, shape.cols);
  }

  Matrix<float> destination(size_t slot, float* data) const {
    if (!enabled(slot) || slot == incoming) {
      return {};
    }
    const auto& shape = shapes_[index(slot)];
    return kernels::contiguous<float>({data, elements(slot)}, shape.rows, shape.cols);
  }

  Status check(const Bindings& arrays) const {
    if (!total_) {
      return Status::invalid_argument;
    }
    Region outputs[4];
    Status status = primal_.check(arrays.primal, &outputs);
    if (status != Status::ok) {
      return status;
    }
    if (tied_ && arrays.primal.input != arrays.primal.residual) {
      return Status::invalid_argument;
    }
    auto data = source(arrays);
    status = data.check();
    if (status != Status::ok) {
      return status;
    }
    for (Region output : outputs) {
      if (output.overlaps(data.region())) {
        return Status::overlap;
      }
    }
    Region writes[incoming]{};
    for (size_t leaf = 0; leaf < incoming; ++leaf) {
      if (!enabled(leaf)) {
        if (arrays.gradients[leaf]) {
          return Status::invalid_argument;
        }
        continue;
      }
      auto matrix = destination(leaf, arrays.gradients[leaf]);
      status = matrix.check();
      if (status != Status::ok) {
        return status;
      }
      Region region = writes[leaf] = matrix.region();
      if (region.overlaps(data.region()) || overlaps_forward_input(region, arrays.primal)) {
        return Status::overlap;
      }
      for (Region output : outputs) {
        if (region.overlaps(output)) {
          return Status::overlap;
        }
      }
      for (size_t i = 0; i < leaf; ++i) {
        if (region.overlaps(writes[i])) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }

private:
  forward_api::Request primal_;
  bool tied_ = false;
  Regularization penalty_;
  quant::Shape shapes_[slot_count]{};
  size_t elements_[slot_count]{};
  size_t indices_[slot_count]{};
  size_t count_ = 0;
  size_t bytes_ = 0;
  size_t total_ = 0;

  bool overlaps_forward_input(Region region, const aigpu_moe_arrays& arrays) const {
    for (size_t i = 0; i < forward_api::output; ++i) {
      if (primal_.present(i) && region.overlaps(primal_.source(arrays, i).region())) {
        return true;
      }
    }
    Span<const uint8_t> enabled{arrays.enabled, static_cast<size_t>(primal_.dimensions().enabled_bytes)};
    return region.overlaps(enabled.region(enabled.size));
  }

  Status select(const aigpu_moe_training& settings, const aigpu_moe_shape& shape) {
    uint32_t mask = settings.leaves;
    if (!mask || mask >= bit(incoming) || settings.tied > 1) {
      return Status::invalid_argument;
    }
    auto requested = [&](Slot slot) { return (mask & bit(slot)) != 0; };
    tied_ = settings.tied;
    if (tied_ && (!requested(input) || requested(residual)
        || !primal_.present(forward_api::residual) || shape.input_width != shape.output_width)) {
      return Status::invalid_argument;
    }
    if ((requested(gate_bias) && !requested(gate))
        || (requested(up_bias) && !requested(up))
        || (requested(down_bias) && !requested(down))) {
      return Status::invalid_argument;
    }
    penalty_ = {settings.balance, settings.z_loss};
    Status status = penalty_.check();
    if (status != Status::ok) {
      return status;
    }
    if (!requested(logits) && (penalty_.balance || penalty_.z)) {
      return Status::invalid_argument;
    }
    constexpr forward_api::Plane operands[] = {
      forward_api::input, forward_api::logits, forward_api::gate, forward_api::up,
      forward_api::down, forward_api::gate_bias, forward_api::up_bias,
      forward_api::down_bias, forward_api::residual, forward_api::output
    };
    static_assert(sizeof(operands) / sizeof(*operands) == slot_count);
    for (size_t i = 0; i < slot_count; ++i) {
      if (i != incoming && !requested(static_cast<Slot>(i))) {
        continue;
      }
      auto plane = operands[i];
      if (!primal_.present(plane)) {
        return Status::invalid_argument;
      }
      auto shape = primal_.shapes()[primal_.slot(plane)];
      if (!kernels::checked_mul(shape.rows, shape.cols, elements_[i])) {
        return Status::overflow;
      }
      indices_[i] = count_;
      shapes_[count_++] = shape;
    }
    return Status::ok;
  }

  Status reserve() {
    size_t forward = static_cast<size_t>(primal_.dimensions().device_bytes);
    Status status = Arena::required(shapes(), bytes_);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::checked_add(forward, bytes_, total_) || total_ > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

} // namespace aigpu::moe::training
