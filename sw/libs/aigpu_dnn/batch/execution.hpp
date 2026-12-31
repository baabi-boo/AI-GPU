// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "binding.hpp"
#include "../../aigpu_blas/engine.hpp"

#include <limits>
#include <vector>

namespace aigpu::dnn::batch {

using blas::device::Engine;
using blas::device::Outcome;
using blas::device::Stage;
using blas::device::Invocation;

inline Outcome checked(Status status, Stage stage = Stage::validate) {
  return status == Status::ok ? Outcome{} : Outcome{status, stage};
}

template <typename T>
inline Buffer location(std::vector<T>& values) {
  if (values.empty()) {
    return {};
  }
  return {reinterpret_cast<uintptr_t>(values.data()), values.size() * sizeof(T)};
}

/// Explicit execution targets. A native failure returns immediately
/// and no host operator runs during a device sequence.
class Host {
public:
  explicit Host(uint32_t workers)
      : workers_(workers) {}

  uint64_t budget() const {
    return UINT64_MAX;
  }

  Status check() const {
    return workers_ ? Status::ok : Status::invalid_argument;
  }

  template <typename Model, typename Sequence>
  Outcome evaluate(const Binding<Model>& bound, Buffer staging, Sequence sequence) {
    std::vector<double> work(bound.layout().workspace() / sizeof(double));
    Frame<Model> data;
    Status status = bound.host(location(work), staging, data);
    return status == Status::ok ? sequence(*this, data) : checked(status);
  }

  template <typename Operation>
  Outcome run(const Operation& op) {
    Metrics metrics;
    size_t workers = kernels::minimum<size_t>(workers_, op.tasks());
    return checked(tensor::run_host(op, workers, metrics), invocation(op).stage);
  }

private:
  uint32_t workers_;
};

class Device {
public:
  Device(Engine& engine, uint64_t bytes)
      : engine_(engine), budget_(bytes) {}

  uint64_t budget() const {
    return budget_;
  }

  Status check() const {
    return budget_ ? Status::ok : Status::insufficient_storage;
  }

  template <typename Model, typename Sequence>
  Outcome evaluate(const Binding<Model>& bound, Buffer staging, Sequence sequence) {
    const auto& layout = bound.layout();
    if (!layout.ready() || layout.capacity() > budget_) {
      return {Status::insufficient_storage, Stage::allocate};
    }
    Status status = staging.check(layout.staging(), alignof(float));
    if (status != Status::ok) {
      return checked(status);
    }
    blas::wmma::detail::Allocation allocation;
    Outcome outcome = allocation.allocate(engine_.context(), layout.capacity());
    if (!outcome.success()) {
      return outcome;
    }
    Frame<Model> resident;
    status = Frame<Model>::device(layout, allocation.buffer(), resident);
    if (status != Status::ok) {
      return checked(status, Stage::address);
    }
    for (size_t i = Model::inputs; i < Model::slots; ++i) {
      auto section = layout.section(i);
      if (!section.bytes) {
        continue;
      }
      auto values = bound.input(i).template as<const uint8_t>();
      outcome = allocation.write(engine_.context(), section.offset, values.data, section.bytes,
                                 Stage::upload);
      if (!outcome.success()) {
        return outcome;
      }
    }
    outcome = sequence(engine_, resident);
    if (!outcome.success()) {
      return outcome;
    }
    return allocation.read(engine_.context(), layout.workspace(), staging.as<float>().data,
                           layout.staging(), Stage::read_results);
  }

private:
  Engine& engine_;
  uint64_t budget_;
};

/// The host staging region starts as NaNs so a missed store is
/// observable even for a caller expecting all-zero results.
template <typename Backend, typename Model, typename Sequence>
Outcome execute(Backend backend, const Model& model, Arguments<Model> arrays, Sequence sequence) {
  Layout<Model> plan;
  Status status = backend.check();
  if (status == Status::ok) {
    status = Layout<Model>::describe(model, plan);
  }
  if (status != Status::ok) {
    return checked(status);
  }
  if (plan.capacity() > backend.budget()) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  Binding<Model> bound;
  status = Binding<Model>::connect(plan, arrays, bound);
  if (status == Status::ok) {
    status = bound.validate();
  }
  if (status != Status::ok) {
    return checked(status);
  }
  std::vector<float> values(plan.staging() / sizeof(float), std::numeric_limits<float>::quiet_NaN());
  Buffer staging = location(values);
  Outcome outcome = backend.evaluate(bound, staging, sequence);
  if (!outcome.success()) {
    return outcome;
  }
  return checked(bound.publish(staging), Stage::publish);
}

} // namespace aigpu::dnn::batch
