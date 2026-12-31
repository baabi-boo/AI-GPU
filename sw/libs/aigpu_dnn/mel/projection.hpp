// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "bank.hpp"
#include "../stft/fourier.hpp"

namespace aigpu::dnn::mel {

namespace detail {

/// The cosine and the lifter are constant across time. Fold the
/// normalization and lifter into each row of the shared projection.
class ProjectionTable {
public:
  explicit ProjectionTable(const Data& data)
      : table_(data.temporary(Projection).data), model_(data.model) {}

  ProjectionTable(const Data&&) = delete;

  Status build() const {
    const auto& c = model_.config;
    for (size_t i = 0; i < c.cepstra; ++i) {
      double scale = 2;
      if (model_.has(AIGPU_MEL_ORTHO)) {
        scale = sqrt((i ? 2. : 1.) / c.bands);
      }
      if (c.lifter) {
        scale *= lifter(i+1, c.lifter);
      }
      for (size_t band = 0; band < c.bands; ++band) {
        // The phase advances by half a sample at the endpoints.
        auto z = spectral::detail::root(uint64_t(i)*(2*band+1), 4*size_t(c.bands));
        double weight = scale * z.real;
        if (!__builtin_isfinite(weight)) {
          return Status::overflow;
        }
        table_[i*c.bands + band] = weight;
      }
    }
    return Status::ok;
  }

  template <typename Access>
  double forward(size_t channel, Access value) const {
    if (!table_) {
      return value(channel);
    }
    Total sum;
    size_t bands = model_.config.bands;
    // Every nonconstant cosine is orthogonal to a constant input.
    // Remove the baseline before multiplication to prevent small
    // roundoff in the row sum from amplifying a large common offset.
    double reference = channel ? value(0) : 0;
    for (size_t j = 0; j < bands; ++j) {
      product(sum, value(j), table_[channel*bands+j]);
      if (reference) {
        product(sum, -reference, table_[channel*bands+j]);
      }
    }
    return sum.value();
  }

  template <typename Access>
  double transpose(size_t band, Access gradient) const {
    if (!table_) {
      return gradient(band);
    }
    Total sum;
    const auto& c = model_.config;
    for (size_t i = 0; i < c.cepstra; ++i) {
      product(sum, gradient(i), table_[i*c.bands+band]);
    }
    return sum.value();
  }

private:
  double* table_;
  const Model& model_;

  static double lifter(double number, double duration) {
    constexpr double pi = 3.14159265358979323846;
    double position = fmod(number, 2*duration);
    bool negative = position > duration;
    double offset = negative ? position-duration : position;
    offset = kernels::minimum(offset, duration-offset);
    return 1 + (negative ? -.5 : .5) * duration * sin(pi * offset / duration);
  }

  static void product(Total& sum, double a, double b) {
    double term = a*b;
    sum.add(term);
    sum.add(fma(a, b, -term));
  }
};

struct Prepare {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model&) {
    return 1;
  }

  static size_t elements(const Model& model) {
    return model.count(Bank);
  }

  static Status run(const Data& data, Interval, Metrics& metrics) {
    Filters filters(data);
    Status status = filters.prepare(data.model);
    if (status == Status::ok) {
      status = ProjectionTable(data).build();
    }
    return status == Status::ok ? filters.publish(data, metrics) : status;
  }
};

} // namespace detail

using Prepare = batch::Pass<Model, detail::Prepare>;

} // namespace aigpu::dnn::mel
