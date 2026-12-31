// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../batch/execution.hpp"

namespace aigpu::dnn::pool {

/// The common result staging buffer contains only finite FP32 words.
/// Two integer digits transport a full 32-bit site without losing the
/// low bits at large spatial positions or using NaN payloads. Convert
/// to the public signed index type only after all planes are validated.
class Switches {
  friend struct Bridge;

  Status bind(const Plan& layout, int64_t* indices, batch::Arguments<Model>& args) {
    if (!layout.ready()) {
      return Status::wrong_order;
    }
    size_t bytes = layout.section(Model::Indices).bytes;
    Buffer destination{reinterpret_cast<uintptr_t>(indices), bytes};
    Status status = destination.check(bytes, alignof(int64_t));
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = Model::outputs; i < Model::slots; ++i) {
      if (i == Model::Indices) {
        continue;
      }
      const void* pointer;
      if (i < Model::inputs) {
        pointer = args.results[i - Model::outputs];
      } else if (i < Model::controls) {
        pointer = args.sources[i - Model::inputs];
      } else {
        pointer = args.masks[i - Model::controls];
      }
      Buffer plane{reinterpret_cast<uintptr_t>(pointer), layout.section(i).bytes};
      if (plane.region().overlaps(destination.region())) {
        return Status::overlap;
      }
    }
    words_.resize(bytes / sizeof(float));
    args.results[Model::Indices - Model::outputs] = bytes ? words_.data() : nullptr;
    target_ = indices;
    return Status::ok;
  }

  Status check(const Plan& layout, Buffer staging) const {
    if (!layout.ready()) {
      return Status::wrong_order;
    }
    auto section = layout.section(Model::Indices);
    if (section.bytes != words_.size() * sizeof(float)) {
      return Status::invalid_shape;
    }
    if (!section.bytes) {
      return Status::ok;
    }
    Buffer tags;
    Status status = layout.locate(staging, Model::outputs, Model::Indices, tags);
    if (status != Status::ok) {
      return status;
    }
    auto values = tags.as<const float>();
    size_t limit = layout.model().dimensions().image;
    for (size_t i = 0; i < values.size; i += 2) {
      if (!digit(values[i]) || !digit(values[i + 1])) {
        return Status::malformed;
      }
      uint32_t site = decode(values.data + i);
      if (site != UINT32_MAX && site >= limit) {
        return Status::malformed;
      }
    }
    return Status::ok;
  }

  Status publish(const batch::Binding<Model>& bound, Buffer staging) const {
    Status status = check(bound.layout(), staging);
    if (status == Status::ok) {
      status = bound.publish(staging);
    }
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < words_.size(); i += 2) {
      uint32_t site = decode(words_.data() + i);
      target_[i / 2] = site == UINT32_MAX ? -1 : int64_t(site);
    }
    return Status::ok;
  }

  std::vector<float> words_;
  int64_t* target_ = nullptr;

  static bool digit(float value) {
    return value >= 0 && value <= 65535 && static_cast<float>(static_cast<uint32_t>(value)) == value;
  }

  static uint32_t decode(const float* digits) {
    return uint32_t(digits[0]) | (uint32_t(digits[1]) << 16);
  }
};

} // namespace aigpu::dnn::pool
