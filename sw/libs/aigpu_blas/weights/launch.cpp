// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "runner.hpp"
#include "../../aigpu_dnn/batch/execution.hpp"

namespace aigpu::blas::weights::native {
namespace {

template <typename Backend>
Outcome project(Backend backend, Buffer image, const Job& job, Arrays arrays) {
  Model model;
  model.config = job;
  dnn::batch::Arguments<Model> arguments;
  for (size_t i = 0; i < Model::operands; ++i) {
    arguments.sources[i] = arrays.inputs[i];
    arguments.results[i + 1] = arrays.derivatives[i];
  }
  arguments.sources[Model::operands] = arrays.upstream;
  arguments.masks[0] = arrays.enabled;
  arguments.results[0] = arrays.result;
  return dnn::batch::execute(backend, model, arguments, [image](auto& runner, const Data& data) {
    return weights::execute(runner, data, image);
  });
}

} // namespace

Outcome describe(const Job& job, Footprint& footprint) {
  Model model;
  model.config = job;
  dnn::batch::Layout<Model> plan;
  Status status = dnn::batch::Layout<Model>::describe(model, plan);
  Sizes sizes;
  if (status == Status::ok) {
    status = requirements(job.weight, sizes);
  }
  if (status != Status::ok) {
    return dnn::batch::checked(status);
  }
  Footprint result{};
  for (size_t i = 0; i < Model::operands; ++i) {
    result.elements[i] = model.count(Model::source(i));
  }
  result.result_elements = model.count(Model::Result);
  result.workspace_bytes = plan.workspace();
  result.staging_bytes = plan.staging();
  result.device_bytes = plan.capacity();
  result.resident_bytes = sizes.image_bytes;
  footprint = result;
  return {};
}

Outcome host(Buffer image, const Job& job, Arrays arrays, uint32_t workers) {
  return project(dnn::batch::Host(workers), image, job, arrays);
}

Outcome run(Engine& engine, uint64_t budget, Buffer image, const Job& job, Arrays arrays) {
  return project(dnn::batch::Device(engine, budget), image, job, arrays);
}

} // namespace aigpu::blas::weights::native
