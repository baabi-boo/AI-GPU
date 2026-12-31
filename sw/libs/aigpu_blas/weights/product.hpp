// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../../aigpu_dnn/ffn/arithmetic.hpp"

namespace aigpu::blas::weights::detail {

/// A projection rounds both operands independently. Even an FP16
/// product is accumulated in FP64. The common format converter also
/// supplies finite saturation and consistent subnormal handling.
inline Status convert(float input, uint32_t type, double& output) {
  if (type == AIGPU_WEIGHT_F32) {
    output = input;
    return kernels::finite(input) ? Status::ok : Status::nonfinite;
  }
  quant::Format format = type == AIGPU_WEIGHT_F16 ? quant::Format::f16
                       : type == AIGPU_WEIGHT_BF16 ? quant::Format::bf16
                                                   : quant::Format::tf32;
  uint32_t code;
  Status status = quant::encode(input, format, code);
  float value;
  if (status == Status::ok) {
    status = quant::decode(code, format, value);
  }
  if (status == Status::ok) {
    output = value;
  }
  return status;
}

/// Arrange the optional workspace in packed order. A permuted group
/// then consumes a contiguous span even with a scattered X layout.
struct Prepare {
  static bool required(const Model& m) {
    return m.precast();
  }

  static size_t tasks(const Model& m) {
    return m.incoming();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, const Records& records, Interval range, Metrics&) {
    auto features = data.temporary(Features);
    auto x = data.source(Model::source(AIGPU_WEIGHT_X));
    const auto& c = data.model.config;
    size_t width = c.weight.cols;
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t logical = records.logical(i % width);
      if (logical >= width) {
        return Status::malformed;
      }
      Status status = convert(x[i / width * width + logical], c.input_type, features[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

inline Status dot(const Data& data, const Records& records, size_t index, size_t part,
                  dnn::Total& sum) {
  const auto& c = data.model.config;
  size_t row = index % c.weight.rows;
  size_t token = index / c.weight.rows;
  size_t base = token * c.weight.cols;
  Interval groups;
  Status status = kernels::partition(records.groups(), c.partitions, part, groups);
  if (status != Status::ok) {
    return status;
  }
  auto x = data.source(Model::source(AIGPU_WEIGHT_X));
  auto features = data.temporary(Features);
  size_t end = groups.end == records.groups() ? c.weight.cols : groups.end * c.weight.group;
  for (size_t col = groups.begin * c.weight.group; col < end; ++col) {
    double feature;
    if (features.data) {
      feature = features[base + col];
    } else {
      size_t logical = records.logical(col);
      if (logical >= c.weight.cols) {
        return Status::malformed;
      }
      status = convert(x[base + logical], c.input_type, feature);
      if (status != Status::ok) {
        return status;
      }
    }
    double weight;
    status = convert(records.value(row, col), c.weight_type, weight);
    if (status != Status::ok) {
      return status;
    }
    // Both factors have at most 24 bits of precision, so the
    // individual multiplications are exact in a double.
    sum.add(feature * weight);
  }
  return sum.valid() ? Status::ok : Status::overflow;
}

struct Split {
  static bool required(const Model& m) {
    return m.split();
  }

  static size_t tasks(const Model& m) {
    return m.count(Partials) / 2;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, const Records& records, Interval range, Metrics&) {
    auto partials = data.temporary(Partials);
    const auto& c = data.model.config;
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t cell = i / c.partitions;
      bool enabled;
      Status status = data.enabled(Model::Enabled, cell / c.weight.rows, enabled);
      dnn::Total sum;
      if (status == Status::ok && enabled) {
        status = dot(data, records, cell, i % c.partitions, sum);
      }
      if (status != Status::ok) {
        return status;
      }
      partials[2 * i] = sum.high;
      partials[2 * i + 1] = sum.low;
    }
    return Status::ok;
  }
};

inline Status preactivation(const Data& data, const Records& records, size_t index, double& result) {
  const auto& c = data.model.config;
  auto parts = data.temporary(Partials);
  dnn::Total sum;
  if (parts.data) {
    for (size_t p = 0; p < c.partitions; ++p) {
      size_t offset = 2 * (index * c.partitions + p);
      sum.merge({parts[offset], parts[offset + 1]});
    }
  } else {
    Status status = dot(data, records, index, 0, sum);
    if (status != Status::ok) {
      return status;
    }
  }
  // Multiplication by alpha precedes bias addition. Preserve both
  // components through this step in case bias cancels a large dot.
  dnn::Total scaled;
  dnn::ffn::multiply(scaled, sum.high, c.alpha);
  dnn::ffn::multiply(scaled, sum.low, c.alpha);
  auto bias = data.source(Model::source(AIGPU_WEIGHT_BIAS));
  if (bias.data) {
    scaled.add(bias[index % c.weight.rows]);
  }
  result = scaled.value();
  return scaled.valid() ? Status::ok : Status::overflow;
}

} // namespace aigpu::blas::weights::detail
