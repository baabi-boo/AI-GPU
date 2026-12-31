// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reader.hpp"
#include "../../aigpu_dnn/batch/contract.hpp"

namespace aigpu::blas::weights {

using Job = aigpu_weight_job;
using Footprint = aigpu_weight_footprint;
using Arrays = aigpu_weight_arrays;
using kernels::Buffer;
using kernels::Interval;
using tensor::Metrics;

enum Scratch : size_t {
  Features,
  Partials,
  Delta,
  ScratchCount
};

struct Model : dnn::batch::Contract<Job, AIGPU_WEIGHT_COUNT, 1, ScratchCount, 1, 1, 1> {
  static constexpr size_t Result = outputs;
  static constexpr size_t Upstream = inputs + operands;
  static constexpr size_t Enabled = controls;

  bool split() const {
    return config.partitions > 1;
  }

  bool precast() const {
    return flag(AIGPU_WEIGHT_PRECAST);
  }

  bool delta() const {
    return wants(AIGPU_WEIGHT_X) || wants(AIGPU_WEIGHT_BIAS);
  }

  size_t incoming() const {
    return size_t(config.tokens) * config.weight.cols;
  }

  size_t outgoing() const {
    return size_t(config.tokens) * config.weight.rows;
  }

  size_t operand_count(size_t operand) const {
    switch (operand) {
    case AIGPU_WEIGHT_X:
      return incoming();
    case AIGPU_WEIGHT_BIAS:
      return config.weight.rows;
    case AIGPU_WEIGHT_GATE:
    case AIGPU_WEIGHT_RESIDUAL:
      return outgoing();
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Features:
      return precast() ? incoming() : 0;
    case Partials:
      return split() ? 2 * outgoing() * config.partitions : 0;
    case Delta:
      return delta() ? outgoing() : 0;
    case Result:
      return outgoing();
    case Upstream:
      return config.gradients ? outgoing() : 0;
    case Enabled:
      return flag(AIGPU_WEIGHT_ENABLED) ? config.tokens : 0;
    default:
      return extent(*this, slot);
    }
  }

  Status check() const {
    Sizes layout;
    Status status = requirements(config.weight, layout);
    if (status == Status::ok) {
      status = flags(AIGPU_WEIGHT_PRECAST | AIGPU_WEIGHT_ENABLED);
    }
    if (status != Status::ok) {
      return status;
    }
    if (!config.tokens || !config.partitions || config.partitions > layout.groups) {
      return Status::invalid_shape;
    }
    if (config.activation > AIGPU_WEIGHT_SQUARED_RELU
        || config.input_type > AIGPU_WEIGHT_TF32 || config.weight_type > AIGPU_WEIGHT_TF32) {
      return Status::unsupported;
    }
    if (!kernels::finite(config.alpha) || !kernels::finite(config.beta)) {
      return Status::nonfinite;
    }
    if (!config.alpha || (config.beta != 0) != has(AIGPU_WEIGHT_RESIDUAL)
        || (precast() && config.input_type == AIGPU_WEIGHT_F32)) {
      return Status::invalid_argument;
    }
    size_t count;
    if (!kernels::checked_mul(config.tokens, config.weight.cols, count)
        || !kernels::checked_mul(config.tokens, config.weight.rows, count)
        || (split() && (!kernels::checked_mul(count, config.partitions, count)
                        || !kernels::checked_mul(count, 2, count)))) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Data = dnn::batch::Frame<Model>;

/// A resident image is immutable storage outside the per-call arena.
/// Metadata and non-overlap can be checked on host without reading
/// device memory. Only the private image cache can issue a token.
template <typename Algorithm>
struct alignas(8) Projection {
  Data data;
  Buffer image;

  size_t tasks() const {
    return Algorithm::tasks(data.model);
  }

  size_t elements() const {
    return Algorithm::elements(data.model);
  }

  bool overlaps(kernels::Region region) const {
    return image.region().overlaps(region) || data.overlaps(region);
  }

  Status check() const {
    Status status = data.check();
    Sizes sizes;
    if (status == Status::ok) {
      status = requirements(data.model.config.weight, sizes);
    }
    if (status == Status::ok) {
      status = image.check(sizes.image_bytes);
    }
    if (status != Status::ok) {
      return status;
    }
    if (image.bytes != sizes.image_bytes) {
      return Status::invalid_layout;
    }
    if (data.overlaps(image.region())) {
      return Status::overlap;
    }
    return tasks() && Algorithm::required(data.model) ? Status::ok : Status::wrong_order;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    detail::Records records;
    status = records.open(data.model.config.weight, image.as<const uint8_t>());
    return status == Status::ok ? Algorithm::run(data, records, range, metrics) : status;
  }
};

} // namespace aigpu::blas::weights
