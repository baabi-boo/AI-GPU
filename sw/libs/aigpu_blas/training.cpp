// SPDX-License-Identifier: Apache-2.0
#include "training.hpp"

namespace aigpu::blas::linear {

device::Outcome DeviceGradients::prepare(device::Context context, const Layer& layer,
                                        Training request) {
  GradientPlan plan;
  Status status = GradientPlan::make(layer, request, plan);
  if (status != Status::ok) {
    return {status, device::Stage::validate};
  }
  quant::Shape shapes[GradientPlan::capacity];
  status = plan.shapes(kernels::view(shapes));
  if (status != Status::ok) {
    return {status, device::Stage::validate};
  }
  auto outcome = device::Arena::allocate(context, {shapes, plan.size()}, storage_);
  if (outcome.success()) {
    plan_ = plan;
    ready_ = false;
    metrics_ = {};
    last_ = Step::differentiate;
  }
  return outcome;
}

device::Outcome DeviceGradients::run(device::Engine& engine, const Layer& layer,
                                    const Tensor& upstream) {
  ready_ = false;
  metrics_ = {};
  last_ = Step::differentiate;
  if (!storage_.size() || storage_.device() != engine.context().device) {
    return {Status::invalid_argument, device::Stage::validate};
  }
  Tensor outputs[GradientPlan::capacity];
  for (size_t i = 0; i < plan_.size(); ++i) {
    Status status = storage_.view(i, outputs[i], Access::writable);
    if (status != Status::ok) {
      return {status, device::Stage::validate};
    }
  }
  Gradients gradients;
  Status status = plan_.bind_slots(layer, upstream, {outputs, plan_.size()}, gradients);
  if (status != Status::ok) {
    return {status, device::Stage::validate};
  }
  DeviceRunner runner(engine);
  status = layer.backward(gradients, runner);
  last_ = runner.last_step();
  if (!runner.outcome().success()) {
    return runner.outcome();
  }
  if (status != Status::ok) {
    return {status, device::Stage::validate};
  }
  ready_ = true;
  metrics_ = runner.metrics();
  return {};
}

Status DeviceGradients::get(Derivative field, Tensor& output) const {
  if (!ready()) {
    return Status::incomplete;
  }
  size_t slot;
  Status status = plan_.index(field, slot);
  if (status != Status::ok) {
    return status;
  }
  return storage_.view(slot, output);
}

device::Outcome DeviceGradients::publish(device::Context context,
                                        Span<const Readback> targets) const {
  if (!ready()) {
    return {Status::incomplete, device::Stage::publish};
  }
  if (targets.empty() || targets.size > plan_.size()) {
    return {Status::invalid_shape, device::Stage::validate};
  }
  Status status = targets.check(targets.size);
  if (status != Status::ok) {
    return {status, device::Stage::validate};
  }
  device::Arena::Readback requests[GradientPlan::capacity];
  bool seen[GradientPlan::capacity]{};
  for (size_t i = 0; i < targets.size; ++i) {
    size_t slot;
    status = plan_.index(targets[i].field, slot);
    if (status != Status::ok || seen[slot]) {
      return {Status::invalid_argument, device::Stage::validate};
    }
    seen[slot] = true;
    requests[i] = {slot, targets[i].output};
  }
  return storage_.publish(context, {requests, targets.size});
}

} // namespace aigpu::blas::linear
