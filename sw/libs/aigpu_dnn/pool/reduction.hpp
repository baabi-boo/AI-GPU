// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "thermal.hpp"

namespace aigpu::dnn::pool::detail {

/// A window retains exactly the statistics required to distribute an
/// upstream scalar to input pixels. Slope is the common coefficient,
/// origin is a winning tap, p-norm or shift, and center is E[logit].
struct Local {
  double value = 0;
  double slope = 0;
  double origin = 0;
  double center = 0;
  double thermal = 0;
  size_t winner = SIZE_MAX;

  Status write(const Data& data, size_t position, Metrics& metrics) const {
    const Model& m = data.model;
    auto upstream = data.source(Model::Upstream);
    double dy = upstream.data ? upstream[position] : 0;
    if (m.reverse()) {
      double gradient = dy * slope;
      if (!__builtin_isfinite(gradient)) {
        return Status::overflow;
      }
      data.temporary(Slope)[position] = gradient;
      auto base = data.temporary(Origin);
      if (base.data) {
        base[position] = origin;
      }
      auto average = data.temporary(Center);
      if (average.data) {
        average[position] = center;
      }
    }
    if (m.wants(AIGPU_POOL_TEMPERATURE)) {
      double term = dy * thermal;
      if (!__builtin_isfinite(term)) {
        return Status::overflow;
      }
      data.temporary(Thermal)[position] = term;
    }
    Status status = data.write(Model::Result, position, value, metrics);
    if (status == Status::ok && m.switches()) {
      uint32_t code = winner == SIZE_MAX ? UINT32_MAX : static_cast<uint32_t>(winner);
      status = data.write(Model::Indices, 2 * position, code & 0xffff, metrics);
      if (status == Status::ok) {
        status = data.write(Model::Indices, 2 * position + 1, code >> 16, metrics);
      }
    }
    return status;
  }
};

class Reduction {
public:
  Reduction(const Data& data, const Domain& domain, size_t batch, size_t channel, size_t site)
      : data_(data), domain_(domain), batch_(batch), channel_(channel), site_(site),
        x_(data.source(Model::source(AIGPU_POOL_X))) {}

  Status evaluate(Local& output) {
    const Model& m = data_.model;
    auto accumulate = [&](size_t pixel, size_t tap) {
      double x = sample(pixel);
      if (!count_ || (m.config.mode == AIGPU_POOL_MAX ? x > high_ : x < low_)) {
        winner_ = pixel;
        tap_ = tap;
      }
      low_ = count_ ? kernels::minimum(low_, x) : x;
      high_ = count_ ? kernels::maximum(high_, x) : x;
      if (m.config.mode == AIGPU_POOL_RMS) {
        sum_.add(x * x);
      } else if (m.thermal() || m.mean() || m.config.mode == AIGPU_POOL_SUM) {
        sum_.add(x);
      }
      ++count_;
      return Status::ok;
    };
    Status status = domain_.neighborhood.visit(site_, false, accumulate);
    if (status != Status::ok || !count_) {
      return status;
    }
    if (!sum_.valid()) {
      return Status::overflow;
    }
    if (m.extrema()) {
      output.value = sample(winner_);
      output.winner = winner_;
      output.origin = static_cast<double>(tap_);
      output.slope = 1;
      return Status::ok;
    }
    if (m.thermal()) {
      return temperature(output);
    }
    if (m.config.mode == AIGPU_POOL_LP) {
      return power(output);
    }
    return arithmetic(output);
  }

private:
  const Data& data_;
  const Domain& domain_;
  size_t batch_;
  size_t channel_;
  size_t site_;
  Span<const float> x_;
  size_t count_ = 0;
  double low_ = 0;
  double high_ = 0;
  size_t winner_ = 0;
  size_t tap_ = 0;
  Total sum_;

  double sample(size_t pixel) const {
    return x_[domain_.input.offset(batch_, channel_, pixel)];
  }

  Status temperature(Local& output) const {
    double t = Domain::temperature(data_, channel_);
    if (!(t > 0) || !__builtin_isfinite(t)) {
      return Status::invalid_argument;
    }
    Distribution distribution(t, low_, high_, sum_.value() / count_);
    auto observe = [&](size_t pixel, size_t) {
      distribution.observe(sample(pixel));
      return Status::ok;
    };
    Status status = domain_.neighborhood.visit(site_, false, observe);
    if (status != Status::ok) {
      return status;
    }
    TemperatureResult result;
    status = distribution.summarize(data_.model.config.mode == AIGPU_POOL_SOFTMAX, result);
    if (status == Status::ok) {
      output.value = result.value;
      output.slope = 1 / result.mass;
      output.origin = distribution.origin();
      output.center = result.logit_mean;
      output.thermal = result.derivative;
    }
    return status;
  }

  Status power(Local& output) const {
    double scale = kernels::maximum(__builtin_fabs(low_), __builtin_fabs(high_));
    if (!scale) {
      return Status::ok;
    }
    double p = data_.model.config.power;
    Total powers;
    auto observe = [&](size_t pixel, size_t) {
      double magnitude = __builtin_fabs(sample(pixel)) / scale;
      powers.add(pow(magnitude, p));
      return Status::ok;
    };
    Status status = domain_.neighborhood.visit(site_, false, observe);
    if (status == Status::ok) {
      output.value = scale * pow(powers.value(), 1 / p);
      output.origin = output.value;
      output.slope = 1;
    }
    return status;
  }

  Status arithmetic(Local& output) const {
    const auto& m = data_.model;
    if (m.config.mode == AIGPU_POOL_SUM) {
      output.value = sum_.value();
      output.slope = 1;
      return Status::ok;
    }
    size_t n = m.config.divisor;
    if (!n) {
      n = m.flag(AIGPU_POOL_INCLUDE_PAD) ? domain_.neighborhood.padded_count(site_) : count_;
    }
    if (!n) {
      return Status::invalid_shape;
    }
    double mean = sum_.value() / n;
    if (m.config.mode == AIGPU_POOL_RMS) {
      output.value = sqrt(mean);
      output.slope = output.value > 0 ? (1. / n) / output.value : 0;
    } else {
      output.value = mean;
      output.slope = 1. / n;
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::pool::detail
