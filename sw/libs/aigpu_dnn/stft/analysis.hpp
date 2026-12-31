// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "spectrum.hpp"

namespace aigpu::dnn::stft::detail {

class Analysis {
public:
  explicit Analysis(const Record& record)
      : r_(record), frequencies_(record) {}

  Analysis(const Record&&) = delete;

  Status run() const {
    for (size_t t = 0; t < r_.frames; ++t) {
      window(t);
      r_.denominator(t);
      Status status = frequencies_.forward(t, Output);
      if (status != Status::ok) {
        return status;
      }
      if (r_.model.gradients()) {
        frequencies_.inverse(t, Upstream);
        transpose(t);
      }
    }
    Status status = r_.empty_spectra(Output);
    if (status == Status::ok && r_.model.has(AIGPU_STFT_D_INPUT)) {
      status = input_gradient();
    }
    return status;
  }

private:
  const Record& r_;
  Frequencies frequencies_;

  void window(size_t time) const {
    r_.work.clear(0, r_.n);
    for (size_t i = 0; i < r_.config.window; ++i) {
      size_t at = r_.index(time, i);
      if (at != SIZE_MAX) {
        r_.work.set(r_.start + i, {r_.taper[i] * r_.source(at), 0});
      }
    }
  }

  // Extended samples all refer back to the filtered signal. Scatter
  // duplicates into a common sum before transposing preemphasis.
  void transpose(size_t time) const {
    for (size_t i = 0; i < r_.config.window; ++i) {
      size_t at = r_.index(time, i);
      if (at == SIZE_MAX) {
        continue;
      }
      double gradient = frequencies_.sample(i);
      if (r_.overlap.data) {
        r_.overlap.add(at, gradient * r_.taper[i]);
      }
      if (r_.window_gradient.data) {
        r_.window_gradient.add(i, gradient * r_.source(at));
      }
    }
  }

  Status input_gradient() const {
    for (size_t i = 0; i < r_.config.samples; ++i) {
      Total value = r_.overlap.total(i);
      if (r_.config.preemphasis && i+1 < r_.samples) {
        Total next = r_.overlap.total(i+1);
        value.add(-r_.config.preemphasis * next.high);
        value.add(-r_.config.preemphasis * next.low);
      }
      Status status = r_.data.write(DInput, r_.sample(i), value.value(), r_.counters);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::stft::detail
