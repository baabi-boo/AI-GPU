// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "scatter.hpp"
#include "../batch/program.hpp"

namespace aigpu::dnn::unpool {

using batch::Invocation;
using batch::Outcome;
using batch::Stage;

inline Invocation invocation(const Scatter& pass) {
  return {"aigpu_unpool_scatter", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Fill& pass) {
  return {"aigpu_unpool_fill", pass.tasks(), Stage::reduce};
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
    for (size_t i = 0; i < Model::operands; ++i) {
      sizes.elements[i] = m.count(Model::source(i));
    }
    sizes.result_elements = m.output_size();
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
  /// Convert signed pooling indices into pairs of exact FP32 digits,
  /// preserving the full unsigned range and the distinguished -1.
  static Status encode(const Plan& plan, const int64_t* indices, batch::Arguments<Model>& args,
                       std::vector<float>& words) {
    Model m = plan.model();
    size_t count = m.input_size();
    size_t sites = m.pixels(m.config.shape.output);
    Span<const int64_t> source{indices, count};
    Status status = source.check(count);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = Model::outputs; i < Model::inputs; ++i) {
      auto target = reinterpret_cast<uintptr_t>(args.results[i - Model::outputs]);
      Region destination{target, plan.section(i).bytes};
      if (source.region(count).overlaps(destination)) {
        return Status::overlap;
      }
    }
    words.resize(2 * count);
    for (size_t i = 0; i < count; ++i) {
      int64_t value = source[i];
      if (value < -1 || value >= int64_t(sites)) {
        return Status::invalid_argument;
      }
      uint32_t code = value < 0 ? UINT32_MAX : uint32_t(value);
      words[2 * i] = static_cast<float>(code & 0xffff);
      words[2 * i + 1] = static_cast<float>(code >> 16);
    }
    args.sources[Model::Indices - Model::inputs] = words.data();
    return Status::ok;
  }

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
    std::vector<float> packed;
    status = encode(plan, arrays.indices, args, packed);
    if (status != Status::ok) {
      return batch::checked(status);
    }
    return batch::execute(backend, m, args, [](auto& runner, const Data& data) {
      return batch::program<detail::Scatter, detail::Fill>(runner, data);
    });
  }
};

} // namespace aigpu::dnn::unpool
