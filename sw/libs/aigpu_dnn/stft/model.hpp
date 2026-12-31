// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "fourier.hpp"
#include "native.h"
#include "../ctc/model.hpp"

namespace aigpu::dnn::stft {

using Config = aigpu_stft_shape;
using Sizes = aigpu_stft_sizes;
using Arrays = aigpu_stft_arrays;
using ctc::volume;
using kernels::Interval;
using spectral::Transform;

enum Slot : size_t {
  Roots,
  Chirps,
  Kernel,
  Taper,
  Spectrum,
  Overlap,
  Energy,
  Sensitivity,
  WindowPartials,
  Output,
  DInput,
  DWindow,
  Envelope,
  Input,
  Coefficients,
  Upstream,
  Lengths,
  SlotCount
};

struct alignas(8) Model : ctc::IndexedSchema<Output, 4, 3, 1> {
  Config config{};

  bool has(uint32_t bits) const {
    return (config.flags & bits) != 0;
  }

  bool inverse() const {
    return has(AIGPU_STFT_INVERSE);
  }

  bool gradients() const {
    return has(AIGPU_STFT_D_INPUT | AIGPU_STFT_D_WINDOW);
  }

  size_t bins() const {
    return has(AIGPU_STFT_ONE_SIDED) ? config.fft / 2 + 1 : config.fft;
  }

  size_t start() const {
    return (config.fft - config.window) / 2;
  }

  size_t border() const {
    return has(AIGPU_STFT_CENTER) ? config.fft / 2 : 0;
  }

  /// Frame counts include the terminal frame if its last sample is
  /// exactly the end of the padded signal. Empty records have none.
  size_t frames(size_t samples) const {
    if (!samples || !config.hop) {
      return 0;
    }
    uint64_t length = uint64_t(samples) + 2 * border();
    if (length < config.fft) {
      return has(AIGPU_STFT_PAD_END) ? 1 : 0;
    }
    uint64_t extra = length - config.fft;
    uint64_t n = 1 + extra/config.hop + (has(AIGPU_STFT_PAD_END) && extra%config.hop);
    return n > SIZE_MAX ? SIZE_MAX : static_cast<size_t>(n);
  }

  size_t frames() const {
    return frames(config.samples);
  }

  size_t signal() const {
    return volume(config.batches, config.samples);
  }

  size_t spectrum() const {
    return volume(config.batches, frames(), bins(), 2);
  }

  size_t input() const {
    return inverse() ? spectrum() : signal();
  }

  size_t output() const {
    return inverse() ? signal() : spectrum();
  }

  Transform transform() const {
    Transform shape;
    Transform::describe(config.fft, shape);
    return shape;
  }

  double scale() const {
    if (has(AIGPU_STFT_UNITARY)) {
      return 1 / sqrt(double(config.fft));
    }
    return inverse() ? 1. / config.fft : 1.;
  }

  size_t count(size_t slot) const {
    const auto& c = config;
    switch (slot) {
    case Roots:
      return 2 * transform().roots();
    case Chirps:
      return 2 * transform().chirps();
    case Kernel:
      return 2 * transform().kernel();
    case Taper:
      return c.window;
    case Spectrum:
      return volume(c.batches, transform().extent, 2);
    case Overlap:
      return inverse() || has(AIGPU_STFT_D_INPUT) ? volume(c.batches, c.samples, 2) : 0;
    case Energy:
      return inverse() || has(AIGPU_STFT_ENVELOPE) ? volume(c.batches, c.samples, 2) : 0;
    case Sensitivity:
      return inverse() && gradients() ? signal() : 0;
    case WindowPartials:
      return has(AIGPU_STFT_D_WINDOW) ? volume(c.batches, c.window, 2) : 0;
    case Output:
      return output();
    case DInput:
      return has(AIGPU_STFT_D_INPUT) ? input() : 0;
    case DWindow:
      return has(AIGPU_STFT_D_WINDOW) ? c.window : 0;
    case Envelope:
      return has(AIGPU_STFT_ENVELOPE) ? signal() : 0;
    case Input:
      return input();
    case Coefficients:
      return c.mode == AIGPU_STFT_CUSTOM ? c.window : 0;
    case Upstream:
      return gradients() ? output() : 0;
    case Lengths:
      return has(AIGPU_STFT_LENGTHS) ? c.batches : 0;
    default:
      return 0;
    }
  }

  Status check() const {
    const auto& c = config;
    Transform shape;
    if (!c.batches || !c.samples || !c.hop || !c.window || c.window > c.fft
        || Transform::describe(c.fft, shape) != Status::ok || !frames()) {
      return Status::invalid_shape;
    }
    if (c.flags > 2047 || c.padding > AIGPU_STFT_CIRCULAR || c.mode > AIGPU_STFT_CUSTOM
        || c.reserved[0] || c.reserved[1]) {
      return Status::unsupported;
    }
    if (!kernels::finite(c.preemphasis) || !kernels::finite(c.minimum)) {
      return Status::nonfinite;
    }
    if (c.preemphasis < -1 || c.preemphasis > 1 || c.minimum < 0
        || (inverse() && c.padding != AIGPU_STFT_ZERO)
        || (!inverse() && (c.minimum || has(AIGPU_STFT_ALLOW_GAPS)))
        || (c.mode == AIGPU_STFT_CUSTOM && has(AIGPU_STFT_SYMMETRIC))
        || (c.mode != AIGPU_STFT_CUSTOM && has(AIGPU_STFT_D_WINDOW))) {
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

static_assert(Model::outputs == Output && Model::inputs == Input
              && Model::controls == Lengths && Model::slots == SlotCount);
static_assert(sizeof(Config) == 48 && sizeof(Model) == 48);
static_assert(sizeof(Data) == sizeof(Model) + Model::slots * 16);
static_assert(sizeof(Sizes) == 112 && sizeof(Arrays) == 8 * sizeof(void*));

} // namespace aigpu::dnn::stft
