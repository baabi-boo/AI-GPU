// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "normalize.hpp"
#include "parameters.hpp"
#include "statistics.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::channel_norm {

using batch::Invocation;
using batch::Outcome;
using batch::Stage;

inline Invocation invocation(const Moments& pass) {
  return {"aigpu_channel_moments", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Resolve& pass) {
  return {"aigpu_channel_resolve", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_channel_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Covariance& pass) {
  return {"aigpu_channel_covariance", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const ResolveCovariance& pass) {
  return {"aigpu_channel_project", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Gradient& pass) {
  return {"aigpu_channel_gradient", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Parameters& pass) {
  return {"aigpu_channel_parameters", pass.tasks(), Stage::reduce};
}

template <typename Backend>
Outcome execute(Backend& backend, const Data& data) {
  return batch::program<detail::Partition<false>, detail::StatisticsPass, detail::Forward,
                        detail::Partition<true>, detail::ProjectionPass, detail::Gradient,
                        detail::Parameters>(backend, data);
}

struct Bridge {
  static Outcome requirements(const Config& config, Sizes& result) {
    Model model;
    model.config = config;
    Plan plan;
    Status status = Plan::describe(model, plan);
    if (status != Status::ok) {
      return batch::checked(status);
    }
    Sizes sizes{};
    auto shape = model.geometry();
    for (size_t i = 0; i < Model::operands; ++i) {
      sizes.elements[i] = model.count(Model::source(i));
    }
    sizes.records = shape.records;
    sizes.reduction_elements = shape.extent;
    sizes.result_elements = model.count(Model::Result);
    sizes.saved_elements = model.count(Model::SavedMean);
    sizes.updated_elements = model.count(Model::UpdatedMean);
    sizes.partial_bytes = plan.section(Partials).bytes;
    sizes.workspace_bytes = plan.workspace();
    sizes.staging_bytes = plan.staging();
    sizes.device_bytes = plan.capacity();
    result = sizes;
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
  static Outcome evaluate(Backend backend, const Config& config, Arrays arrays) {
    Model model;
    model.config = config;
    batch::Arguments<Model> args;
    args.results[0] = arrays.result;
    args.results[1] = arrays.saved_mean;
    args.results[2] = arrays.saved_inverse;
    args.results[3] = arrays.updated_mean;
    args.results[4] = arrays.updated_variance;
    args.sources[Model::operands] = arrays.upstream;
    args.masks[0] = arrays.enabled;
    for (size_t i = 0; i < Model::operands; ++i) {
      args.sources[i] = arrays.inputs[i];
      args.results[Model::destinations + i] = arrays.derivatives[i];
    }
    return batch::execute(backend, model, args, [](auto& runner, const Data& data) {
      return execute(runner, data);
    });
  }
};

} // namespace aigpu::dnn::channel_norm
