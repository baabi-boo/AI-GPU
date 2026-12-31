// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "binding.hpp"
#include "runner.hpp"

#include <vector>

namespace aigpu::dnn::lm::native {
namespace {

Outcome checked(Status status, Stage stage = Stage::validate) {
  return status == Status::ok ? Outcome{} : Outcome{status, stage};
}

template <typename T>
Buffer location(std::vector<T>& values) {
  if (values.empty()) {
    return {};
  }
  return {reinterpret_cast<uintptr_t>(values.data()), values.size() * sizeof(T)};
}

/// Typed staging is shared by the host executor and device readback.
/// Device calls need no host copy of the reverse tape or class blocks.
struct Results {
  alignas(8) Summary summary{};
  std::vector<uint32_t> predictions;
  std::vector<float> values;

  explicit Results(const Binding& bound)
      : predictions(bound.plan().section(Predictions).count), values(bound.floats().count) {}

  Status bind(const Binding& bound, Storage& data) {
    auto floats = bound.floats();
    Buffer block = location(values);
    data.planes[Report] = {reinterpret_cast<uintptr_t>(&summary), sizeof(summary)};
    data.planes[Predictions] = location(predictions);
    for (size_t i = Loss; i < Input; ++i) {
      auto part = bound.plan().section(i);
      if (part.bytes) {
        Status status = block.subrange(part.offset - floats.offset, part.bytes, data.planes[i]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  Status publish(const Binding& bound) {
    return bound.publish(summary, location(predictions), location(values));
  }
};

/// Program order is the barrier between class blocks. A failed launch
/// stops the schedule before its consumers can observe partial data.
template <typename Backend>
Outcome execute(Backend& backend, const Storage& data) {
  const Shape& shape = data.shape;
  Outcome outcome = backend.run(Project{data});
  if (outcome.success()) {
    outcome = backend.run(Classify{data});
  }
  if (outcome.success()) {
    outcome = backend.run(Summarize{data});
  }
  if (!shape.train()) {
    return outcome;
  }
  for (size_t i = 0; i < shape.blocks() && outcome.success(); ++i) {
    Block block{data, static_cast<uint32_t>(i)};
    outcome = backend.run(Differentiate{block});
    if (outcome.success() && shape.parameters()) {
      outcome = backend.run(Parameters{block});
    }
    if (outcome.success() && shape.has(AIGPU_LM_D_INPUT)) {
      outcome = backend.run(Activation{block});
    }
  }
  return outcome;
}

class Host {
public:
  explicit Host(uint32_t workers)
      : workers_(workers) {}

  Outcome evaluate(const Binding& bound, Results& results) {
    const auto& plan = bound.plan();
    Storage data{plan.shape()};
    for (size_t i = Input; i < Slots; ++i) {
      data.planes[i] = bound.source(i);
    }
    std::vector<Partial> partials(plan.section(Shards).count);
    std::vector<Row> rows(plan.section(Distributions).count);
    std::vector<LossRecord> evidence(plan.section(Evidence).count);
    std::vector<Delta> deltas(plan.section(Derivatives).count);
    std::vector<Accumulator> sums(plan.section(Accumulators).count);
    Statistics batch;
    data.planes[Shards] = location(partials);
    data.planes[Distributions] = location(rows);
    data.planes[Evidence] = location(evidence);
    data.planes[Batch] = {reinterpret_cast<uintptr_t>(&batch), sizeof(batch)};
    data.planes[Derivatives] = location(deltas);
    data.planes[Accumulators] = location(sums);
    Status status = results.bind(bound, data);
    if (status != Status::ok) {
      return checked(status);
    }
    return execute(*this, data);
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
  explicit Device(Engine& engine)
      : engine_(engine) {}

  Outcome evaluate(const Binding& bound, Results& results) {
    const auto& plan = bound.plan();
    blas::wmma::detail::Allocation memory;
    Outcome outcome = memory.allocate(engine_.context(), plan.sizes().device_bytes);
    if (!outcome.success()) {
      return outcome;
    }
    Storage data;
    Status status = Storage::bind(plan, memory.buffer(), data);
    if (status != Status::ok) {
      return checked(status, Stage::address);
    }
    for (size_t i = Input; i < Slots; ++i) {
      auto source = bound.source(i);
      if (source.absent()) {
        continue;
      }
      auto bytes = source.as<const uint8_t>();
      outcome = memory.write(engine_.context(), plan.section(i).offset, bytes.data,
                             bytes.size, Stage::upload);
      if (!outcome.success()) {
        return outcome;
      }
    }
    outcome = execute(engine_, data);
    if (outcome.success()) {
      outcome = memory.read(engine_.context(), plan.section(Report).offset, &results.summary,
                            sizeof(results.summary), Stage::read_results);
    }
    if (outcome.success() && !results.predictions.empty()) {
      auto section = plan.section(Predictions);
      outcome = memory.read(engine_.context(), section.offset, results.predictions.data(),
                            section.bytes, Stage::read_results);
    }
    if (outcome.success()) {
      auto section = bound.floats();
      outcome = memory.read(engine_.context(), section.offset, results.values.data(),
                            section.bytes, Stage::read_results);
    }
    return outcome;
  }

private:
  Engine& engine_;
};

template <typename Backend>
Outcome evaluate(Backend& backend, uint64_t budget, const Config& config, Arrays arrays) {
  Plan plan;
  Status status = Plan::build(config, plan);
  if (status != Status::ok) {
    return checked(status);
  }
  if (plan.sizes().device_bytes > budget) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  Binding bound;
  status = Binding::connect(plan, arrays, bound);
  if (status == Status::ok) {
    status = bound.validate();
  }
  if (status != Status::ok) {
    return checked(status);
  }
  Results results(bound);
  Outcome outcome = backend.evaluate(bound, results);
  if (!outcome.success()) {
    return outcome;
  }
  return checked(results.publish(bound), Stage::publish);
}

} // namespace

Outcome requirements(const Config& config, Sizes& sizes) {
  Plan plan;
  Status status = Plan::build(config, plan);
  if (status == Status::ok) {
    sizes = plan.sizes();
  }
  return checked(status);
}

Outcome host(const Config& config, Arrays arrays, uint32_t workers) {
  if (!workers) {
    return {Status::invalid_argument, Stage::validate};
  }
  Host backend(workers);
  return evaluate(backend, UINT64_MAX, config, arrays);
}

Outcome run(Engine& engine, uint64_t budget, const Config& config, Arrays arrays) {
  Device backend(engine);
  return evaluate(backend, budget, config, arrays);
}

} // namespace aigpu::dnn::lm::native
