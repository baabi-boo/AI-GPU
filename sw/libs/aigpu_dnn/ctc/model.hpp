// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../batch/frame.hpp"

namespace aigpu::dnn::ctc {

using Config = aigpu_ctc_shape;
using Arrays = aigpu_ctc_arrays;
using Sizes = aigpu_ctc_sizes;
using kernels::Interval;

enum Slot : size_t {
  Likelihood,
  Normalizers,
  Checkpoints,
  Alpha,
  Beta,
  Branch,
  BiasPartials,
  Loss,
  Posterior,
  ScoreGradient,
  WeightGradient,
  BiasGradient,
  Scores,
  Weights,
  Bias,
  Upstream,
  Targets,
  InputLengths,
  TargetLengths,
  First,
  Stop,
  SlotCount
};

/// Keep the invalid count distinct from zero (an omitted plane).
/// All elements in these models are at least four bytes.
inline size_t volume(size_t a, size_t b, size_t c = 1, size_t d = 1) {
  size_t product;
  if (!kernels::checked_mul(a, b, product)
      || !kernels::checked_mul(product, c, product)
      || !kernels::checked_mul(product, d, product)) {
    return SIZE_MAX;
  }
  return product;
}

template <size_t Work, size_t Results, size_t Inputs, size_t Indices>
struct IndexedSchema : batch::Schema<Work, Results, Inputs, Indices> {
  using Base = batch::Schema<Work, Results, Inputs, Indices>;

  static constexpr size_t width(size_t slot) {
    return slot >= Base::controls ? sizeof(uint32_t) : Base::width(slot);
  }
};

inline Status score_options(uint32_t kind, bool bias, float scale, float cap) {
  if (kind > AIGPU_CTC_PROJECTED) {
    return Status::unsupported;
  }
  if (!kernels::finite(scale) || !kernels::finite(cap)) {
    return Status::nonfinite;
  }
  if (scale <= 0 || cap < 0 || (kind != AIGPU_CTC_LOGITS && (bias || scale != 1 || cap))) {
    return Status::invalid_argument;
  }
  return Status::ok;
}

struct alignas(8) Model : IndexedSchema<Loss, 5, 4, 5> {
  Config config{};

  bool has(uint32_t options) const {
    return (config.flags & options) != 0;
  }

  bool reverse() const {
    return has(AIGPU_CTC_POSTERIOR | AIGPU_CTC_D_SCORES | AIGPU_CTC_D_BIAS);
  }

  bool gradients() const {
    return has(AIGPU_CTC_D_SCORES | AIGPU_CTC_D_WEIGHTS | AIGPU_CTC_D_BIAS);
  }

  size_t states() const {
    return size_t(config.targets) * 2 + 1;
  }

  size_t checkpoints() const {
    return config.stride ? kernels::ceil_div(config.tokens, config.stride) : 0;
  }

  size_t rolling() const {
    // Two alternating rows during the forward scan. In the
    // pullback, hold one chunk of replayed rows in the same space.
    return config.stride > 3 ? config.stride - 1 : 2;
  }

  size_t losses() const {
    return config.reduction == AIGPU_CTC_ROWS ? config.batches : 1;
  }

  size_t count(size_t index) const {
    size_t b = config.batches;
    size_t c = config.classes;
    size_t t = config.tokens;
    switch (index) {
    case Likelihood:
      return volume(b, 2);
    case Normalizers:
      return reverse() && config.kind == AIGPU_CTC_LOGITS ? volume(b, t, 4) : 0;
    case Checkpoints:
      return reverse() ? volume(b, checkpoints(), states(), 2) : 0;
    case Alpha:
      return volume(b, rolling(), states(), 2);
    case Beta:
      return reverse() ? volume(b, states(), 4) : 0;
    case Branch:
      return reverse() ? volume(b, c, 2) : 0;
    case BiasPartials:
      return has(AIGPU_CTC_D_BIAS) ? volume(b, c, 2) : 0;
    case Loss:
      return losses();
    case Posterior:
      return has(AIGPU_CTC_POSTERIOR) ? volume(b, t, c) : 0;
    case ScoreGradient:
      return has(AIGPU_CTC_D_SCORES) ? volume(b, t, c) : 0;
    case WeightGradient:
      return has(AIGPU_CTC_D_WEIGHTS) ? b : 0;
    case BiasGradient:
      return has(AIGPU_CTC_D_BIAS) ? c : 0;
    case Scores:
      return volume(b, t, c);
    case Weights:
      return has(AIGPU_CTC_WEIGHTS) ? b : 0;
    case Bias:
      return has(AIGPU_CTC_BIAS) ? c : 0;
    case Upstream:
      return gradients() ? losses() : 0;
    case Targets:
      return volume(b, config.targets);
    case InputLengths:
    case TargetLengths:
      return b;
    case First:
    case Stop:
      return has(AIGPU_CTC_WINDOWS) ? volume(b, config.targets) : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.batches || !c.tokens || !c.classes || c.blank >= c.classes) {
      return Status::invalid_shape;
    }
    if (c.reserved || c.reduction > AIGPU_CTC_BATCH_MEAN || c.flags > 255) {
      return Status::unsupported;
    }
    if (c.stride > c.tokens || (c.stride != 0) != reverse()
        || (has(AIGPU_CTC_D_BIAS) && !has(AIGPU_CTC_BIAS))
        || (has(AIGPU_CTC_D_WEIGHTS) && !has(AIGPU_CTC_WEIGHTS))) {
      return Status::invalid_argument;
    }
    Status status = score_options(c.kind, has(AIGPU_CTC_BIAS), c.scale, c.cap);
    if (status != Status::ok) {
      return status;
    }
    size_t n;
    if (!kernels::checked_mul(c.targets, 2, n) || !kernels::checked_add(n, 1, n)) {
      return Status::overflow;
    }
    for (size_t i = 0; i < slots; ++i) {
      if (count(i) == SIZE_MAX) {
        return Status::overflow;
      }
    }
    return Status::ok;
  }
};

using Data = batch::Frame<Model>;
using Plan = batch::Layout<Model>;

static_assert(Model::outputs == Loss && Model::inputs == Scores
              && Model::controls == Targets && Model::slots == SlotCount);
static_assert(sizeof(Config) == 48 && sizeof(Model) == 48);
static_assert(sizeof(Data) == sizeof(Model) + 16 * Model::slots);
static_assert(sizeof(Sizes) == 96 && sizeof(Arrays) == 14 * sizeof(void*));

} // namespace aigpu::dnn::ctc
