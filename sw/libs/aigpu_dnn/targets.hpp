// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "logits.hpp"

namespace aigpu::dnn {

/// Either one unsigned class per sample, or a matrix of nonnegative
/// masses normalized on each row. Label smoothing distributes a fraction
/// of that normalized target uniformly over the selected classes.
struct alignas(8) Targets {
  Tensor mass;
  Buffer classes;
  Buffer sample_weights;
  Buffer class_weights;
  uint32_t ignore = UINT32_MAX;
  float smoothing = 0;
  float z_loss = 0;
  uint32_t reserved = 0;

  Status check(size_t rows, size_t cols) const {
    if (reserved || mass.absent() == classes.absent()) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(smoothing) || !kernels::finite(z_loss)) {
      return Status::nonfinite;
    }
    if (smoothing < 0 || smoothing > 1 || z_loss < 0) {
      return Status::invalid_argument;
    }
    if (classes.absent() && ignore != UINT32_MAX) {
      return Status::invalid_argument;
    }
    Status status = classes.absent() ? require_shape(mass, rows, cols)
                                     : records<uint32_t>(classes, rows);
    if (status != Status::ok) {
      return status;
    }
    status = records<float>(sample_weights, rows, true);
    if (status != Status::ok) {
      return status;
    }
    return records<float>(class_weights, cols, true);
  }

  bool overlaps(Region region) const {
    return mass.overlaps(region) || classes.region().overlaps(region)
        || sample_weights.region().overlaps(region) || class_weights.region().overlaps(region);
  }

  bool overlaps(const Tensor& view) const {
    return overlaps(view.data.region()) || overlaps(view.scales.region());
  }
};

struct TargetRow {
  double weight = 0;
  double multiplier = 0;
  double uniform = 0;
  uint32_t row = 0;
  uint32_t primary = UINT32_MAX;
  bool ignored = false;
};

class TargetReader {
public:
  static Status open(const Targets& targets, size_t rows, size_t cols, TargetReader& result) {
    Status status = targets.check(rows, cols);
    if (status != Status::ok) {
      return status;
    }
    TargetReader reader;
    reader.targets_ = &targets;
    reader.rows_ = rows;
    reader.cols_ = cols;
    if (!targets.mass.absent()) {
      status = tensor::Reader::open(targets.mass, reader.mass_);
      if (status != Status::ok) {
        return status;
      }
    }
    result = reader;
    return Status::ok;
  }

  static Status open(const Targets&&, size_t, size_t, TargetReader&) = delete;

  Status row(size_t index, const Selection& active, TargetRow& output) const {
    if (index >= rows_) {
      return Status::invalid_argument;
    }
    TargetRow target;
    target.row = static_cast<uint32_t>(index);
    double total = 1;
    if (targets_->mass.absent()) {
      uint32_t label = targets_->classes.as<const uint32_t>()[index];
      if (label == targets_->ignore) {
        target.ignored = true;
        output = target;
        return Status::ok;
      }
      if (label >= cols_ || !active.includes(label)) {
        return Status::invalid_argument;
      }
      target.primary = label;
    } else {
      Status status = validate_mass(index, active, total, target.primary);
      if (status != Status::ok) {
        return status;
      }
    }
    size_t selected = active.count();
    if (!selected) {
      return Status::invalid_shape;
    }
    Status status = weight(targets_->sample_weights, index, target.weight);
    if (status != Status::ok) {
      return status;
    }
    target.multiplier = (1.0 - targets_->smoothing) / total;
    target.uniform = static_cast<double>(targets_->smoothing) / selected;
    output = target;
    return Status::ok;
  }

  /// Read a selected class. Weighting follows normalization and smoothing.
  Status value(const TargetRow& row, size_t col, double& output) const {
    if (row.ignored || row.row >= rows_ || col >= cols_) {
      return Status::invalid_argument;
    }
    double class_weight;
    Status status = weight(targets_->class_weights, col, class_weight);
    if (status != Status::ok) {
      return status;
    }
    float mass = row.primary == col ? 1 : 0;
    if (!targets_->mass.absent()) {
      status = mass_.read(row.row, col, mass);
      if (status != Status::ok) {
        return status;
      }
    }
    output = (row.multiplier * mass + row.uniform) * class_weight;
    return Status::ok;
  }

private:
  Status validate_mass(size_t row, const Selection& active,
                       double& total, uint32_t& primary) const {
    Total sum;
    float peak = 0;
    for (size_t col = 0; col < cols_; ++col) {
      float value;
      Status status = mass_.read(row, col, value);
      if (status != Status::ok) {
        return status;
      }
      if (value < 0 || (value > 0 && !active.includes(col))) {
        return Status::invalid_argument;
      }
      sum.add(value);
      if (value > peak) {
        peak = value;
        primary = static_cast<uint32_t>(col);
      }
    }
    total = sum.value();
    return total > 0 ? Status::ok : Status::invalid_argument;
  }

  static Status weight(Buffer storage, size_t index, double& output) {
    if (storage.absent()) {
      output = 1;
      return Status::ok;
    }
    float value = storage.as<const float>()[index];
    if (!kernels::finite(value)) {
      return Status::nonfinite;
    }
    if (value < 0) {
      return Status::invalid_argument;
    }
    output = value;
    return Status::ok;
  }

  const Targets* targets_ = nullptr;
  tensor::Reader mass_;
  size_t rows_ = 0;
  size_t cols_ = 0;
};

static_assert(sizeof(Targets) == 128);

} // namespace aigpu::dnn
