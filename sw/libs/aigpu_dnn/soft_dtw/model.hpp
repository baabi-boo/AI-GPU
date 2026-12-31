// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../contrast/pair.hpp"

namespace aigpu::dnn::soft_dtw {

using Config = aigpu_soft_dtw_shape;
using Sizes = aigpu_soft_dtw_sizes;
using Arrays = aigpu_soft_dtw_arrays;
using ctc::volume;
using kernels::Interval;

enum Slot : size_t {
  Costs,
  Prefix,
  Suffix,
  Branches,
  LeftSums,
  RightSums,
  MetricSums,
  GapSums,
  GammaSums,
  Loss,
  Alignment,
  DLeft,
  DRight,
  DMetric,
  DGaps,
  DWeights,
  DGamma,
  Left,
  Right,
  Gamma,
  Metric,
  Gaps,
  Weights,
  Upstream,
  LeftLengths,
  RightLengths,
  Mask,
  SlotCount
};

struct alignas(8) Model : ctc::IndexedSchema<Loss, 8, 7, 3> {
  Config config{};

  bool has(uint32_t mask) const {
    return (config.flags & mask) != 0;
  }

  bool wants(uint32_t mask) const {
    return (config.gradients & mask) != 0;
  }

  bool reverse() const {
    return has(AIGPU_DTW_ALIGNMENT) || (config.gradients & ~uint32_t(AIGPU_DTW_D_WEIGHTS));
  }

  size_t losses() const {
    return config.reduction == AIGPU_DTW_ROWS ? config.batches : 1;
  }

  size_t cells() const {
    return volume(config.batches, config.left_frames, config.right_frames);
  }

  size_t count(size_t slot) const {
    size_t b = config.batches;
    size_t l = config.left_frames;
    size_t r = config.right_frames;
    size_t d = config.features;
    switch (slot) {
    case Costs:
      return volume(b, 3);
    case Prefix:
      return volume(b, r+1, 6);
    case Suffix:
      return reverse() ? volume(b, r+1, 4) : 0;
    case Branches:
      return reverse() ? volume(b, l, r, 4) : 0;
    case LeftSums:
      return wants(AIGPU_DTW_D_LEFT) ? volume(b, l, d, 2) : 0;
    case RightSums:
      return wants(AIGPU_DTW_D_RIGHT) ? volume(b, r, d, 2) : 0;
    case MetricSums:
      return wants(AIGPU_DTW_D_METRIC) ? volume(b, d, 2) : 0;
    case GapSums:
      return wants(AIGPU_DTW_D_GAPS) ? volume(b, 4) : 0;
    case GammaSums:
      return wants(AIGPU_DTW_D_GAMMA) ? volume(b, 2) : 0;
    case Loss:
      return losses();
    case Alignment:
      return has(AIGPU_DTW_ALIGNMENT) ? cells() : 0;
    case DLeft:
      return wants(AIGPU_DTW_D_LEFT) ? volume(b, l, d) : 0;
    case DRight:
      return wants(AIGPU_DTW_D_RIGHT) ? volume(b, r, d) : 0;
    case DMetric:
      return wants(AIGPU_DTW_D_METRIC) ? d : 0;
    case DGaps:
      return wants(AIGPU_DTW_D_GAPS) ? 2 : 0;
    case DWeights:
      return wants(AIGPU_DTW_D_WEIGHTS) ? b : 0;
    case DGamma:
    case Gamma:
      return slot == Gamma || wants(AIGPU_DTW_D_GAMMA) ? 1 : 0;
    case Left:
      return volume(b, l, d);
    case Right:
      return volume(b, r, d);
    case Metric:
      return has(AIGPU_DTW_METRIC) ? d : 0;
    case Gaps:
      return has(AIGPU_DTW_GAPS) ? 2 : 0;
    case Weights:
      return has(AIGPU_DTW_WEIGHTS) ? b : 0;
    case Upstream:
      return config.gradients ? losses() : 0;
    case LeftLengths:
    case RightLengths:
      return has(AIGPU_DTW_LENGTHS) ? b : 0;
    case Mask:
      return has(AIGPU_DTW_MASK) ? cells() : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.batches || !c.left_frames || !c.right_frames || !c.features) {
      return Status::invalid_shape;
    }
    if (c.reduction > AIGPU_DTW_MEAN || c.flags > 511 || c.gradients > 63) {
      return Status::unsupported;
    }
    if ((wants(AIGPU_DTW_D_METRIC) && !has(AIGPU_DTW_METRIC))
        || (wants(AIGPU_DTW_D_GAPS) && !has(AIGPU_DTW_GAPS))
        || (wants(AIGPU_DTW_D_WEIGHTS) && !has(AIGPU_DTW_WEIGHTS))) {
      return Status::invalid_argument;
    }
    size_t sum;
    if (!kernels::checked_add(c.left_frames, c.right_frames, sum) || cells() == SIZE_MAX) {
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

static_assert(Model::outputs == Loss && Model::inputs == Left
              && Model::controls == LeftLengths && Model::slots == SlotCount);
static_assert(sizeof(Model) == 32 && sizeof(Config) == 32 && sizeof(Sizes) == 96);
static_assert(sizeof(Data) == sizeof(Model)+Model::slots*16 && sizeof(Arrays) == 18*sizeof(void*));

} // namespace aigpu::dnn::soft_dtw
