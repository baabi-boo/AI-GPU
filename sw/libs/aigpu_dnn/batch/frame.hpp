// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "layout.hpp"

namespace aigpu::dnn::batch {

/// FP64 state and FP32 results each occupy one ordered region.
/// The two regions can be backed by separate typed host vectors.
/// Read-only operands may share memory with other read-only operands.
template <typename Model>
struct alignas(8) Frame {
  Model model{};
  Buffer planes[Model::slots]{};

  bool overlaps(Region region) const {
    for (const auto& plane : planes) {
      if (plane.region().overlaps(region)) {
        return true;
      }
    }
    return false;
  }

  Status check() const {
    Layout<Model> plan;
    Status status = Layout<Model>::describe(model, plan);
    if (status != Status::ok) {
      return status;
    }
    Buffer work;
    Buffer staging;
    for (size_t i = 0; i < Model::slots; ++i) {
      Buffer plane = planes[i];
      const auto part = plan.section(i);
      status = plane.check(part.bytes, Model::width(i));
      if (status != Status::ok) {
        return status;
      }
      if (part.bytes != plane.bytes) {
        return Status::invalid_shape;
      }
      if (!part.bytes) {
        continue;
      }
      if (i < Model::inputs) {
        bool scratch = i < Model::outputs;
        Buffer& group = scratch ? work : staging;
        if (group.absent()) {
          size_t size = scratch ? plan.workspace() : plan.staging();
          group = {plane.address, size};
          status = group.check(size, Model::width(i));
          if (status != Status::ok) {
            return status;
          }
        }
        size_t offset = scratch ? part.offset : part.offset - plan.workspace();
        if (plane.address != group.address + offset) {
          return Status::invalid_layout;
        }
      } else if (plane.region().overlaps(work.region()) || plane.region().overlaps(staging.region())) {
        return Status::overlap;
      }
    }
    return work.region().overlaps(staging.region()) ? Status::overlap : Status::ok;
  }

  static Status device(const Layout<Model>& plan, Buffer allocation, Frame& output) {
    if (!plan.ready()) {
      return Status::wrong_order;
    }
    Status status = allocation.check(plan.capacity(), alignof(double));
    if (status != Status::ok) {
      return status;
    }
    Frame data{plan.model()};
    for (size_t i = 0; i < Model::slots; ++i) {
      status = plan.locate(allocation, 0, i, data.planes[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    status = data.check();
    if (status == Status::ok) {
      output = data;
    }
    return status;
  }

  Span<double> temporary(size_t slot) const {
    return slot < Model::outputs ? planes[slot].template as<double>() : Span<double>{};
  }

  Span<const float> source(size_t slot) const {
    return slot >= Model::inputs && slot < Model::controls
         ? planes[slot].template as<const float>() : Span<const float>{};
  }

  /// Optional boolean masks default to true. Noncanonical byte values
  /// are rejected so recomputation cannot silently change the mask.
  Status enabled(size_t slot, size_t index, bool& value) const {
    if (slot < Model::controls || slot >= Model::slots) {
      return Status::invalid_argument;
    }
    if (planes[slot].absent() && !model.count(slot)) {
      value = true;
      return Status::ok;
    }
    auto mask = planes[slot].template as<const uint8_t>();
    if (index >= mask.size || !mask.data) {
      return Status::insufficient_storage;
    }
    if (mask[index] > 1) {
      return Status::malformed;
    }
    value = mask[index] != 0;
    return Status::ok;
  }

  Status write(size_t slot, size_t index, double value, Metrics& metrics) const {
    if (slot < Model::outputs || slot >= Model::inputs) {
      return Status::invalid_argument;
    }
    auto plane = planes[slot].template as<float>();
    if (index >= plane.size || !plane.data) {
      return Status::insufficient_storage;
    }
    float out;
    Status status = narrow(value, out);
    if (status != Status::ok) {
      return status;
    }
    plane[index] = out;
    ++metrics.elements;
    metrics.conversion.zeros += out == 0;
    metrics.conversion.underflow += out == 0 && value != 0;
    metrics.conversion.input_peak = kernels::maximum(metrics.conversion.input_peak, kernels::magnitude(out));
    return Status::ok;
  }
};

/// Algorithms have no mutable per-grid bookkeeping. The execution
/// adapter partitions their logical tasks and enforces output accounting.
template <typename Model, typename Algorithm>
struct alignas(8) Pass {
  Frame<Model> data;

  size_t tasks() const {
    return Algorithm::tasks(data.model);
  }

  size_t elements() const {
    return Algorithm::elements(data.model);
  }

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  Status check() const {
    Status status = data.check();
    if (status != Status::ok) {
      return status;
    }
    return tasks() && Algorithm::required(data.model) ? Status::ok : Status::wrong_order;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    return Algorithm::run(data, range, metrics);
  }
};

} // namespace aigpu::dnn::batch
