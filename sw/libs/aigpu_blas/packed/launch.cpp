// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "binding.hpp"
#include "runner.hpp"
#include "../linear_runner.hpp"
#include "../operators/program.hpp"
#include "../../aigpu_dnn/runner.hpp"

#include <algorithm>
#include <vector>

namespace aigpu::blas::packed::native {
namespace {

using device::Stage;

Outcome checked(Status status, Stage stage = Stage::validate) {
  return status == Status::ok ? Outcome{} : Outcome{status, stage};
}

/// Host inputs are borrowed directly from validated immutable slices.
/// The destination order matches the device allocation byte for byte.
class Host {
public:
  explicit Host(uint32_t workers)
      : workers_(workers) {}

  Outcome allocate(const Plan& plan, Buffer& records, Buffer& writable) {
    records_.resize(plan.reduction_count());
    writable_.resize(plan.writable_elements());
    if (!records_.empty()) {
      records = {reinterpret_cast<uintptr_t>(records_.data()), records_.size() * sizeof(Accumulator)};
    }
    writable = {reinterpret_cast<uintptr_t>(writable_.data()), writable_.size() * sizeof(float)};
    return {};
  }

  Outcome upload(const Plan&, size_t, const Tensor& source, Tensor& destination) {
    destination = source;
    return {};
  }

  Outcome execute(const op::Contract& contract, const op::Views& views) {
    linear::HostRunner runner(workers_);
    Status status = op::Program(views).execute(contract, runner);
    return checked(status, Stage::multiply);
  }

  Outcome reduce(const Reduction& reduction) {
    Metrics metrics;
    return checked(tensor::run_host(reduction, workers_, metrics), Stage::reduce);
  }

  Outcome download(const Plan&, size_t, const Tensor& source, Span<float> output) {
    auto data = source.data.as<const float>();
    if (data.size != output.size) {
      return {Status::incomplete, Stage::read_results};
    }
    std::copy_n(data.data, data.size, output.data);
    return {};
  }

private:
  uint32_t workers_;
  std::vector<Accumulator> records_;
  std::vector<float> writable_;
};

/// A request owns its device allocation, including any cached shared
/// operands. Transferring raw bytes preserves the exact packed source
/// for both forward and transposed products in the reverse pass.
class Device {
public:
  explicit Device(Engine& engine)
      : engine_(engine) {}

  Outcome allocate(const Plan& plan, Buffer& records, Buffer& writable) {
    Outcome outcome = allocation_.allocate(engine_.context(), plan.sizes().device_bytes);
    if (!outcome.success()) {
      return outcome;
    }
    return checked(plan.device_sections(allocation_.buffer(), records, writable), Stage::address);
  }

  Outcome upload(const Plan& plan, size_t slot, const Tensor& source, Tensor& destination) {
    Tensor view;
    Status status = plan.input_view(allocation_.buffer(), slot, source.tensor_scale, view);
    if (status != Status::ok) {
      return {status, Stage::address};
    }
    auto data = source.data.as<const uint8_t>();
    auto scales = source.scales.as<const uint8_t>();
    if (data.size != view.data.bytes || scales.size != view.scales.bytes) {
      return {Status::incomplete, Stage::validate};
    }
    size_t start = plan.offset(slot);
    Outcome outcome = allocation_.write(engine_.context(), start, data.data, data.size, Stage::upload);
    if (outcome.success() && scales.size) {
      outcome = allocation_.write(engine_.context(), start + data.size, scales.data, scales.size,
                                  Stage::upload);
    }
    if (outcome.success()) {
      destination = view;
    }
    return outcome;
  }

  Outcome execute(const op::Contract& contract, const op::Views& views) {
    linear::DeviceRunner runner(engine_);
    Status status = op::Program(views).execute(contract, runner);
    return runner.outcome().success() ? checked(status) : runner.outcome();
  }

  Outcome reduce(const Reduction& reduction) {
    return engine_.run(reduction);
  }

  Outcome download(const Plan& plan, size_t slot, const Tensor& source, Span<float> output) {
    if (source.data.bytes != output.size * sizeof(float)) {
      return {Status::incomplete, Stage::read_results};
    }
    return allocation_.read(engine_.context(), plan.offset(slot), output.data, source.data.bytes,
                            Stage::read_results);
  }

private:
  Engine& engine_;
  wmma::detail::Allocation allocation_;
};

/// Rebind ordinary writable tensors once per request. Shared gradient
/// slots form a single dense reduction vector on both execution paths.
Status destinations(const Plan& plan, Buffer writable, Buffer records,
                    op::Views& views, Reduction& reduction) {
  for (size_t slot = op::result; slot < op::plane_count; ++slot) {
    if (!plan.has(slot)) {
      continue;
    }
    auto plane = plan.plane(slot);
    size_t start;
    Status status = plan.writable_offset(slot, start);
    Buffer data;
    if (status == Status::ok) {
      status = writable.subrange(start, plane.data(), data);
    }
    if (status == Status::ok) {
      status = Tensor::bind(plane.shape(), data, {}, Access::writable, views.planes[slot]);
    }
    if (status != Status::ok) {
      return status;
    }
  }
  if (!plan.reduction_count()) {
    return Status::ok;
  }
  Buffer gradients;
  Status status = writable.subrange(0, plan.reduction_count() * sizeof(float), gradients);
  if (status != Status::ok) {
    return status;
  }
  reduction = {gradients, records, plan.reduction_count(), 0, plan.batches()};
  return reduction.check();
}

template <typename Backend>
Outcome process(Backend& backend, const Binding& bound, op::Views& views,
                Reduction reduction, uint32_t batch, Span<float> staging) {
  const auto& plan = bound.plan();
  for (size_t slot = 0; slot < AIGPU_MM_INPUTS; ++slot) {
    if (!plan.has(slot) || (batch && plan.shared(slot))) {
      continue;
    }
    Tensor source;
    Status status = bound.source(slot, batch, source);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Outcome outcome = backend.upload(plan, slot, source, views.planes[slot]);
    if (!outcome.success()) {
      return outcome;
    }
  }
  Outcome outcome = backend.execute(plan.contract(), views);
  if (outcome.success() && reduction.count) {
    reduction.batch = batch;
    outcome = backend.reduce(reduction);
  }
  if (!outcome.success()) {
    return outcome;
  }
  for (size_t slot = op::result; slot < op::saved; ++slot) {
    if (!plan.has(slot) || (plan.reduced(slot) && batch + 1 != plan.batches())) {
      continue;
    }
    Span<float> target;
    Status status = plan.target(staging, slot, batch, target);
    if (status != Status::ok) {
      return {status, Stage::address};
    }
    outcome = backend.download(plan, slot, views.planes[slot], target);
    if (!outcome.success()) {
      return outcome;
    }
  }
  return {};
}

template <typename Backend>
Outcome evaluate(Backend& backend, uint64_t budget, const Configuration& config, const Arrays& arrays) {
  Plan plan;
  Status status = Plan::build(config, plan);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  if (plan.sizes().device_bytes > budget) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  Binding bound;
  status = Binding::connect(plan, arrays, bound);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Buffer records;
  Buffer writable;
  Outcome outcome = backend.allocate(plan, records, writable);
  if (!outcome.success()) {
    return outcome;
  }
  op::Views views;
  Reduction reduction;
  status = destinations(plan, writable, records, views, reduction);
  if (status != Status::ok) {
    return {status, Stage::address};
  }
  std::vector<float> storage(plan.sizes().staging_bytes / sizeof(float));
  Span<float> staging{storage.data(), storage.size()};
  for (uint32_t batch = 0; batch < plan.batches(); ++batch) {
    outcome = process(backend, bound, views, reduction, batch, staging);
    if (!outcome.success()) {
      outcome.group = batch;
      return outcome;
    }
  }
  return checked(bound.publish(staging.read_only()), Stage::publish);
}

} // namespace

Outcome requirements(const Configuration& config, Sizes& sizes) {
  Plan plan;
  Status status = Plan::build(config, plan);
  if (status == Status::ok) {
    sizes = plan.sizes();
  }
  return checked(status);
}

Outcome host(const Configuration& config, Arrays arrays, uint32_t workers) {
  if (!workers) {
    return {Status::invalid_argument, Stage::validate};
  }
  Host backend(workers);
  return evaluate(backend, UINT64_MAX, config, arrays);
}

Outcome run(Engine& engine, uint64_t budget, const Configuration& config, Arrays arrays) {
  Device backend(engine);
  return evaluate(backend, budget, config, arrays);
}

} // namespace aigpu::blas::packed::native
