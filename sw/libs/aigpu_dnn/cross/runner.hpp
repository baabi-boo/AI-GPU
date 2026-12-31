// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "gradients.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::cross {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Encode& pass) {
  return {"aigpu_cross_encode", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Attend& pass) {
  return {"aigpu_cross_attend", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Finish& pass) {
  return {"aigpu_cross_finish", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const OutputParameters& pass) {
  return {"aigpu_cross_output_parameters", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const Seed& pass) {
  return {"aigpu_cross_seed", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Edges& pass) {
  return {"aigpu_cross_edges", pass.tasks(), Stage::reduce};
}

inline Invocation invocation(const DenseTranspose& pass) {
  return {"aigpu_cross_dense_transpose", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Gains& pass) {
  return {"aigpu_cross_gains", pass.tasks(), Stage::reduce};
}

template <typename Backend>
batch::Outcome execute(Backend& backend, const Data& data) {
  return batch::program<detail::Encode, detail::Attend, detail::Finish, detail::OutputParameters,
                        detail::Seed, detail::Edges, detail::DenseTranspose, detail::Gains>(backend,
                                                                                           data);
}

struct Bridge {
  static batch::Outcome requirements(const Config& config, Sizes& output) {
    Model model;
    model.config = config;
    Plan layout;
    Status status = Plan::describe(model, layout);
    if (status != Status::ok) {
      return batch::checked(status);
    }
    auto bytes = [&](size_t slot) {
      return layout.section(slot).bytes;
    };
    Sizes sizes{};
    for (size_t i = 0; i < Model::operands; ++i) {
      sizes.elements[i] = bytes(Model::source(i)) / sizeof(float);
    }
    sizes.result_elements = bytes(Model::Result) / sizeof(float);
    sizes.query_bytes = bytes(Model::Queries);
    sizes.key_bytes = bytes(Model::Keys);
    sizes.visible_bytes = bytes(Model::Visible);
    sizes.keep_bytes = bytes(Model::Keep);
    sizes.projection_bytes = bytes(QueryProjection) + bytes(KeyProjection) + bytes(ValueProjection);
    sizes.row_bytes = bytes(XStats) + bytes(MemoryStats) + bytes(Mass) + bytes(Weighted);
    sizes.context_bytes = bytes(Context);
    sizes.adjoint_bytes = bytes(QuerySlope) + bytes(KeySlope) + bytes(ValueSlope)
                        + bytes(HeadSlope) + bytes(XSlope) + bytes(MemorySlope);
    sizes.workspace_bytes = layout.workspace();
    sizes.staging_bytes = layout.staging();
    sizes.device_bytes = layout.capacity();
    output = sizes;
    return {};
  }

  static batch::Outcome host(const Config& config, Arrays arrays, uint32_t workers) {
    return evaluate(batch::Host(workers), config, arrays);
  }

  static batch::Outcome run(batch::Engine& engine, uint64_t budget, const Config& config,
                            Arrays arrays) {
    return evaluate(batch::Device(engine, budget), config, arrays);
  }

private:
  template <typename Backend>
  static batch::Outcome evaluate(Backend backend, const Config& config, const Arrays& arrays) {
    Model model;
    model.config = config;
    batch::Arguments<Model> args;
    args.results[0] = arrays.result;
    for (size_t i = 0; i < Model::operands; ++i) {
      args.sources[i] = arrays.inputs[i];
      args.results[i + 1] = arrays.derivatives[i];
    }
    args.sources[Model::operands] = arrays.upstream;
    args.masks[0] = arrays.queries;
    args.masks[1] = arrays.keys;
    args.masks[2] = arrays.visible;
    args.masks[3] = arrays.keep;
    return batch::execute(backend, model, args, [](auto& runner, const Data& data) {
      return execute(runner, data);
    });
  }
};

} // namespace aigpu::dnn::cross
