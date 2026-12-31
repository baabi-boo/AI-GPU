// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "plan.hpp"
#include "runner.hpp"
#include "../../aigpu_blas/ports/execution.hpp"

#include <algorithm>
#include <vector>

namespace aigpu::dnn::optim::native {
namespace {

using Allocation = blas::wmma::detail::Allocation;
using Arena = blas::device::Arena;
using Bindings = ports::Bindings<slots>;
using Views = ports::Views<slots>;

/// Capture every publication pointer before an update. The host path
/// publishes temporary views after evaluation. The device path uses
/// the arena's staged multi-slot readback for the same guarantee.
class Publication {
public:
  explicit Publication(const aigpu_opt_arrays& arrays)
    : data_{arrays.parameter, arrays.first, arrays.second, arrays.third} {}

  Bindings bindings() const {
    Bindings bound{};
    for (size_t i = 0; i < planes; ++i) {
      bound.arrays[i] = ports::Array::read(data_[i]);
    }
    return bound;
  }

  void copy(const Plan& plan, const std::vector<float> (&storage)[slots]) const {
    for (size_t i = 0; i < planes; ++i) {
      if (plan.has(i)) {
        const auto& updated = storage[planes + i];
        std::copy(updated.begin(), updated.end(), data_[i]);
      }
    }
  }

  Outcome publish(const Engine& engine, const Plan& plan, const Arena& arena) const {
    Arena::Readback pending[planes];
    size_t count = 0;
    const auto& layout = plan.storage();
    for (size_t i = 0; i < planes; ++i) {
      if (plan.has(i)) {
        size_t slot = planes + i;
        pending[count++] = {layout.index(slot), layout.matrix(slot, data_[i])};
      }
    }
    return arena.publish(engine.context(), {pending, count});
  }

private:
  float* data_[planes];
};

Outcome prepare(const Configuration& shape, Span<const Group> groups,
                const aigpu_opt_arrays& arrays, uint64_t budget, Plan& output) {
  Status status = Plan::build(shape, groups, output);
  if (status == Status::ok && output.sizes().device_bytes > budget) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  if (status == Status::ok) {
    status = output.check(groups, arrays);
  }
  return status == Status::ok ? Outcome{} : Outcome{status, Stage::validate};
}

/// Read the global decision once per call. Skipped steps return before
/// the update launch and bypass every parameter and state publication.
template <typename Submit, typename Read>
Outcome evaluate(const Workspace& work, const Views& views, Submit submit, Read read, Summary& result) {
  Gradient gradient{work.gradient, {}};
  Outcome outcome = submit(Scan{work.rules, gradient, work.partials});
  if (outcome.success()) {
    outcome = submit(Reduce{work.rules, work.partials, work.decision});
  }
  if (!outcome.success()) {
    return outcome;
  }
  Decision decision;
  outcome = read(decision);
  if (!outcome.success()) {
    return outcome;
  }
  Status status = decision.check(work.rules);
  if (status != Status::ok) {
    return {status, Stage::read_statistics};
  }
  if (!decision.summary.skipped) {
    Update update;
    update.rules = work.rules;
    update.gradient = gradient;
    update.decision = work.decision;
    for (size_t i = 0; i < planes; ++i) {
      update.current.fields[i] = views.at(i);
      update.next.fields[i] = views.at(planes + i);
    }
    outcome = submit(update);
    if (!outcome.success()) {
      return outcome;
    }
  }
  result = decision.summary;
  return {};
}

Outcome upload(const Engine& engine, const Plan& plan, Span<const Group> groups,
               const float* gradients, Allocation& storage, Workspace& work) {
  auto context = engine.context();
  Outcome outcome = storage.allocate(context, plan.workspace_bytes());
  if (!outcome.success()) {
    return outcome;
  }
  Status status = plan.bind(storage.buffer(), 1, work);
  if (status != Status::ok) {
    return {status, Stage::address};
  }
  auto sizes = plan.sizes();
  outcome = storage.write(context, 0, groups.data, sizes.group_bytes, Stage::upload);
  if (!outcome.success()) {
    return outcome;
  }
  return storage.write(context, plan.gradient_offset(), gradients, sizes.gradient_bytes, Stage::upload);
}

} // namespace

Outcome requirements(const Configuration& shape, Span<const Group> groups, aigpu_opt_sizes& sizes) {
  Plan plan;
  Status status = Plan::build(shape, groups, plan);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  sizes = plan.sizes();
  return {};
}

Outcome advance(const Scaling& policy, uint32_t skipped, ScaleState& state) {
  Status status = optim::advance(policy, skipped, state);
  return status == Status::ok ? Outcome{} : Outcome{status, Stage::validate};
}

Outcome host(const Configuration& shape, Span<const Group> groups,
             aigpu_opt_arrays arrays, uint32_t workers) {
  if (!workers) {
    return {Status::invalid_argument, Stage::validate};
  }
  Plan plan;
  Outcome outcome = prepare(shape, groups, arrays, UINT64_MAX, plan);
  if (!outcome.success()) {
    return outcome;
  }
  Publication destinations(arrays);
  std::vector<float> storage[slots];
  Views views;
  Status status = views.bind_host(plan.storage(), destinations.bindings(), storage);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  std::vector<Partial> partials(plan.partials());
  Decision decision;
  Workspace work;
  status = Rules::bind(shape, groups, work.rules);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  work.partials = {reinterpret_cast<uintptr_t>(partials.data()), partials.size() * sizeof(Partial)};
  work.gradient = {reinterpret_cast<uintptr_t>(arrays.gradient), plan.sizes().gradient_bytes};
  work.decision = {reinterpret_cast<uintptr_t>(&decision), sizeof(decision)};
  auto submit = [workers](const auto& operation) -> Outcome {
    Metrics metrics;
    Status status = tensor::run_host(operation, workers, metrics);
    return status == Status::ok ? Outcome{} : Outcome{status, Stage::validate};
  };
  Summary summary;
  outcome = evaluate(work, views, submit, [&](Decision& output) {
    output = decision;
    return Outcome{};
  }, summary);
  if (outcome.success()) {
    if (!summary.skipped) {
      destinations.copy(plan, storage);
    }
    *arrays.summary = summary;
  }
  return outcome;
}

Outcome run(Engine& engine, uint64_t budget, const Configuration& shape, Span<const Group> groups,
            aigpu_opt_arrays arrays) {
  Plan plan;
  Outcome outcome = prepare(shape, groups, arrays, budget, plan);
  if (!outcome.success()) {
    return outcome;
  }
  Publication destinations(arrays);
  Arena arena;
  outcome = Arena::allocate(engine.context(), plan.storage().shapes(), arena);
  if (!outcome.success()) {
    return outcome;
  }
  if (arena.bytes() != plan.sizes().arena_bytes) {
    return {Status::incomplete, Stage::allocate};
  }
  Views views;
  outcome = views.bind_device(engine, plan.storage(), destinations.bindings(), arena);
  if (!outcome.success()) {
    return outcome;
  }
  Workspace work;
  Allocation storage;
  outcome = upload(engine, plan, groups, arrays.gradient, storage, work);
  if (!outcome.success()) {
    return outcome;
  }
  auto read = [&](Decision& output) {
    return storage.read(engine.context(), plan.decision_offset(), &output,
                        sizeof(output), Stage::read_statistics);
  };
  Summary summary;
  outcome = evaluate(work, views, [&](const auto& operation) {
    return engine.run(operation);
  }, read, summary);
  if (outcome.success() && !summary.skipped) {
    outcome = destinations.publish(engine, plan, arena);
  }
  if (outcome.success()) {
    *arrays.summary = summary;
  }
  return outcome;
}

} // namespace aigpu::dnn::optim::native
