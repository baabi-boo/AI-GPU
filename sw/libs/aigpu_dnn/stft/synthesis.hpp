// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "spectrum.hpp"

namespace aigpu::dnn::stft::detail {

class Synthesis {
public:
  explicit Synthesis(const Record& record)
      : r_(record), frequencies_(record) {}

  Synthesis(const Record&&) = delete;

  Status run() const {
    for (size_t t = 0; t < r_.frames; ++t) {
      frequencies_.inverse(t, Input);
      r_.denominator(t);
      accumulate(t);
    }
    Status status = reconstruct();
    if (status == Status::ok && r_.model.gradients()) {
      status = transpose();
    }
    return status;
  }

private:
  const Record& r_;
  Frequencies frequencies_;

  void accumulate(size_t time) const {
    for (size_t i = 0; i < r_.config.window; ++i) {
      size_t at = r_.index(time, i);
      if (at != SIZE_MAX) {
        r_.overlap.add(at, frequencies_.sample(i) * r_.taper[i]);
      }
    }
  }

  // A gap splits the recurrence into independent segments. Distinguish
  // this from padding, where missing coverage is always legal.
  Status reconstruct() const {
    Total previous;
    for (size_t i = 0; i < r_.config.samples; ++i) {
      double denominator = r_.energy.get(i);
      if (i < r_.samples && denominator > r_.config.minimum) {
        Total filtered = r_.overlap.total(i);
        Total next;
        next.add(filtered.high / denominator);
        next.add(filtered.low / denominator);
        next.add(r_.config.preemphasis * previous.high);
        next.add(r_.config.preemphasis * previous.low);
        previous = next;
      } else if (i < r_.samples && !r_.model.has(AIGPU_STFT_ALLOW_GAPS)) {
        return Status::rejected;
      } else {
        previous = {};
      }
      Status status = r_.data.write(Output, r_.sample(i), previous.value(), r_.counters);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status transpose() const {
    auto upstream = r_.data.source(Upstream);
    Total suffix;
    for (size_t i = r_.samples; i; --i) {
      size_t at = i-1;
      double denominator = r_.energy.get(at);
      if (denominator > r_.config.minimum) {
        Total next;
        next.add(upstream[r_.sample(at)]);
        next.add(r_.config.preemphasis * suffix.high);
        next.add(r_.config.preemphasis * suffix.low);
        suffix = next;
        r_.backward[at] = next.value() / denominator;
      } else {
        suffix = {};
        r_.backward[at] = 0;
      }
    }
    for (size_t t = 0; t < r_.frames; ++t) {
      if (r_.window_gradient.data) {
        // Recompute this frame to avoid a full batch-by-frame FFT tape.
        frequencies_.inverse(t, Input);
        window_gradient(t);
      }
      if (r_.model.has(AIGPU_STFT_D_INPUT)) {
        Status status = spectrum_gradient(t);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return r_.model.has(AIGPU_STFT_D_INPUT) ? r_.empty_spectra(DInput) : Status::ok;
  }

  void window_gradient(size_t time) const {
    for (size_t i = 0; i < r_.config.window; ++i) {
      size_t at = r_.index(time, i);
      if (at == SIZE_MAX || !r_.backward[at]) {
        continue;
      }
      double a = r_.overlap.get(at);
      double energy = r_.energy.get(at);
      // Quotient rule. The numerator involves the synthesis window
      // once and the energy denominator involves it twice.
      double delta = fma(-2*r_.taper[i], a / energy, frequencies_.sample(i));
      r_.window_gradient.add(i, r_.backward[at] * delta);
    }
  }

  Status spectrum_gradient(size_t time) const {
    r_.work.clear(0, r_.n);
    for (size_t i = 0; i < r_.config.window; ++i) {
      size_t at = r_.index(time, i);
      if (at != SIZE_MAX) {
        r_.work.set(r_.start + i, {r_.backward[at] * r_.taper[i], 0});
      }
    }
    return frequencies_.forward(time, DInput);
  }
};

} // namespace aigpu::dnn::stft::detail
