// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "record.hpp"

namespace aigpu::dnn::stft::detail {

/// A one-sided synthesis input contains both halves of a Hermitian
/// pair implicitly. A one-sided analysis output has only one independent
/// cotangent per reported bin. The factor of two belongs to synthesis
/// and its adjoint alone.
class Frequencies {
public:
  explicit Frequencies(const Record& record)
      : r_(record), one_(record.model.has(AIGPU_STFT_ONE_SIDED)) {}

  Frequencies(const Record&&) = delete;

  void inverse(size_t time, size_t source) const {
    auto bins = r_.data.source(source);
    auto at = [&](size_t k) -> Complex {
      size_t base = r_.spectrum(time, k);
      return {bins[base], bins[base + 1]};
    };
    // Only the real part survives. Folding the full input before
    // transformation removes any skew-Hermitian component exactly.
    r_.work.set(0, {at(0).real, 0});
    for (size_t k = 1; k <= r_.n/2; ++k) {
      Complex value = at(k);
      size_t other = r_.n-k;
      if (other == k) {
        value.imag = 0;
      } else {
        if (!one_) {
          value = value.plus(at(other).conjugate());
        } else if (r_.model.inverse()) {
          value = value.scale(2);
        }
        r_.work.set(other, {});
      }
      r_.work.set(k, value);
    }
    r_.transform.apply(r_.work, true);
  }

  double sample(size_t tap) const {
    return r_.work.get(r_.start + tap).real * r_.scale;
  }

  Status forward(size_t time, size_t slot) const {
    // The real endpoint bins admit exact compensated scalar sums.
    // For the other bins, a constant shift has no mathematical effect.
    // Removing the first sample keeps a large baseline from leaking
    // into small non-DC coefficients in the chirp convolution.
    Total dc;
    Total nyquist;
    double baseline = r_.transform.shape.convolution() ? r_.work.get(0).real : 0;
    for (size_t i = 0; i < r_.n; ++i) {
      double value = r_.work.get(i).real;
      dc.add(value);
      if (!(r_.n % 2)) {
        nyquist.add((i%2) ? -value : value);
      }
      if (baseline) {
        r_.work.set(i, {value - baseline, 0});
      }
    }
    r_.transform.apply(r_.work, false);
    r_.work.set(0, {dc.value(), 0});
    if (!(r_.n % 2)) {
      r_.work.set(r_.n / 2, {nyquist.value(), 0});
    }
    for (size_t k = 0; k < r_.width; ++k) {
      double scale = r_.scale;
      if (r_.model.inverse() && one_ && k && 2*k != r_.n) {
        scale *= 2;
      }
      auto z = k <= r_.n/2 ? r_.work.get(k) : r_.work.get(r_.n - k).conjugate();
      size_t index = r_.spectrum(time, k);
      Status status = r_.data.write(slot, index, scale * z.real, r_.counters);
      if (status == Status::ok) {
        status = r_.data.write(slot, index + 1, scale * z.imag, r_.counters);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  const Record& r_;
  bool one_;
};

} // namespace aigpu::dnn::stft::detail
