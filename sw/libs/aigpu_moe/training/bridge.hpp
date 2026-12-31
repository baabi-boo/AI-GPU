// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "plan.hpp"
#include "../experts/bridge.hpp"

namespace aigpu::moe::training {

/// Bind the saved forward and all selected gradient tensors to the
/// existing operator graph. The same code runs on each execution path.
struct Reverse {
  Tensor planes[slot_count];

  experts::Backward program(const Plan& plan, const Tape& tape, experts::Memory memory,
                            const experts::Forward& recorded) const {
    experts::Parameters parameters{{planes[gate], planes[gate_bias]},
                                   {planes[up], planes[up_bias]},
                                   {planes[down], planes[down_bias]}};
    experts::Gradients leaves{planes[input], planes[residual], planes[logits], parameters, plan.tied()};
    experts::Backward result{recorded, memory.reverse, planes[incoming], leaves,
                             {tape, plan.penalty(), {}}};
    if (plan.tied()) {
      // Tied source pointers are checked before upload. Separate arena
      // slots may contain identical copies of the original token matrix.
      result.forward.result.residual = result.forward.network.input;
    }
    return result;
  }
};

/// A private publication for leaves keeps host writes atomic across
/// forward execution, the entire pullback and all device readbacks.
class Publication {
public:
  void reserve(const Plan& plan) {
    for (size_t i = 0; i < incoming; ++i) {
      results_[i].resize(plan.elements(i));
    }
  }

  Matrix<float> destination(const Plan& plan, size_t slot) {
    if (slot >= incoming) {
      return {};
    }
    return plan.destination(slot, results_[slot].data());
  }

  void publish(const Bindings& bindings) const {
    for (size_t i = 0; i < incoming; ++i) {
      const auto& values = results_[i];
      if (!values.empty()) {
        std::copy(values.begin(), values.end(), bindings.gradients[i]);
      }
    }
  }

private:
  std::vector<float> results_[incoming];
};

class HostTraining {
public:
  Outcome run(const Plan& plan, const Bindings& bindings, uint32_t workers) {
    Status status = plan.check(bindings);
    if (status != Status::ok || !workers) {
      return {workers ? status : Status::invalid_argument, Stage::validate};
    }
    auto source = plan.source(bindings);
    for (size_t i = 0; i < source.storage.size; ++i) {
      if (!kernels::finite(source.storage[i])) {
        return {Status::nonfinite, Stage::validate};
      }
    }
    Reverse reverse;
    status = Tensor::input(source, reverse.planes[incoming]);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Publication publication;
    publication.reserve(plan);
    for (size_t slot = 0; slot < incoming; ++slot) {
      if (plan.enabled(slot)) {
        status = Tensor::destination(publication.destination(plan, slot), reverse.planes[slot]);
        if (status != Status::ok) {
          return {status, Stage::validate};
        }
      }
    }
    forward_api::HostExecution forward;
    auto differentiate = [&](Host& runner, const Tape& tape, experts::Memory storage,
                             const experts::Forward& inference) -> Outcome {
      auto gradient = reverse.program(plan, tape, storage, inference);
      auto report = gradient.run(runner);
      return report.success() ? Outcome{} : Outcome{report.status, Stage::reduce};
    };
    Outcome result = forward.run(plan.primal(), bindings.primal, workers, differentiate);
    if (result.success()) {
      publication.publish(bindings);
    }
    return result;
  }
};

class Training {
public:
  Outcome run(Engine& engine, uint64_t capacity, const Plan& plan, const Bindings& bindings) {
    Status status = plan.check(bindings);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    if (plan.sizes().device_bytes > capacity) {
      return {Status::insufficient_storage, Stage::allocate};
    }
    Publication publication;
    publication.reserve(plan);
    Reverse reverse;
    Arena arena;
    Outcome started = prepare(engine, plan, bindings, reverse, arena);
    if (!started.success()) {
      return started;
    }
    forward_api::Execution forward;
    auto differentiate = [&](Device& runner, const Tape& tape, experts::Memory storage,
                             const experts::Forward& inference) -> Outcome {
      auto gradient = reverse.program(plan, tape, storage, inference);
      auto report = gradient.run(runner);
      if (!report.success()) {
        return runner.last().success() ? Outcome{report.status, Stage::reduce} : runner.last();
      }
      return read(engine, plan, publication, arena);
    };
    Outcome result = forward.run(engine, capacity, plan.primal(), bindings.primal, differentiate);
    if (result.success()) {
      publication.publish(bindings);
    }
    return result;
  }

private:
  static Outcome prepare(const Engine& engine, const Plan& plan, const Bindings& bindings,
                         Reverse& reverse, Arena& arena) {
    auto context = engine.context();
    Outcome result = Arena::allocate(context, plan.shapes(), arena);
    if (!result.success()) {
      return result;
    }
    if (arena.bytes() != plan.sizes().gradient_bytes) {
      return {Status::incomplete, Stage::allocate};
    }
    for (size_t slot = 0; slot < slot_count; ++slot) {
      if (!plan.enabled(slot)) {
        continue;
      }
      Access access = slot == incoming ? Access::input : Access::writable;
      Status status = arena.view(plan.index(slot), reverse.planes[slot], access);
      if (status != Status::ok) {
        return {status, Stage::address};
      }
    }
    return arena.encode(context, plan.index(incoming), plan.source(bindings));
  }

  static Outcome read(const Engine& engine, const Plan& plan, Publication& values,
                      const Arena& arena) {
    for (size_t i = 0; i < incoming; ++i) {
      if (plan.enabled(i)) {
        auto out = values.destination(plan, i);
        Outcome result = arena.decode(engine.context(), plan.index(i), out);
        if (!result.success()) {
          return result;
        }
      }
    }
    return {};
  }
};

} // namespace aigpu::moe::training
