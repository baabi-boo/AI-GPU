// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::stft {

namespace detail {

using spectral::detail::Complex;
using spectral::detail::Fourier;
using spectral::detail::Vector;

inline Fourier fourier(const Data& data) {
  return {data.model.transform(), {data.temporary(Roots).data},
          {data.temporary(Chirps).data}, {data.temporary(Kernel).data}};
}

/// Distance from the closer endpoint keeps symmetric taps identical.
/// Express cosine windows as polynomials in sin^2(pi * i / period),
/// which retains small weights near either edge of a long frame.
inline double taper(uint32_t mode, size_t length, bool symmetric, size_t index) {
  if (length == 1 || mode == AIGPU_STFT_RECTANGULAR) {
    return 1;
  }
  size_t period = length - symmetric;
  size_t offset = kernels::minimum(index, period - index);
  double x = double(offset) / period;
  if (mode == AIGPU_STFT_BARTLETT) {
    return 2*x;
  }
  double z = sin(3.14159265358979323846 * x);
  double h = z*z;
  switch (mode) {
  case AIGPU_STFT_HANN:
    return h;
  case AIGPU_STFT_HAMMING:
    return .08 + .92*h;
  case AIGPU_STFT_BLACKMAN:
    return h * (.36 + .64*h);
  case AIGPU_STFT_BLACKMAN_HARRIS:
    // 0.35875 - 0.48829 cos(x) + 0.14128 cos(2x) - 0.01168 cos(3x).
    return .00006 + h * (.05658 + h * (.5696 + h * .37376));
  default:
    return 0;
  }
}

struct Prepare {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model&) {
    return 1;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval, Metrics&) {
    fourier(data).prepare();
    const Config& c = data.model.config;
    auto output = data.temporary(Taper);
    auto input = data.source(Coefficients);
    for (size_t i = 0; i < output.size; ++i) {
      output[i] = input.data ? input[i]
                             : taper(c.mode, c.window, data.model.has(AIGPU_STFT_SYMMETRIC), i);
    }
    return Status::ok;
  }
};

/// Map an integer coordinate to a valid sample, or to SIZE_MAX
/// for a zero. Reflection can cross the signal many times when a
/// padded frame is longer than its active record.
inline size_t extend(uint32_t padding, size_t length, int64_t coordinate) {
  if (!length) {
    return SIZE_MAX;
  }
  if (coordinate >= 0 && uint64_t(coordinate) < length) {
    return static_cast<size_t>(coordinate);
  }
  if (padding == AIGPU_STFT_ZERO) {
    return SIZE_MAX;
  }
  if (padding == AIGPU_STFT_BORDER || length == 1) {
    return coordinate < 0 ? 0 : length - 1;
  }
  int64_t period = padding == AIGPU_STFT_CIRCULAR ? int64_t(length) : 2*(int64_t(length)-1);
  int64_t n = coordinate % period;
  if (n < 0) {
    n += period;
  }
  return static_cast<size_t>(uint64_t(n) < length ? n : period-n);
}

} // namespace detail

using Prepare = batch::Pass<Model, detail::Prepare>;

} // namespace aigpu::dnn::stft
