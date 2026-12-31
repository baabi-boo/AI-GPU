// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../spatial/images.hpp"

namespace aigpu::dnn::unpool {

using Config = aigpu_unpool_shape;
using Sizes = aigpu_unpool_sizes;
using Arrays = aigpu_unpool_arrays;
using kernels::Interval;

enum Scratch : size_t {
  Chosen,
  Sum,
  Correction,
  Missing,
  ScratchCount
};

struct Model : spatial::ImageProblem<Config, AIGPU_UNPOOL_COUNT, ScratchCount, 1> {
  static constexpr size_t Indices = Upstream + 1;

  bool reduce() const {
    return config.collision == AIGPU_UNPOOL_SUM || config.collision == AIGPU_UNPOOL_MEAN;
  }

  bool fill() const {
    return wants(AIGPU_UNPOOL_FILL);
  }

  bool last() const {
    return flag(AIGPU_UNPOOL_CHANNEL_LAST);
  }

  size_t operand_count(size_t index) const {
    switch (index) {
    case AIGPU_UNPOOL_X:
      return input_size();
    case AIGPU_UNPOOL_FILL:
      return config.shape.channels;
    default:
      return 0;
    }
  }

  size_t count(size_t slot) const {
    switch (slot) {
    case Chosen:
    case Result:
      return output_size();
    case Sum:
    case Correction:
      return reduce() ? output_size() : 0;
    case Missing:
      return fill() ? 2 * planes() : 0;
    case Upstream:
      return upstream_size();
    case Indices:
      return 2 * input_size();
    case Enabled:
      return flag(AIGPU_UNPOOL_ENABLED) ? config.shape.batches * pixels(config.shape.input) : 0;
    default:
      return extent(*this, slot);
    }
  }

  Status check() const {
    Status status = flags(AIGPU_UNPOOL_CHANNEL_LAST | AIGPU_UNPOOL_ENABLED);
    if (status != Status::ok) {
      return status;
    }
    if (config.collision > AIGPU_UNPOOL_REJECT) {
      return Status::unsupported;
    }
    spatial::Images images;
    status = spatial::Images::describe(config.shape, last(), images);
    if (status != Status::ok) {
      return status;
    }
    // The largest unsigned 32-bit code denotes a missing output.
    // Selection and collision counts must be exact binary64 integers.
    size_t n;
    if (images.output.spatial > UINT32_MAX || images.input.spatial > (UINT64_C(1) << 53)
        || !kernels::checked_mul(images.input_elements, 2, n)) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

using Plan = batch::Layout<Model>;
using Data = batch::Frame<Model>;
static_assert(sizeof(Model) == 56);
static_assert(sizeof(Data) == sizeof(Model) + 16 * Model::slots);

namespace detail {

struct Sites {
  Span<const float> words;
  size_t extent;

  Status read(size_t index, size_t& site) const {
    if (index >= words.size / 2 || !words.data) {
      return Status::insufficient_storage;
    }
    float low = words[2 * index];
    float high = words[2 * index + 1];
    if (!digit(low) || !digit(high)) {
      return Status::malformed;
    }
    uint32_t code = uint32_t(low) | (uint32_t(high) << 16);
    if (code != UINT32_MAX && code >= extent) {
      return Status::invalid_argument;
    }
    site = code == UINT32_MAX ? extent : size_t(code);
    return Status::ok;
  }

  static bool digit(float value) {
    return value >= 0 && value <= 65535 && static_cast<float>(uint32_t(value)) == value;
  }
};

} // namespace detail
} // namespace aigpu::dnn::unpool
