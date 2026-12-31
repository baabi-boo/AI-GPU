// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"
#include "execution.hpp"

namespace aigpu::dnn::batch {

/// Translate a sequence's C arrays once, keeping the host and device
/// bindings identical. Read only the copied descriptor during a call.
template <typename Model, typename Arrays>
Arguments<Model> sequence_arguments(const Arrays& arrays) {
  static_assert(Model::destinations == 2 && Model::upstreams == 2);
  static_assert(Model::slots - Model::controls == 2);
  static_assert(sizeof(arrays.inputs) == sizeof(void*) * Model::operands);
  static_assert(sizeof(arrays.derivatives) == sizeof(void*) * Model::operands);
  Arguments<Model> result;
  result.results[0] = arrays.result;
  result.results[1] = arrays.final_state;
  for (size_t i = 0; i < Model::operands; ++i) {
    result.results[i + Model::destinations] = arrays.derivatives[i];
    result.sources[i] = arrays.inputs[i];
  }
  result.sources[Model::operands] = arrays.upstream;
  result.sources[Model::operands + 1] = arrays.final_upstream;
  result.masks[0] = arrays.enabled;
  result.masks[1] = arrays.reset;
  return result;
}

template <typename Model, typename Sizes>
Outcome sequence_sizes(const Model& model, Sizes& output) {
  Layout<Model> layout;
  Status status = Layout<Model>::describe(model, layout);
  if (status != Status::ok) {
    return checked(status);
  }
  Sizes sizes{};
  static_assert(sizeof(sizes.elements) == sizeof(uint64_t) * Model::operands);
  for (size_t i = 0; i < Model::operands; ++i) {
    sizes.elements[i] = model.count(Model::source(i));
  }
  sizes.result_elements = model.count(Model::Result);
  sizes.final_elements = model.count(Model::Final);
  sizes.workspace_bytes = layout.workspace();
  sizes.staging_bytes = layout.staging();
  sizes.device_bytes = layout.capacity();
  output = sizes;
  return {};
}

/// Public host and device entry points for sequence operators that
/// share the two-result C layout. ADL selects the model-specific
/// pass schedule after the frame and all borrowed inputs are checked.
template <typename Model, typename Arrays, typename Sizes>
struct SequenceBridge {
  using Config = decltype(Model::config);

  static Outcome requirements(const Config& config, Sizes& sizes) {
    Model model;
    model.config = config;
    return sequence_sizes(model, sizes);
  }

  static Outcome host(const Config& config, Arrays arrays, uint32_t workers) {
    return evaluate(Host(workers), config, arrays);
  }

  static Outcome run(Engine& engine, uint64_t budget, const Config& config, Arrays arrays) {
    return evaluate(Device(engine, budget), config, arrays);
  }

private:
  template <typename Backend>
  static Outcome evaluate(Backend backend, const Config& config, Arrays arrays) {
    Model model;
    model.config = config;
    return execute(backend, model, sequence_arguments<Model>(arrays),
                   [](auto& runner, const Frame<Model>& data) {
      return execute(runner, data);
    });
  }
};

} // namespace aigpu::dnn::batch
