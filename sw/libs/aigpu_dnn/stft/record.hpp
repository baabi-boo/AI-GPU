// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "window.hpp"

namespace aigpu::dnn::stft::detail {

struct Accumulator {
  double* data;
  size_t extent;

  void reset() const {
    for (size_t i = 0; i < 2*extent; ++i) {
      data[i] = 0;
    }
  }

  Total total(size_t index) const {
    return {data[2*index], data[2*index+1]};
  }

  double get(size_t index) const {
    return total(index).value();
  }

  void add(size_t index, double value) const {
    auto t = total(index);
    t.add(value);
    data[2*index] = t.high;
    data[2*index+1] = t.low;
  }
};

/// A sequence owns its work vector for the entire transform pass.
/// Only the twiddles, convolution filter and analysis window are shared.
class Record {
public:
  Record(const Data& frame, size_t index, Metrics& metrics)
      : data(frame), model(frame.model), config(model.config), batch(index), counters(metrics),
        transform(fourier(frame)), scale(model.scale()), taper(frame.temporary(Taper).data),
        n(config.fft), width(model.bins()), start(model.start()) {}

  Record(const Data&&, size_t, Metrics&) = delete;

  Status open() {
    if (batch >= config.batches) {
      return Status::invalid_argument;
    }
    auto lengths = data.planes[Lengths].as<const uint32_t>();
    samples = lengths.data ? lengths[batch] : config.samples;
    if (samples > config.samples) {
      return Status::malformed;
    }
    frames = model.frames(samples);
    work = {slab(Spectrum)};
    overlap = sums(Overlap);
    energy = sums(Energy);
    window_gradient = sums(WindowPartials);
    backward = slab(Sensitivity);
    overlap.reset();
    energy.reset();
    window_gradient.reset();
    return Status::ok;
  }

  size_t sample(size_t index) const {
    return batch * config.samples + index;
  }

  size_t spectrum(size_t time, size_t bin) const {
    return 2 * ((batch * model.frames() + time) * width + bin);
  }

  int64_t offset(size_t time, size_t tap) const {
    return int64_t(time) * config.hop + int64_t(start + tap) - int64_t(model.border());
  }

  size_t index(size_t time, size_t tap) const {
    return extend(config.padding, samples, offset(time, tap));
  }

  double source(size_t at) const {
    auto input = data.source(Input);
    double x = input[sample(at)];
    if (at && config.preemphasis) {
      x -= double(config.preemphasis) * input[sample(at - 1)];
    }
    return x;
  }

  /// Only the uncropped portions of the windows contribute to the
  /// synthesis denominator, regardless of the analysis padding mode.
  void denominator(size_t time) const {
    if (energy.data) {
      for (size_t i = 0; i < config.window; ++i) {
        int64_t at = offset(time, i);
        if (at >= 0 && uint64_t(at) < samples) {
          energy.add(static_cast<size_t>(at), taper[i] * taper[i]);
        }
      }
    }
  }

  Status publish_energy() const {
    if (!model.has(AIGPU_STFT_ENVELOPE)) {
      return Status::ok;
    }
    for (size_t i = 0; i < config.samples; ++i) {
      Status status = data.write(Envelope, sample(i), energy.get(i), counters);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status empty_spectra(size_t slot) const {
    size_t end = spectrum(model.frames(), 0);
    for (size_t at = spectrum(frames, 0); at < end; ++at) {
      Status status = data.write(slot, at, 0, counters);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  const Data& data;
  const Model& model;
  const Config& config;
  size_t batch;
  Metrics& counters;
  Fourier transform;
  double scale;
  const double* taper;
  size_t n;
  size_t width;
  size_t start;
  size_t samples = 0;
  size_t frames = 0;
  Vector work;
  Accumulator overlap{};
  Accumulator energy{};
  Accumulator window_gradient{};
  double* backward = nullptr;

private:
  double* slab(size_t slot) const {
    auto values = data.temporary(slot);
    return values.data ? values.data + batch * (values.size / config.batches) : nullptr;
  }

  Accumulator sums(size_t slot) const {
    return {slab(slot), data.planes[slot].bytes / sizeof(double) / config.batches / 2};
  }
};

} // namespace aigpu::dnn::stft::detail
