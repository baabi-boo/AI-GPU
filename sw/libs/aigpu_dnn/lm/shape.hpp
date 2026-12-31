// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../objectives/reduction.hpp"

namespace aigpu::dnn::lm {

using Arrays = aigpu_lm_arrays;
using Config = aigpu_lm_shape;
using Summary = aigpu_lm_summary;
using Sizes = aigpu_lm_sizes;
using Reduction = objectives::Reduction;
using Statistics = objectives::Statistics;

/// A half-open interval of vocabulary indices. All addresses for the
/// derivative block are relative to first. The end block can be short.
struct Slice {
  size_t first = 0;
  size_t end = 0;

  size_t count() const {
    return end - first;
  }
};

struct alignas(8) Shape {
  Config config{};

  bool has(uint32_t flags) const {
    return (config.flags & flags) != 0;
  }

  bool train() const {
    return has(AIGPU_LM_D_INPUT | AIGPU_LM_D_WEIGHT | AIGPU_LM_D_BIAS);
  }

  bool parameters() const {
    return has(AIGPU_LM_D_WEIGHT | AIGPU_LM_D_BIAS);
  }

  Reduction reduction() const {
    return static_cast<Reduction>(config.reduction);
  }

  size_t losses() const {
    return reduction() == Reduction::rows ? config.rows : 1;
  }

  size_t input() const {
    return size_t(config.rows) * config.width;
  }

  size_t weights() const {
    return size_t(config.classes) * config.width;
  }

  size_t logits() const {
    return has(AIGPU_LM_LOGITS) ? size_t(config.rows) * config.classes : 0;
  }

  size_t chunk() const {
    if (config.chunk) {
      return config.chunk;
    }
    return kernels::minimum<size_t>(config.classes, 256);
  }

  size_t blocks() const {
    size_t size = chunk();
    return size && config.classes ? 1 + (config.classes - 1) / size : 0;
  }

  /// Bound the number of saved partial distributions per token.
  /// A segment owns at least one complete backward block.
  size_t segments() const {
    return kernels::minimum<size_t>(blocks(), 8);
  }

  size_t partials() const {
    return size_t(config.rows) * segments();
  }

  size_t derivatives() const {
    return train() ? size_t(config.rows) * chunk() : 0;
  }

  size_t accumulators() const {
    return has(AIGPU_LM_D_INPUT) && blocks() > 1 ? input() : 0;
  }

  Status block(size_t index, Slice& slice) const {
    if (index >= blocks()) {
      return Status::invalid_argument;
    }
    size_t start = index * chunk();
    slice = {start, start + kernels::minimum<size_t>(chunk(), config.classes - start)};
    return Status::ok;
  }

  Status segment(size_t index, Slice& slice) const {
    kernels::Interval indices;
    Status status = kernels::partition(blocks(), segments(), index, indices);
    if (status != Status::ok) {
      return status;
    }
    if (indices.begin == indices.end) {
      return Status::invalid_shape;
    }
    Slice last;
    status = block(indices.end - 1, last);
    if (status == Status::ok) {
      slice = {indices.begin * chunk(), last.end};
    }
    return status;
  }

  Status check() const {
    constexpr uint32_t supported = AIGPU_LM_BIAS | AIGPU_LM_SAMPLE_WEIGHTS | AIGPU_LM_CLASS_WEIGHTS
                                 | AIGPU_LM_LOGITS | AIGPU_LM_PREDICTION | AIGPU_LM_LOG_PARTITION
                                 | AIGPU_LM_D_INPUT | AIGPU_LM_D_WEIGHT | AIGPU_LM_D_BIAS;
    const auto& c = config;
    if (c.reserved || !objectives::valid(reduction()) || (c.flags & ~supported)) {
      return Status::unsupported;
    }
    if (!c.rows || !c.width || !c.classes || c.chunk > c.classes) {
      return Status::invalid_shape;
    }
    if (!kernels::finite(c.scale) || !kernels::finite(c.cap) || !kernels::finite(c.smoothing)
        || !kernels::finite(c.z_loss)) {
      return Status::nonfinite;
    }
    if (c.scale <= 0 || c.cap < 0 || c.z_loss < 0 || c.smoothing < 0 || c.smoothing > 1
        || (has(AIGPU_LM_D_BIAS) && !has(AIGPU_LM_BIAS))) {
      return Status::invalid_argument;
    }
    // A forward-only call never needs an address spanning rows*classes
    // unless the caller explicitly requests the logit matrix.
    size_t count;
    if (!kernels::checked_mul(c.rows, c.width, count)
        || !kernels::checked_mul(c.classes, c.width, count)
        || !kernels::checked_mul(c.rows, segments(), count)
        || (has(AIGPU_LM_LOGITS) && !kernels::checked_mul(c.rows, c.classes, count))
        || (train() && !kernels::checked_mul(c.rows, chunk(), count))) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

static_assert(sizeof(Shape) == 48 && sizeof(Config) == 48);
static_assert(sizeof(Sizes) == 96 && sizeof(Arrays) == 15 * sizeof(void*));
static_assert(sizeof(Summary) == 72 && alignof(Summary) <= 8);

} // namespace aigpu::dnn::lm
