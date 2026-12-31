// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../ctc/model.hpp"

namespace aigpu::dnn::pcen {

using Config = aigpu_pcen_shape;
using Sizes = aigpu_pcen_sizes;
using Arrays = aigpu_pcen_arrays;
using ctc::volume;
using kernels::Interval;

enum Slot : size_t {
  Checkpoints,
  Replay,
  Current,
  Candidates,
  Suffix,
  InitialSums,
  RowSums,
  ParameterSums,
  Result,
  Final,
  Trace,
  DInput,
  DReference,
  DInitial,
  DSmoothing,
  DStrength,
  DBias,
  DExponent,
  DEpsilon,
  Input,
  Reference,
  Initial,
  Smoothing,
  Strength,
  Bias,
  Exponent,
  Epsilon,
  Upstream,
  FinalUpstream,
  Lengths,
  Reset,
  SlotCount
};

struct alignas(8) Model : ctc::IndexedSchema<Result, 11, 10, 2> {
  Config config{};

  bool has(uint32_t mask) const {
    return (config.flags & mask) != 0;
  }

  bool wants(uint32_t mask) const {
    return (config.gradients & mask) != 0;
  }

  bool gradients() const {
    return config.gradients != 0;
  }

  size_t parameters() const {
    size_t count = 0;
    for (size_t i = Smoothing; i <= Epsilon; ++i) {
      count += wants(1u << (i-Input));
    }
    return count;
  }

  size_t checkpoints() const {
    return config.stride ? kernels::ceil_div(config.frames, config.stride) : 0;
  }

  size_t count(size_t slot) const {
    size_t b = config.batches;
    size_t c = config.channels;
    size_t t = config.frames;
    if (slot >= DInput && slot <= DEpsilon) {
      return wants(1u << (slot-DInput)) ? count(Input+slot-DInput) : 0;
    }
    if (slot >= Smoothing && slot <= Epsilon) {
      return (config.shared & (1u << (slot-Input))) ? 1 : c;
    }
    switch (slot) {
    case Checkpoints:
      return volume(b, checkpoints(), c, 2);
    case Replay:
      return config.stride > 1 ? volume(b, config.stride, c, 2) : 0;
    case Current:
      return volume(b, c, 2);
    case Candidates:
      return config.radius ? volume(b, c) : 0;
    case Suffix:
      return gradients() ? volume(b, c, 2) : 0;
    case InitialSums:
      return wants(AIGPU_PCEN_STATE) ? volume(b, c, 2) : 0;
    case RowSums:
      return wants(AIGPU_PCEN_INPUT | AIGPU_PCEN_REF) ? volume(b, c, 2) : 0;
    case ParameterSums:
      return volume(b, c, parameters(), 2);
    case Result:
    case Input:
      return volume(b, t, c);
    case Final:
      return volume(b, c);
    case Trace:
      return has(AIGPU_PCEN_TRACE) ? volume(b, t, c) : 0;
    case Reference:
      return has(AIGPU_PCEN_REFERENCE) ? volume(b, t, c) : 0;
    case Initial:
      return has(AIGPU_PCEN_INITIAL) ? volume(b, c) : 0;
    case Upstream:
      return gradients() ? volume(b, t, c) : 0;
    case FinalUpstream:
      return has(AIGPU_PCEN_FINAL_SEED) ? volume(b, c) : 0;
    case Lengths:
      return has(AIGPU_PCEN_LENGTHS) ? b : 0;
    case Reset:
      return has(AIGPU_PCEN_RESET) ? volume(b, t) : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.batches || !c.frames || !c.channels) {
      return Status::invalid_shape;
    }
    if (c.flags > 127 || c.gradients > 255 || (c.shared & ~uint32_t(248))) {
      return Status::unsupported;
    }
    if (c.stride > c.frames || bool(c.stride) != gradients()
        || (has(AIGPU_PCEN_PRIME) && has(AIGPU_PCEN_INITIAL))
        || (has(AIGPU_PCEN_FINAL_SEED) && !gradients())
        || (wants(AIGPU_PCEN_REF) && !has(AIGPU_PCEN_REFERENCE))
        || (wants(AIGPU_PCEN_STATE) && !has(AIGPU_PCEN_INITIAL))) {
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

static_assert(Model::outputs == Result && Model::inputs == Input
              && Model::controls == Lengths && Model::slots == SlotCount);
static_assert(sizeof(Config) == 32 && sizeof(Model) == 32);
static_assert(sizeof(Data) == sizeof(Model) + Model::slots*16);
static_assert(sizeof(Sizes) == 96 && sizeof(Arrays) == 23 * sizeof(void*));

} // namespace aigpu::dnn::pcen
