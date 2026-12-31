// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "passes.hpp"
#include "switches.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::pool {

using batch::Invocation;
using batch::Outcome;
using batch::Stage;

inline Invocation invocation(const Index& pass) {
  return {"aigpu_pool_index", pass.tasks(), Stage::quantize};
}

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_pool_forward", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Backward& pass) {
  return {"aigpu_pool_backward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Temperature& pass) {
  return {"aigpu_pool_temperature", pass.tasks(), Stage::reduce};
}

struct Bridge {
  static Outcome requirements(const Config& config, Sizes& output) {
    Model m;
    m.config = config;
    Plan plan;
    Status status = Plan::describe(m, plan);
    if (status != Status::ok) {
      return batch::checked(status);
    }
    Sizes sizes{};
    if (m.adaptive()) {
      for (size_t i = 0; i < spatial::dimensions; ++i) {
        sizes.output[i] = config.target[i];
      }
    } else {
      m.geometry().extents(sizes.output);
    }
    for (size_t i = 0; i < Model::operands; ++i) {
      sizes.elements[i] = m.count(Model::source(i));
    }
    sizes.indexed = m.indexed();
    sizes.result_elements = m.results();
    sizes.index_bytes = plan.section(Slope).offset;
    sizes.indices_bytes = plan.section(Model::Indices).bytes;
    sizes.workspace_bytes = plan.workspace();
    sizes.staging_bytes = plan.staging();
    sizes.device_bytes = plan.capacity();
    output = sizes;
    return {};
  }

  static Outcome host(const Config& config, Arrays arrays, uint32_t workers) {
    return evaluate(batch::Host(workers), config, arrays);
  }

  static Outcome run(batch::Engine& engine, uint64_t budget, const Config& config, Arrays arrays) {
    return evaluate(batch::Device(engine, budget), config, arrays);
  }

private:
  template <typename Backend>
  static Outcome evaluate(Backend backend, const Config& config, const Arrays& arrays) {
    Model m;
    m.config = config;
    Plan plan;
    Status status = backend.check();
    if (status == Status::ok) {
      status = Plan::describe(m, plan);
    }
    if (status != Status::ok) {
      return batch::checked(status);
    }
    if (plan.capacity() > backend.budget()) {
      return {Status::insufficient_storage, Stage::allocate};
    }

    batch::Arguments<Model> args;
    args.results[0] = arrays.result;
    args.sources[Model::operands] = arrays.upstream;
    args.masks[0] = arrays.enabled;
    for (size_t i = 0; i < Model::operands; ++i) {
      args.results[Model::destinations + i] = arrays.derivatives[i];
      args.sources[i] = arrays.inputs[i];
    }
    Switches indices;
    status = indices.bind(plan, arrays.indices, args);
    batch::Binding<Model> bound;
    if (status == Status::ok) {
      status = batch::Binding<Model>::connect(plan, args, bound);
    }
    if (status == Status::ok) {
      status = bound.validate();
    }
    if (status != Status::ok) {
      return batch::checked(status);
    }
    auto scales = bound.input(Model::source(AIGPU_POOL_TEMPERATURE)).as<const float>();
    for (size_t i = 0; i < scales.size; ++i) {
      if (!(scales[i] > 0)) {
        return batch::checked(Status::invalid_argument);
      }
    }
    std::vector<float> words(plan.staging() / sizeof(float), std::numeric_limits<float>::quiet_NaN());
    Buffer staging = batch::location(words);
    Outcome outcome = backend.evaluate(bound, staging, [](auto& runner, const Data& data) {
      return batch::program<spatial::Index<Model>, detail::Forward, detail::Backward,
                            detail::Temperature>(runner, data);
    });
    if (!outcome.success()) {
      return outcome;
    }
    return batch::checked(indices.publish(bound, staging), Stage::publish);
  }
};

} // namespace aigpu::dnn::pool
