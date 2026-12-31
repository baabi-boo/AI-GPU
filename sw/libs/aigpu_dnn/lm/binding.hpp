// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "layout.hpp"

namespace aigpu::dnn::lm {

/// Copy the borrowed array addresses into a checked descriptor before
/// use. A caller can share input tensors, including tied weights.
class Binding {
public:
  static Status connect(const Plan& plan, Arrays arrays, Binding& output) {
    if (!plan.ready()) {
      return Status::wrong_order;
    }
    const void* pointers[] = {
      arrays.summary, arrays.prediction, arrays.loss, arrays.logits,
      arrays.log_partition, arrays.d_input, arrays.d_weight, arrays.d_bias,
      arrays.input, arrays.weight, arrays.bias, arrays.labels,
      arrays.sample_weights, arrays.class_weights, arrays.upstream
    };
    static_assert(sizeof(pointers) / sizeof(*pointers) == Slots - Report);
    Binding bound;
    bound.plan_ = plan;
    for (size_t i = Report; i < Slots; ++i) {
      size_t bytes = plan.section(i).bytes;
      Buffer memory{reinterpret_cast<uintptr_t>(pointers[i - Report]), bytes};
      Status status = memory.check(bytes, i == Report ? alignof(Summary) : alignment(i));
      if (status != Status::ok) {
        return status;
      }
      for (size_t j = Report; j < Input && j < i; ++j) {
        if (bound.memory_[j].region().overlaps(memory.region())) {
          return Status::overlap;
        }
      }
      bound.memory_[i] = memory;
    }
    output = bound;
    return Status::ok;
  }

  const Plan& plan() const & {
    return plan_;
  }

  const Plan& plan() const && = delete;

  Buffer source(size_t index) const {
    return index >= Input && index < Slots ? memory_[index] : Buffer{};
  }

  /// Validate all input weights, including samples that happen to be
  /// ignored. The projection itself checks every matrix and bias cell.
  Status validate() const {
    if (!plan_.ready()) {
      return Status::wrong_order;
    }
    auto labels = source(Labels).as<const uint32_t>();
    const auto& c = plan_.shape().config;
    for (size_t row = 0; row < labels.size; ++row) {
      if (labels[row] != c.ignore && labels[row] >= c.classes) {
        return Status::invalid_argument;
      }
    }
    for (size_t slot = Samples; slot <= Upstream; ++slot) {
      auto values = source(slot).as<const float>();
      for (size_t i = 0; i < values.size; ++i) {
        if (!kernels::finite(values[i])) {
          return Status::nonfinite;
        }
        if (slot != Upstream && values[i] < 0) {
          return Status::invalid_argument;
        }
      }
    }
    return Status::ok;
  }

  Section floats() const {
    size_t start = plan_.section(Loss).offset;
    size_t bytes = plan_.section(Input).offset - start;
    return {start, bytes / sizeof(float), bytes};
  }

  /// Validate every output before the first store to caller memory.
  /// This includes scalar narrowing and all label bounds on readback.
  Status publish(const Summary& summary, Buffer predictions, Buffer values) const {
    if (!plan_.ready()) {
      return Status::wrong_order;
    }
    const Summary report = summary;
    Status status = check_summary(report);
    if (status != Status::ok) {
      return status;
    }
    status = predictions.check(plan_.section(Predictions).bytes, alignof(uint32_t));
    if (status == Status::ok) {
      status = values.check(floats().bytes, alignof(float));
    }
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = Report; i < Input; ++i) {
      if (memory_[i].region().overlaps(values.region()) || memory_[i].region().overlaps(predictions.region())) {
        return Status::overlap;
      }
    }
    auto ids = predictions.as<const uint32_t>();
    size_t rows = plan_.section(Predictions).count;
    for (size_t row = 0; row < rows; ++row) {
      if (ids[row] >= plan_.shape().config.classes) {
        return Status::malformed;
      }
    }
    auto data = values.as<const float>();
    Section section = floats();
    for (size_t i = 0; i < section.count; ++i) {
      if (!kernels::finite(data[i])) {
        return Status::nonfinite;
      }
    }
    if (plan_.shape().reduction() != Reduction::rows) {
      float scalar;
      status = narrow(report.loss.objective, scalar);
      if (status != Status::ok || scalar != data[0]) {
        return Status::malformed;
      }
    }
    memory_[Report].as<Summary>()[0] = report;
    auto destination = memory_[Predictions].as<uint32_t>();
    for (size_t row = 0; row < rows; ++row) {
      destination[row] = ids[row];
    }
    for (size_t i = Loss; i < Input; ++i) {
      size_t offset = (plan_.section(i).offset - section.offset) / sizeof(float);
      auto array = memory_[i].as<float>();
      for (size_t j = 0; j < array.size; ++j) {
        array[j] = data[offset + j];
      }
    }
    return Status::ok;
  }

private:
  Plan plan_;
  Buffer memory_[Slots]{};

  Status check_summary(const Summary& report) const {
    const auto& loss = report.loss;
    if (!__builtin_isfinite(report.hard_nll) || report.hard_nll < 0
        || (!loss.active && report.hard_nll != 0)) {
      return Status::malformed;
    }
    Shape shape = plan_.shape();
    Statistics stats;
    stats.summary.active = loss.active;
    stats.summary.ignored = loss.ignored;
    stats.summary.correct = loss.correct;
    stats.summary.entropy.high = loss.entropy;
    stats.summary.regularization.high = loss.regularization;
    stats.summary.weights.high = loss.sample_weights;
    stats.denominator = loss.denominator;
    stats.objective = loss.objective;
    stats.classes = shape.config.classes;
    stats.kind = shape.reduction();
    return stats.check(shape.config.rows, shape.config.classes, shape.reduction());
  }
};

} // namespace aigpu::dnn::lm
