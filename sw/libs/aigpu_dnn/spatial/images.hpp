// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "sampling.h"
#include "bins.hpp"
#include "../batch/contract.hpp"

namespace aigpu::dnn::spatial {

using Pair = aigpu_spatial_pair;

struct Images {
  Extents source{};
  Extents target{};
  Tensor input{};
  Tensor output{};
  size_t planes = 0;
  size_t input_elements = 0;
  size_t output_elements = 0;

  static Status describe(const Pair& shape, bool last, Images& out) {
    if (!shape.channels || !shape.batches) {
      return Status::invalid_shape;
    }
    Images images;
    Status status = Extents::describe(shape.rank, shape.input, images.source);
    if (status == Status::ok) {
      status = Extents::describe(shape.rank, shape.output, images.target);
    }
    if (status != Status::ok) {
      return status;
    }
    images.input = {shape.channels, images.source.total, last};
    images.output = {shape.channels, images.target.total, last};
    if (!kernels::checked_mul(shape.channels, shape.batches, images.planes)
        || !kernels::checked_mul(images.planes, images.source.total, images.input_elements)
        || !kernels::checked_mul(images.planes, images.target.total, images.output_elements)) {
      return Status::overflow;
    }
    out = images;
    return Status::ok;
  }

  /// Internal planes keep each channel contiguous. Decode only
  /// positions inside a checked batch extent.
  void split(size_t index, size_t volume, size_t& batch, size_t& channel, size_t& site) const {
    size_t plane = index / volume;
    batch = plane / input.channels;
    channel = plane % input.channels;
    site = index % volume;
  }
};

/// Single-result image operations use the first input for X. Additional
/// read-only planes follow the upstream when a model requires metadata.
template <typename Config, size_t Count, size_t Work, size_t Extra = 0>
struct ImageProblem : batch::Contract<Config, Count, 1, Work, 1, 1 + Extra, 1> {
  using Base = batch::Contract<Config, Count, 1, Work, 1, 1 + Extra, 1>;
  static constexpr size_t Result = Base::outputs;
  static constexpr size_t Upstream = Base::inputs + Count;
  static constexpr size_t Enabled = Base::controls;

  size_t planes() const {
    return size_t(this->config.shape.batches) * this->config.shape.channels;
  }

  size_t pixels(const uint32_t (&extent)[dimensions]) const {
    size_t count = 1;
    for (size_t i = 0; i < dimensions; ++i) {
      if (i < this->config.shape.rank) {
        count *= extent[i];
      }
    }
    return count;
  }

  size_t input_size() const {
    return planes() * pixels(this->config.shape.input);
  }

  size_t output_size() const {
    return planes() * pixels(this->config.shape.output);
  }

  size_t upstream_size() const {
    return this->config.gradients ? output_size() : 0;
  }
};

} // namespace aigpu::dnn::spatial
