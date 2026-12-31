// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../ctc/model.hpp"

namespace aigpu::dnn::contrast {

using Config = aigpu_contrast_shape;
using Sizes = aigpu_contrast_sizes;
using Arrays = aigpu_contrast_arrays;
using ctc::volume;
using kernels::Interval;

enum Slot : size_t {
  Normalizers,
  Partitions,
  Factors,
  VectorSums,
  ScaleSums,
  MetricSums,
  Loss,
  Statistics,
  DLeft,
  DRight,
  DScale,
  DMetric,
  DLeftBias,
  DRightBias,
  DLeftWeight,
  DRightWeight,
  Left,
  Right,
  Scale,
  Metric,
  LeftBias,
  RightBias,
  LeftWeight,
  RightWeight,
  Upstream,
  LeftIds,
  RightIds,
  SlotCount
};

struct alignas(8) Model : ctc::IndexedSchema<Loss, 10, 9, 2> {
  Config config{};
  static constexpr size_t norm_words = 4;
  static constexpr size_t distribution_words = 7;
  static constexpr size_t row_words = 2*distribution_words + 2;
  static constexpr size_t diagnostics = 6;

  bool has(uint32_t bit) const {
    return (config.flags & bit) != 0;
  }

  bool wants(uint32_t bit) const {
    return (config.gradients & bit) != 0;
  }

  bool normalized() const {
    return config.similarity == AIGPU_CONTRAST_COSINE;
  }

  bool distance() const {
    return config.similarity == AIGPU_CONTRAST_DISTANCE;
  }

  bool reverse() const {
    return (config.gradients & 63) != 0;
  }

  size_t rows() const {
    return size_t(config.left_rows)+config.right_rows;
  }

  size_t pairs() const {
    return volume(config.left_rows, config.right_rows);
  }

  /// Allocate only the banks with requested embedding gradients.
  /// An incoming candidate derivative and outgoing query derivative
  /// share one accumulator per component.
  size_t vector_rows() const {
    size_t left = wants(AIGPU_CONTRAST_D_LEFT) ? config.left_rows : 0;
    return left + (wants(AIGPU_CONTRAST_D_RIGHT) ? config.right_rows : 0);
  }

  size_t count(size_t slot) const {
    size_t left = config.left_rows;
    size_t right = config.right_rows;
    size_t width = config.features;
    if (slot >= DLeft && slot <= DRightWeight) {
      return wants(1u << (slot-DLeft)) ? count(slot-DLeft+Left) : 0;
    }
    switch (slot) {
    case Normalizers:
      return normalized() ? volume(rows(), norm_words) : 0;
    case Partitions:
      return volume(rows(), row_words);
    case Factors:
      return config.gradients ? 2 : 0;
    case VectorSums:
      return volume(vector_rows(), width, 2);
    case ScaleSums:
      return wants(AIGPU_CONTRAST_D_SCALE) ? volume(rows(), 2) : 0;
    case MetricSums:
      return wants(AIGPU_CONTRAST_D_METRIC) ? volume(rows(), width, 2) : 0;
    case Loss:
    case Scale:
      return 1;
    case Statistics:
      return has(AIGPU_CONTRAST_STATS) ? volume(rows(), diagnostics) : 0;
    case Left:
      return volume(left, width);
    case Right:
      return volume(right, width);
    case Metric:
      return has(AIGPU_CONTRAST_METRIC) ? width : 0;
    case LeftBias:
      return has(AIGPU_CONTRAST_LEFT_BIAS) ? left : 0;
    case RightBias:
      return has(AIGPU_CONTRAST_RIGHT_BIAS) ? right : 0;
    case LeftWeight:
      return has(AIGPU_CONTRAST_LEFT_WEIGHT) ? left : 0;
    case RightWeight:
      return has(AIGPU_CONTRAST_RIGHT_WEIGHT) ? right : 0;
    case Upstream:
      return config.gradients ? 1 : 0;
    case LeftIds:
      return has(AIGPU_CONTRAST_IDS) ? left : 0;
    case RightIds:
      return has(AIGPU_CONTRAST_IDS) ? right : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.left_rows || !c.right_rows || !c.features
        || (!has(AIGPU_CONTRAST_IDS) && c.left_rows != c.right_rows)) {
      return Status::invalid_shape;
    }
    if (c.similarity > AIGPU_CONTRAST_DISTANCE || c.flags > 1023 || c.gradients > 255
        || c.reserved || (has(AIGPU_CONTRAST_STATS)
        && (c.left_rows > (1u << 24) || c.right_rows > (1u << 24)))) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.left_factor) || !kernels::finite(c.right_factor)
        || !kernels::finite(c.smoothing) || !kernels::finite(c.margin)
        || !kernels::finite(c.epsilon)) {
      return Status::nonfinite;
    }
    if (c.left_factor < 0 || c.right_factor < 0 || !(c.left_factor || c.right_factor)
        || c.smoothing < 0 || c.smoothing > 1 || c.margin < 0
        || (normalized() ? c.epsilon <= 0 : c.epsilon != 0)) {
      return Status::invalid_argument;
    }
    size_t total;
    if (!kernels::checked_add(c.left_rows, c.right_rows, total) || pairs() == SIZE_MAX) {
      return Status::overflow;
    }
    for (size_t i = 0; i < slots; ++i) {
      size_t n = count(i);
      if (n == SIZE_MAX) {
        return Status::overflow;
      }
      if (i >= DLeft && i <= DRightWeight && !n && wants(1u << (i-DLeft))) {
        return Status::invalid_argument;
      }
    }
    return Status::ok;
  }
};

using Data = batch::Frame<Model>;
using Plan = batch::Layout<Model>;

static_assert(Model::outputs == Loss && Model::inputs == Left
              && Model::controls == LeftIds && Model::slots == SlotCount);
static_assert(sizeof(Model) == 48 && sizeof(Config) == 48);
static_assert(sizeof(Data) == sizeof(Model) + 16*Model::slots);
static_assert(sizeof(Sizes) == 96 && sizeof(Arrays) == sizeof(void*)*21);

} // namespace aigpu::dnn::contrast
