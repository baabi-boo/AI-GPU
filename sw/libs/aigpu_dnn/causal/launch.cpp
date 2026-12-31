// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "runner.hpp"
#include "../batch/sequence.hpp"

namespace aigpu::dnn::causal::native {
namespace {

template <typename Backend>
Outcome evaluate(Backend backend, const Config& config, Arrays arrays) {
  Model model;
  model.config = config;
  return batch::execute(backend, model, batch::sequence_arguments<Model>(arrays),
                        [](auto& runner, const Data& data) {
    return causal::execute(runner, data);
  });
}

} // namespace

Outcome requirements(const Config& config, Sizes& sizes) {
  Model model;
  model.config = config;
  return batch::sequence_sizes(model, sizes);
}

Outcome host(const Config& config, Arrays arrays, uint32_t workers) {
  return evaluate(batch::Host(workers), config, arrays);
}

Outcome run(Engine& engine, uint64_t budget, const Config& config, Arrays arrays) {
  return evaluate(batch::Device(engine, budget), config, arrays);
}

} // namespace aigpu::dnn::causal::native
