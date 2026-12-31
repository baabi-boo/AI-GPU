// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"
#include "../runner.hpp"
#include "../../aigpu_blas/linear_runner.hpp"

namespace aigpu::moe::experts {

inline Invocation invocation(const Expand& op) {
  return {"aigpu_expert_expand", op.output.product.chunks(), Stage::multiply};
}

inline Invocation invocation(const Down& op) {
  return {"aigpu_expert_down", op.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const GatePullback& op) {
  return {"aigpu_expert_gate_pullback", op.dgate.chunks(), Stage::multiply};
}

inline Invocation invocation(const InputGradient& op) {
  return {"aigpu_expert_input_gradient", op.output.chunks(), Stage::multiply};
}

inline Invocation invocation(const ParameterGradient& op) {
  return {"aigpu_expert_parameter_gradient", op.output.matrix.chunks(), Stage::reduce};
}

class DeviceMemory {
public:
  DeviceMemory() = default;
  DeviceMemory(DeviceMemory&&) noexcept = default;
  DeviceMemory& operator=(DeviceMemory&&) noexcept = default;

  static Outcome allocate(const Engine& engine, const Plan& plan, DeviceMemory& result) {
    if (!engine.context().device || !plan.ready()) {
      return {Status::invalid_argument, Stage::validate};
    }
    DeviceMemory next;
    next.device_ = engine.context().device;
    next.storage_ = std::make_unique<blas::wmma::detail::Allocation>();
    Outcome outcome = next.storage_->allocate(engine.context(), plan.bytes());
    if (!outcome.success()) {
      return outcome;
    }
    Status status = plan.bind(next.storage_->buffer(), next.memory_);
    if (status != Status::ok) {
      return {status, Stage::allocate};
    }
    result = std::move(next);
    return {};
  }

  bool matches(const Engine& engine) const {
    return storage_ && device_ == engine.context().device;
  }

  size_t bytes() const {
    return storage_ ? storage_->buffer().bytes : 0;
  }

  Memory views() const & {
    return storage_ ? memory_ : Memory{};
  }

  Memory views() const && = delete;

private:
  vx_device_h device_ = nullptr;
  std::unique_ptr<blas::wmma::detail::Allocation> storage_;
  Memory memory_;
};

} // namespace aigpu::moe::experts
