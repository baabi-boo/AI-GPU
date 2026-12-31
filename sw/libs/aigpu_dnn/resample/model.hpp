// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../ctc/model.hpp"

namespace aigpu::dnn::resample {

using Config = aigpu_resample_shape;
using Sizes = aigpu_resample_sizes;
using Arrays = aigpu_resample_arrays;
using ctc::volume;
using kernels::Interval;

/// Reduce both rates once. A center is represented by an integer
/// source index and a remainder measured in units of 1/up.
struct Grid {
  static constexpr size_t limit = 1u << 20;
  size_t up = 0;
  size_t down = 0;
  size_t radius = 0;
  size_t taps = 0;
  size_t first = 0;
  size_t count = 0;
  size_t phases = 0;
  int64_t left = 0;
  double base = 0;
  double cutoff = 0;

  uint64_t outputs(uint32_t samples) const {
    uint64_t wide = uint64_t(samples) * up;
    return wide/down + (wide%down != 0);
  }

  size_t active(uint32_t samples) const {
    uint64_t total = outputs(samples);
    if (total <= first) {
      return 0;
    }
    return total - first < count ? static_cast<size_t>(total - first) : count;
  }

  struct Center {
    int64_t source;
    uint32_t remainder;
  };

  Center center(size_t index) const {
    // For a selected index k, k*down < samples*up. Both factors
    // on the right fit in 32 bits, even for a very late output crop.
    uint64_t numerator = uint64_t(first + index) * down;
    return {static_cast<int64_t>(numerator/up), static_cast<uint32_t>(numerator%up)};
  }

  static Status describe(const Config& c, Grid& result) {
    if (!c.samples || !c.source_rate || !c.target_rate || !c.lobes) {
      return Status::invalid_shape;
    }
    if (!(c.rolloff > 0 && c.rolloff <= 1)) {
      return Status::invalid_argument;
    }
    uint32_t a = c.source_rate;
    uint32_t b = c.target_rate;
    while (b) {
      uint32_t temp = a%b;
      a = b;
      b = temp;
    }
    Grid g;
    g.up = c.target_rate/a;
    g.down = c.source_rate/a;
    g.base = g.up < g.down ? double(g.up)/g.down : 1;
    g.cutoff = g.base * c.rolloff;
    // Compare the exact integer cross products near each support
    // boundary. The computed quotient can round to an integer from
    // either side, including exactly at the admissible limit.
    if (c.lobes > limit) {
      return Status::unsupported;
    }
    double edge = double(c.lobes) * kernels::maximum(g.up, g.down);
    double quotient = double(c.lobes) / g.cutoff;
    if (quotient > limit + 1.) {
      return Status::unsupported;
    }
    size_t whole = static_cast<size_t>(quotient);
    if (fma(double(c.rolloff), double(whole)*g.up, -edge) < 0) {
      ++whole;
    }
    if (whole > limit) {
      return Status::unsupported;
    }
    g.radius = whole;
    size_t extra = (c.flags & AIGPU_RESAMPLE_DELAYS) != 0;
    g.left = 1 - int64_t(g.radius + extra);
    g.taps = 2 * (g.radius + extra);
    uint64_t total = g.outputs(c.samples);
    if (c.first >= total || c.count > total - c.first || (c.first && !c.count)) {
      return Status::invalid_shape;
    }
    uint64_t count = c.count ? c.count : total;
    if (c.first > SIZE_MAX || count > SIZE_MAX - c.first) {
      return Status::overflow;
    }
    g.first = static_cast<size_t>(c.first);
    g.count = static_cast<size_t>(count);
    g.phases = kernels::minimum(g.up, g.count);
    result = g;
    return Status::ok;
  }
};

enum Slot : size_t {
  Coefficients,
  InputSums,
  PartialsSlot,
  Result,
  DInput,
  DDelays,
  DRolloff,
  DBeta,
  Input,
  Delays,
  Upstream,
  Lengths,
  SlotCount
};

struct alignas(8) Model : ctc::IndexedSchema<Result, 5, 3, 1> {
  Config config{};

  bool has(uint32_t bits) const {
    return (config.flags & bits) != 0;
  }

  bool gradients() const {
    return has(AIGPU_RESAMPLE_D_INPUT | AIGPU_RESAMPLE_D_DELAYS
               | AIGPU_RESAMPLE_D_ROLLOFF | AIGPU_RESAMPLE_D_BETA);
  }

  size_t parameters() const {
    return size_t(has(AIGPU_RESAMPLE_D_DELAYS)) + has(AIGPU_RESAMPLE_D_ROLLOFF)
         + has(AIGPU_RESAMPLE_D_BETA);
  }

  Grid grid() const {
    Grid g;
    Grid::describe(config, g);
    return g;
  }

  size_t channels() const {
    return volume(config.batches, config.channels);
  }

  size_t tables() const {
    if (!has(AIGPU_RESAMPLE_TABLE)) {
      return 0;
    }
    return has(AIGPU_RESAMPLE_DELAYS) ? config.batches : 1;
  }

  size_t count(size_t slot) const {
    const auto& c = config;
    switch (slot) {
    case Coefficients:
      return volume(tables(), grid().phases, grid().taps, 1 + parameters());
    case InputSums:
      return has(AIGPU_RESAMPLE_D_INPUT) ? volume(channels(), c.samples, 2) : 0;
    case PartialsSlot:
      return volume(channels(), parameters(), 2);
    case Result:
      return volume(channels(), grid().count);
    case DInput:
      return has(AIGPU_RESAMPLE_D_INPUT) ? volume(channels(), c.samples) : 0;
    case DDelays:
      return has(AIGPU_RESAMPLE_D_DELAYS) ? c.batches : 0;
    case DRolloff:
      return has(AIGPU_RESAMPLE_D_ROLLOFF);
    case DBeta:
      return has(AIGPU_RESAMPLE_D_BETA);
    case Input:
      return volume(channels(), c.samples);
    case Delays:
      return has(AIGPU_RESAMPLE_DELAYS) ? c.batches : 0;
    case Upstream:
      return gradients() ? count(Result) : 0;
    case Lengths:
      return has(AIGPU_RESAMPLE_LENGTHS) ? c.batches : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    if (!c.batches || !c.channels) {
      return Status::invalid_shape;
    }
    if (c.reserved[0] || c.reserved[1] || c.flags > 127 || c.window > AIGPU_RESAMPLE_BLACKMAN
        || c.padding > AIGPU_RESAMPLE_CIRCULAR || c.normalization > AIGPU_RESAMPLE_VALID) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.beta) || !kernels::finite(c.rolloff)) {
      return Status::nonfinite;
    }
    if (c.beta < 0 || c.beta > 64
        || (c.window != AIGPU_RESAMPLE_KAISER && (c.beta || has(AIGPU_RESAMPLE_D_BETA)))
        || (has(AIGPU_RESAMPLE_D_DELAYS) && !has(AIGPU_RESAMPLE_DELAYS))
        || (c.normalization == AIGPU_RESAMPLE_VALID && c.padding != AIGPU_RESAMPLE_ZERO)) {
      return Status::invalid_argument;
    }
    Grid shape;
    Status status = Grid::describe(c, shape);
    if (status != Status::ok) {
      return status;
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
static_assert(sizeof(Config) == 72 && sizeof(Model) == 72);
static_assert(sizeof(Data) == sizeof(Model) + Model::slots*16);
static_assert(sizeof(Sizes) == 128 && sizeof(Arrays) == 9 * sizeof(void*));

} // namespace aigpu::dnn::resample
