// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../batch/program.hpp"

namespace aigpu::dnn::ctc {

inline const uint8_t* bytes(const uint32_t* indices) {
  return reinterpret_cast<const uint8_t*>(indices);
}

/// The frame transport borrows byte pointers for opaque control data.
/// Transcript controls are 32-bit indices. The sequence kernel validates
/// their meaning before accessing any labels or following transitions.
template <typename Model, typename Interface>
class Indexed {
public:
  using Config = decltype(Model::config);
  using Arrays = typename Interface::Arrays;
  using Sizes = typename Interface::Sizes;
  using Layout = batch::Layout<Model>;
  using Binding = batch::Binding<Model>;

  static batch::Outcome requirements(const Config& shape, Sizes& result) {
    Layout layout;
    Model model;
    model.config = shape;
    Status status = Layout::describe(model, layout);
    if (status == Status::ok) {
      Sizes sizes{};
      Interface::describe(model, layout, sizes);
      sizes.workspace_bytes = layout.workspace();
      sizes.staging_bytes = layout.staging();
      sizes.device_bytes = layout.capacity();
      result = sizes;
    }
    return batch::checked(status);
  }

  static batch::Outcome host(const Config& shape, Arrays arrays, uint32_t workers) {
    return evaluate(batch::Host(workers), shape, arrays);
  }

  static batch::Outcome run(batch::Engine& engine, uint64_t budget, const Config& shape,
                            Arrays arrays) {
    return evaluate(batch::Device(engine, budget), shape, arrays);
  }

private:
  static Status validate(const Binding& bound) {
    for (size_t i = Model::inputs; i < Model::controls; ++i) {
      auto values = bound.input(i).template as<const float>();
      for (size_t j = 0; j < values.size; ++j) {
        if (!kernels::finite(values[j])) {
          return Status::nonfinite;
        }
      }
    }
    return Status::ok;
  }

  template <typename Backend>
  static batch::Outcome evaluate(Backend backend, const Config& shape, const Arrays& arrays) {
    Model model;
    model.config = shape;
    Layout layout;
    Status status = backend.check();
    if (status == Status::ok) {
      status = Layout::describe(model, layout);
    }
    if (status != Status::ok) {
      return batch::checked(status);
    }
    if (layout.capacity() > backend.budget()) {
      return {Status::insufficient_storage, batch::Stage::allocate};
    }
    Binding bound;
    status = Binding::connect(layout, Interface::arguments(arrays), bound);
    if (status == Status::ok) {
      status = validate(bound);
    }
    if (status != Status::ok) {
      return batch::checked(status);
    }
    std::vector<float> result(layout.staging() / sizeof(float),
                              std::numeric_limits<float>::quiet_NaN());
    Buffer staging = batch::location(result);
    auto outcome = backend.evaluate(bound, staging, [](auto& runner, const batch::Frame<Model>& data) {
      return Interface::evaluate(runner, data);
    });
    if (!outcome.success()) {
      return outcome;
    }
    return batch::checked(Interface::publish(bound, staging, arrays), batch::Stage::publish);
  }
};

} // namespace aigpu::dnn::ctc
