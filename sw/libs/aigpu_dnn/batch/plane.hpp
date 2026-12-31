// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"
#include "execution.hpp"

namespace aigpu::dnn::batch {

/// A single primary output can have an optional upstream seed. Each
/// model reports its shape-specific extents as well as the common
/// source lengths and storage totals, using the checked layout.
template <typename Model, typename Arrays, typename Sizes>
struct PlaneBridge {
  static_assert(Model::destinations == 1 && Model::upstreams == 1);
  static_assert(Model::slots - Model::controls == 1);
  using Config = decltype(Model::config);

  static Outcome requirements(const Config& config, Sizes& output) {
    Model model;
    model.config = config;
    Layout<Model> layout;
    Status status = Layout<Model>::describe(model, layout);
    if (status != Status::ok) {
      return checked(status);
    }
    Sizes sizes{};
    static_assert(sizeof(sizes.elements) == sizeof(uint64_t) * Model::operands);
    for (size_t i = 0; i < Model::operands; ++i) {
      sizes.elements[i] = layout.section(Model::source(i)).bytes / sizeof(float);
    }
    sizes.result_elements = layout.section(Model::Result).bytes / sizeof(float);
    sizes.workspace_bytes = layout.workspace();
    sizes.staging_bytes = layout.staging();
    sizes.device_bytes = layout.capacity();
    model.extents(layout, sizes);
    output = sizes;
    return {};
  }

  static Outcome host(const Config& config, Arrays arrays, uint32_t workers) {
    return evaluate(Host(workers), config, arrays);
  }

  static Outcome run(Engine& engine, uint64_t budget, const Config& config, Arrays arrays) {
    return evaluate(Device(engine, budget), config, arrays);
  }

private:
  template <typename Backend>
  static Outcome evaluate(Backend backend, const Config& config, const Arrays& arrays) {
    static_assert(sizeof(arrays.inputs) == sizeof(void*) * Model::operands);
    static_assert(sizeof(arrays.derivatives) == sizeof(void*) * Model::operands);
    Model model;
    model.config = config;
    Arguments<Model> args;
    args.results[0] = arrays.result;
    for (size_t i = 0; i < Model::operands; ++i) {
      args.results[i + 1] = arrays.derivatives[i];
      args.sources[i] = arrays.inputs[i];
    }
    args.sources[Model::operands] = arrays.upstream;
    args.masks[0] = arrays.enabled;
    return execute(backend, model, args, [](auto& runner, const Frame<Model>& data) {
      return execute(runner, data);
    });
  }
};

} // namespace aigpu::dnn::batch
