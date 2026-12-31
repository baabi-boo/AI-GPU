// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "frame.hpp"

namespace aigpu::dnn::batch {

/// Fixed slots keep the C array ordering independent of the execution
/// representation. Only explicitly enabled slots may be non-null.
template <typename Model>
struct Arguments {
  float* results[Model::inputs - Model::outputs]{};
  const float* sources[Model::controls - Model::inputs]{};
  const uint8_t* masks[Model::slots - Model::controls]{};
};

template <typename Model>
class Binding {
public:
  static Status connect(const Layout<Model>& plan, Arguments<Model> arrays, Binding& output) {
    if (!plan.ready()) {
      return Status::wrong_order;
    }
    Binding bound;
    bound.plan_ = plan;
    for (size_t i = Model::outputs; i < Model::slots; ++i) {
      const void* pointer;
      if (i < Model::inputs) {
        pointer = arrays.results[i - Model::outputs];
      } else if (i < Model::controls) {
        pointer = arrays.sources[i - Model::inputs];
      } else {
        pointer = arrays.masks[i - Model::controls];
      }
      Buffer plane{reinterpret_cast<uintptr_t>(pointer), plan.section(i).bytes};
      Status status = plane.check(plane.bytes, Model::width(i));
      if (status != Status::ok) {
        return status;
      }
      for (size_t j = Model::outputs; j < Model::inputs && j < i; ++j) {
        if (plane.region().overlaps(bound.memory_[j].region())) {
          return Status::overlap;
        }
      }
      bound.memory_[i] = plane;
    }
    output = bound;
    return Status::ok;
  }

  const Layout<Model>& layout() const & {
    return plan_;
  }

  const Layout<Model>& layout() const && = delete;

  Buffer input(size_t slot) const {
    return slot >= Model::inputs && slot < Model::slots ? memory_[slot] : Buffer{};
  }

  Status validate() const {
    if (!plan_.ready()) {
      return Status::wrong_order;
    }
    for (size_t i = Model::inputs; i < Model::controls; ++i) {
      auto values = memory_[i].template as<const float>();
      for (size_t j = 0; j < values.size; ++j) {
        if (!kernels::finite(values[j])) {
          return Status::nonfinite;
        }
      }
    }
    for (size_t i = Model::controls; i < Model::slots; ++i) {
      auto mask = memory_[i].template as<const uint8_t>();
      for (size_t j = 0; j < mask.size; ++j) {
        if (mask[j] > 1) {
          return Status::malformed;
        }
      }
    }
    return Status::ok;
  }

  Status host(Buffer scratch, Buffer staging, Frame<Model>& output) const {
    if (!plan_.ready()) {
      return Status::wrong_order;
    }
    Status status = scratch.check(plan_.workspace(), sizeof(double));
    if (status == Status::ok) {
      status = staging.check(plan_.staging(), alignof(float));
    }
    if (status != Status::ok) {
      return status;
    }
    if (aliases(scratch) || aliases(staging) || scratch.region().overlaps(staging.region())) {
      return Status::overlap;
    }
    Frame<Model> result{plan_.model()};
    for (size_t i = 0; i < Model::inputs; ++i) {
      bool work = i < Model::outputs;
      status = plan_.locate(work ? scratch : staging, work ? 0 : Model::outputs, i, result.planes[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t i = Model::inputs; i < Model::slots; ++i) {
      result.planes[i] = memory_[i];
    }
    status = result.check();
    if (status == Status::ok) {
      output = result;
    }
    return status;
  }

  Status publish(Buffer staging) const {
    if (!plan_.ready()) {
      return Status::wrong_order;
    }
    Status status = staging.check(plan_.staging(), alignof(float));
    if (status != Status::ok) {
      return status;
    }
    if (aliases(staging)) {
      return Status::overlap;
    }
    auto data = staging.as<const float>();
    for (size_t i = 0; i < plan_.staging() / sizeof(float); ++i) {
      if (!kernels::finite(data[i])) {
        return Status::nonfinite;
      }
    }
    for (size_t i = Model::outputs; i < Model::inputs; ++i) {
      size_t start = (plan_.section(i).offset - plan_.workspace()) / sizeof(float);
      auto target = memory_[i].template as<float>();
      for (size_t j = 0; j < target.size; ++j) {
        target[j] = data[start + j];
      }
    }
    return Status::ok;
  }

private:
  Layout<Model> plan_;
  Buffer memory_[Model::slots]{};

  bool aliases(Buffer other) const {
    for (size_t i = Model::outputs; i < Model::slots; ++i) {
      if (memory_[i].region().overlaps(other.region())) {
        return true;
      }
    }
    return false;
  }
};

} // namespace aigpu::dnn::batch
