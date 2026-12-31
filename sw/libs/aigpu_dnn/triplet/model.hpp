// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../contrast/adjoint.hpp"

namespace aigpu::dnn::triplet {

using Config = aigpu_triplet_shape;
using Sizes = aigpu_triplet_sizes;
using Arrays = aigpu_triplet_arrays;
using kernels::Interval;
using ctc::volume;

enum Slot : size_t {
  Normalizers,
  Selected,
  Multiplier,
  Boundaries,
  Cursor,
  Incidence,
  Components,
  Loss,
  Report,
  DInput,
  DMetric,
  DWeights,
  DMargin,
  Input,
  Margin,
  Metric,
  Weights,
  Upstream,
  Labels,
  Groups,
  Tuples,
  SlotCount
};

struct alignas(8) Model : ctc::IndexedSchema<Loss, 6, 5, 3> {
  Config config{};
  static constexpr size_t tuple_words = 8;

  bool mining() const {
    return config.mining != AIGPU_TRIPLET_EXPLICIT;
  }

  bool has(uint32_t bit) const {
    return (config.flags & bit) != 0;
  }

  bool wants(uint32_t bit) const {
    return (config.gradients & bit) != 0;
  }

  size_t count(size_t slot) const {
    size_t n = config.rows;
    size_t k = config.items;
    size_t d = config.features;
    switch (slot) {
    case Normalizers:
      return config.epsilon ? volume(n, 4) : 0;
    case Selected:
      return volume(k, tuple_words);
    case Multiplier:
      return config.gradients ? 1 : 0;
    case Boundaries:
      return wants(AIGPU_TRIPLET_D_INPUT) ? n+1 : 0;
    case Cursor:
      return wants(AIGPU_TRIPLET_D_INPUT) ? n : 0;
    case Incidence:
      return wants(AIGPU_TRIPLET_D_INPUT) ? volume(k, 3) : 0;
    case Components:
      return wants(AIGPU_TRIPLET_D_INPUT) ? volume(n, d, 2) : 0;
    case Loss:
      return 1;
    case Report:
      return has(AIGPU_TRIPLET_REPORT) ? volume(k, 8) : 0;
    case DInput:
      return wants(AIGPU_TRIPLET_D_INPUT) ? volume(n, d) : 0;
    case DMetric:
      return wants(AIGPU_TRIPLET_D_METRIC) ? d : 0;
    case DWeights:
      return wants(AIGPU_TRIPLET_D_WEIGHTS) ? k : 0;
    case DMargin:
      return wants(AIGPU_TRIPLET_D_MARGIN) ? count(Margin) : 0;
    case Input:
      return volume(n, d);
    case Margin:
      return has(AIGPU_TRIPLET_MARGINS) ? k : 1;
    case Metric:
      return has(AIGPU_TRIPLET_METRIC) ? d : 0;
    case Weights:
      return has(AIGPU_TRIPLET_WEIGHTS) ? k : 0;
    case Upstream:
      return config.gradients ? 1 : 0;
    case Labels:
      return mining() ? n : 0;
    case Groups:
      return has(AIGPU_TRIPLET_GROUPS) ? n : 0;
    case Tuples:
      return mining() ? 0 : volume(k, 3);
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.rows || !c.features || !c.items || (mining() && c.items != c.rows)) {
      return Status::invalid_shape;
    }
    if (c.distance > AIGPU_TRIPLET_MANHATTAN || c.mining > AIGPU_TRIPLET_SEMI_ONLY
        || c.flags > 127 || c.gradients > 15 || c.reduction > AIGPU_TRIPLET_ACTIVE_MEAN
        || (has(AIGPU_TRIPLET_REPORT) && c.rows > (1u << 24))) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.epsilon) || !kernels::finite(c.temperature)) {
      return Status::nonfinite;
    }
    if (c.epsilon < 0 || c.temperature < 0
        || (!mining() && has(AIGPU_TRIPLET_GROUPS | AIGPU_TRIPLET_STRICT))
        || (!has(AIGPU_TRIPLET_METRIC) && wants(AIGPU_TRIPLET_D_METRIC))
        || (!has(AIGPU_TRIPLET_WEIGHTS) && wants(AIGPU_TRIPLET_D_WEIGHTS))) {
      return Status::invalid_argument;
    }
    size_t end;
    if (!kernels::checked_add(c.rows, 1, end)) {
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

static_assert(Model::outputs == Loss && Model::inputs == Input
              && Model::controls == Labels && Model::slots == SlotCount);
static_assert(sizeof(Config) == 40 && sizeof(Model) == 40 && sizeof(Sizes) == 96);
static_assert(sizeof(Data) == sizeof(Model)+Model::slots*16 && sizeof(Arrays) == 14*sizeof(void*));

} // namespace aigpu::dnn::triplet
