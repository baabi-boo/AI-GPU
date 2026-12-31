// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "delta.hpp"
#include "nonlinear.hpp"
#include "projection.hpp"

namespace aigpu::dnn::mel::detail {

/// All feature frames of a sequence share its dynamic range. Keep
/// their compressed energies, and retain compression slopes in the
/// adjoint buffer until the transpose replaces them.
class Sequence {
public:
  Sequence(const Data& data, size_t batch, Metrics& metrics)
      : data_(data), model_(data.model), c_(model_.config), batch_(batch), metrics_(metrics),
        filters_(data), projection_(data), energy_(data.temporary(Energies).data),
        adjoint_(data.temporary(Adjoint).data), power_(data.temporary(SavedPower).data),
        sums_{data.temporary(BinSums).data + 2*batch*c_.bands} {}

  Sequence(const Data&&, size_t, Metrics&) = delete;

  Status run() {
    size_t frames;
    Status status = length(data_, batch_, frames);
    if (status != Status::ok) {
      return status;
    }
    Series series(data_, batch_, frames, metrics_);
    for (size_t t = 0; t < frames; ++t) {
      status = accumulate(row(t));
      if (status != Status::ok) {
        return status;
      }
    }
    status = publish(series, frames);
    if (status == Status::ok && model_.gradients()) {
      series.transpose();
      status = propagate(series, frames);
    }
    if (status == Status::ok && model_.has(AIGPU_MEL_D_INPUT)) {
      status = inputs(frames);
    }
    return status;
  }

private:
  const Data& data_;
  const Model& model_;
  const Config& c_;
  size_t batch_;
  Metrics& metrics_;
  Filters filters_;
  ProjectionTable projection_;
  double* energy_;
  double* adjoint_;
  double* power_;
  Sums sums_;
  Range range_;

  size_t row(size_t time) const {
    return batch_*c_.frames + time;
  }

  Status accumulate(size_t frame) {
    for (size_t m = 0; m < c_.bands; ++m) {
      sums_.set(m, {});
    }
    for (size_t k = 0; k < model_.bins(); ++k) {
      Magnitude magnitude;
      size_t bin = frame*model_.bins() + k;
      Status status = Magnitude::evaluate(data_, bin, magnitude);
      if (status != Status::ok) {
        return status;
      }
      if (power_) {
        power_[bin] = magnitude.power;
      }
      status = filters_.visit(k, [&](size_t band, double weight) {
        sums_.product(band, magnitude.power, weight);
      });
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t m = 0; m < c_.bands; ++m) {
      auto compressed = Compressed::apply(c_, sums_.get(m).value());
      if (!__builtin_isfinite(compressed.value) || !__builtin_isfinite(compressed.slope)) {
        return Status::overflow;
      }
      size_t at = frame*c_.bands+m;
      energy_[at] = compressed.value;
      if (adjoint_) {
        adjoint_[at] = compressed.slope;
      }
      range_.add(compressed.value);
    }
    return Status::ok;
  }

  Status publish(const Series& series, size_t frames) const {
    for (size_t t = 0; t < frames; ++t) {
      size_t start = row(t)*c_.bands;
      for (size_t i = 0; i < model_.channels(); ++i) {
        // Nonconstant cosine coefficients and time differences
        // annihilate the feature bias. Avoid adding and subtracting
        // that potentially large constant before their calculation.
        bool absolute = !c_.cepstra || !i;
        auto relative = [&](size_t m) {
          return range_.relative(c_, energy_[start+m]);
        };
        double value = absolute ? projection_.forward(i, [&](size_t m) {
          return range_.map(c_, energy_[start+m]);
        }) : projection_.forward(i, relative);
        double clean = absolute && c_.order && (c_.bias || c_.top)
                     ? projection_.forward(i, relative) : value;
        Status status = series.emit(t, i, value, clean);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return series.finish();
  }

  Status propagate(const Series& series, size_t frames) const {
    Total limit;
    if (c_.top) {
      for (size_t t = 0; t < frames; ++t) {
        for (size_t m = 0; m < c_.bands; ++m) {
          if (range_.clipped(energy_[row(t)*c_.bands + m], c_.top)) {
            limit.add(seed(series, t, m));
          }
        }
      }
    }
    for (size_t t = 0; t < frames; ++t) {
      for (size_t m = 0; m < c_.bands; ++m) {
        size_t at = row(t)*c_.bands + m;
        double x = energy_[at];
        double gradient = 0;
        if (!range_.clipped(x, c_.top)) {
          gradient = seed(series, t, m) + range_.share(x, limit);
        }
        adjoint_[at] *= gradient;
        if (!__builtin_isfinite(adjoint_[at])) {
          return Status::overflow;
        }
      }
    }
    return Status::ok;
  }

  double seed(const Series& series, size_t time, size_t band) const {
    return c_.gain * projection_.transpose(band, [&](size_t channel) {
      return series.gradient(time, channel);
    });
  }

  Status inputs(size_t frames) const {
    size_t bins = model_.bins();
    for (size_t t = 0; t < frames; ++t) {
      size_t first = row(t)*c_.bands;
      for (size_t k = 0; k < bins; ++k) {
        Total sum;
        Status status = filters_.visit(k, [&](size_t band, double weight) {
          double a = adjoint_[first+band];
          double term = a * weight;
          sum.add(term);
          sum.add(fma(a, weight, -term));
        });
        size_t bin = row(t)*bins+k;
        Magnitude magnitude;
        if (status == Status::ok) {
          status = Magnitude::evaluate(data_, bin, magnitude);
        }
        if (status != Status::ok) {
          return status;
        }
        size_t start = bin*model_.components();
        status = data_.write(DInput, start, sum.value()*magnitude.real, metrics_);
        if (status == Status::ok && model_.components() == 2) {
          status = data_.write(DInput, start+1, sum.value()*magnitude.imag, metrics_);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    size_t last = row(c_.frames)*bins*model_.components();
    for (size_t i = row(frames)*bins*model_.components(); i < last; ++i) {
      Status status = data_.write(DInput, i, 0, metrics_);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::mel::detail
