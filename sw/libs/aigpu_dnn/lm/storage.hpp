// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "layout.hpp"

namespace aigpu::dnn::lm {

/// The kernels use only typed planes. This supports both the packed
/// resident allocation and separate, naturally aligned host vectors.
struct alignas(8) Storage {
  Shape shape;
  Buffer planes[Slots]{};

  bool overlaps(Region region) const {
    for (const auto& plane : planes) {
      if (plane.region().overlaps(region)) {
        return true;
      }
    }
    return false;
  }

  Status check() const {
    Plan plan;
    Status status = Plan::build(shape.config, plan);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < Slots; ++i) {
      size_t bytes = plan.section(i).bytes;
      status = planes[i].check(bytes, alignment(i));
      if (status != Status::ok) {
        return status;
      }
      if (planes[i].bytes != bytes) {
        return Status::invalid_shape;
      }
      if (!bytes) {
        continue;
      }
      for (size_t j = 0; j < Input && j < i; ++j) {
        if (planes[j].region().overlaps(planes[i].region())) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }

  static Status bind(const Plan& plan, Buffer memory, Storage& output) {
    if (!plan.ready()) {
      return Status::wrong_order;
    }
    Storage device{plan.shape()};
    for (size_t i = 0; i < Slots; ++i) {
      Status status = plan.locate(memory, i, device.planes[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    Status status = device.check();
    if (status == Status::ok) {
      output = device;
    }
    return status;
  }

  Targets targets() const {
    Targets descriptor;
    descriptor.classes = planes[Labels];
    descriptor.class_weights = planes[Classes];
    descriptor.sample_weights = planes[Samples];
    descriptor.ignore = shape.config.ignore;
    descriptor.smoothing = shape.config.smoothing;
    descriptor.z_loss = shape.config.z_loss;
    return descriptor;
  }

  Status write(Slot slot, size_t offset, double value, Metrics& metrics) const {
    if (slot < Loss || slot >= Input) {
      return Status::invalid_argument;
    }
    auto target = planes[slot].as<float>();
    if (!target.data || offset >= target.size) {
      return Status::insufficient_storage;
    }
    float result;
    Status status = narrow(value, result);
    if (status != Status::ok) {
      return status;
    }
    target[offset] = result;
    ++metrics.elements;
    metrics.conversion.zeros += result == 0;
    metrics.conversion.underflow += result == 0 && value != 0;
    metrics.conversion.input_peak = kernels::maximum(metrics.conversion.input_peak, kernels::magnitude(result));
    return Status::ok;
  }
};

/// Matrix rows for vocabulary projection. This reader owns all its
/// descriptors. The buffers must remain live and immutable during use.
class Projection {
public:
  static Status open(const Storage& data, Projection& reader) {
    Status status = data.check();
    if (status != Status::ok) {
      return status;
    }
    reader.config_ = data.shape.config;
    reader.x_ = data.planes[Input].as<const float>();
    reader.w_ = data.planes[Weight].as<const float>();
    reader.bias_ = data.planes[Bias].as<const float>();
    reader.ready_ = true;
    return Status::ok;
  }

  Status value(size_t row, size_t column, Score& result) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    if (row >= config_.rows || column >= config_.classes) {
      return Status::invalid_argument;
    }
    double shift = 0;
    if (bias_.data) {
      shift = bias_[column];
      if (!__builtin_isfinite(shift)) {
        return Status::nonfinite;
      }
    }
    size_t x = row * config_.width;
    size_t w = column * config_.width;
    Total dot;
    for (size_t i = 0; i < config_.width; ++i) {
      float left = x_[x + i];
      float right = w_[w + i];
      if (!kernels::finite(left) || !kernels::finite(right)) {
        return Status::nonfinite;
      }
      dot.add(double(left) * right);
    }
    // Scale the two parts separately. The bias may nearly cancel the
    // leading product and expose a much smaller compensated residual.
    double affine = fma(dot.low, config_.scale, fma(dot.high, config_.scale, shift));
    if (!__builtin_isfinite(affine)) {
      return Status::overflow;
    }
    softcap(affine, config_.cap, result);
    return __builtin_isfinite(result.value) && __builtin_isfinite(result.derivative)
         ? Status::ok : Status::overflow;
  }

private:
  Config config_{};
  Span<const float> x_{};
  Span<const float> w_{};
  Span<const float> bias_{};
  bool ready_ = false;
};

/// Resolve sparse labels for a full row. The target descriptor is
/// local so no reader can outlive the descriptor it references.
class LabelsView {
public:
  explicit LabelsView(const Storage& data)
      : targets_(data.targets()), rows_(data.shape.config.rows), classes_(data.shape.config.classes) {}

  LabelsView(const LabelsView&) = delete;
  LabelsView& operator=(const LabelsView&) = delete;

  Status open() {
    Status status = TargetReader::open(targets_, rows_, classes_, reader_);
    ready_ = status == Status::ok;
    return status;
  }

  Status row(size_t index, TargetRow& output) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    if (index >= rows_) {
      return Status::invalid_argument;
    }
    Selection selected;
    Status status = Domain{}.select(index, classes_, selected);
    return status == Status::ok ? reader_.row(index, selected, output) : status;
  }

  Status value(const TargetRow& row, size_t column, double& output) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    if (column >= classes_ || row.row >= rows_) {
      return Status::invalid_argument;
    }
    if (row.ignored) {
      output = 0;
      return Status::ok;
    }
    return reader_.value(row, column, output);
  }

private:
  Targets targets_;
  uint32_t rows_;
  uint32_t classes_;
  TargetReader reader_;
  bool ready_ = false;
};

static_assert(sizeof(Storage) == 384);

} // namespace aigpu::dnn::lm
