// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../ctc/model.hpp"

namespace aigpu::dnn::mel {

using Config = aigpu_mel_shape;
using Sizes = aigpu_mel_sizes;
using Arrays = aigpu_mel_arrays;
using ctc::volume;
using kernels::Interval;

enum Slot : size_t {
  Intervals,
  Projection,
  Energies,
  BinSums,
  Static,
  First,
  Adjoint,
  Pooled,
  SavedPower,
  Result,
  DInput,
  DFilter,
  Bank,
  Input,
  Filter,
  Upstream,
  Lengths,
  SlotCount
};

struct alignas(8) Model : ctc::IndexedSchema<Result, 4, 3, 1> {
  Config config{};

  bool has(uint32_t bits) const {
    return (config.flags & bits) != 0;
  }

  bool custom() const {
    return config.mode == AIGPU_MEL_CUSTOM;
  }

  bool gradients() const {
    return has(AIGPU_MEL_D_INPUT | AIGPU_MEL_D_FILTER);
  }

  size_t bins() const {
    return config.fft / 2 + 1;
  }

  size_t channels() const {
    return config.cepstra ? config.cepstra : config.bands;
  }

  size_t components() const {
    return has(AIGPU_MEL_COMPLEX) ? 2 : 1;
  }

  size_t count(size_t slot) const {
    const auto& c = config;
    size_t b = c.batches;
    size_t t = c.frames;
    size_t m = c.bands;
    switch (slot) {
    case Intervals:
      return custom() ? 0 : volume(bins(), 3);
    case Projection:
      return volume(m, c.cepstra);
    case Energies:
      return volume(b, t, m);
    case BinSums:
      return volume(b, m, 2);
    case Static:
      return c.order ? volume(b, t, channels()) : 0;
    case First:
      return c.order > 1 ? volume(b, t, channels()) : 0;
    case Adjoint:
      return gradients() ? volume(b, t, m) : 0;
    case Pooled:
      return gradients() && c.order ? volume(b, t, channels(), 2) : 0;
    case SavedPower:
      return has(AIGPU_MEL_D_FILTER) ? volume(b, t, bins()) : 0;
    case Result:
      return volume(b, t, c.order + 1, channels());
    case DInput:
      return has(AIGPU_MEL_D_INPUT) ? volume(b, t, bins(), components()) : 0;
    case DFilter:
      return has(AIGPU_MEL_D_FILTER) ? volume(m, bins()) : 0;
    case Bank:
      return has(AIGPU_MEL_RETURN_BANK) ? volume(m, bins()) : 0;
    case Input:
      return volume(b, t, bins(), components());
    case Filter:
      return custom() ? volume(m, bins()) : 0;
    case Upstream:
      return gradients() ? count(Result) : 0;
    case Lengths:
      return has(AIGPU_MEL_LENGTHS) ? b : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.batches || !c.frames || !c.bands || !c.fft || c.cepstra > c.bands) {
      return Status::invalid_shape;
    }
    if (c.reserved || c.flags > 255 || c.mode > AIGPU_MEL_CUSTOM
        || c.compression > AIGPU_MEL_LOG1P || c.order > 2 || c.radius > 64) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.sample_rate) || !kernels::finite(c.low) || !kernels::finite(c.high)
        || !kernels::finite(c.power) || !kernels::finite(c.minimum) || !kernels::finite(c.top)
        || !kernels::finite(c.gain) || !kernels::finite(c.bias) || !kernels::finite(c.lifter)) {
      return Status::nonfinite;
    }
    if (custom()) {
      if (c.sample_rate || c.low || c.high || has(AIGPU_MEL_AREA)) {
        return Status::invalid_argument;
      }
    } else if (has(AIGPU_MEL_D_FILTER) || c.low < 0 || c.low >= c.high
               || c.high > .5 * c.sample_rate) {
      return Status::invalid_argument;
    }
    bool floor = c.compression != AIGPU_MEL_IDENTITY && c.compression != AIGPU_MEL_LOG1P;
    if (c.power < 1 || c.power > 4 || c.top < 0 || (c.top && c.compression == AIGPU_MEL_IDENTITY)
        || (floor ? c.minimum <= 0 : c.minimum != 0) || bool(c.radius) != bool(c.order)
        || c.lifter < 0 || (!c.cepstra && (c.lifter || has(AIGPU_MEL_ORTHO)))) {
      return Status::invalid_argument;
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

inline Status length(const Data& data, size_t batch, size_t& result) {
  if (batch >= data.model.config.batches) {
    return Status::invalid_argument;
  }
  auto lengths = data.planes[Lengths].as<const uint32_t>();
  size_t frames = lengths.data ? lengths[batch] : data.model.config.frames;
  if (frames > data.model.config.frames) {
    return Status::malformed;
  }
  result = frames;
  return Status::ok;
}

static_assert(Model::outputs == Result && Model::inputs == Input
              && Model::controls == Lengths && Model::slots == SlotCount);
static_assert(sizeof(Config) == 80 && sizeof(Model) == 80);
static_assert(sizeof(Data) == sizeof(Model) + Model::slots * 16);
static_assert(sizeof(Sizes) == 112 && sizeof(Arrays) == 8 * sizeof(void*));

} // namespace aigpu::dnn::mel
