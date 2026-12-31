// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "runner.hpp"
#include "../batch/execution.hpp"

namespace aigpu::dnn::ssm::native {
namespace {

template <typename Backend>
Outcome evaluate(Backend backend, const Config& config, Arrays arrays) {
  Model model;
  model.config = config;
  batch::Arguments<Model> arguments;
  arguments.results[0] = arrays.result;
  arguments.results[1] = arrays.final_state;
  for (size_t i = 0; i < AIGPU_SSM_COUNT; ++i) {
    arguments.results[2 + i] = arrays.derivatives[i];
    arguments.sources[i] = arrays.inputs[i];
  }
  arguments.sources[AIGPU_SSM_COUNT] = arrays.upstream;
  arguments.sources[AIGPU_SSM_COUNT + 1] = arrays.final_upstream;
  arguments.masks[0] = arrays.enabled;
  arguments.masks[1] = arrays.reset;
  return batch::execute(backend, model, arguments, [](auto& runner, const Data& data) {
    return ssm::execute(runner, data);
  });
}

} // namespace

Outcome requirements(const Config& config, Sizes& sizes) {
  Model model;
  model.config = config;
  Plan plan;
  Status status = Plan::describe(model, plan);
  if (status != Status::ok) {
    return batch::checked(status);
  }
  Sizes counts{};
  for (size_t i = 0; i < AIGPU_SSM_COUNT; ++i) {
    counts.elements[i] = model.operand_count(i);
  }
  counts.result_elements = model.output_count();
  counts.final_elements = model.count(Final);
  counts.workspace_bytes = plan.workspace();
  counts.staging_bytes = plan.staging();
  counts.device_bytes = plan.capacity();
  sizes = counts;
  return {};
}

Outcome host(const Config& config, Arrays arrays, uint32_t workers) {
  return evaluate(batch::Host(workers), config, arrays);
}

Outcome run(Engine& engine, uint64_t budget, const Config& config, Arrays arrays) {
  return evaluate(batch::Device(engine, budget), config, arrays);
}

} // namespace aigpu::dnn::ssm::native
