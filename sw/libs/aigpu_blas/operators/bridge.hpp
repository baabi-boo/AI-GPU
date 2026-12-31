// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "program.hpp"
#include "../linear_runner.hpp"
#include "../../aigpu_dnn/runner.hpp"

#include <algorithm>
#include <vector>

namespace aigpu::blas::operators {

using device::Arena;
using device::Engine;
using device::Outcome;
using device::Stage;

/// Reserve one private array per external output. Host kernels can write
/// into these arrays directly and device readbacks can fail independently
/// without leaving any caller-visible partial update.
class Publication {
public:
  void reserve(const Plan& plan) {
    for (size_t i = result; i < saved; ++i) {
      storage_[i - result].resize(plan.elements(i));
    }
  }

  Matrix<float> target(const Plan& plan, size_t plane) {
    if (!destination(plane)) {
      return {};
    }
    auto& output = storage_[plane - result];
    if (output.size() != plan.elements(plane)) {
      return {};
    }
    return plan.view(plane, output.data());
  }

  void publish(const Binding& bound) const {
    for (size_t i = result; i < saved; ++i) {
      const auto& output = storage_[i - result];
      if (!output.empty()) {
        std::copy(output.begin(), output.end(), bound.output(i));
      }
    }
  }

private:
  std::vector<float> storage_[saved - result];
};

namespace detail {

/// Device encoding rejects all nonfinite operands before launch. Use
/// the same input contract on host, including unused rows and biases.
inline Status bind_source(Matrix<const float> matrix, Tensor& view) {
  Status status = matrix.check();
  if (status != Status::ok) {
    return status;
  }
  for (size_t i = 0; i < matrix.storage.size; ++i) {
    if (!kernels::finite(matrix.storage[i])) {
      return Status::nonfinite;
    }
  }
  return Tensor::input(matrix, view);
}

template <typename Record>
Buffer storage(std::vector<Record>& records) {
  if (records.empty()) {
    return {};
  }
  return {reinterpret_cast<uintptr_t>(records.data()), records.size() * sizeof(Record)};
}

class HostStorage {
public:
  Status bind(const Plan& plan, const Binding& bound, Publication& outputs, Views& views) {
    for (size_t i = 0; i < plane_count; ++i) {
      if (!plan.has(i)) {
        continue;
      }
      auto& tensor = views.planes[i];
      Status status;
      if (source(i)) {
        status = bind_source(plan.view(i, bound.input(i)), tensor);
      } else if (destination(i)) {
        status = Tensor::destination(outputs.target(plan, i), tensor);
      } else {
        auto& stage = scratch_[i - saved];
        stage.resize(plan.elements(i));
        status = Tensor::destination(plan.view(i, stage.data()), tensor);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    if (plan.contract().normalize()) {
      normalization_.resize(plan.records());
      views.records = storage(normalization_);
    } else if (plan.contract().softmax()) {
      probabilities_.resize(plan.records());
      views.records = storage(probabilities_);
    }
    return views.records.bytes == plan.sizes().record_bytes ? Status::ok : Status::incomplete;
  }

private:
  std::vector<float> scratch_[plane_count - saved];
  std::vector<dnn::NormRecord> normalization_;
  std::vector<dnn::SoftmaxRecord> probabilities_;
};

/// One request owns the entire allocation lifetime. No mutable arena
/// slots survive a failed launch or an operator change.
class DeviceStorage {
public:
  Outcome prepare(const Engine& engine, const Plan& plan, const Binding& bound, Views& views) {
    auto context = engine.context();
    Outcome outcome = Arena::allocate(context, plan.shapes(), arena_);
    if (!outcome.success()) {
      return outcome;
    }
    auto sizes = plan.sizes();
    if (arena_.bytes() != sizes.external_bytes + sizes.temporary_bytes) {
      return {Status::incomplete, Stage::allocate};
    }
    if (sizes.record_bytes) {
      outcome = records_.allocate(context, sizes.record_bytes);
      if (!outcome.success()) {
        return outcome;
      }
      views.records = records_.buffer();
    }
    for (size_t i = 0; i < plane_count; ++i) {
      if (!plan.has(i)) {
        continue;
      }
      auto access = source(i) ? Access::input : Access::writable;
      Status status = arena_.view(plan.slot(i), views.planes[i], access);
      if (status != Status::ok) {
        return {status, Stage::address};
      }
      if (source(i)) {
        outcome = arena_.encode(context, plan.slot(i), plan.view(i, bound.input(i)));
        if (!outcome.success()) {
          return outcome;
        }
      }
    }
    return {};
  }

  Outcome read(const Engine& engine, const Plan& plan, Publication& outputs) const {
    for (size_t i = result; i < saved; ++i) {
      if (plan.has(i)) {
        auto target = outputs.target(plan, i);
        Outcome outcome = arena_.decode(engine.context(), plan.slot(i), target);
        if (!outcome.success()) {
          return outcome;
        }
      }
    }
    return {};
  }

private:
  Arena arena_;
  wmma::detail::Allocation records_;
};

} // namespace detail

inline Outcome host(const Plan& plan, Binding bound, uint32_t workers) {
  if (!workers) {
    return {Status::invalid_argument, Stage::validate};
  }
  Status status = plan.check(bound);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Publication outputs;
  outputs.reserve(plan);
  detail::HostStorage memory;
  Views views;
  status = memory.bind(plan, bound, outputs, views);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  linear::HostRunner runner(workers);
  status = Program(views).execute(plan.contract(), runner);
  if (status != Status::ok) {
    return {status, Stage::multiply, VX_SUCCESS, static_cast<uint32_t>(runner.completed())};
  }
  outputs.publish(bound);
  return {};
}

inline Outcome run(Engine& engine, uint64_t capacity, const Plan& plan, Binding bound) {
  Status status = plan.check(bound);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  if (plan.sizes().device_bytes > capacity) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  Publication outputs;
  outputs.reserve(plan);
  detail::DeviceStorage memory;
  Views views;
  Outcome outcome = memory.prepare(engine, plan, bound, views);
  if (!outcome.success()) {
    return outcome;
  }
  linear::DeviceRunner runner(engine);
  status = Program(views).execute(plan.contract(), runner);
  if (!runner.outcome().success()) {
    return runner.outcome();
  }
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  outcome = memory.read(engine, plan, outputs);
  if (outcome.success()) {
    outputs.publish(bound);
  }
  return outcome;
}

} // namespace aigpu::blas::operators
